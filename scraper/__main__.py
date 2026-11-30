"""Fetch the parish schedule, merge it into state, and write the .ics.

Usage: python -m scraper [--html FILE] [--now ISO] [--force]
Exits non-zero (and writes nothing) on any fetch, parse, safeguard or validation failure.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

from . import ics, state as st
from .parse import SOURCE_URL, ParseError, parse_html
from .validate import ValidationError, validate

ROOT = Path(__file__).resolve().parent.parent
USER_AGENT = "Mozilla/5.0 (compatible; parish-calendar-feed/1.0)"


def fetch(url: str, attempts: int = 3) -> bytes:
    last = None
    for i in range(attempts):
        try:
            r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
            r.raise_for_status()
            if b"content-middle-inner" not in r.content:
                raise RuntimeError("page fetched but schedule container is missing")
            return r.content
        except Exception as e:  # noqa: BLE001
            last = e
            print(f"fetch attempt {i + 1}/{attempts} failed: {e}", file=sys.stderr)
            if i + 1 < attempts:
                time.sleep(10 * (i + 1))
    raise RuntimeError(f"could not fetch {url}: {last}")


def write_if_changed(path: Path, text: str) -> bool:
    data = text.encode("utf-8")  # compare bytes: read_text() would turn CRLF into LF
    if path.exists() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return True


def run(args: argparse.Namespace) -> int:
    now = datetime.fromisoformat(args.now) if args.now else datetime.now(st.PARIS)
    if now.tzinfo is None:
        now = now.replace(tzinfo=st.PARIS)
    html = Path(args.html).read_bytes() if args.html else fetch(SOURCE_URL)

    events = parse_html(html, now.astimezone(st.PARIS).date())
    page = st.to_records(events, args.uid_domain)
    state_path, out_path = Path(args.state), Path(args.out)
    result = st.merge(st.load(state_path), page, now, force=args.force)

    ics_text = ics.render(list(result.state["events"].values()), SOURCE_URL)
    print(validate(ics_text, page, len(result.state["events"])))

    changed_ics = write_if_changed(out_path, ics_text)
    changed_state = write_if_changed(state_path, st.dump(result.state))
    print(
        f"added {len(result.added)}, updated {len(result.updated)}, "
        f"removed (cancelled) {len(result.removed)}, kept past {len(result.kept_past)}"
    )
    for label, uids in (("added", result.added), ("updated", result.updated), ("removed", result.removed)):
        for uid in uids:
            print(f"  {label}: {uid}")
    print("files changed" if (changed_ics or changed_state) else "no changes")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="python -m scraper")
    p.add_argument("--html", help="parse this local HTML file instead of fetching the page")
    p.add_argument("--now", help="ISO datetime to treat as now (testing)")
    p.add_argument("--force", action="store_true", help="skip the 'too many future events vanished' check")
    p.add_argument("--state", default=str(ROOT / "state" / "events.json"))
    p.add_argument("--out", default=str(ROOT / "docs" / "ruhram.ics"))
    p.add_argument("--uid-domain", default=os.environ.get("UID_DOMAIN", "translit.github.io"))
    args = p.parse_args()
    try:
        return run(args)
    except ParseError as e:
        print("PARSE FAILED - nothing written:", file=sys.stderr)
        for prob in e.problems:
            print(f"  - {prob}", file=sys.stderr)
    except (st.SafeguardError, ValidationError, RuntimeError) as e:
        print(f"FAILED - nothing written: {e}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
