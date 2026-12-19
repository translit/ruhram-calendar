"""Parse the ruhram.eu schedule page into a list of events.

The page is hand-edited HTML: a bold date heading per day, followed by
service lines separated by <br> (sometimes <p> inside a table cell).
"""
from __future__ import annotations

import os
import re
import sys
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
_MONTH_NAMES = {v: k for k, v in MONTHS.items()}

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

# "Литургия", "Ночная литургия", "Пасхальная (2-я) литургия", "Вечерня. Литургия." - the word must come
# within the first few words, and not after "накануне"/"после"/"по окончании", so that
# "Вечернее богослужение накануне дня совершения литургии" and "Панихида после литургии" don't count.
LITURGY_RE = re.compile(r"^(?:(?!после\b|по\b|накануне\b|канун\b|в\b)\S+\s+){0,3}литурги", re.IGNORECASE)
CONFESSION_RE = re.compile(r"^(?:начало\s+)?исповед", re.IGNORECASE)
HOURS_RE = re.compile(r"^(?:[\d\s,и-]|й\b)*час(?:ы|ов)\b", re.IGNORECASE)  # "3-й и 6-й часы", "Часы"


# Lines like "18 avril. Samedi radieux." pasted from the French page: skipped with a warning.
FOREIGN_DATE_RE = re.compile(
    r"^\d{1,2}\s+(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|septembre|octobre|"
    r"novembre|d[ée]cembre)\b",
    re.IGNORECASE,
)

# A confession/hours group also takes in other services listed shortly after it
# (Bright Week: "8:00 исповедь, 8:10 Пасхальная утреня, 8:40 Часы, 9:00 Литургия").
GROUP_GAP = timedelta(minutes=90)


def is_liturgy_part(text: str) -> bool:
    return bool(LITURGY_RE.search(text) or CONFESSION_RE.search(text) or HOURS_RE.search(text))


# Abbreviations that end with "." but don't end a sentence: "Литургия св. Василия Великого."
ABBREVIATIONS = {
    "св", "свв", "свт", "свтт", "прп", "прпп", "мч", "мчч", "мц", "мцц", "вмч", "вмц", "сщмч", "ап", "апп",
    "блж", "блгв", "блгвв", "прав", "равноап", "еп", "архиеп", "кн", "кнн", "вел", "иер", "прор", "г", "ок",
}


def _sentences(text: str) -> list[str]:
    out: list[str] = []
    for piece in re.split(r"(?<=\.)\s+", text.strip()):
        last_word = re.search(r"(\w+)\.$", out[-1]) if out else None
        if last_word and last_word.group(1).lower() in ABBREVIATIONS:
            out[-1] += " " + piece
        else:
            out.append(piece)
    return out


