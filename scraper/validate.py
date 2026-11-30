"""Check a generated .ics against the events parsed from the page, using the icalendar package."""
from __future__ import annotations

import sys
from datetime import datetime

import icalendar


class ValidationError(Exception):
    pass


def _events(ics_text: str) -> list[dict]:
    cal = icalendar.Calendar.from_ical(ics_text)
    tzids = [str(tz["TZID"]) for tz in cal.walk("VTIMEZONE")]
    if tzids != ["Europe/Paris"]:
        raise ValidationError(f"expected one Europe/Paris VTIMEZONE, got {tzids}")
    out = []
    for ve in cal.walk("VEVENT"):
        start = ve.decoded("DTSTART")
        end = ve.decoded("DTEND")
        if start.tzinfo is None or str(start.tzinfo) != "Europe/Paris":
            raise ValidationError(f"{ve['UID']}: DTSTART not in Europe/Paris ({start!r})")
        if end <= start:
            raise ValidationError(f"{ve['UID']}: DTEND not after DTSTART")
        out.append({
            "uid": str(ve["UID"]),
            "start": start.replace(tzinfo=None).isoformat(timespec="minutes"),
            "title": str(ve["SUMMARY"]),
        })
    return sorted(out, key=lambda e: (e["start"], e["uid"]))


def validate(ics_text: str, page_records: dict[str, dict], state_count: int) -> str:
    """Raise ValidationError on mismatch; return a short human-readable report."""
    ics = _events(ics_text)
    if len(ics) != state_count:
        raise ValidationError(f"ics has {len(ics)} events, state has {state_count}")
    uids = [e["uid"] for e in ics]
    if len(set(uids)) != len(uids):
        raise ValidationError("duplicate UIDs in ics")

    page = sorted(page_records.values(), key=lambda e: (e["start"], e["uid"]))
    lo, hi = page[0]["start"], page[-1]["start"]
    window = [e for e in ics if lo <= e["start"] <= hi]
    if len(window) != len(page):
        raise ValidationError(f"page has {len(page)} events but ics has {len(window)} in {lo}..{hi}")
    for which, p, c in (("first", page[0], window[0]), ("last", page[-1], window[-1])):
        if (p["uid"], p["start"], p["title"]) != (c["uid"], c["start"], c["title"]):
            raise ValidationError(f"{which} event mismatch: page {p} vs ics {c}")
    return (
        f"ics OK: {len(ics)} events total, {len(page)} from page "
        f"(first {page[0]['start']} {page[0]['title']!r}, last {page[-1]['start']} {page[-1]['title']!r})"
    )


if __name__ == "__main__":  # quick manual check: python -m scraper.validate docs/ruhram.ics
    evs = _events(open(sys.argv[1], encoding="utf-8").read())
    print(f"{len(evs)} events; first {evs[0]}; last {evs[-1]}")
