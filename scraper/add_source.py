"""Handle an "Add a chess source" issue: try the link, and add it to sources.yaml if events are found.

Reads the issue body from $ISSUE_BODY (GitHub issue-form markdown).
Writes the comment to post into comment.md and prints ADDED=true|false.
"""

from __future__ import annotations

import os
import re
import sys
from datetime import datetime
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))
import scrape  # noqa: E402

FIELDS = {"Link": "url", "Name": "name", "Only events whose title contains (optional)": "include",
          "Area of London (optional)": "area", "Default venue (optional)": "location"}


def parse_issue(body: str) -> dict:
    out = {}
    for heading, value in re.findall(r"^###\s+(.+?)\s*\n+(.*?)(?=\n###\s|\Z)", body, re.S | re.M):
        key = FIELDS.get(heading.strip())
        value = value.strip()
        if key and value and value != "_No response_":
            out[key] = value
    return out


def main() -> int:
    fields = parse_issue(os.environ.get("ISSUE_BODY", ""))
    comment = Path("comment.md")
    url, name = fields.get("url", ""), fields.get("name", "")
    if not re.match(r"^(https?|webcal)://\S+$", url) or not name:
        comment.write_text("I couldn't read a link and a name from this issue. Edit it to fill both in and I'll try again.")
        print("ADDED=false")
        return 0

    config_path = scrape.ROOT / "sources.yaml"
    config = yaml.safe_load(config_path.read_text()) or {}
    existing = config.get("sources") or []
    if any(s["name"] == name or (s["url"] == url and s.get("include") == fields.get("include")) for s in existing):
        comment.write_text(f"A source with this link or the name **{name}** is already in `sources.yaml`.")
        print("ADDED=false")
        return 0

    source = {"name": name, "url": url}
    for k in ("include", "area", "location"):
        if fields.get(k):
            source[k] = fields[k]

    today = datetime.now(scrape.LONDON).date()
    try:
        events, method = scrape.scrape(dict(source), today)
        events = [e for e in events if scrape.in_window(e, today)]
        if source.get("include"):
            events = [e for e in events if re.search(source["include"], e["title"], re.I)]
    except Exception as exc:
        comment.write_text(
            f"I couldn't pull events automatically from {url}.\n\n> {type(exc).__name__}: {str(exc)[:400]}\n\n"
            "This usually means the page has no calendar feed or event data. If the sessions are a regular "
            "weekly slot, it can be added as a `recurring` source in `sources.yaml` (see the examples there), "
            "and I'll leave this issue open for that.")
        print("ADDED=false")
        return 0

    if not events:
        comment.write_text(
            f"I read {url} ({method}) but found no upcoming events"
            + (f" matching `{source['include']}`" if source.get("include") else "")
            + ". Check the link or the title filter and edit the issue to retry.")
        print("ADDED=false")
        return 0

    if not existing:
        config_text = re.sub(r"^sources:\s*\[\]\s*$", "sources:", config_path.read_text(), flags=re.M)
    else:
        config_text = config_path.read_text()
    entry = yaml.safe_dump([source], allow_unicode=True, sort_keys=False, width=1000)
    config_text = config_text.rstrip("\n") + "\n\n" + re.sub(r"^", "  ", entry, flags=re.M).rstrip() + "\n"
    config_path.write_text(config_text)

    sample = "\n".join(f"- {e['start'][:16].replace('T', ' ')} — {e['title']}" for e in events[:8])
    more = f"\n- …and {len(events) - 8} more" if len(events) > 8 else ""
    comment.write_text(
        f"Added **{name}** to the calendar: found {len(events)} upcoming events ({method}).\n\n{sample}{more}\n\n"
        "The calendar refreshes now and then daily from this link.")
    print("ADDED=true")
    return 0


if __name__ == "__main__":
    sys.exit(main())
