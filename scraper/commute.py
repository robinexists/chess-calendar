"""Public-transport commute times (minutes) from a home postcode to each event's venue.

Uses TfL's Journey Planner (no key needed) for a weekday 17:30 departure, and
postcodes.io to turn postcodes / postcode districts into coordinates.
Results are cached in scraper/commute_cache.json so each venue is looked up once.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path

import requests

CACHE = Path(__file__).resolve().parent / "commute_cache.json"
FULL_PC = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})\b")
OUT_PC = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\b(?=\s*(?:,|$|England|United Kingdom))")
UA = {"User-Agent": "LondonChessCalendar/1.0"}


def coords(place: str) -> str | None:
    """'W6 0JD' or 'W12' -> 'lat,lon' via postcodes.io."""
    place = place.strip().upper()
    url = (f"https://api.postcodes.io/postcodes/{place.replace(' ', '')}" if " " in place
           else f"https://api.postcodes.io/outcodes/{place}")
    r = requests.get(url, headers=UA, timeout=20)
    if r.status_code != 200:
        return None
    res = r.json()["result"]
    return f"{res['latitude']:.5f},{res['longitude']:.5f}"


def venue_key(location: str) -> str | None:
    loc = (location or "").upper()
    m = FULL_PC.search(loc)
    if m:
        return f"{m.group(1)} {m.group(2)}"
    m = OUT_PC.search(loc)
    return m.group(1) if m else None


def journey_minutes(origin: str, dest: str) -> int | None:
    d = date.today()
    d += timedelta(days=(1 - d.weekday()) % 7 or 7)  # next Tuesday
    url = f"https://api.tfl.gov.uk/Journey/JourneyResults/{origin}/to/{dest}"
    params = {"date": d.strftime("%Y%m%d"), "time": "1730", "timeIs": "Departing",
              "mode": "tube,overground,elizabeth-line,dlr,bus,national-rail,tram,walking"}
    r = requests.get(url, params=params, headers=UA, timeout=30)
    if r.status_code != 200:
        return None
    durations = [j["duration"] for j in r.json().get("journeys", [])]
    return min(durations) if durations else None


def add_commutes(events: list[dict], home: str) -> None:
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    if cache.get("_home") != home:
        cache = {"_home": home}
    origin = None
    for e in events:
        key = venue_key(e.get("location", ""))
        if not key:
            continue
        if key not in cache:
            try:
                origin = origin or coords(home)
                dest = coords(key) or coords(key.split()[0])  # unknown postcode -> its district
                cache[key] = journey_minutes(origin, dest) if origin and dest else None
            except requests.RequestException:
                continue  # try again next run
            print(f"      commute {home} -> {key}: {cache[key]} min")
        if cache.get(key) is not None:
            e["commute"] = cache[key]
    CACHE.write_text(json.dumps(cache, indent=1, sort_keys=True) + "\n")
