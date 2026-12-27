# London Chess Calendar

A calendar of chess sessions around London, rebuilt every day from the club and event pages listed in [`sources.yaml`](sources.yaml).

- **Web calendar:** `docs/index.html` (served by GitHub Pages) — month / week / list views, filter by source, search.
- **Subscribe:** `docs/events.ics` — add it to Google Calendar, Apple Calendar or Outlook as a subscribed calendar.

## How it stays up to date

`.github/workflows/update.yml` runs daily (and on every push to `main`):

1. `scraper/scrape.py` visits each source in `sources.yaml`.
2. It writes `docs/events.json`, `docs/events.ics` and `docs/status.json`, and commits them if anything changed.
3. The `docs/` folder is deployed to GitHub Pages.

If a source can't be fetched, its last good events are kept and the failure is shown under **Sources** on the page.

## Adding a source

Add an entry to `sources.yaml` and push — the calendar rebuilds automatically. Supported automatically:

| Source kind | `type` |
|---|---|
| iCal / webcal feed | `ical` (or `auto`) |
| Meetup group page | `meetup` (or `auto`) |
| Pages with schema.org Event data (Eventbrite, many club sites) | `jsonld` (or `auto`) |
| A page that just says "every Tuesday 7pm" | `recurring` with a `schedule` |

Sites that need custom parsing get their own adapter in `scraper/scrape.py`.

## Run locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python scraper/scrape.py
cd docs && python3 -m http.server 8000
```

## Pausing a source (e.g. a winter break)

Paused sources show greyed out on the calendar and are left out of the .ics feed.
On GitHub go to **Actions → Pause or resume a source → Run workflow**, enter the source name and pick
`pause` or `resume`. The calendar republishes within a couple of minutes.

## Commute colouring

Events are coloured by public-transport time from `commute_from` in `sources.yaml` (currently `W12`),
using TfL's Journey Planner for a weekday 5:30pm departure. Times are cached per venue in
`scraper/commute_cache.json`; change `commute_from` (e.g. to your full postcode) and they are recalculated.
