#!/usr/bin/env python3
"""Review queue for community submissions.

    python inbox/review.py list [--market ID] [--all]
    python inbox/review.py show <submission_id>
    python inbox/review.py approve <submission_id> [--event N] [--set field=value ...]
    python inbox/review.py reject  <submission_id> [--reason "..."]
    python inbox/review.py auto [--min-confidence 0.85] [--free-min-confidence 0.7]
                                # paid: confident, dated, venued; free: lighter bar
    python inbox/review.py purge [--days 90]                # delete reviewed submissions older than N days

Approved events are appended to inbox/approved/<market>.json, which the
pipeline's `community` source ingests per market (comprehensive_bahamas_scraper
CommunityEventsScraper). Decisions are recorded in each submission folder as
review.json so nothing is approved twice."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from links import is_paid, safe_source_url  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("INBOX_DATA_DIR", os.path.join(HERE, "data"))
APPROVED = os.path.join(HERE, "approved")


def submissions(market_filter: str = ""):
    if not os.path.isdir(DATA):
        return
    for market in sorted(os.listdir(DATA)):
        if market_filter and market != market_filter:
            continue
        mdir = os.path.join(DATA, market)
        if not os.path.isdir(mdir):
            continue
        for sid in sorted(os.listdir(mdir)):
            sdir = os.path.join(mdir, sid)
            if os.path.exists(os.path.join(sdir, "submission.json")):
                yield market, sid, sdir


def load(path):
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def find(sid: str):
    for market, s, sdir in submissions():
        if s == sid:
            return market, sdir
    raise SystemExit(f"submission {sid} not found under {DATA}")


def append_approved(market: str, event: dict, sid: str):
    os.makedirs(APPROVED, exist_ok=True)
    path = os.path.join(APPROVED, f"{market}.json")
    rows = load(path) or []
    event = dict(event)
    event["submission"] = sid
    event["approved_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    event.pop("confidence", None)
    # An event read from a news article (inbox/news_bridge.py) says so: the
    # pipeline scores a newspaper report as a listing, not as a forwarded post.
    sub = load(os.path.join(DATA, market, sid, "submission.json")) or {}
    if str(sub.get("device") or "").startswith("news:"):
        event["via"] = "news"
    rows.append(event)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)


def write_review(sdir: str, decision: dict):
    decision["decided_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(os.path.join(sdir, "review.json"), "w", encoding="utf-8") as fh:
        json.dump(decision, fh, ensure_ascii=False, indent=1)


def cmd_list(args):
    n = 0
    for market, sid, sdir in submissions(args.market):
        rev = load(os.path.join(sdir, "review.json"))
        if rev and not args.all:
            continue
        ext = load(os.path.join(sdir, "extracted.json"))
        sub = load(os.path.join(sdir, "submission.json")) or {}
        state = rev["decision"] if rev else ("extracted" if ext else "pending")
        evs = (ext or {}).get("events") or []
        head = evs[0]["name"] if evs else (sub.get("text") or sub.get("url") or sub.get("image") or "")[:60]
        conf = f" conf={evs[0]['confidence']:.2f}" if evs else ""
        print(f"{market:18} {sid}  {state:9} {len(evs)} ev{conf}  {head}")
        n += 1
    print(f"{n} submission(s)")


def cmd_show(args):
    market, sdir = find(args.id)
    for fn in ("submission.json", "extracted.json", "review.json"):
        d = load(os.path.join(sdir, fn))
        if d is not None:
            if fn == "submission.json":
                d = {k: v for k, v in d.items()}
            print(f"--- {fn}")
            print(json.dumps(d, ensure_ascii=False, indent=1))


def apply_overrides(event: dict, sets: list[str]) -> dict:
    out = dict(event)
    for s in sets or []:
        k, _, v = s.partition("=")
        if k in out or k in ("date", "time_start", "time_end", "venue", "price", "name",
                             "category", "source_url", "description", "organiser"):
            out[k] = v or None if k in ("date", "time_start", "time_end") else v
    return out


def cmd_approve(args):
    market, sdir = find(args.id)
    if load(os.path.join(sdir, "review.json")):
        raise SystemExit("already reviewed; edit inbox/approved/<market>.json by hand to change it")
    ext = load(os.path.join(sdir, "extracted.json"))
    if not ext or not ext.get("events"):
        raise SystemExit("nothing extracted yet — run inbox/extract.py first")
    events = ext["events"]
    chosen = [events[args.event]] if args.event is not None else events
    approved = []
    for ev in chosen:
        ev = apply_overrides(ev, args.set)
        if not ev.get("date") or not ev.get("name"):
            raise SystemExit(f"event needs at least a name and a date: {ev}")
        append_approved(market, ev, args.id)
        approved.append(ev["name"])
    write_review(sdir, {"decision": "approved", "events": approved})
    print(f"approved {len(approved)} event(s) -> inbox/approved/{market}.json")


def cmd_reject(args):
    _, sdir = find(args.id)
    write_review(sdir, {"decision": "rejected", "reason": args.reason})
    print("rejected")


def auto_approved_today(market: str) -> dict[str, int]:
    """Automatic approvals already made today in this market, per tier."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    rows = load(os.path.join(APPROVED, f"{market}.json")) or []
    used = {"paid": 0, "free": 0}
    for r in rows:
        if r.get("auto") and str(r.get("approved_at", "")).startswith(today):
            # Rows from before the tiers carry no "paid" flag: count them as paid.
            used["paid" if r.get("paid", True) else "free"] += 1
    return used


