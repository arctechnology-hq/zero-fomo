#!/usr/bin/env python3
"""Last check before the feeds go live (run after merge_feeds.py).

    python guard_feeds.py <feeds_dir> [--live https://0fomo.app/] [--floor bs-nassau=15]

1. Empty / collapsed feeds: when a market that is live with events comes back
   empty, or loses more than 70 % of its upcoming events, the scrape failed
   (blocked IP, node down past the 36 h merge window) rather than the city
   going quiet. The app replaces a market's rows with whatever it gets and
   then drops saved events that left the feed, so publishing that feed would
   wipe users' favourites. The live feed's upcoming events are kept instead.
2. Id continuity: event ids are sha1(title|date), and the title behind an id
   depends on which source won the dedupe that run. A new event that matches
   a live one (same date, fuzzy title, as the Deduplicator matches) keeps the
   live id, so favourites, reminders and deep links survive the title change.
3. Floors: the quality floor is checked here, on the merged feed, so a CI
   scrape blocked at the datacentre does not fail a publish the node covered.

Network trouble reading the live site skips 1 and 2 for that market (first
publish, outage); it never blocks the deploy. A floor breach exits 1."""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from datetime import date, timedelta

from comprehensive_bahamas_scraper import SIMILARITY_THRESHOLD, title_similarity

COLLAPSE_RATIO = 0.3        # keep live when the new feed has < 30 % of it
COLLAPSE_MIN_LIVE = 10      # ...and live had at least this many upcoming


def fetch_live(base: str, market: str) -> dict | None:
    url = f"{base.rstrip('/')}/feeds/{market}/events.json"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "0fomo-guard/1.0"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - live site is advisory only
        print(f"  {market}: live feed unreadable ({type(exc).__name__}) - guard skipped")
        return None


def upcoming(events: list[dict], since: str) -> list[dict]:
    return [e for e in events if str(e.get("date") or "") >= since]


def carry_ids(new: list[dict], live: list[dict]) -> int:
    live_by_date: dict[str, list[dict]] = {}
    for e in live:
        live_by_date.setdefault(str(e.get("date")), []).append(e)
    used = {e.get("id") for e in new}
    n = 0
    for e in new:
        if e.get("id") in {x.get("id") for x in live_by_date.get(str(e.get("date")), [])}:
            continue
        for cand in live_by_date.get(str(e.get("date")), []):
            cid = cand.get("id")
            if cid and cid not in used and \
                    title_similarity(str(e.get("name", "")), str(cand.get("name", ""))) >= SIMILARITY_THRESHOLD:
                used.discard(e.get("id"))
                e["id"] = cid
                used.add(cid)
                n += 1
                break
    # An event already underway is listed on "today", so its date (and with
    # it the id) moves forward every day. A live event with the same title
    # one or two days earlier whose id the new feed no longer holds is the
    # same listing: keep its id.
    live_ids_by_date = {d: {x.get("id") for x in xs} for d, xs in live_by_date.items()}
    for e in new:
        d = str(e.get("date") or "")
        if e.get("id") in live_ids_by_date.get(d, set()):
            continue
        try:
            day = date.fromisoformat(d)
        except ValueError:
            continue
        for back in (1, 2):
            prev = (day - timedelta(days=back)).isoformat()
            hit = next((c for c in live_by_date.get(prev, [])
                        if c.get("id") and c.get("id") not in used and
                        title_similarity(str(e.get("name", "")), str(c.get("name", ""))) >= SIMILARITY_THRESHOLD),
                       None)
            if hit:
                used.discard(e.get("id"))
                e["id"] = hit["id"]
                used.add(hit["id"])
                n += 1
                break
    return n


def write_json(path: str, data: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("feeds")
    ap.add_argument("--live", default="https://0fomo.app/")
    ap.add_argument("--floor", action="append", default=[], help="market=min_events")
    args = ap.parse_args()
    since = (date.today() - timedelta(days=1)).isoformat()   # UTC runner: keep "today" in every zone

    for market in sorted(os.listdir(args.feeds)):
        path = os.path.join(args.feeds, market, "events.json")
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                feed = json.load(fh)
        except (OSError, ValueError):
            feed = {"events": []}
        live = fetch_live(args.live, market)
        if not live:
            continue
        new_up = upcoming(feed.get("events") or [], since)
        live_up = upcoming(live.get("events") or [], since)
        if live_up and (not new_up or (len(live_up) >= COLLAPSE_MIN_LIVE
                                      and len(new_up) < COLLAPSE_RATIO * len(live_up))):
            print(f"::warning::{market}: {len(new_up)} upcoming vs {len(live_up)} live - keeping the live feed")
            kept = dict(live)
            kept["events"] = live_up
            write_json(path, kept)
            continue
        n = carry_ids(feed.get("events") or [], live.get("events") or [])
        if n:
            print(f"  {market}: {n} id(s) carried over from the live feed")
            write_json(path, feed)

    failed = False
    for spec in args.floor:
        market, _, floor = spec.partition("=")
        path = os.path.join(args.feeds, market, "events.json")
        try:
            with open(path, encoding="utf-8") as fh:
                count = len(json.load(fh).get("events") or [])
        except (OSError, ValueError):
            count = 0
        if count < int(floor or 0):
            print(f"::error::FLOOR BREACH: {market} has {count} event(s) after the merge (floor {floor})")
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
