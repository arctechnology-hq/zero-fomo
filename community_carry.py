#!/usr/bin/env python3
"""Carry approved community events into the CI scrape (Pages workflow).

Approved events live on the inbox node (inbox/approved/<market>.json, written
by inbox/review.py). Before this, the CI scrape never saw them: they reached
the feed only through the node's exported feeds, and vanished from it while
the node was down or its export older than merge_feeds.py's 36 h window.

    python community_carry.py restore <node_export_dir> [--live https://0fomo.app/]
        Fills inbox/approved/ from the node export (approved/*.json); when the
        export has none, from the copy the last publish left on the live site
        (community/index.json + community/<market>.json).
    python community_carry.py publish <site_dir>
        Writes <site_dir>/community/<market>.json (upcoming rows, feed fields
        only) and index.json, so the next run can restore from it.

Rows are what the public feed already shows (name, date, times, venue, price,
category, link, description) plus the opaque submission id; review metadata
stays on the node. Never fails the job: a missing source leaves the folder
as it was."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
APPROVED = os.path.join(HERE, "inbox", "approved")
FIELDS = ("name", "date", "time_start", "time_end", "venue", "price", "category",
          "source_url", "description", "submission")
MARKET_RX = re.compile(r"^[a-z]{2}-[a-z0-9-]{2,40}$")
MAX_ROWS = 2000


def clean_rows(rows) -> list[dict]:
    if not isinstance(rows, list):
        return []
    since = (date.today() - timedelta(days=1)).isoformat()
    out = []
    for r in rows[-MAX_ROWS:]:
        if not isinstance(r, dict) or not r.get("name") or str(r.get("date") or "") < since:
            continue
        out.append({k: (str(r[k])[:600] if r.get(k) is not None else None) for k in FIELDS if k in r})
    return out


def write(market: str, rows: list[dict]) -> None:
    os.makedirs(APPROVED, exist_ok=True)
    path = os.path.join(APPROVED, f"{market}.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def get_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "0fomo-community/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def restore(export_dir: str, live: str) -> int:
    src = os.path.join(export_dir, "approved")
    n = 0
    if os.path.isdir(src):
        for fn in sorted(os.listdir(src)):
            market = fn[:-5] if fn.endswith(".json") else ""
            if not MARKET_RX.match(market):
                continue
            try:
                with open(os.path.join(src, fn), encoding="utf-8") as fh:
                    rows = clean_rows(json.load(fh))
            except (OSError, ValueError):
                continue
            write(market, rows)
            n += len(rows)
        print(f"community: {n} upcoming approved event(s) from the node export")
        return 0
    base = live.rstrip("/") + "/community/"
    try:
        markets = get_json(base + "index.json").get("markets") or []
    except Exception as exc:  # noqa: BLE001 - first publish, or the site is down
        print(f"community: no node export and no live copy ({type(exc).__name__}) - nothing restored")
        return 0
    for market in markets:
        if not MARKET_RX.match(str(market)):
            continue
        try:
            rows = clean_rows(get_json(f"{base}{market}.json"))
        except Exception:  # noqa: BLE001
            continue
        write(market, rows)
        n += len(rows)
    print(f"::warning::community: node export missing - {n} approved event(s) restored from the live copy")
    return 0


def publish(site_dir: str) -> int:
    out = os.path.join(site_dir, "community")
    os.makedirs(out, exist_ok=True)
    markets = []
    if os.path.isdir(APPROVED):
        for fn in sorted(os.listdir(APPROVED)):
            market = fn[:-5] if fn.endswith(".json") else ""
            if not MARKET_RX.match(market):
                continue
            try:
                with open(os.path.join(APPROVED, fn), encoding="utf-8") as fh:
                    rows = clean_rows(json.load(fh))
            except (OSError, ValueError):
                continue
            with open(os.path.join(out, fn), "w", encoding="utf-8") as fh:
                json.dump(rows, fh, ensure_ascii=False, indent=1)
            markets.append(market)
    with open(os.path.join(out, "index.json"), "w", encoding="utf-8") as fh:
        json.dump({"markets": markets}, fh)
    print(f"community: published {len(markets)} market file(s)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("restore"); p.add_argument("export_dir"); p.add_argument("--live", default="https://0fomo.app/")
    p = sp.add_parser("publish"); p.add_argument("site_dir")
    args = ap.parse_args()
    if args.cmd == "restore":
        return restore(args.export_dir, args.live)
    return publish(args.site_dir)


if __name__ == "__main__":
    sys.exit(main())
