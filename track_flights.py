import csv
import json
import os
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import requests

ORIGIN = "MUC"
DESTINATIONS = ["DFW", "IAH", "AUS", "SAT"]
CURRENCY = "EUR"
TRAVEL_CLASS = "2"  # 1 = Economy, 2 = Premium Economy, 3 = Business, 4 = First
TRAVEL_CLASS_LABEL = "Premium Economy"

OUT_CSV = Path("flight_prices_muc_texas_premium_economy.csv")
LATEST_JSON = Path("latest.json")

# 5 Abflugtage & 5 Rückflugtage × 4 Flughäfen = 100 Kombinationen pro Lauf
OUTBOUND_START = date(2027, 9, 21)
OUTBOUND_END = date(2027, 9, 25)
RETURN_START = date(2027, 10, 12)
RETURN_END = date(2027, 10, 16)


def date_range(start: date, end: date):
    cur = start
    while cur <= end:
        yield cur
        cur += timedelta(days=1)


def fetch_best_price_serpapi(
    destination: str,
    outbound: date,
    ret: date,
    api_key: str,
    retries: int = 3,
) -> dict:
    params = {
        "engine": "google_flights",
        "departure_id": ORIGIN,
        "arrival_id": destination,
        "outbound_date": outbound.isoformat(),
        "return_date": ret.isoformat(),
        "currency": CURRENCY,
        "hl": "de",
        "type": "1",  # Round trip
        "travel_class": TRAVEL_CLASS,
        "api_key": api_key,
    }

    data = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.get(
                "https://serpapi.com/search",
                params=params,
                timeout=(10, 60),  # Connect: 10s, Read: 60s
            )
            resp.raise_for_status()
            data = resp.json()
            break
        except requests.RequestException as exc:
            if attempt == retries:
                print(
                    f"WARNUNG: Timeout/Fehler bei {ORIGIN}->{destination} "
                    f"{outbound}..{ret} nach {retries} Versuchen: {exc}",
                    flush=True,
                )
                return {"price": None, "airlines": "", "stops": None}
            sleep_s = 2 ** attempt
            print(
                f"Retry {attempt}/{retries} für {ORIGIN}->{destination} "
                f"{outbound}..{ret} in {sleep_s}s ({exc})",
                flush=True,
            )
            time.sleep(sleep_s)

    if not data:
        return {"price": None, "airlines": "", "stops": None}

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
    for dest in DESTINATIONS:
        print(f"Starte Abfragen für {ORIGIN} -> {dest}...", flush=True)
        for out_d in date_range(OUTBOUND_START, OUTBOUND_END):
            for ret_d in date_range(RETURN_START, RETURN_END):
                info = fetch_best_price_serpapi(dest, out_d, ret_d, api_key)
                rows.append({
                    "checked_at_utc": checked_at,
                    "origin": ORIGIN,
                    "destination": dest,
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

        by_destination = {}
        for dest in DESTINATIONS:
            dest_valid = [r for r in valid if r["destination"] == dest]
            if dest_valid:
                best = min(dest_valid, key=lambda r: r["min_price_eur"])
                by_destination[dest] = {
                    "price": best["min_price_eur"],
                    "outbound_date": best["outbound_date"],
                    "return_date": best["return_date"],
                    "airlines": best["airlines"],
                    "stops": best["stops"],
                }

        summary = {
            "origin": ORIGIN,
            "destination": cheapest["destination"],
            "travel_class": TRAVEL_CLASS_LABEL,
            "price": cheapest["min_price_eur"],
            "currency": CURRENCY,
            "outbound_date": cheapest["outbound_date"],
            "return_date": cheapest["return_date"],
            "airlines": cheapest["airlines"],
            "stops": cheapest["stops"],
            "by_destination": by_destination,
            "checked_at_utc": checked_at,
        }
        LATEST_JSON.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(
            f"Günstigste Kombi ({TRAVEL_CLASS_LABEL}): {ORIGIN} -> {cheapest['destination']} "
            f"{cheapest['outbound_date']} -> {cheapest['return_date']} für "
            f"{cheapest['min_price_eur']} {CURRENCY} ({cheapest['airlines']})",
            flush=True,
        )
        for dest, info in by_destination.items():
            print(
                f"  {dest}: {info['outbound_date']} -> {info['return_date']} "
                f"für {info['price']} {CURRENCY} ({info['airlines']})",
                flush=True,
            )
    else:
        print(
            "Keine gültigen Preise in diesem Durchlauf gefunden; latest.json unverändert gelassen.",
            flush=True,
        )


if __name__ == "__main__":
    main()