def auto_ok(e: dict, paid: bool, args, today: str) -> bool:
    """Paid events (money changes hands through the link) keep the strict
    bar: --min-confidence, a date and a venue. Free events need only a name,
    a date and --free-min-confidence. Neither may be in the past."""
    if not (e.get("name") and e.get("date")) or str(e["date"]) < today:
        return False
    conf = e.get("confidence", 0) or 0
    if paid:
        return conf >= args.min_confidence and bool(e.get("venue"))
    return conf >= args.free_min_confidence


def cmd_auto(args):
    """Confidence is the model's own score and a post can talk it up, so it
    is never enough alone: links are re-checked against what was actually
    forwarded (inbox/links.py), past dates are refused, and each market takes
    a capped number of automatic approvals a day (--daily-cap for paid
    events, --free-daily-cap for free ones); the rest wait for a person.
    Paid vs free is links.is_paid, which reads the forwarded text as well as
    the model's price, so "free" on a "$20 at the door" post stays paid."""
    n = 0
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    caps = {"paid": args.daily_cap, "free": args.free_daily_cap}
    used: dict[str, dict[str, int]] = {}
    for market, sid, sdir in submissions(args.market):
        if load(os.path.join(sdir, "review.json")):
            continue
        ext = load(os.path.join(sdir, "extracted.json"))
        if not ext:
            continue
        sub = load(os.path.join(sdir, "submission.json")) or {}
        good = []
        for e in ext.get("events") or []:
            e = dict(e)
            e["source_url"] = safe_source_url(e.get("source_url"), sub)
            paid = is_paid(e, sub)
            if not auto_ok(e, paid, args, today):
                continue
            e["paid"] = paid
            good.append(e)
        if not good:
            continue
        if market not in used:
            used[market] = auto_approved_today(market)
        want = {"paid": sum(1 for e in good if e["paid"]), "free": sum(1 for e in good if not e["paid"])}
        full = [t for t in want if want[t] and used[market][t] + want[t] > caps[t]]
        if full:
            print(f"{market}/{sid}: daily auto cap reached ({', '.join(f'{t} {caps[t]}' for t in full)}) - left for review")
            continue
        for e in good:
            e["auto"] = True
            append_approved(market, e, sid)
        for t in want:
            used[market][t] += want[t]
        write_review(sdir, {"decision": "approved", "auto": True, "events": [e["name"] for e in good]})
        n += len(good)
        print(f"{market}/{sid}: auto-approved {want['paid']} paid, {want['free']} free")
    print(f"auto-approved {n} event(s)")


def cmd_purge(args):
    """Retention promise in site/privacy.html: forwarded posts live at most
    --days days. Only reviewed folders go (an unreviewed one still needs eyes);
    approved events already sit in inbox/approved/ and survive."""
    cutoff = time.time() - args.days * 86400
    n = 0
    for market, sid, sdir in submissions(args.market):
        if not load(os.path.join(sdir, "review.json")):
            continue
        if os.path.getmtime(os.path.join(sdir, "submission.json")) < cutoff:
            shutil.rmtree(sdir, ignore_errors=True)
            n += 1
    print(f"purged {n} reviewed submission(s) older than {args.days} days")


def main() -> int:
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("list"); p.add_argument("--market", default=""); p.add_argument("--all", action="store_true"); p.set_defaults(fn=cmd_list)
    p = sp.add_parser("show"); p.add_argument("id"); p.set_defaults(fn=cmd_show)
    p = sp.add_parser("approve"); p.add_argument("id"); p.add_argument("--event", type=int); p.add_argument("--set", action="append"); p.set_defaults(fn=cmd_approve)
    p = sp.add_parser("reject"); p.add_argument("id"); p.add_argument("--reason", default=""); p.set_defaults(fn=cmd_reject)
    p = sp.add_parser("auto"); p.add_argument("--market", default=""); p.add_argument("--min-confidence", type=float, default=0.85); p.add_argument("--daily-cap", type=int, default=15, help="paid events per market per day"); p.add_argument("--free-min-confidence", type=float, default=0.7); p.add_argument("--free-daily-cap", type=int, default=40, help="free events per market per day"); p.set_defaults(fn=cmd_auto)
    p = sp.add_parser("purge"); p.add_argument("--market", default=""); p.add_argument("--days", type=int, default=90); p.set_defaults(fn=cmd_purge)
    for stream in (sys.stdout, sys.stderr):   # cp1252 console/pipe cannot print event names
        stream.reconfigure(encoding="utf-8", errors="replace")
    args = ap.parse_args()
    args.fn(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