def _liturgy_sentence(text: str) -> str | None:
    """The sentence naming a liturgy, e.g. in "8:15 – 3-й, 6-й, 9-й часы. Изобразительны. Вечерня. Литургия." """
    return next((x for x in _sentences(text) if LITURGY_RE.search(x)), None)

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
    location: str | None = None  # set only when the page names another venue ("адрес: ...")

    @property
    def uid_stem(self) -> str:
        return "ruhram-" + self.start.strftime("%Y%m%dT%H%M")

    def description(self) -> str:
        # Date and source URL are left out: the event already carries DTSTART and URL.
        blocks = [
            [self.feast] if self.feast else [],
            [txt if dt is None else f"{_hm(dt)} – {txt}" for dt, txt in self.parts],
            self.notes,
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


WEEKDAY_FIX_DAYS = 3     # how far a heading's date may be moved to match its weekday


def _warn(msg: str) -> None:
    # On GitHub Actions this shows up as an annotation on the run (no email).
    prefix = "::warning::" if os.environ.get("GITHUB_ACTIONS") else "warning: "
    print(prefix + msg, file=sys.stderr)


@dataclass
class _Heading:
    start: date
    end: date
    feast: str
    weekday: int | None
    mismatch: bool          # the written date is not on the written weekday
    note: str = ""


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


def _parse_heading(m: re.Match, ref: date) -> _Heading:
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
        mismatch = weekday is not None and start.weekday() != weekday
    else:
        try:
            y, mismatch = _infer_year(d1, m1, weekday, ref), False
        except ValueError:
            if weekday is None:
                raise
            y, mismatch = _infer_year(d1, m1, None, ref), True  # resolved later from neighbours
        start = date(y, m1, d1)
        if d2:
            end = date(start.year if (m2, d2) >= (m1, d1) else start.year + 1, m2, d2)
        else:
            end = start
    return _Heading(start, end, feast, weekday, mismatch)


def _resolve_weekday_typos(heads: list[_Heading | None], texts: list[str], problems: list[str]) -> None:
    """Fix headings whose date and weekday disagree, e.g. "29 апреля. Суббота" (29.4.2025 was a Tuesday).

    Takes the date within WEEKDAY_FIX_DAYS that falls on the written weekday and still lies between the
    neighbouring headings. Fails if there is no such date or more than one.
    """
    for i, h in enumerate(heads):
        if h is None or not h.mismatch:
            continue
        prev = next((x.start for x in reversed(heads[:i]) if x and not x.mismatch), None)
        nxt = next((x.start for x in heads[i + 1:] if x and not x.mismatch), None)
        def fitting(candidates: list[date]) -> list[date]:
            return sorted({c for c in candidates if c.weekday() == h.weekday
                           and (prev is None or c > prev) and (nxt is None or c < nxt)})

        # first a nearby day (wrong day number), then the same day a month off (wrong month name)
        options = fitting([h.start + timedelta(days=k) for k in range(-WEEKDAY_FIX_DAYS, WEEKDAY_FIX_DAYS + 1)])
        if not options:
            shifted = []
            for dm in (-1, 1):
                y, m = divmod(h.start.year * 12 + h.start.month - 1 + dm, 12)
                try:
                    shifted.append(date(y, m + 1, h.start.day))
                except ValueError:
                    pass
            options = fitting(shifted)
        if len(options) != 1:
            problems.append(f"bad date heading {texts[i]!r}: {h.start} is not that weekday, and the date "
                            "can't be corrected unambiguously")
            heads[i] = None
            continue
        fixed = options[0]
        _warn(f"heading {texts[i]!r}: {h.start} is not that weekday; using {fixed}")
        h.note = (f"Дата на сайте указана как {h.start.day} {_MONTH_NAMES[h.start.month]}; "
                  f"исправлено по дню недели.")
        span = h.end - h.start
        h.start, h.end, h.mismatch = fixed, fixed + span, False


# ---------------------------------------------------------------- events

# First match wins; anything else (акафист, unknown) is 60 minutes.
# Панихида and молебен come last so "Вечерня и молебен" keeps the longer estimate.
DURATIONS = [
    (re.compile(r"плащаниц", re.I), 210),           # Великая Пятница: вечерня с выносом / погребение Плащаницы
    (re.compile(r"страстных\s+евангели", re.I), 150),  # утреня с 12 Страстными Евангелиями
    (re.compile(r"царские\s+часы", re.I), 120),
    (re.compile(r"бдени", re.I), 120),
    (re.compile(r"вечерн|утрен|повечери", re.I), 90),
    (re.compile(r"панихид", re.I), 45),
    (re.compile(r"молеб", re.I), 30),
]


def _estimated_end(start: datetime, title: str) -> datetime:
    minutes = next((m for rx, m in DURATIONS if rx.search(title)), 60)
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
    note: str
    events: list[Event] = field(default_factory=list)
    day_notes: list[str] = field(default_factory=list)
    last_dt: datetime | None = None
    open_group: Event | None = None


def _group_has_liturgy(ev: Event) -> bool:
    return any(_liturgy_sentence(t) for _, t in ev.parts)


def _last_timed(ev: Event) -> datetime:
    return [dt for dt, _ in ev.parts if dt is not None][-1]


def _finish_group(ev: Event) -> None:
    last_dt = ev.start
    for dt, txt in ev.parts:
        if dt is not None:
            last_dt = dt
        if LITURGY_RE.search(txt) and dt is not None:
            # "9:00 – Литургия." / "10:00 – Литургия. Раздача артоса."
            ev.title, ev.end = _clean_title(txt), _liturgy_end(dt)
            return
        sentence = _liturgy_sentence(txt)
        if sentence:
            # inside a longer line ("08:30 - Начало исповеди. ... Литургия Преждеосвященных Даров.")
            # or on its own untimed line after the timed one ("Вечерня. Литургия.")
            ev.title, ev.end = _clean_title(sentence), last_dt + timedelta(minutes=150)
            return
    # no liturgy: confession followed by some other service; name it after that service
    timed = [(dt, txt) for dt, txt in ev.parts if dt is not None]
    main = next(((dt, t) for dt, t in timed if not CONFESSION_RE.search(t)), timed[0])
    ev.title = _clean_title(main[1])
    last = timed[-1]
    ev.end = max(_estimated_end(last[0], _clean_title(last[1])), ev.start + timedelta(hours=1))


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

    grp = day.open_group
    only_prep = grp is not None and all(is_liturgy_part(t) for d, t in grp.parts if d is not None)
    if grp is not None and not _group_has_liturgy(grp) and (
        # confession/hours ... liturgy, however far apart (21:00 исповедь -> 00:00 ночная литургия)
        (is_liturgy_part(text) and only_prep)
        # or anything listed shortly after (Bright Week: 8:00 исповедь, 8:10 утреня, 8:40 часы, 9:00 литургия)
        or dt - _last_timed(grp) <= GROUP_GAP
    ):
        grp.parts.append((dt, text))
        return
    if is_liturgy_part(text):
        grp = Event(start=dt, end=dt, title="", heading=day.heading, feast=day.feast, is_liturgy_group=True)
        grp.parts.append((dt, text))
        day.events.append(grp)
        day.open_group = grp
        return

    day.open_group = None
    title = _clean_title(text)
    day.events.append(Event(start=dt, end=_estimated_end(dt, title), title=title,
                                heading=day.heading, feast=day.feast))


LEADING_JUNK_RE = re.compile(r"^[.,;:·•*]+\s*(?=\d)")  # ".17:30 - Молебен..."


def parse_lines(lines: list[Line], ref: date) -> list[Event]:
    problems: list[str] = []
    lines = [Line(LEADING_JUNK_RE.sub("", ln.text), ln.italic) for ln in lines]

    # pass 1: date headings (needs neighbours to fix weekday typos)
    head_idx = [i for i, ln in enumerate(lines) if HEADING_RE.match(ln.text)]
    heads: list[_Heading | None] = []
    for i in head_idx:
        try:
            heads.append(_parse_heading(HEADING_RE.match(lines[i].text), ref))
        except ValueError as e:
            problems.append(f"bad date heading {lines[i].text!r}: {e}")
            heads.append(None)
    _resolve_weekday_typos(heads, [lines[i].text for i in head_idx], problems)
    head_at = dict(zip(head_idx, heads))

    # pass 2: services and notes under each heading
    days: list[_Day] = []
    for n, line in enumerate(lines):
        text = line.text
        if n in head_at:
            h = head_at[n]
            # a None entry swallows lines until the next good heading
            days.append(_Day(h.start, h.end, text, h.feast, h.note) if h else None)
            continue
        if not days:
            continue  # preamble before the first heading
        if FOREIGN_DATE_RE.match(text):
            print(f"warning: skipped foreign-language line {text!r}", file=sys.stderr)
            continue
        day = days[-1]
        if day is None:
            continue
        sm = SERVICE_RE.match(text)
        if sm and not line.italic:
            _add_service(day, int(sm.group(1)), int(sm.group(2)), sm.group(3).strip(), problems, text)
            continue
        if not line.italic and text[:1].isdigit():
            problems.append(f"{day.heading!r}: unparseable line {text!r}")
            continue
        if not line.italic and TIME_ANYWHERE_RE.search(text):
            # e.g. "Храм открыт для молитвы и раздачи Крещенской воды до 18:00." - kept as a note
            _warn(f"{day.heading!r}: line with a time kept as a note: {text!r}")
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
            elif any(_liturgy_sentence(n) for n in [ev.title] + ev.notes):
                # "00:00 - Пасхальная утреня. Часы Пасхи. Ночная пасхальная (1-я) литургия."
                # or the liturgy in a note right after: "Ночная пасхальная (1-я) литургия."
                ev.end = max(ev.end, ev.start + timedelta(minutes=150))
            ev.location = _venue(ev)
            ev.notes = ([day.note] if day.note else []) + day.day_notes + ev.notes
        events.extend(day.events)
    _move_eve_feasts(events, [d for d in days if d is not None])
    return _dedupe(events)


# Services of the evening cycle: the liturgical day starts at vespers, so these belong to the next day.
# Molebens, panikhidas and akathists are not part of the cycle and keep their own day.
EVE_SERVICE_RE = re.compile(r"бдени|вечерн|утрен|повечери|полуношниц|накануне", re.IGNORECASE)
EVE_FROM_HOUR = 16


def _move_eve_feasts(events: list[Event], days: list[_Day]) -> None:
    feast_on: dict[date, str] = {}
    for day in days:
        d = day.start
        while d <= day.end:
            feast_on.setdefault(d, day.feast)
            d += timedelta(days=1)
    for ev in events:
        if ev.is_liturgy_group or ev.start.hour < EVE_FROM_HOUR or not EVE_SERVICE_RE.search(ev.title):
            continue
        ev.feast = feast_on.get(ev.start.date() + timedelta(days=1), "")


VENUE_RE = re.compile(r"\(([^()]*?),?\s*адрес:\s*([^()]+?)\s*\)|адрес:\s*([^()]+)", re.IGNORECASE)


def _venue(ev: Event) -> str | None:
    """'... в храме св.Петра Древнего (Eglise Saint Pierre le Vieux, адрес: 6 Pl. ..., 67000 Strasbourg).'"""
    for text in [ev.title] + [t for _, t in ev.parts]:
        m = VENUE_RE.search(text)
        if m:
            name, addr, bare = m.groups()
            return f"{name.strip()}, {addr.strip()}" if addr and name.strip() else (addr or bare).strip(" .")
    return None


def _timed_set(ev: Event) -> set[tuple[datetime, str]]:
    timed = {(dt, _clean_title(t)) for dt, t in ev.parts if dt is not None}
    return timed or {(ev.start, ev.title)}


def _merge_notes(into: Event, src: Event) -> None:
    for n in [t for dt, t in src.parts if dt is None] + src.notes:
        if n not in into.notes and (None, n) not in into.parts:
            into.notes.append(n)


def _dedupe(events: list[Event]) -> list[Event]:
    """Drop repeats: the 00:00 night liturgy listed under both 31 Dec and 1 Jan, or a day heading
    pasted twice where the first copy is incomplete ("9:15 - Исповедь." then the full day)."""
    kept: list[Event] = []
    for ev in events:
        merged = False
        for i, k in enumerate(kept):
            same = k.start == ev.start and k.title == ev.title
            inside = any(dt == ev.start and _clean_title(t) == ev.title for dt, t in k.parts) or any(
                dt == k.start and _clean_title(t) == k.title for dt, t in ev.parts
            )
            if k.start == ev.start and _timed_set(k) < _timed_set(ev):
                _merge_notes(ev, k)  # the earlier copy was incomplete
                kept[i] = ev
                merged = True
                break
            if same or inside or (k.start == ev.start and _timed_set(ev) <= _timed_set(k)):
                _merge_notes(k, ev)
                merged = True
                break
        if not merged:
            kept.append(ev)
    return kept


def parse_html(html: str | bytes, ref: date) -> list[Event]:
    events = parse_lines(extract_lines(html), ref)
    if not events:
        raise ParseError(["page parsed but contained zero events"])
    return sorted(events, key=lambda e: e.start)
