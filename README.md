# ruhram-calendar

Calendar feed for the service schedule of the Russian Orthodox parish of All Saints in Strasbourg
(Храм Всех Святых, 106 Rue du Général Conrad). The parish publishes the schedule only as a web page,
<https://www.ruhram.eu/ru/calendar/>. This repo scrapes that page every 3 hours and publishes an `.ics` file.

**Subscribe URL**

- `https://translit.github.io/ruhram-calendar/ruhram.ics`
- `webcal://translit.github.io/ruhram-calendar/ruhram.ics`

## Subscribing

**iPhone / iPad:** Settings → Apps → Calendar → Calendar Accounts → Add Account → Other →
Add Subscribed Calendar. (On older iOS: Settings → Calendar → Accounts → Add Subscribed Calendar.)
Paste the `https://` URL, tap Next, then Save. Under that account you can set **Fetch** to hourly.
Or just open the `webcal://` link on the phone.

**Mac:** Calendar → File → New Calendar Subscription → paste the URL → set Auto-refresh to “Every hour”.
To have the subscription sync to all your devices, choose **Location: iCloud**.

**Outlook (web / new Outlook):** Calendar → Add calendar → Subscribe from web → paste the `https://` URL →
name it → Import. Outlook refreshes subscribed calendars on its own schedule, which can take several hours.

## What is in the feed

- One event per service. A liturgy day is one event that starts at confession; the description lists
  the confession, the 3rd and 6th Hours and the Liturgy times.
- Titles and descriptions are copied in Russian from the page. Only the trailing full stop is removed from titles.
- The page gives start times only. End times are estimates: evening service 90 min, vigil 120 min,
  moleben 30 min, panikhida 45 min, other services 60 min, liturgy day until about 11:30 (9:00 liturgy) or 12:00 (10:00 liturgy).
  Descriptions do not say so; an event with nothing to describe has no DESCRIPTION.
- Descriptions hold the feast from the day heading, the liturgy sub-times and any notes; the date and the
  source link are not repeated there (they are in the event's start time and URL field).
- The liturgical day starts at vespers, so an evening service from 16:00 on (vigil, vespers, matins, compline,
  midnight office, "вечернее богослужение накануне") shows the feast of the next day's heading, or none if that
  day has no feast or is not on the page. Molebens, panikhidas and liturgy days keep their own day's feast.
- Location is the Apple Maps place "Eglise de Tous les Saints" with its address and coordinates, so Apple
  Calendar shows a map and "Time to Leave".

## How updates work

`state/events.json` remembers every event seen. On each run:

- new services are added;
- changed services are updated in place (the UID is the start date and time, e.g.
  `ruhram-20261204T0815@translit.github.io`);
- future services that disappear from the page are removed (treated as cancelled);
  a changed start time therefore shows up as remove + add;
- past services stay in the calendar.

Nothing is committed when nothing changed.

**Safeguards.** The run fails (and GitHub emails you) without touching the published file if:
the page can't be fetched; zero events are parsed; a line under a date heading starts with a number but
isn't a valid service line; or the number of future events drops below half of the previous run (when that
run had at least 4). If the parish really did remove most of the schedule, run the workflow manually with
**force** ticked.

**Typos on the page** (all seen in archived copies) are handled without failing; each shows as a warning
annotation on the Actions run:

- a heading whose date and weekday disagree ("29 апреля. Суббота", "17 апреля. Воскресенье о слепом") is
  moved to the matching weekday within 3 days, or to the same day a month off, provided it still fits
  between its neighbours; the event description then says the date was corrected. If no single date fits,
  the run fails;
- a day heading pasted twice is merged; stray characters before a time (".17:30") are ignored;
- lines pasted from the French page ("18 avril. Samedi radieux.") are skipped;
- a note that mentions a time ("… до 18:00") is kept as a note.

A service held elsewhere ("… (Eglise Saint Pierre le Vieux, адрес: 6 Pl. Saint-Pierre-le-Vieux, …)")
gets that address as its location.

The workflow also commits a `.keepalive` timestamp on the 1st of each month, so GitHub doesn't disable the
schedule for inactivity.

## Running it manually

On GitHub: **Actions → Update calendar → Run workflow** (tick *force* only to override the drop safeguard).

Locally:

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q                 # tests against saved pages in tests/fixtures/
.venv/bin/python -m scraper                   # fetch live page, update state/ and docs/ruhram.ics
.venv/bin/python -m scraper --html page.html  # parse a saved page instead
.venv/bin/python -m scraper.validate docs/ruhram.ics
```

## When the page format changes

If a run fails with `PARSE FAILED`, the log lists each problem line. Save the page
(`curl -o tests/fixtures/new.html https://www.ruhram.eu/ru/calendar/`), add a test for the new pattern in
`tests/test_scraper.py`, and adjust `scraper/parse.py`.
