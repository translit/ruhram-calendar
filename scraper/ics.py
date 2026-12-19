"""Hand-written iCalendar (RFC 5545) output."""
from __future__ import annotations

from datetime import datetime, timezone

CAL_NAME = "Храм Всех Святых, Страсбург"
CAL_DESC = "Расписание богослужений с https://www.ruhram.eu/ru/calendar/ (обновляется автоматически)"
ADDRESS = "106 Rue du Général Conrad, 67000 Strasbourg, France"
APPLE_TITLE = "Eglise de Tous les Saints"   # the Apple Maps place name
# Apple Calendar shows a map only when LOCATION is "<X-TITLE>\n<address>", as in its own exports.
LOCATION = f"{APPLE_TITLE}\n{ADDRESS}"
LAT, LON = "48.590348", "7.786775"
TZID = "Europe/Paris"

VTIMEZONE = [
    "BEGIN:VTIMEZONE",
    f"TZID:{TZID}",
    f"X-LIC-LOCATION:{TZID}",
    "BEGIN:DAYLIGHT",
    "TZOFFSETFROM:+0100",
    "TZOFFSETTO:+0200",
    "TZNAME:CEST",
    "DTSTART:19700329T020000",
    "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU",
    "END:DAYLIGHT",
    "BEGIN:STANDARD",
    "TZOFFSETFROM:+0200",
    "TZOFFSETTO:+0100",
    "TZNAME:CET",
    "DTSTART:19701025T030000",
    "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU",
    "END:STANDARD",
    "END:VTIMEZONE",
]


def escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\n")
        .replace("\n", "\\n")
    )


def fold(line: str) -> str:
    """Fold to 75 octets per line without splitting UTF-8 characters."""
    out, cur, limit = [], b"", 75
    for ch in line:
        b = ch.encode("utf-8")
        if len(cur) + len(b) > limit:
            out.append(cur.decode("utf-8"))
            cur, limit = b"", 74  # continuation lines start with a space
        cur += b
    out.append(cur.decode("utf-8"))
    return "\r\n ".join(out)


def _local(iso: str) -> str:
    return datetime.fromisoformat(iso).strftime("%Y%m%dT%H%M%S")


def _utc(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _location_lines(other: str | None) -> list[str]:
    if other:  # service held elsewhere: plain address text, which Apple/Outlook geocode themselves
        return [f"LOCATION:{escape(other)}"]
    return [
        f"LOCATION:{escape(LOCATION)}",
        f"GEO:{LAT};{LON}",
        f'X-APPLE-STRUCTURED-LOCATION;VALUE=URI;X-ADDRESS="{ADDRESS}";'
        f'X-APPLE-RADIUS=70;X-TITLE="{APPLE_TITLE}":geo:{LAT},{LON}',
    ]


def render(events: list[dict], source_url: str) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ruhram-calendar//scraper//RU",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escape(CAL_NAME)}",
        f"X-WR-CALDESC:{escape(CAL_DESC)}",
        f"X-WR-TIMEZONE:{TZID}",
        "REFRESH-INTERVAL;VALUE=DURATION:PT3H",
        "X-PUBLISHED-TTL:PT3H",
        *VTIMEZONE,
    ]
    for ev in sorted(events, key=lambda e: (e["start"], e["uid"])):
        lines += [
            "BEGIN:VEVENT",
            f"UID:{ev['uid']}",
            f"DTSTAMP:{_utc(ev['last_modified'])}",
            f"CREATED:{_utc(ev['first_seen'])}",
            f"LAST-MODIFIED:{_utc(ev['last_modified'])}",
            f"SEQUENCE:{ev['sequence']}",
            f"DTSTART;TZID={TZID}:{_local(ev['start'])}",
            f"DTEND;TZID={TZID}:{_local(ev['end'])}",
            f"SUMMARY:{escape(ev['title'])}",
            *([f"DESCRIPTION:{escape(ev['description'])}"] if ev["description"] else []),
            *_location_lines(ev.get("location")),
            f"URL:{source_url}",
            "STATUS:CONFIRMED",
            "TRANSP:OPAQUE",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "".join(fold(l) + "\r\n" for l in lines)
