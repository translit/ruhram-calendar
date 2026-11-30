"""Parse the ruhram.eu schedule page into a list of events.

The page is hand-edited HTML: a bold date heading per day, followed by
service lines separated by <br> (sometimes <p> inside a table cell).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

SOURCE_URL = "https://www.ruhram.eu/ru/calendar/"
CONTAINER_ID = "content-middle-inner"

MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
    "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}
WEEKDAYS = {
    "понедельник": 0, "вторник": 1, "среда": 2, "четверг": 3,
    "пятница": 4, "суббота": 5, "воскресенье": 6,
    "воскресение": 6,  # common misspelling on the page
}
_MONTH = "|".join(MONTHS)

# "26 ноября. Четверг. ..." / "31 декабря - 1 января. Четверг." / "1 января 2027 года. Пятница."
HEADING_RE = re.compile(
    rf"^(\d{{1,2}})\s+({_MONTH})"
    rf"(?:\s*[-–—]\s*(\d{{1,2}})\s+({_MONTH}))?"
    rf"(?:\s+(\d{{4}})\s*(?:года|г\.?)?)?"
    rf"\s*[.,:]\s*(.*)$",
    re.IGNORECASE,
)
# "17:00 - Панихида." ; also tolerates 17.00 / 17h00 / missing dash.
SERVICE_RE = re.compile(r"^(\d{1,2})\s*[:.hч]\s*(\d{2})\s*(?:[-–—]\s*)?(\S.*)$")
TIME_ANYWHERE_RE = re.compile(r"\b\d{1,2}[:.hч]\d{2}\b")

# Anchored at the start so "Вечернее богослужение накануне дня совершения литургии" is not a liturgy.
LITURGY_RE = re.compile(r"^(?:[\w-]+\s+){0,2}литурги", re.IGNORECASE)  # Литургия / Ночная литургия
CONFESSION_RE = re.compile(r"^(?:начало\s+)?исповед", re.IGNORECASE)
HOURS_RE = re.compile(r"^(?:[\d\s,и-]|й\b)*час(?:ы|ов)\b", re.IGNORECASE)  # "3-й и 6-й часы", "Часы"


def is_liturgy_part(text: str) -> bool:
    return bool(LITURGY_RE.search(text) or CONFESSION_RE.search(text) or HOURS_RE.search(text))

BLOCK_TAGS = {
    "p", "div", "td", "th", "tr", "table", "tbody", "thead", "li", "ul", "ol",
    "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "section", "article",
}
SKIP_TAGS = {"script", "style", "img", "svg", "noscript"}
_BREAK = object()


class ParseError(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


@dataclass
class Line:
    text: str
    italic: bool


@dataclass
class Event:
    start: datetime          # naive, Europe/Paris wall time
    end: datetime
    title: str
    heading: str
    # liturgy-day sub-times in page order; untimed lines (e.g. "Вечерня. Утреня. Часы.") have dt=None
    parts: list[tuple[datetime | None, str]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    is_liturgy_group: bool = False
    feast: str = ""          # heading text minus date and weekday, e.g. "Введение во храм ..."

    @property
    def uid_stem(self) -> str:
        return "ruhram-" + self.start.strftime("%Y%m%dT%H%M")

    def description(self) -> str:
        # Date and source URL are left out: the event already carries DTSTART and URL.
        blocks = [
            [self.feast] if self.feast else [],
            [txt if dt is None else f"{_hm(dt)} – {txt}" for dt, txt in self.parts],
            self.notes,
            ["Время окончания приблизительное."],
        ]
        return "\n\n".join("\n".join(b) for b in blocks if b)


def _hm(dt: datetime) -> str:
    return dt.strftime("%H:%M") if dt.hour == 0 else f"{dt.hour}:{dt.minute:02d}"


# ---------------------------------------------------------------- lines

def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("\xa0", " ")).strip()


def _walk(node: Tag, italic: bool, out: list) -> None:
    for child in node.children:
        if isinstance(child, Comment):
            continue
        if isinstance(child, NavigableString):
            out.append((str(child), italic))
            continue
        if not isinstance(child, Tag) or child.name in SKIP_TAGS:
            continue
        if child.name == "br":
            out.append(_BREAK)
            continue
        block = child.name in BLOCK_TAGS
        if block:
            out.append(_BREAK)
        _walk(child, italic or child.name in ("em", "i"), out)
        if block:
            out.append(_BREAK)


def extract_lines(html: str | bytes) -> list[Line]:
    soup = BeautifulSoup(html, "html.parser")
    container = soup.find(id=CONTAINER_ID)
    if container is None:
        raise ParseError([f"container #{CONTAINER_ID} not found in page"])
    tokens: list = []
    _walk(container, False, tokens)
    tokens.append(_BREAK)

    lines: list[Line] = []
    buf: list[tuple[str, bool]] = []
    for tok in tokens:
        if tok is _BREAK:
            text = _norm("".join(t for t, _ in buf))
            if text:
                italic = all(it for t, it in buf if t.strip())
                lines.append(Line(text, italic))
            buf = []
        else:
            buf.append(tok)
    return lines


# ---------------------------------------------------------------- dates

PAST_WINDOW_DAYS = 150
FUTURE_WINDOW_DAYS = 300


def _infer_year(day: int, month: int, weekday: int | None, ref: date) -> int:
    candidates = []
    for y in (ref.year - 1, ref.year, ref.year + 1):
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        # the page lists recent and upcoming weeks only
        if -PAST_WINDOW_DAYS <= (d - ref).days <= FUTURE_WINDOW_DAYS:
            candidates.append(d)
    if weekday is not None:
        matching = [d for d in candidates if d.weekday() == weekday]
        if not matching:
            raise ValueError(f"no year near {ref.year} has {day}.{month} on weekday {weekday}")
        candidates = matching
    if not candidates:
        raise ValueError(f"invalid date {day}.{month}")
    return min(candidates, key=lambda d: abs((d - ref).days)).year


def _parse_heading(m: re.Match, ref: date) -> tuple[date, date, str]:
    d1, m1, d2, m2, year, rest = m.groups()
    d1, m1 = int(d1), MONTHS[m1.lower()]
    first_word = re.split(r"[\s.,]+", rest.strip(), maxsplit=1)[0].lower() if rest.strip() else ""
    weekday = WEEKDAYS.get(first_word)
    if d2:
        d2, m2 = int(d2), MONTHS[m2.lower()]
    feast = rest.strip()
    if weekday is not None:
        feast = re.sub(r"^\w+\s*[.,]\s*", "", feast)  # "Пятница. Введение во храм..." -> "Введение во храм..."
    if year:
        y = int(year)
        if d2:  # year written after the second date
            end = date(y, m2, d2)
            start = date(y if (m1, d1) <= (m2, d2) else y - 1, m1, d1)
        else:
            start = end = date(y, m1, d1)
        if weekday is not None and start.weekday() != weekday:
            raise ValueError(f"{start} is not weekday {first_word}")
    else:
        start = date(_infer_year(d1, m1, weekday, ref), m1, d1)
        if d2:
            end = date(start.year if (m2, d2) >= (m1, d1) else start.year + 1, m2, d2)
        else:
            end = start
    return start, end, feast


# ---------------------------------------------------------------- events

def _estimated_end(start: datetime, title: str) -> datetime:
    t = title.lower()
    if "бдени" in t:
        minutes = 120
    elif re.search(r"вечерн|утрен|повечери", t):
        minutes = 90
    else:  # молебен, панихида, акафист, unknown
        minutes = 60
    return start + timedelta(minutes=minutes)


def _liturgy_end(liturgy_start: datetime) -> datetime:
    # 9:00 -> 11:30, 10:00 -> 12:00, 00:00 (night) -> 02:30
    return liturgy_start + timedelta(minutes=150 if liturgy_start.hour < 10 else 120)


def _clean_title(text: str) -> str:
    text = text.strip()
    if text.endswith(".") and not text.endswith(".."):
        text = text[:-1].rstrip()
    return text


@dataclass
class _Day:
    start: date
    end: date
    heading: str
    feast: str
    events: list[Event] = field(default_factory=list)
    day_notes: list[str] = field(default_factory=list)
    last_dt: datetime | None = None
    open_group: Event | None = None


def _finish_group(ev: Event) -> None:
    timed = [(dt, txt) for dt, txt in ev.parts if dt is not None]
    lit = [(dt, txt) for dt, txt in timed if LITURGY_RE.search(txt)]
    if lit:
        ev.title = _clean_title(lit[-1][1])
        ev.end = _liturgy_end(lit[-1][0])
    else:
        # one-line form: "08:30 - Начало исповеди. Чтение часов. ... Литургия Преждеосвященных Даров."
        # (the liturgy may also sit on its own untimed line right after the timed one)
        sentences = [x for _, txt in ev.parts for x in re.split(r"(?<=\.)\s+", txt)]
        lit_sentences = [x for x in sentences if LITURGY_RE.search(x)]
        if lit_sentences:
            ev.title = _clean_title(lit_sentences[0])
            ev.end = ev.start + timedelta(minutes=150)
            return
        ev.title = _clean_title(timed[0][1])
        ev.end = _estimated_end(ev.start, ev.title)
        if ev.end <= ev.start:
            ev.end = ev.start + timedelta(hours=1)


def _add_service(day: _Day, hh: int, mm: int, text: str, problems: list[str], raw: str) -> None:
    if hh > 23 or mm > 59:
        problems.append(f"{day.heading!r}: bad time in line {raw!r}")
        return
    d = day.start
    dt = datetime(d.year, d.month, d.day, hh, mm)
    if day.last_dt is not None and dt < day.last_dt:
        # after-midnight service on a "31 декабря - 1 января" style day, or 21:00 -> 00:00
        if day.end != day.start or (day.last_dt.hour >= 20 and hh < 4):
            dt += timedelta(days=1)
    day.last_dt = dt

    if is_liturgy_part(text):
        grp = day.open_group
        if grp is None or any(dt and LITURGY_RE.search(t) for dt, t in grp.parts):
            grp = Event(start=dt, end=dt, title="", heading=day.heading,
                        feast=day.feast, is_liturgy_group=True)
            day.events.append(grp)
            day.open_group = grp
        grp.parts.append((dt, text))
        return

    day.open_group = None
    title = _clean_title(text)
    day.events.append(Event(start=dt, end=_estimated_end(dt, title), title=title,
                                heading=day.heading, feast=day.feast))


def parse_lines(lines: list[Line], ref: date) -> list[Event]:
    problems: list[str] = []
    days: list[_Day] = []
    for line in lines:
        text = line.text
        hm = HEADING_RE.match(text)
        if hm:
            try:
                start, end, feast = _parse_heading(hm, ref)
            except ValueError as e:
                problems.append(f"bad date heading {text!r}: {e}")
                days.append(None)  # swallow lines until the next good heading
                continue
            days.append(_Day(start, end, text, feast))
            continue
        if not days:
            continue  # preamble before the first heading
        day = days[-1]
        if day is None:
            continue
        sm = SERVICE_RE.match(text)
        if sm and not line.italic:
            _add_service(day, int(sm.group(1)), int(sm.group(2)), sm.group(3).strip(), problems, text)
            continue
        if not line.italic and (text[:1].isdigit() or TIME_ANYWHERE_RE.search(text)):
            problems.append(f"{day.heading!r}: unparseable line {text!r}")
            continue
        # free-text note: stays in place inside an open liturgy group,
        # else belongs to the latest event, else to the whole day
        if day.open_group is not None:
            day.open_group.parts.append((None, text))
        elif day.events:
            day.events[-1].notes.append(text)
        else:
            day.day_notes.append(text)

    if problems:
        raise ParseError(problems)

    events: list[Event] = []
    for day in days:
        for ev in day.events:
            if ev.is_liturgy_group:
                _finish_group(ev)
            ev.notes = day.day_notes + ev.notes
        events.extend(day.events)
    return _dedupe(events)


def _dedupe(events: list[Event]) -> list[Event]:
    """Drop repeats, e.g. the 00:00 night liturgy listed under both 31 Dec and 1 Jan."""
    kept: list[Event] = []
    for ev in events:
        dup_of = None
        for k in kept:
            same = k.start == ev.start and k.title == ev.title
            inside = any(dt == ev.start and _clean_title(t) == ev.title for dt, t in k.parts) or any(
                dt == k.start and _clean_title(t) == k.title for dt, t in ev.parts
            )
            if same or inside:
                dup_of = k
                break
        if dup_of is None:
            kept.append(ev)
            continue
        for n in [t for dt, t in ev.parts if dt is None] + ev.notes:
            if n not in dup_of.notes and (None, n) not in dup_of.parts:
                dup_of.notes.append(n)
    return kept


def parse_html(html: str | bytes, ref: date) -> list[Event]:
    events = parse_lines(extract_lines(html), ref)
    if not events:
        raise ParseError(["page parsed but contained zero events"])
    return sorted(events, key=lambda e: e.start)
