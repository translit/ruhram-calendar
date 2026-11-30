from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import icalendar
import pytest

from scraper import ics, state as st
from scraper.__main__ import main
from scraper.parse import ParseError, is_liturgy_part, parse_html
from scraper.validate import validate

FIXTURE = Path(__file__).parent / "fixtures" / "calendar-2026-11-30.html"
PARIS = ZoneInfo("Europe/Paris")
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=PARIS)
DOMAIN = "test.example"


@pytest.fixture(scope="module")
def html():
    return FIXTURE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def events(html):
    return parse_html(html, NOW.date())


def by_start(events, iso):
    found = [e for e in events if e.start.isoformat(timespec="minutes") == iso]
    assert len(found) == 1, f"{iso}: {found}"
    return found[0]


def wrap(body: str) -> str:
    return f'<html><body><div id="content-middle-inner">{body}</div></body></html>'


# ------------------------------------------------------------ parsing the saved page

def test_event_count_and_range(events):
    assert len(events) == 36
    assert events[0].start == datetime(2026, 11, 26, 17, 0)
    assert events[0].title == "Вечернее богослужение накануне дня совершения литургии"
    assert events[-1].start == datetime(2027, 1, 3, 9, 15)
    assert events[-1].title == "Литургия"


def test_weekday_matches_every_heading(events):
    names = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
    for e in events:
        assert names[e.start.weekday()] in e.heading or e.start.date() != e.start.date()


def test_liturgy_day_is_one_event(events):
    e = by_start(events, "2026-12-04T08:15")
    assert e.title == "Литургия"
    assert e.end == datetime(2026, 12, 4, 11, 30)
    d = e.description()
    assert "8:15 – Начало исповеди." in d
    assert "8:40 – 3-й и 6-й часы." in d
    assert "9:00 – Литургия." in d
    assert d.startswith("Введение во храм Пресвятой Владычицы нашей Богородицы и Приснодевы Марии.\n\n8:15")
    assert d.endswith("\n\nВремя окончания приблизительное.")
    assert "декабря" not in d and "Пятница" not in d and "http" not in d


def test_plain_day_description_has_no_date(events):
    assert by_start(events, "2026-12-02T17:00").description() == "Время окончания приблизительное."


def test_feast_keeps_sunday_name_and_drops_weekday(events):
    assert by_start(events, "2026-12-27T09:15").feast == "Воскресенье святых праотец."
    assert by_start(events, "2026-11-28T17:00").feast == "Начало Рождественского поста."
    assert by_start(events, "2026-12-31T21:00").feast == ""


def test_sunday_liturgy_ends_at_noon(events):
    assert by_start(events, "2026-12-06T09:15").end == datetime(2026, 12, 6, 12, 0)


def test_table_formatted_day(events):
    sat = [e for e in events if e.start.date() == date(2026, 12, 5)]
    assert [(e.start.hour, e.start.minute, e.title) for e in sat] == [
        (9, 15, "Литургия на румынском языке"),
        (17, 0, "Воскресное всенощное бдение"),
    ]
    assert "9:40 – 3-й и 6-й часы." in sat[0].description()


def test_two_evening_services_same_day(events):
    day = [e for e in events if e.start.date() == date(2026, 12, 24)]
    assert [(e.start.hour, e.title.split()[0]) for e in day] == [(16, "Панихида"), (17, "Вечернее")]


def test_end_time_estimates(events):
    assert by_start(events, "2026-11-28T17:00").end.hour == 19            # vigil 120 min
    assert by_start(events, "2026-12-03T17:00").end.minute == 30           # evening 90 min
    assert by_start(events, "2026-12-02T17:00").end == datetime(2026, 12, 2, 18, 0)  # panikhida 60
    assert by_start(events, "2026-12-08T17:00").end == datetime(2026, 12, 8, 18, 0)  # moleben 60


def test_evening_service_mentioning_liturgy_is_not_a_liturgy(events):
    assert not is_liturgy_part("Вечернее богослужение накануне дня совершения литургии.")
    e = by_start(events, "2026-11-26T17:00")
    assert not e.parts


