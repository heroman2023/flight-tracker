import csv
import json
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import requests

DEFAULT_ORIGIN = "MUC"
DEFAULT_DESTINATIONS = ["DFW", "IAH", "AUS", "SAT"]
CURRENCY = "EUR"
TRAVEL_CLASS = "2"  # 1 = Economy, 2 = Premium Economy, 3 = Business, 4 = First
TRAVEL_CLASS_LABEL = "Premium Economy"

LATEST_JSON = Path("latest.json")

DEFAULT_OUTBOUND_START = date(2027, 9, 21)
DEFAULT_OUTBOUND_END = date(2027, 9, 25)
DEFAULT_RETURN_START = date(2027, 10, 12)
DEFAULT_RETURN_END = date(2027, 10, 16)


def date_range(start: date, end: date):
    cur = start
    while cur <= end:
        yield cur
        cur += timedelta(days=1)


def prompt_airport_codes(prompt_text: str, defaults: list[str], allow_multiple: bool) -> list[str]:
    default_display = ",".join(defaults)
    while True:
        raw = input(f"{prompt_text} [{default_display}]: ").strip()
        if not raw:
            return defaults

        codes = [c.strip().upper() for c in re.split(r"[,\s;]+", raw) if c.strip()]
        if not codes:
            print("Bitte mindestens einen gültigen IATA-Code (z. B. MUC) eingeben.")
            continue

        if not allow_multiple and len(codes) != 1:
            print("Bitte genau einen Abflugort (IATA-Code) eingeben.")
            continue

        if all(re.fullmatch(r"[A-Z]{3}", c) for c in codes):
            return list(dict.fromkeys(codes))

        print("Ungültiges Format. Bitte 3-stellige IATA-Codes verwenden (z. B. MUC oder DFW,IAH,AUS).")


def prompt_date(prompt_text: str, default: date, min_date: date | None = None) -> date:
    while True:
        raw = input(f"{prompt_text} [{default.isoformat()}]: ").strip()
        if not raw:
            parsed = default
        else:
            parsed = None
            for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
                try:
                    parsed = datetime.strptime(raw, fmt).date()
                    break
                except ValueError:
                    continue
            if parsed is None:
                print("Ungültiges Datumsformat. Bitte YYYY-MM-DD (z. B. 2027-09-21) oder TT.MM.JJJJ verwenden.")
                continue

        if min_date and parsed < min_date:
            print(f"Das Datum darf nicht vor {min_date.isoformat()} liegen.")
            continue

        return parsed


def prompt_optional_int(prompt_text: str, min_val: int = 0) -> int | None:
    while True:
        raw = input(f"{prompt_text} [Enter = kein Limit]: ").strip()
        if not raw:
            return None
        try:
            val = int(raw)
        except ValueError:
            print("Bitte eine ganze Zahl eingeben oder Enter drücken.")
            continue
        if val < min_val:
            print(f"Der Wert muss mindestens {min_val} sein.")
            continue
        return val


def build_date_pairs(
    outbound_start: date,
    outbound_end: date,
    return_start: date,
    return_end: date,
    min_nights: int | None,
    max_nights: int | None,
) -> list[tuple[date, date]]:
    pairs = []
    for out_d in date_range(outbound_start, outbound_end):
        for ret_d in date_range(return_start, return_end):
            nights = (ret_d - out_d).days
            if nights < 0:
                continue
            if min_nights is not None and nights < min_nights:
                continue
            if max_nights is not None and nights > max_nights:
                continue
            pairs.append((out_d, ret_d))
    return pairs


def build_csv_path(origin: str, destinations: list[str]) -> Path:
    dest_part = "-".join(d.lower() for d in destinations[:3])
    if len(destinations) > 3:
        dest_part += f"-plus{len(destinations) - 3}"
    return Path(f"flight_prices_{origin.lower()}_{dest_part}_premium_economy.csv")


