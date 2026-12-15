#!/usr/bin/env python3
"""annual_watch.py - is a known annual event due and missing from the feed?

registry/<CC>.json lists the annual events of a country. An entry that also
carries "months" (the months it usually runs in, in order: [12, 1] for a
December to January season) is watched: from LEAD_DAYS before the first of
those months until the end of the last, the event should be in one of that
country's feeds. When it is not, the daily health report says so and the
phone alert carries it (first day, then every REMIND_DAYS until it is listed
or the season is QUIET_AFTER_DAYS old).

    python annual_watch.py                 # print the watch for every registry
    python annual_watch.py --today 2027-05-01

Called by source_health.py (--report / --notify). Reads only local files.
State (what was found, what was already notified) lives beside the other
health files: feeds/health/annual_watch_state.json.
"""
from __future__ import annotations

import argparse
import calendar
import json
import os
import sys
from datetime import date, timedelta

import confidence as C

HERE = os.path.dirname(os.path.abspath(__file__))
FEEDS = os.path.join(HERE, "feeds")
STATE = os.path.join(FEEDS, "health", "annual_watch_state.json")
REPORT = os.path.join(FEEDS, "health", "annual_watch.json")

LEAD_DAYS = 45       # start asking this long before the usual first month
REMIND_DAYS = 7      # repeat the alert this often while still missing
QUIET_AFTER_DAYS = 10  # no repeat alerts this far into the season
KEEP_DAYS = 400      # state entries older than this are dropped


def season(months: list, today: date) -> tuple[date, date] | None:
    """The current or next season for a list of months in running order."""
    try:
        months = [int(m) for m in months]
    except (TypeError, ValueError):
        return None
    if not months or any(m < 1 or m > 12 for m in months):
        return None
    first, last = months[0], months[-1]
    for year in (today.year - 1, today.year, today.year + 1):
        end_year = year + (1 if last < first else 0)
        start = date(year, first, 1)
        end = date(end_year, last, calendar.monthrange(end_year, last)[1])
        if end >= today:
            return start, end
    return None


def _load(path: str, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def feed_names(feeds_dir: str, country: str) -> list[str]:
    """Names of every event in the country's feeds (bs-nassau, bs-freeport...)."""
    names: list[str] = []
    prefix = country.lower() + "-"
    if not os.path.isdir(feeds_dir):
        return names
    for market in sorted(os.listdir(feeds_dir)):
        if not market.startswith(prefix):
            continue
        data = _load(os.path.join(feeds_dir, market, "events.json"), {})
        for ev in (data.get("events") or []) if isinstance(data, dict) else []:
            if isinstance(ev, dict) and ev.get("name"):
                names.append(str(ev["name"]))
    return names


def _span(start: date, end: date) -> str:
    a, b = calendar.month_abbr[start.month], calendar.month_abbr[end.month]
    return a if a == b else f"{a}-{b}"


def check(today: date | None = None, feeds_dir: str = FEEDS,
          registry_dir: str = C.REGISTRY_DIR, state_path: str = STATE,
          report_path: str = REPORT) -> list[dict]:
    """One row per watched annual event that is in season or due."""
    today = today or date.today()
    state = _load(state_path, {})
    found_log: dict = dict(state.get("found") or {})
    notified: dict = dict(state.get("notified") or {})
    rows: list[dict] = []
    files = sorted(os.listdir(registry_dir)) if os.path.isdir(registry_dir) else []
    for fn in files:
        if not fn.endswith(".json"):
            continue
        country = fn[:-5].upper()
        data = _load(os.path.join(registry_dir, fn), {})
        entries = [e for e in (data.get("annual_events") or [])
                   if isinstance(e, dict) and e.get("name") and e.get("months")]
        if not entries:
            continue
        registry = C.Registry(data)
        in_feed = {registry.annual_event(n) for n in feed_names(feeds_dir, country)}
        for entry in entries:
            span = season(entry["months"], today)
            if not span:
                continue
            start, end = span
            if today < start - timedelta(days=LEAD_DAYS):
                continue
            name = str(entry["name"])
            key = f"{country}|{name}|{start.isoformat()}"
            if name in in_feed:
                found_log.setdefault(key, today.isoformat())
            listed = key in found_log
            last = notified.get(key, "")
            # Weekly while it can still be added; once the season is well
            # under way the event may already be over, so it goes quiet.
            remind = not listed and (not last or (
                (today - date.fromisoformat(last)).days >= REMIND_DAYS
                and today <= start + timedelta(days=QUIET_AFTER_DAYS)))
            days = (start - today).days
            when = f"starts in about {days} days" if days > 0 else "season under way"
            where = str(entry.get("market") or country.lower())
            rows.append({
                "key": key, "country": country, "name": name, "market": where,
                "season_start": start.isoformat(), "season_end": end.isoformat(),
                "status": "listed" if listed else "missing", "remind": remind,
                "line": f"ANNUAL {where} {name}: usually {_span(start, end)}, "
                        f"not in the feed ({when})",
            })
    cutoff = (today - timedelta(days=KEEP_DAYS)).isoformat()
    state = {
        "found": {k: v for k, v in found_log.items() if k.rsplit("|", 1)[-1] >= cutoff},
        "notified": {k: v for k, v in notified.items() if k.rsplit("|", 1)[-1] >= cutoff},
    }
    for path, payload in ((state_path, state),
                          (report_path, {"date": today.isoformat(), "events": rows})):
        if path:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=1)
    return rows


def mark_notified(keys: list[str], today: date | None = None, state_path: str = STATE) -> None:
    """Record that these rows went out in an alert today."""
    if not keys:
        return
    state = _load(state_path, {})
    notified = dict(state.get("notified") or {})
    for key in keys:
        notified[key] = (today or date.today()).isoformat()
    state["notified"] = notified
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    with open(state_path, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=1)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--today", default="", help="YYYY-MM-DD (default: today)")
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    today = date.fromisoformat(args.today) if args.today else None
    # A what-if date must not touch the real state.
    rows = check(today, state_path="" if args.today else STATE,
                 report_path="" if args.today else REPORT) if not args.today else \
        _dry(today)
    missing = [r for r in rows if r["status"] == "missing"]
    print(f"annual watch: {len(rows)} in season or due, {len(missing)} missing")
    for r in rows:
        mark = "MISSING" if r["status"] == "missing" else "listed "
        print(f"  [{mark}] {r['market']:<22} {r['name']}  "
              f"({r['season_start']} to {r['season_end']})")
    return 0


def _dry(today: date | None) -> list[dict]:
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        return check(today, state_path=os.path.join(tmp, "s.json"),
                     report_path=os.path.join(tmp, "r.json"))


if __name__ == "__main__":
    sys.exit(main())