def test_new_year_night_liturgy_deduplicated(events):
    e = by_start(events, "2026-12-31T21:00")
    assert e.title == "Ночная литургия. Благословение на новый год"
    assert e.end == datetime(2027, 1, 1, 2, 30)
    d = e.description()
    assert d.index("21:00 – Начало исповеди.") < d.index("Вечерня. Утреня. Часы.") < d.index("00:00 – Ночная литургия")
    assert "храм открыт для посещения" in d
    assert not [x for x in events if x.start.date() == date(2027, 1, 1)]


def test_heading_italic_part_kept(events):
    assert "Начало Рождественского поста." in by_start(events, "2026-11-28T17:00").heading


def test_titles_copied_as_written(events):
    e = by_start(events, "2026-12-01T17:00")
    assert e.title.startswith('Молебен Божией Матери перед иконой Её "Всецарица"')


# ------------------------------------------------------------ dates and failures

def test_year_rollover_without_explicit_year():
    html = wrap("<p><strong>2 января. Суббота.</strong><br/>17:00 - Всенощное бдение.</p>")
    (e,) = parse_html(html, date(2026, 12, 20))
    assert e.start == datetime(2027, 1, 2, 17, 0)


def test_weekday_mismatch_fails():
    html = wrap("<p><strong>2 января. Пятница.</strong><br/>17:00 - Всенощное бдение.</p>")
    with pytest.raises(ParseError, match="bad date heading"):
        parse_html(html, date(2026, 12, 20))


@pytest.mark.parametrize("line", ["Вечерня в 17:00", "17 - Вечерня", "1 декабря Вторник", "25:00 - Вечерня"])
def test_unparseable_line_fails(line):
    html = wrap(f"<p><strong>1 декабря. Вторник.</strong><br/>{line}</p>")
    with pytest.raises(ParseError):
        parse_html(html, date(2026, 11, 30))


def test_lenient_time_formats():
    html = wrap("<p><strong>1 декабря. Вторник.</strong><br/>17.00 – Панихида.<br/>18h00 Молебен.</p>")
    evs = parse_html(html, date(2026, 11, 30))
    assert [(e.start.hour, e.title) for e in evs] == [(17, "Панихида"), (18, "Молебен")]


def test_italic_note_with_time_is_allowed():
    html = wrap("<p><strong>1 декабря. Вторник.</strong><br/>17:00 - Панихида.<br/><em>Храм открыт с 12:00.</em></p>")
    (e,) = parse_html(html, date(2026, 11, 30))
    assert "Храм открыт с 12:00." in e.description()


def test_zero_events_fails():
    with pytest.raises(ParseError, match="zero events"):
        parse_html(wrap("<p>Ничего</p>"), date(2026, 11, 30))


def test_missing_container_fails():
    with pytest.raises(ParseError, match="container"):
        parse_html("<html><body>maintenance</body></html>", date(2026, 11, 30))


# ------------------------------------------------------------ state merge

def records(html_body: str, ref=date(2026, 11, 30)):
    return st.to_records(parse_html(wrap(html_body), ref), DOMAIN)


DAY1 = "<p><strong>1 декабря. Вторник.</strong><br/>17:00 - Панихида.</p>"
DAY2 = "<p><strong>2 декабря. Среда.</strong><br/>17:00 - Молебен.</p>"
PAST = "<p><strong>29 ноября. Воскресенье.</strong><br/>17:00 - Молебен.</p>"


def test_merge_add_update_remove_keep():
    s1 = st.merge({}, records(PAST + DAY1 + DAY2), NOW).state
    assert len(s1["events"]) == 3
    changed = DAY1.replace("Панихида", "Панихида по усопшим")
    later = datetime(2026, 11, 30, 15, 0, tzinfo=PARIS)
    r = st.merge(s1, records(changed), later)  # PAST and DAY2 gone from page
    uid1 = f"ruhram-20261201T1700@{DOMAIN}"
    assert r.updated == [uid1]
    assert r.state["events"][uid1]["sequence"] == 1
    assert r.state["events"][uid1]["title"] == "Панихида по усопшим"
    assert r.removed == [f"ruhram-20261202T1700@{DOMAIN}"]
    assert r.kept_past == [f"ruhram-20261129T1700@{DOMAIN}"]


