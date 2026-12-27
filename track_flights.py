import csv
import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import requests

ORIGIN = "MUC"
DESTINATION = "DFW"
CURRENCY = "EUR"
TRAVEL_CLASS = "2"  # 1 = Economy, 2 = Premium Economy, 3 = Business, 4 = First
TRAVEL_CLASS_LABEL = "Premium Economy"

OUT_CSV = Path("flight_prices_muc_dfw_premium_economy.csv")
LATEST_JSON = Path("latest.json")

# 5 Abflugtage & 5 Rückflugtage (25 Kombinationen pro Lauf)
OUTBOUND_START = date(2027, 9, 21)
OUTBOUND_END = date(2027, 9, 25)
RETURN_START = date(2027, 10, 12)
RETURN_END = date(2027, 10, 16)


def date_range(start: date, end: date):
    cur = start
    while cur <= end:
        yield cur
        cur += timedelta(days=1)


def fetch_best_price_serpapi(outbound: date, ret: date, api_key: str) -> dict:
    params = {
        "engine": "google_flights",
        "departure_id": ORIGIN,
        "arrival_id": DESTINATION,
        "outbound_date": outbound.isoformat(),
        "return_date": ret.isoformat(),
        "currency": CURRENCY,
        "hl": "de",
        "type": "1",  # Round trip
        "travel_class": TRAVEL_CLASS,
        "api_key": api_key,
    }
    resp = requests.get("https://serpapi.com/search", params=params, timeout=30)
    resp.raise_for_status()
    data = resp.json()

    candidates = []
    for bucket in ("best_flights", "other_flights"):
        for item in data.get(bucket, []):
            price = item.get("price")
            if isinstance(price, (int, float)):
                flights = item.get("flights", [])
                airlines = sorted({f.get("airline", "") for f in flights if f.get("airline")})
                stops = max(0, len(flights) - 1) if flights else None
                candidates.append((price, ", ".join(airlines), stops))

    if not candidates:
        return {"price": None, "airlines": "", "stops": None}

    price, airlines, stops = min(candidates, key=lambda x: x[0])
    return {"price": price, "airlines": airlines, "stops": stops}


def main():
    api_key = os.environ.get("SERPAPI_API_KEY")
    if not api_key:
        raise RuntimeError("Bitte SERPAPI_API_KEY als Umgebungsvariable setzen.")

    checked_at = datetime.now(timezone.utc).isoformat()
    file_exists = OUT_CSV.exists()

    rows = []
    for out_d in date_range(OUTBOUND_START, OUTBOUND_END):
        for ret_d in date_range(RETURN_START, RETURN_END):
            info = fetch_best_price_serpapi(out_d, ret_d, api_key)
            rows.append({
                "checked_at_utc": checked_at,
                "origin": ORIGIN,
                "destination": DESTINATION,
                "travel_class": TRAVEL_CLASS_LABEL,
                "outbound_date": out_d.isoformat(),
                "return_date": ret_d.isoformat(),
                "min_price_eur": info["price"],
                "stops": info["stops"],
                "airlines": info["airlines"],
            })

    fieldnames = [
        "checked_at_utc",
        "origin",
        "destination",
        "travel_class",
        "outbound_date",
        "return_date",
        "min_price_eur",
        "stops",
        "airlines",
    ]
    with OUT_CSV.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
        writer.writerows(rows)

    valid = [r for r in rows if r["min_price_eur"] is not None]
    if valid:
        cheapest = min(valid, key=lambda r: r["min_price_eur"])
        summary = {
            "origin": ORIGIN,
            "destination": DESTINATION,
            "travel_class": TRAVEL_CLASS_LABEL,
            "price": cheapest["min_price_eur"],
            "currency": CURRENCY,
            "outbound_date": cheapest["outbound_date"],
            "return_date": cheapest["return_date"],
            "airlines": cheapest["airlines"],
            "stops": cheapest["stops"],
            "checked_at_utc": checked_at,
        }
        LATEST_JSON.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(
            f"Günstigste Kombi ({TRAVEL_CLASS_LABEL}): {cheapest['outbound_date']} -> "
            f"{cheapest['return_date']} für {cheapest['min_price_eur']} {CURRENCY} "
            f"({cheapest['airlines']})"
        )
    else:
        print("Keine gültigen Preise in diesem Durchlauf gefunden; latest.json unverändert gelassen.")


if __name__ == "__main__":
    main()
