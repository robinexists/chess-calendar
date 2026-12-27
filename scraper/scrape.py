"""Fetch chess sessions from the links in sources.yaml and write the calendar data.

Outputs (all under docs/, served by GitHub Pages):
  events.json  - events for the web calendar
  events.ics   - the same events as a subscribable calendar feed
  status.json  - per-source result of the last run

If a source fails, its previously scraped events are kept so a temporary
outage doesn't blank it from the calendar.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import icalendar
import recurring_ical_events
import requests
import yaml
from bs4 import BeautifulSoup
from dateutil import parser as dateparser

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
LONDON = ZoneInfo("Europe/London")
UA = "Mozilla/5.0 (compatible; LondonChessCalendar/1.0; +https://github.com/robinexists/chess-calendar)"
PAST_DAYS = 14
FUTURE_DAYS = 180
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


# ---------------------------------------------------------------- helpers

def fetch(url: str) -> requests.Response:
    url = re.sub(r"^webcal://", "https://", url)
    r = requests.get(url, headers={"User-Agent": UA, "Accept-Language": "en-GB"}, timeout=30)
    r.raise_for_status()
    return r


def to_london(value) -> tuple[str, bool]:
    """Return (ISO string, all_day) for a date/datetime/string."""
    if isinstance(value, str):
        value = dateparser.isoparse(value) if re.match(r"\d{4}-\d{2}-\d{2}", value) else dateparser.parse(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=LONDON)
        return value.astimezone(LONDON).isoformat(), False
    if isinstance(value, date):
        return value.isoformat(), True
    raise ValueError(f"unrecognised date {value!r}")


def clean_text(s, limit: int = 600) -> str:
    if not s:
        return ""
    s = BeautifulSoup(html.unescape(str(s)), "html.parser").get_text(" ")
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def make_event(source: dict, title, start, end=None, location=None, url=None, description=None) -> dict:
    start_iso, all_day = to_london(start)
    end_iso = to_london(end)[0] if end else None
    title = clean_text(title, 200) or source["name"]
    uid = hashlib.sha1(f"{source['name']}|{title}|{start_iso}".encode()).hexdigest()[:16]
    return {
        "id": uid,
        "title": title,
        "start": start_iso,
        "end": end_iso,
        "allDay": all_day,
        "location": clean_text(location, 300) or source.get("location", ""),
        "url": url or source.get("link") or source["url"],
        "description": clean_text(description),
        "source": source["name"],
        "area": source.get("area", ""),
    }


def in_window(ev: dict, today: date) -> bool:
    d = date.fromisoformat(ev["start"][:10])
    return today - timedelta(days=PAST_DAYS) <= d <= today + timedelta(days=FUTURE_DAYS)


# ---------------------------------------------------------------- adapters

def parse_ical(source: dict, text: str, today: date) -> list[dict]:
    cal = icalendar.Calendar.from_ical(text)
    start = today - timedelta(days=PAST_DAYS)
    end = today + timedelta(days=FUTURE_DAYS)
    out = []
    for comp in recurring_ical_events.of(cal).between(start, end):
        dtstart = comp.get("DTSTART")
        if dtstart is None:
            continue
        dtend = comp.get("DTEND")
        out.append(make_event(
            source,
            comp.get("SUMMARY"),
            dtstart.dt,
            dtend.dt if dtend else None,
            comp.get("LOCATION"),
            str(comp.get("URL")) if comp.get("URL") else None,
            comp.get("DESCRIPTION"),
        ))
    return out


def meetup_ical_url(url: str) -> str:
    parts = [p for p in urlparse(url).path.split("/") if p]
    if not parts:
        raise ValueError("Meetup URL needs a group name, e.g. https://www.meetup.com/my-chess-group/")
    return f"https://www.meetup.com/{parts[0]}/events/ical/"


def iter_jsonld(node):
    if isinstance(node, list):
        for n in node:
            yield from iter_jsonld(n)
    elif isinstance(node, dict):
        yield node
        for key in ("@graph", "itemListElement", "item", "subEvent", "event", "events"):
            if key in node:
                yield from iter_jsonld(node[key])


def is_event(node: dict) -> bool:
    t = node.get("@type", "")
    types = t if isinstance(t, list) else [t]
    return any(isinstance(x, str) and x.endswith("Event") for x in types) and "startDate" in node


def jsonld_location(loc) -> str:
    if isinstance(loc, list):
        loc = loc[0] if loc else None
    if isinstance(loc, str):
        return loc
    if not isinstance(loc, dict):
        return ""
    name = loc.get("name", "")
    addr = loc.get("address", "")
    if isinstance(addr, dict):
        addr = ", ".join(str(addr[k]) for k in ("streetAddress", "addressLocality", "postalCode") if addr.get(k))
    return ", ".join(x for x in (name, addr) if x)


def parse_jsonld(source: dict, page: str, today: date) -> list[dict]:
    soup = BeautifulSoup(page, "html.parser")
    out, seen = [], set()
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or tag.get_text() or "")
        except json.JSONDecodeError:
            continue
        for node in iter_jsonld(data):
            if not is_event(node):
                continue
            key = (node.get("name"), node.get("startDate"))
            if key in seen:
                continue
            seen.add(key)
            try:
                out.append(make_event(
                    source, node.get("name"), node["startDate"], node.get("endDate"),
                    jsonld_location(node.get("location")), node.get("url"), node.get("description"),
                ))
            except (ValueError, OverflowError):
                continue
    return out


def parse_recurring(source: dict, today: date) -> list[dict]:
    out = []
    for slot in source.get("schedule", []):
        wd = WEEKDAYS.index(slot["weekday"].strip().lower())
        every = int(slot.get("every", 1))
        first = date.fromisoformat(str(slot["from"])) if slot.get("from") else None
        until = date.fromisoformat(str(slot["until"])) if slot.get("until") else None
        anchor = first or today
        d = anchor + timedelta(days=(wd - anchor.weekday()) % 7)
        while d <= today + timedelta(days=FUTURE_DAYS):
            if until and d > until:
                break
            if d >= today - timedelta(days=PAST_DAYS):
                st = datetime.combine(d, time.fromisoformat(slot["start"]), LONDON)
                en = datetime.combine(d, time.fromisoformat(slot["end"]), LONDON) if slot.get("end") else None
                out.append(make_event(source, slot.get("title", source["name"]), st, en,
                                      slot.get("location"), source["url"], slot.get("description")))
            d += timedelta(weeks=every)
    return out


WATCH_DIR = ROOT / "scraper" / "watch"


def watch_section(source: dict, text: str) -> str | None:
    w = source.get("watch")
    if not w:
        return None
    i = text.find(w["from"])
    if i < 0:
        return f"[section start '{w['from']}' not found on page]"
    j = text.find(w["to"], i) if w.get("to") else -1
    return text[i: j if j > 0 else i + 2000].strip()


def check_watch(source: dict, text: str) -> None:
    """Compare the watched page section with the last accepted snapshot.

    Snapshot lives in scraper/watch/<source>.txt. A first run creates it.
    A difference is recorded on the source so the workflow can raise an issue;
    edit sources.yaml and replace the snapshot with the new text to accept it.
    """
    section = watch_section(source, text)
    if section is None:
        return
    WATCH_DIR.mkdir(parents=True, exist_ok=True)
    snap = WATCH_DIR / (re.sub(r"[^a-z0-9]+", "-", source["name"].lower()).strip("-") + ".txt")
    if not snap.exists():
        snap.write_text(section + "\n")
        return
    accepted = snap.read_text().strip()
    if accepted != section:
        source["_changed"] = {"snapshot": str(snap.relative_to(ROOT)), "before": accepted, "after": section}


def find_key(node, key):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == key:
                yield v
            yield from find_key(v, key)
    elif isinstance(node, list):
        for x in node:
            yield from find_key(x, key)


def parse_eventbrite_organiser(source: dict, page: str) -> list[dict]:
    """Eventbrite organiser pages (/o/...) carry their upcoming events in __NEXT_DATA__."""
    tag = BeautifulSoup(page, "html.parser").find("script", id="__NEXT_DATA__")
    if not tag or not tag.string:
        raise RuntimeError("Eventbrite page has no __NEXT_DATA__ block")
    data = json.loads(tag.string)
    out = []
    for lst in find_key(data, "upcomingEvents"):
        for e in lst if isinstance(lst, list) else []:
            if e.get("is_cancelled") or not e.get("start_date"):
                continue
            tz = ZoneInfo(e.get("timezone") or "Europe/London")
            start = datetime.fromisoformat(f"{e['start_date']}T{e.get('start_time') or '00:00:00'}").replace(tzinfo=tz)
            end = None
            if not e.get("hide_end_date") and e.get("end_date"):
                end = datetime.fromisoformat(f"{e['end_date']}T{e.get('end_time') or '00:00:00'}").replace(tzinfo=tz)
                if end <= start:
                    end = None
            venue = e.get("primary_venue") or {}
            addr = (venue.get("address") or {}).get("localized_address_display", "")
            location = ", ".join(x for x in (venue.get("name"), addr) if x)
            out.append(make_event(source, e.get("name"), start, end, location, e.get("url"), e.get("summary")))
    return out


DAY = r"(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)"


def parse_designmynight(source: dict, page: str, today: date) -> list[dict]:
    """DesignMyNight event pages: schedule is in the text ("Every Tuesday 19:30 - 23:00" or
    "Tuesday 19th January 2027 19:00 - 22:00"); its JSON-LD times are unreliable, so only
    name/venue/link come from there."""
    meta = parse_jsonld(source, page, today)
    base = meta[0] if meta else {"title": source["name"], "location": "", "url": source["url"], "description": ""}
    soup = BeautifulSoup(page, "html.parser")
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    text = re.sub(r"\s+", " ", soup.get_text(" "))
    m = re.search(rf"Every {DAY} (\d\d:\d\d) - (\d\d:\d\d)", text)
    if m:
        slot = {"weekday": m.group(1), "start": m.group(2), "end": m.group(3), "title": base["title"],
                "location": base["location"], "description": base["description"]}
        events = parse_recurring({**source, "schedule": [slot]}, today)
        for e in events:
            e["url"] = base["url"]
        return events
    out = []
    for m in re.finditer(rf"{DAY} (\d{{1,2}})(?:st|nd|rd|th)? ([A-Z][a-z]+) (\d{{4}}) (\d\d:\d\d) - (\d\d:\d\d)", text):
        d = datetime.strptime(f"{m.group(2)} {m.group(3)} {m.group(4)}", "%d %B %Y").date()
        st = datetime.combine(d, time.fromisoformat(m.group(5)), LONDON)
        en = datetime.combine(d, time.fromisoformat(m.group(6)), LONDON)
        out.append(make_event(source, base["title"], st, en, base["location"], base["url"], base["description"]))
    if not out:
        raise RuntimeError("couldn't find a day and time on the DesignMyNight page")
    return list({e["id"]: e for e in out}.values())


def scrape(source: dict, today: date) -> tuple[list[dict], str]:
    kind = source.get("type", "auto")
    url = source["url"]
    host = urlparse(url).netloc.lower()

    if kind == "recurring":
        # Schedule comes from config; check the page still advertises it.
        soup = BeautifulSoup(fetch(url).text, "html.parser")
        for t in soup(["script", "style", "noscript"]):
            t.decompose()
        text = re.sub(r"\s+", " ", soup.get_text(" "))
        missing = [x for x in source.get("expect", []) if x.lower() not in text.lower()]
        if missing:
            raise RuntimeError(f"page no longer mentions {missing} - schedule may have changed, check {url}")
        check_watch(source, text)
        return parse_recurring(source, today), "recurring"

    if kind == "meetup" or (kind == "auto" and "meetup.com" in host and "/events/ical" not in url):
        return parse_ical(source, fetch(meetup_ical_url(url)).text, today), "meetup-ical"

    if kind == "designmynight" or (kind == "auto" and "designmynight.com" in host):
        return parse_designmynight(source, fetch(url).text, today), "designmynight"

    if kind == "eventbrite" or (kind == "auto" and "eventbrite." in host and re.match(r"/o/", urlparse(url).path)):
        return parse_eventbrite_organiser(source, fetch(url.split("?")[0]).text), "eventbrite-organiser"

    resp = fetch(url)
    body = resp.text
    if kind == "ical" or (kind == "auto" and (
            "text/calendar" in resp.headers.get("content-type", "") or body.lstrip().startswith("BEGIN:VCALENDAR"))):
        return parse_ical(source, body, today), "ical"

    if kind in ("jsonld", "auto"):
        events = parse_jsonld(source, body, today)
        if events or kind == "jsonld":
            return events, "jsonld"
        # Auto: look for a linked iCal feed on the page
        soup = BeautifulSoup(body, "html.parser")
        link = soup.find("a", href=re.compile(r"(\.ics(\?|$)|^webcal:|/ical/?$)", re.I)) or \
            soup.find("link", type="text/calendar")
        if link and link.get("href"):
            feed = requests.compat.urljoin(url, link["href"])
            return parse_ical(source, fetch(feed).text, today), f"ical (linked: {feed})"
        raise RuntimeError("no events found: page has no iCal feed or schema.org Event data — "
                           "this source needs a custom adapter or type: recurring")

    raise ValueError(f"unknown type {kind!r}")


# ---------------------------------------------------------------- main

def main() -> int:
    today = datetime.now(LONDON).date()
    config = yaml.safe_load((ROOT / "sources.yaml").read_text()) or {}
    sources = config.get("sources") or []

    previous = {}
    prev_file = DOCS / "events.json"
    if prev_file.exists():
        for ev in json.loads(prev_file.read_text()).get("events", []):
            previous.setdefault(ev["source"], []).append(ev)

    all_events, status = [], []
    for src in sources:
        entry = {"name": src["name"], "url": src["url"]}
        try:
            events, method = scrape(src, today)
            events = [e for e in events if in_window(e, today)]
            if src.get("include"):  # keep only events whose title matches this regex
                events = [e for e in events if re.search(src["include"], e["title"], re.I)]
            if src.get("paused"):  # shown greyed out on the page, left out of the .ics feed
                for e in events:
                    e["paused"] = True
                    e["pausedNote"] = src.get("paused_note", "Paused")
            entry["paused"] = bool(src.get("paused"))
            entry.update(ok=True, method=method, count=len(events))
            if src.get("_changed"):
                entry["changed"] = src.pop("_changed")
        except Exception as exc:  # keep going; fall back to last good data
            events = [e for e in previous.get(src["name"], []) if in_window(e, today)]
            entry.update(ok=False, error=f"{type(exc).__name__}: {exc}"[:300], count=len(events), stale=True)
        all_events.extend(events)
        status.append(entry)
        flag = "ok " if entry["ok"] else "ERR"
        print(f"[{flag}] {src['name']}: {entry['count']} events {entry.get('method') or entry.get('error')}")
        if entry.get("changed"):
            print(f"      ! watched section changed on {src['url']}")

    if config.get("commute_from"):
        from commute import add_commutes
        add_commutes(all_events, str(config["commute_from"]))

    unique = {e["id"]: e for e in all_events}
    events = sorted(unique.values(), key=lambda e: (e["start"], e["title"]))
    colours = {s["name"]: s.get("colour") for s in sources if s.get("colour")}

    DOCS.mkdir(exist_ok=True)
    payload = {"sources": [s["name"] for s in sources], "colours": colours,
               "commuteFrom": config.get("commute_from"), "events": events}
    new_json = json.dumps(payload, indent=1, ensure_ascii=False)
    status_file = DOCS / "status.json"
    old_status = json.loads(status_file.read_text()).get("sources") if status_file.exists() else None
    events_changed = not prev_file.exists() or prev_file.read_text() != new_json
    if events_changed:
        prev_file.write_text(new_json)
        write_ics(events)
    # Only rewrite status when something changed, so quiet days make no commit.
    if events_changed or old_status != status:
        status_file.write_text(json.dumps(
            {"updated": datetime.now(LONDON).isoformat(timespec="minutes"), "sources": status},
            indent=1, ensure_ascii=False))
    else:
        print("no changes")
    return 0


def write_ics(events: list[dict]) -> None:
    cal = icalendar.Calendar()
    cal.add("prodid", "-//London Chess Calendar//EN")
    cal.add("version", "2.0")
    cal.add("x-wr-calname", "London Chess Sessions")
    cal.add("x-wr-timezone", "Europe/London")
    for e in events:
        if e.get("paused"):
            continue
        ve = icalendar.Event()
        ve.add("uid", f"{e['id']}@london-chess-calendar")
        ve.add("summary", e["title"])
        if e["allDay"]:
            ve.add("dtstart", date.fromisoformat(e["start"]))
        else:
            ve.add("dtstart", datetime.fromisoformat(e["start"]))
            if e["end"] and "T" in e["end"]:
                ve.add("dtend", datetime.fromisoformat(e["end"]))
        if e["location"]:
            ve.add("location", e["location"])
        ve.add("url", e["url"])
        ve.add("description", f"{e['description']}\n\nSource: {e['source']} — {e['url']}".strip())
        ve.add("dtstamp", datetime.now(LONDON))
        cal.add_component(ve)
    (DOCS / "events.ics").write_bytes(cal.to_ical())


if __name__ == "__main__":
    sys.exit(main())