def test_merge_is_idempotent():
    recs = records(DAY1 + DAY2)
    s1 = st.merge({}, recs, NOW).state
    r = st.merge(s1, recs, datetime(2026, 11, 30, 18, 0, tzinfo=PARIS))
    assert (r.added, r.updated, r.removed) == ([], [], [])
    assert st.dump(r.state) == st.dump(s1)


def test_safeguard_on_mass_disappearance():
    big = "".join(f"<p><strong>{d} декабря. {w}.</strong><br/>17:00 - Молебен.</p>"
                  for d, w in [(1, "Вторник"), (2, "Среда"), (3, "Четверг"), (4, "Пятница"), (5, "Суббота")])
    s1 = st.merge({}, records(big), NOW).state
    with pytest.raises(st.SafeguardError):
        st.merge(s1, records(DAY1), NOW)
    assert len(st.merge(s1, records(DAY1), NOW, force=True).state["events"]) == 1


# ------------------------------------------------------------ ICS output

@pytest.fixture(scope="module")
def full_ics(events):
    page = st.to_records(events, DOMAIN)
    state = st.merge({}, page, NOW).state
    return ics.render(list(state["events"].values()), "https://www.ruhram.eu/ru/calendar/"), page, state


def test_ics_validates_against_page(full_ics):
    text, page, state = full_ics
    report = validate(text, page, len(state["events"]))
    assert "36 events" in report


def test_ics_structure(full_ics):
    text, _, _ = full_ics
    assert text.endswith("\r\n") and "\n" not in text.replace("\r\n", "")
    assert all(len(l.encode()) <= 75 for l in text.split("\r\n"))
    cal = icalendar.Calendar.from_ical(text)
    ev = next(e for e in cal.walk("VEVENT") if str(e["UID"]) == f"ruhram-20261231T2100@{DOMAIN}")
    assert ev.decoded("DTSTART") == datetime(2026, 12, 31, 21, 0, tzinfo=PARIS)
    assert ev.decoded("DTEND") == datetime(2027, 1, 1, 2, 30, tzinfo=PARIS)
    assert str(ev["LOCATION"]) == "Eglise de Tous les Saints\n106 Rue du Général Conrad, 67000 Strasbourg, France"
    apple = ev["X-APPLE-STRUCTURED-LOCATION"]
    assert apple.params["X-TITLE"] == str(ev["LOCATION"]).split("\n")[0]
    assert str(ev["URL"]) == "https://www.ruhram.eu/ru/calendar/"
    summer = icalendar.Calendar.from_ical(text).walk("VTIMEZONE")[0]
    assert {c.name for c in summer.subcomponents} == {"DAYLIGHT", "STANDARD"}


def test_cli_end_to_end(tmp_path, monkeypatch, capsys):
    out, state_file = tmp_path / "f.ics", tmp_path / "s.json"
    argv = ["scraper", "--html", str(FIXTURE), "--now", "2026-11-30T12:00:00+01:00",
            "--state", str(state_file), "--out", str(out)]
    monkeypatch.setattr("sys.argv", argv)
    assert main() == 0
    first = out.read_bytes()
    monkeypatch.setattr("sys.argv", argv[:4] + ["2026-11-30T15:00:00+01:00"] + argv[5:])
    assert main() == 0
    assert out.read_bytes() == first
    assert capsys.readouterr().out.rstrip().endswith("no changes")

    bad = tmp_path / "bad.html"
    bad.write_text(wrap("<p><strong>1 декабря. Вторник.</strong><br/>Вечерня в 17:00</p>"), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["scraper", "--html", str(bad), "--state", str(state_file), "--out", str(out)])
    assert main() == 1
    assert out.read_bytes() == first


# ------------------------------------------------------------ archived copies (web.archive.org)

