#!/usr/bin/env python3
"""Schema check for the node's discovery patch before it is committed to main.

    python check_discovery.py            # checks the paths staged in the index

The node is the only writer of the patch, but it is produced by code that
reads the open web, travels over the network, and is committed to the public
repository that builds the app's feed. So every staged file must be one
discovery owns, parse, and have the shape the pipeline and bridges read:

  markets/<id>.json        id = file name; name, 2-letter country, real IANA
                           zone, lat/lng in range, sources = {known reader: {}}
                           with http(s) urls only. A deleted market must have
                           been discovery's own ("auto": true), never Nassau.
  markets/regions.json     JSON object
  sources_watchlist.json   JSON object or list
  inbox/bridges/*.json     {channel/subreddit: existing market id}

Exit 1 lists every problem; the workflow then reverses the patch, so main
never receives a file the next run would choke on."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from urllib.parse import urlsplit

from comprehensive_bahamas_scraper import SCRAPER_REGISTRY, registry_key

MARKET_RX = re.compile(r"^[a-z]{2}-[a-z0-9-]{2,40}$")
HANDLE_RX = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
PROTECTED = {"bs-nassau"}


def staged() -> list[tuple[str, str]]:
    out = subprocess.run(["git", "diff", "--cached", "--name-status", "--no-renames"],
                         capture_output=True, text=True, check=True).stdout
    return [tuple(line.split("\t", 1)) for line in out.splitlines() if "\t" in line]


def head_json(path: str):
    r = subprocess.run(["git", "show", f"HEAD:{path}"], capture_output=True, text=True)
    try:
        return json.loads(r.stdout) if r.returncode == 0 else None
    except ValueError:
        return None


def load(path: str):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def zone_ok(tz: str) -> bool:
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(tz)
        return True
    except Exception:  # noqa: BLE001
        return False


def urls_ok(value) -> bool:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return False
    for u in value:
        try:
            p = urlsplit(str(u))
        except ValueError:
            return False
        if p.scheme not in ("http", "https") or not p.hostname or p.username:
            return False
    return True


def check_market(path: str, d) -> list[str]:
    errs = []
    stem = os.path.basename(path)[:-5]
    if not isinstance(d, dict):
        return [f"{path}: not a JSON object"]
    if d.get("id") != stem or not MARKET_RX.match(stem):
        errs.append(f"{path}: id {d.get('id')!r} does not match the file name")
    if not isinstance(d.get("name"), str) or not d["name"].strip():
        errs.append(f"{path}: name missing")
    if not re.fullmatch(r"[A-Za-z]{2}", str(d.get("country") or "")):
        errs.append(f"{path}: country must be a 2-letter code")
    if not zone_ok(str(d.get("tz") or "")):
        errs.append(f"{path}: tz {d.get('tz')!r} is not an IANA zone")
    try:
        lat, lng = float(d["lat"]), float(d["lng"])
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        errs.append(f"{path}: lat/lng missing or out of range")
    for k in ("radius_km", "min_events"):
        if k in d and not isinstance(d[k], int):
            errs.append(f"{path}: {k} must be an integer")
    sources = d.get("sources")
    if not isinstance(sources, dict) or not sources:
        errs.append(f"{path}: sources must be a non-empty object")
        return errs
    for key, params in sources.items():
        if registry_key(key) not in SCRAPER_REGISTRY:
            errs.append(f"{path}: source {key!r} has no reader")
        if not isinstance(params, dict):
            errs.append(f"{path}: source {key!r} params must be an object")
            continue
        for uk in ("url", "urls", "base_url", "feed", "feeds", "ics", "calendar"):
            if uk in params and not urls_ok(params[uk]):
                errs.append(f"{path}: source {key!r} {uk} must be http(s) links")
    return errs


def main() -> int:
    errs: list[str] = []
    changes = staged()
    markets_after = {f[:-5] for f in os.listdir("markets") if f.endswith(".json")}
    for status, path in changes:
        allowed = (path.startswith("markets/") and path.endswith(".json")
                   or path == "sources_watchlist.json"
                   or path.startswith("inbox/bridges/") and path.endswith(".json"))
        if not allowed:
            errs.append(f"{path}: discovery may not change this path")
            continue
        if status.startswith("D"):
            stem = os.path.basename(path)[:-5]
            old = head_json(path)
            if path.startswith("markets/") and (stem in PROTECTED or not (isinstance(old, dict) and old.get("auto"))):
                errs.append(f"{path}: only discovery's own markets may be removed")
            continue
        try:
            d = load(path)
        except (OSError, ValueError) as exc:
            errs.append(f"{path}: does not parse ({exc})")
            continue
        if path == "markets/regions.json":
            if not isinstance(d, dict):
                errs.append(f"{path}: not a JSON object")
        elif path.startswith("markets/"):
            errs += check_market(path, d)
        elif path == "sources_watchlist.json":
            if not isinstance(d, (dict, list)):
                errs.append(f"{path}: not a JSON object or list")
        else:
            if not isinstance(d, dict):
                errs.append(f"{path}: not a JSON object")
                continue
            for handle, market in d.items():
                if handle.startswith("_"):
                    continue
                if not HANDLE_RX.match(str(handle)):
                    errs.append(f"{path}: bad channel name {handle!r}")
                if market not in markets_after:
                    errs.append(f"{path}: {handle!r} maps to unknown market {market!r}")
    for e in errs:
        print(f"::error::discovery patch: {e}")
    if not errs:
        print(f"discovery patch: {len(changes)} file(s) pass the schema check")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
