#!/usr/bin/env python3
"""Local news -> 0 FOMO inbox (15 Dec 2026).

Many events are announced only in the press ("the fair returns to Clifford
Park on Saturday"). This reads the RSS feeds listed in news_sources.json,
keeps the few articles that announce something still to come, and files each
as an inbox submission, so the same extract -> review path that handles
forwarded flyers turns it into an event. The article link travels with the
event; the article text is never published.

    python inbox/news_bridge.py [--data DIR] [--market ID] [--dry-run]

Runs once and exits (the daily scrape calls it before inbox/extract.py).
Submissions are written straight into the inbox data folder, so no token and
no running inbox server are needed.

Rules it keeps:
  * robots.txt is obeyed for every feed and article fetch, under the bridge's
    own name. A site that bars automated or AI readers is not listed.
  * an article must name a kind of event and point to the future, else it is
    skipped before any model sees it; at most MAX_PER_FEED a run.
  * each article is filed once (state: <data>/.news.state.json).
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCES = os.path.join(HERE, "news_sources.json")
UA = "zerofomo-bridge/1.0 (events inbox; https://0fomo.app; contact info@arctechnologyhq.com)"
ROBOTS_NAME = "zerofomo-bridge"
MAX_FEED_BYTES = 3 * 1024 * 1024
MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_PER_FEED = 8          # submissions per feed per run
MAX_FETCHES = 12          # article pages per feed per run
MAX_TEXT = 6000           # the inbox keeps 8000
SHORT_BODY = 600          # a feed summary this short: read the article itself
KEEP_IDS = 400
GAP = 2.0
CONTENT_NS = "{http://purl.org/rss/1.0/modules/content/}encoded"

# A kind of event the public goes to.
EVENT_RX = re.compile(
    r"\b(festivals?|fest|concerts?|fairs?|funfair|carnivals?|parades?|regattas?|junkanoo|rush-?out|"
    r"exhibitions?|exhibit|art show|craft (show|market)|farmers'? market|christmas market|holiday market|"
    r"pop-?up|gala|fundraiser|fun ?run|fun ?walk|walkathon|marathon|5k|10k|triathlon|tournament|"
    r"pageant|recital|play|musical|comedy show|talent show|fashion show|car show|boat show|air show|"
    r"job fair|health fair|expo|conference|summit|symposium|workshop|seminar|open house|open day|"
    r"tree lighting|fireworks|cook-?out|fish fry|homecoming|heritage (day|festival)|celebration|"
    r"cantata|crusade|revival|retreat|movie night|book (fair|launch|signing)|launch party|"
    r"street party|block party|beach party|boat cruise|fete)\b", re.I)
# The article is about something still to come.
FUTURE_RX = re.compile(
    r"\b(will be held|will take place|will be staged|will be hosted|to be held|is set for|are set for|"
    r"set to take place|slated for|scheduled for|kicks? off (on|this|next)|returns? (on|this|next|to)|"
    r"this (coming )?(monday|tuesday|wednesday|thursday|friday|saturday|sunday|weekend)|"
    r"next (week|month|weekend|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
    r"upcoming|tickets (are|go|will|can)|doors open|gates open|admission is|admission will|"
    r"open to the public|(is|are) invited|invites? (the public|all|everyone|residents)|"
    r"mark your calendars?|save the date|on sale|tickets for|selling (fast|out))\b", re.I)
TAG_RX = re.compile(r"<[^>]+>")
P_RX = re.compile(r"<p\b[^>]*>(.*?)</p>", re.S | re.I)
DROP_RX = re.compile(r"<(script|style|noscript|figure|aside|nav|footer|form)\b.*?</\1>", re.S | re.I)

_robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}


def _http(url: str, limit: int, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("response too large")
        charset = r.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, "replace")


def allowed(url: str) -> bool:
    """robots.txt verdict for this bridge. A site whose robots.txt cannot be
    read (network error, 5xx) is skipped for the run; a missing file allows."""
    parts = urlsplit(url)
    root = f"{parts.scheme}://{parts.netloc}"
    if root not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            rp.parse(_http(root + "/robots.txt", 512 * 1024, timeout=20).splitlines())
            _robots[root] = rp
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 410):
                rp.parse([])
                _robots[root] = rp
            else:
                _robots[root] = None
        except Exception:  # noqa: BLE001
            _robots[root] = None
    rp = _robots[root]
    return bool(rp) and rp.can_fetch(ROBOTS_NAME, url)


def plain(markup: str) -> str:
    text = DROP_RX.sub(" ", markup or "")
    text = re.sub(r"<(br|/p|/div|/li|/h\d)\b[^>]*>", "\n", text, flags=re.I)
    text = html.unescape(TAG_RX.sub(" ", text))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def parse_feed(xml_text: str) -> list[dict]:
    """RSS 2.0 items as {id, title, link, body}; newest first as the feed has them."""
    try:
        root = ET.fromstring(xml_text.encode("utf-8"))
    except ET.ParseError:
        return []
    items = []
    for item in root.iter("item"):
        def field(tag: str) -> str:
            el = item.find(tag)
            return (el.text or "").strip() if el is not None else ""
        link = field("link")
        if not link.startswith("http"):
            continue
        body = plain(field(CONTENT_NS)) or plain(field("description"))
        items.append({"id": field("guid") or link, "title": plain(field("title"))[:300],
                      "link": link, "body": body})
    return items


def article_text(page: str) -> str:
    """The paragraphs of an article page (no site-specific markup knowledge)."""
    paras = [plain(p) for p in P_RX.findall(DROP_RX.sub(" ", page))]
    return "\n".join(p for p in paras if len(p) >= 30)


def names_an_event(text: str) -> bool:
    return bool(EVENT_RX.search(text))


def announces(text: str) -> bool:
    """An event word and a pointer to the future, both required."""
    return bool(EVENT_RX.search(text) and FUTURE_RX.search(text))


def write_submission(data_dir: str, market: str, slug: str, name: str, item: dict,
                     text: str) -> str:
    """Same record inbox/server.py writes for an app or bridge submission."""
    now = datetime.now(timezone.utc)
    sid = now.strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(4)
    sdir = os.path.join(data_dir, market, sid)
    os.makedirs(sdir, exist_ok=True)
    record = {
        "id": sid, "market": market, "kind": "text", "device": f"news:{slug}"[:64],
        "received_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "text": f"{item['title']}\n\n{text}"[:MAX_TEXT], "url": item["link"][:500],
        "source_hint": f"News: {name}"[:120], "app_version": "news-bridge/1",
    }
    with open(os.path.join(sdir, "submission.json"), "w", encoding="utf-8") as fh:
        json.dump(record, fh, ensure_ascii=False, indent=1)
    return sid


def read_source(src: dict, market: str, data_dir: str, seen: list[str], dry_run: bool,
                fetch=_http, permitted=allowed, pause: float = GAP) -> tuple[int, list[str]]:
    """File this feed's new announcements. Returns (filed, updated seen ids)."""
    feed = str(src.get("feed") or "")
    name = str(src.get("name") or urlsplit(feed).netloc)
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "news"
    if not permitted(feed):
        print(f"{name}: robots.txt does not allow the feed - skipped", file=sys.stderr)
        return 0, seen
    items = parse_feed(fetch(feed, MAX_FEED_BYTES))
    known = set(seen)
    filed = fetched = 0
    for item in items:
        if item["id"] in known:
            continue
        known.add(item["id"])
        seen.append(item["id"])
        text = item["body"]
        if not names_an_event(f"{item['title']} {text}"):
            continue
        if len(text) < SHORT_BODY and fetched < MAX_FETCHES and permitted(item["link"]):
            fetched += 1
            time.sleep(pause)
            try:
                text = article_text(fetch(item["link"], MAX_PAGE_BYTES)) or text
            except Exception as exc:  # noqa: BLE001 - the summary is still usable
                print(f"{name}: {item['link']}: {type(exc).__name__}: {exc}", file=sys.stderr)
        if not announces(f"{item['title']} {text}"):
            continue
        if filed >= MAX_PER_FEED:
            print(f"{name}: run limit of {MAX_PER_FEED} reached - '{item['title'][:60]}' not filed")
            continue
        filed += 1
        if dry_run:
            print(f"[dry-run] {market} <- {name}: {item['title'][:90]} ({len(text)} chars)")
        else:
            sid = write_submission(data_dir, market, slug, name, item, text)
            print(f"{market} <- {name}: {item['title'][:90]} -> {sid}")
    return filed, seen[-KEEP_IDS:]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default=os.environ.get("INBOX_DATA_DIR", os.path.join(HERE, "data")))
    ap.add_argument("--sources", default=SOURCES)
    ap.add_argument("--market", default="")
    ap.add_argument("--dry-run", action="store_true", help="print what would be filed; keep no state")
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        with open(args.sources, encoding="utf-8") as fh:
            sources = {k: v for k, v in json.load(fh).items() if not k.startswith("_")}
    except (OSError, ValueError) as exc:
        print(f"news sources unreadable: {exc}", file=sys.stderr)
        return 2
    state_path = os.path.join(args.data, ".news.state.json")
    try:
        with open(state_path, encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        state = {}
    total = 0
    for market, feeds in sorted(sources.items()):
        if args.market and market != args.market:
            continue
        for src in feeds or []:
            feed = str(src.get("feed") or "")
            try:
                n, seen = read_source(src, market, args.data, list(state.get(feed) or []),
                                      args.dry_run)
                total += n
                if not args.dry_run:
                    state[feed] = seen
            except Exception as exc:  # noqa: BLE001 - one feed never stops the rest
                print(f"{src.get('name') or feed}: {type(exc).__name__}: {exc}", file=sys.stderr)
            time.sleep(GAP)
    if not args.dry_run:
        os.makedirs(args.data, exist_ok=True)
        with open(state_path, "w", encoding="utf-8") as fh:
            json.dump(state, fh)
    print(f"news: {total} article(s) filed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