FEB = Path(__file__).parent / "fixtures" / "calendar-20260207020506.html"
JUL = Path(__file__).parent / "fixtures" / "calendar-20260716172025.html"


@pytest.fixture(scope="module")
def feb():
    return parse_html(FEB.read_bytes(), date(2026, 2, 7))


@pytest.fixture(scope="module")
def jul():
    return parse_html(JUL.read_bytes(), date(2026, 7, 16))


def test_feb_archive(feb):
    assert len(feb) == 42
    assert (feb[0].start, feb[0].title) == (datetime(2026, 2, 1, 9, 15), "Литургия")
    assert (feb[-1].start, feb[-1].title) == (datetime(2026, 3, 1, 9, 15), "Литургия")


def test_feb_heading_without_weekday_name(feb):
    # "14 февраля. Вселенская родительская суббота." + italic note before the services
    day = [e for e in feb if e.start.date() == date(2026, 2, 14)]
    assert [e.title for e in day] == ["Панихида", "Воскресное всенощное бдение"]
    assert "Память совершаем всех от века усопших" in day[0].description()


def test_feb_one_line_presanctified_liturgy(feb):
    e = by_start(feb, "2026-02-25T08:30")
    assert e.title == "Литургия Преждеосвященных Даров"
    assert e.end == datetime(2026, 2, 25, 11, 0)
    assert "08:30" not in e.description() and "8:30 – Начало исповеди. Чтение часов." in e.description()
    evening = by_start(feb, "2026-02-27T17:00")
    assert evening.title == "Литургия Преждеосвященных Даров"


def test_feb_great_compline_90_min(feb):
    assert by_start(feb, "2026-02-23T18:00").end == datetime(2026, 2, 23, 19, 30)


def test_feb_untimed_heading_continuation(feb):
    e = by_start(feb, "2026-02-22T09:15")
    assert "Заговенье на Великий пост." in e.description()


def test_jul_archive(jul):
    assert len(jul) == 38
    assert (jul[0].start, jul[0].title) == (datetime(2026, 7, 3, 10, 0), "Молебен святому Севастиану Карагандинскому")
    assert jul[-1].start == datetime(2026, 8, 2, 9, 15)
    assert jul[-1].title == "Литургия. Малое освящение воды"


def test_jul_misspelt_sunday_still_checked():
    # "Воскресение" (sic) must be read as Sunday, so a wrong date fails
    html = wrap("<p><strong>13 июля. Воскресение.</strong><br/>17:00 - Молебен.</p>")
    with pytest.raises(ParseError, match="bad date heading"):
        parse_html(html, date(2026, 7, 16))


def test_jul_morning_moleben_and_liturgy_with_extra(jul):
    assert by_start(jul, "2026-07-08T10:00").end == datetime(2026, 7, 8, 11, 0)
    e = by_start(jul, "2026-07-12T09:15")
    assert e.title == "Литургия. Концерт в честь праздника святых апостолов Петра и Павла"
    assert e.end == datetime(2026, 7, 12, 12, 0)


MAR24 = Path(__file__).parent / "fixtures" / "calendar-20240228232651.html"


@pytest.fixture(scope="module")
def mar24():
    return parse_html(MAR24.read_bytes(), date(2024, 2, 28))


def test_2024_archive(mar24):
    assert len(mar24) == 51
    assert mar24[0].start == datetime(2024, 2, 27, 10, 0)
    assert (mar24[-1].start, mar24[-1].title) == (datetime(2024, 3, 31, 9, 15), "Литургия")
    assert by_start(mar24, "2024-02-29T10:00").title == "Молебен святой Матроне Московской"  # leap day


def test_2024_preamble_dates_ignored(mar24):
    # "18 марта - начало Великого поста." sits above the first heading
    assert not [e for e in mar24 if e.start < datetime(2024, 2, 27)]


def test_2024_liturgy_on_untimed_continuation_line(mar24):
    e = by_start(mar24, "2024-03-29T17:00")
    assert e.title == "Литургия Преждеосвященных Даров на французском языке"
    assert e.end == datetime(2024, 3, 29, 19, 30)