def fetch_best_price_serpapi(
    origin: str,
    destination: str,
    outbound: date,
    ret: date,
    api_key: str,
    retries: int = 3,
) -> dict:
    params = {
        "engine": "google_flights",
        "departure_id": origin,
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
                timeout=(10, 60),
            )
            resp.raise_for_status()
            data = resp.json()
            break
        except requests.RequestException as exc:
            if attempt == retries:
                print(
                    f"WARNUNG: Timeout/Fehler bei {origin}->{destination} "
                    f"{outbound}..{ret} nach {retries} Versuchen: {exc}",
                    flush=True,
                )
                return {"price": None, "airlines": "", "stops": None}
            sleep_s = 2 ** attempt
            print(
                f"Retry {attempt}/{retries} für {origin}->{destination} "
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

    origin = prompt_airport_codes("Abflugort (IATA)", [DEFAULT_ORIGIN], allow_multiple=False)[0]
    destinations = prompt_airport_codes(
        "Ankunftsorte (IATA, kommagetrennt)",
        DEFAULT_DESTINATIONS,
        allow_multiple=True,
    )

    outbound_start = prompt_date("Abflug von (YYYY-MM-DD)", DEFAULT_OUTBOUND_START)
    outbound_end = prompt_date("Abflug bis (YYYY-MM-DD)", DEFAULT_OUTBOUND_END, min_date=outbound_start)
    return_start = prompt_date("Rückflug von (YYYY-MM-DD)", DEFAULT_RETURN_START, min_date=outbound_start)
    return_end = prompt_date("Rückflug bis (YYYY-MM-DD)", DEFAULT_RETURN_END, min_date=return_start)

    min_nights = prompt_optional_int("Mindestaufenthalt in Nächten", min_val=0)
    max_nights = prompt_optional_int("Maximalaufenthalt in Nächten", min_val=min_nights or 0)

    date_pairs = build_date_pairs(
        outbound_start, outbound_end, return_start, return_end, min_nights, max_nights
    )
    if not date_pairs:
        raise RuntimeError("Keine gültigen Abflug-/Rückflug-Kombinationen mit den gewählten Filtern.")

    total_queries = len(date_pairs) * len(destinations)
    print(
        f"Datums-Kombinationen: {len(date_pairs)} × {len(destinations)} Flughäfen = {total_queries} API-Abfragen",
        flush=True,
    )

    confirm = input("Abfragen starten? [J/n]: ").strip().lower()
    if confirm in {"n", "nein", "no"}:
        print("Abgebrochen.", flush=True)
        return

    out_csv = build_csv_path(origin, destinations)
    print(f"Speichere Ergebnisse in: {out_csv}", flush=True)

    checked_at = datetime.now(timezone.utc).isoformat()
    file_exists = out_csv.exists()

    rows = []
    for dest in destinations:
        print(f"Starte Abfragen für {origin} -> {dest}...", flush=True)
        for out_d, ret_d in date_pairs:
            info = fetch_best_price_serpapi(origin, dest, out_d, ret_d, api_key)
            rows.append({
                "checked_at_utc": checked_at,
                "origin": origin,
                "destination": dest,
                "travel_class": TRAVEL_CLASS_LABEL,
                "outbound_date": out_d.isoformat(),
                "return_date": ret_d.isoformat(),
                "nights": (ret_d - out_d).days,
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
        "nights",
        "min_price_eur",
        "stops",
        "airlines",
    ]
    with out_csv.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
        writer.writerows(rows)

    valid = [r for r in rows if r["min_price_eur"] is not None]
    if valid:
        cheapest = min(valid, key=lambda r: r["min_price_eur"])

        by_destination = {}
        for dest in destinations:
            dest_valid = [r for r in valid if r["destination"] == dest]
            if dest_valid:
                best = min(dest_valid, key=lambda r: r["min_price_eur"])
                by_destination[dest] = {
                    "price": best["min_price_eur"],
                    "outbound_date": best["outbound_date"],
                    "return_date": best["return_date"],
                    "nights": best["nights"],
                    "airlines": best["airlines"],
                    "stops": best["stops"],
                }

        summary = {
            "origin": origin,
            "destination": cheapest["destination"],
            "travel_class": TRAVEL_CLASS_LABEL,
            "price": cheapest["min_price_eur"],
            "currency": CURRENCY,
            "outbound_date": cheapest["outbound_date"],
            "return_date": cheapest["return_date"],
            "nights": cheapest["nights"],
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
            f"Günstigste Kombi ({TRAVEL_CLASS_LABEL}): {origin} -> {cheapest['destination']} "
            f"{cheapest['outbound_date']} -> {cheapest['return_date']} ({cheapest['nights']} Nächte) "
            f"für {cheapest['min_price_eur']} {CURRENCY} ({cheapest['airlines']})",
            flush=True,
        )
        for dest, info in by_destination.items():
            print(
                f"  {dest}: {info['outbound_date']} -> {info['return_date']} ({info['nights']} Nächte) "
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
