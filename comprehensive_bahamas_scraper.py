#!/usr/bin/env python3
"""
===============================================================================
 comprehensive_bahamas_scraper.py
 New Providence / Nassau, Bahamas — 2026 Events Aggregation Pipeline
===============================================================================

 Purpose
 -------
 Extract -> Clean -> Deduplicate -> Export 2026 event data for an Android
 events application covering New Providence, The Bahamas.

 Sources implemented (each fully isolated — one failing source never kills
 the run):

   1. Ticket Flare      https://ticket-flare.com/events
                        Custom PHP ticketing platform. Server-rendered card
                        listing + per-event detail pages (JSON-LD when present).
   2. ETickets Live     https://eticketslive.com/event_loc/bahamas/
                        WordPress events/tickets plugin. Server-rendered,
                        /page/N/ pagination, card text carries date/time/price.
   3. BahaEvents        https://bahaevents.com
                        JavaScript SPA — direct HTML is an empty shell.
                        Strategy: probe common JSON/XHR endpoints + sitemap
                        harvesting; optional Playwright rendering (--js).
   4. Bid Bahamas       https://bid-bahamas.com/events
                        Marketplace platform, events vertical. Same layered
                        strategy as BahaEvents (endpoint probe -> sitemap ->
                        optional Playwright).
   5. Eventbrite        https://www.eventbrite.com/d/bahamas/events/
                        Parses the embedded  window.__SERVER_DATA__  JSON blob
                        (the same payload their internal search XHR returns),
                        with JSON-LD and HTML-card fallbacks. Optional official
                        API via env var EVENTBRITE_API_TOKEN.
   6. AllEvents.in      https://allevents.in/nassau  (bonus source)
                        Aggregator with rich JSON-LD ItemList markup.
   7. BahamasLocal      https://www.bahamaslocal.com  (bonus source)
                        Long-standing Bahamian directory with an events section.

 Architecture
 ------------
   RequestEngine          rotating user-agents, retry/backoff, polite jittered
                          delays per domain, 429 Retry-After handling
   BaseScraper            error-isolated scrape() contract + run-status record
   Parsing helpers        JSON-LD extraction, fuzzy date/time/price regexes,
                          sitemap harvesting, recursive JSON event mining
   TransformEngine        canonical pandas DataFrame:
                          [Event Name, Date, Time, Venue/Location,
                           Ticket Price (USD), Category, Source URL, Description]
   Deduplicator           date-blocked fuzzy title matching (difflib, with
                          rapidfuzz auto-upgrade if installed); cross-listed
                          events melt into one master record, richest fields win
   Exporter               Excel workbook (Events / Needs Review / By Source /
                          Run Summary sheets) + CSV backup

 JavaScript-heavy pages — fallback notes
 ---------------------------------------
 BahaEvents and Bid Bahamas ship almost no server-side HTML. This script
 first probes their likely JSON endpoints and sitemaps (cheap, ban-safe).
 If those yield nothing and you pass --js, it will render the pages with
 Playwright (headless Chromium) and re-parse the hydrated DOM:

     pip install playwright
     playwright install chromium
     python comprehensive_bahamas_scraper.py --js

 Install
 -------
     pip install requests beautifulsoup4 lxml pandas python-dateutil openpyxl

 Optional extras:
     pip install rapidfuzz            # faster/better dedup similarity
     pip install playwright && playwright install chromium   # --js fallback

 Run
 ---
     python comprehensive_bahamas_scraper.py
     python comprehensive_bahamas_scraper.py --sources eventbrite,eticketslive
     python comprehensive_bahamas_scraper.py --year 2026 --max-pages 10 --verbose

 Output: New_Providence_Events_2026.xlsx (+ .csv backup) in this directory.
===============================================================================
"""

from __future__ import annotations

import argparse
import hashlib
import html as htmllib
import json
import logging
import os
import random
import re
import string
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from functools import lru_cache
from typing import Callable, Iterable, Optional
from urllib.parse import urljoin, urlparse

import pandas as pd
import requests
from bs4 import BeautifulSoup
from dateutil import parser as dateparser
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

import confidence as CONF

# --- optional accelerators (never required) ---------------------------------
try:
    from rapidfuzz import fuzz as _rapidfuzz  # type: ignore

    HAVE_RAPIDFUZZ = True
except ImportError:
    HAVE_RAPIDFUZZ = False

try:
    import playwright.sync_api  # type: ignore  # noqa: F401

    HAVE_PLAYWRIGHT = True
except ImportError:
    HAVE_PLAYWRIGHT = False

log = logging.getLogger("bahamas_scraper")

# =============================================================================
# CONFIGURATION
# =============================================================================

HORIZON_DAYS = 730           # rolling window: today -> +2 years
OUTPUT_BASENAME = "New_Providence_Events"


# =============================================================================
# MARKETS (docs/GLOBAL_DESIGN.md §4) — one pipeline run = one market
# =============================================================================

@dataclass
class Market:
    """A city/island cluster with its own sources, timezone and feed."""
    id: str                       # "bs-nassau", "us-miami"
    name: str
    country: str                  # ISO 3166-1 alpha-2
    tz: str                       # IANA zone
    lat: float
    lng: float
    radius_km: int = 50
    currency: str = "USD"
    island_filter: bool = False   # Bahamas-only New Providence verdicting
    date_order: str = ""          # "dmy" | "mdy"; "" = by country
    min_events: int = 0           # dead-man floor for this market
    sources: dict = field(default_factory=dict)   # {source_key: params}

    @property
    def dayfirst(self) -> bool:
        if self.date_order in ("dmy", "mdy"):
            return self.date_order == "dmy"
        return self.country.upper() not in MONTH_FIRST_COUNTRIES

    @property
    def feed_dir(self) -> str:
        return os.path.join("feeds", self.id)


DEFAULT_MARKET = Market(
    id="bs-nassau", name="Nassau, New Providence", country="BS",
    tz="America/Nassau", lat=25.06, lng=-77.345, radius_km=40, currency="BSD",
    island_filter=True, min_events=15,
    sources={k: {} for k in ("ticket-flare", "eticketslive", "bahaevents",
                             "bid-bahamas", "eventbrite", "allevents.in",
                             "bahamaslocal", "bandsintown", "songkick",
                             "reggaeville", "manual")},
)

MARKETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "markets")


def load_market(market_id: str) -> Market:
    path = os.path.join(MARKETS_DIR, f"{market_id}.json")
    with open(path, encoding="utf-8") as fh:
        d = json.load(fh)
    return Market(
        id=d["id"], name=d["name"], country=d["country"].upper(), tz=d["tz"],
        lat=float(d["lat"]), lng=float(d["lng"]),
        radius_km=int(d.get("radius_km", 50)), currency=d.get("currency", "USD"),
        island_filter=bool(d.get("island_filter", False)),
        date_order=str(d.get("date_order") or "").lower(),
        min_events=int(d.get("min_events", 0)),
        sources=dict(d.get("sources") or {}),
    )


def list_markets() -> list[str]:
    """Market ids = markets/<id>.json files that carry an "id" (regions.json
    and any other lookup table in the folder are not markets)."""
    if not os.path.isdir(MARKETS_DIR):
        return []
    ids = []
    for f in sorted(os.listdir(MARKETS_DIR)):
        if not f.endswith(".json") or f == "regions.json":
            continue
        try:
            with open(os.path.join(MARKETS_DIR, f), encoding="utf-8") as fh:
                if "id" in json.load(fh):
                    ids.append(f[:-5])
        except (OSError, ValueError):
            continue
    return ids

# Keywords that positively identify New Providence
NEW_PROVIDENCE_KEYWORDS = [
    "nassau", "new providence", "paradise island", "cable beach", "baha mar",
    "atlantis", "arawak cay", "fish fry", "downtown nassau", "west bay",
    "east bay", "carmichael", "clifton", "goombay park", "junkanoo beach",
    "montagu", "fort charlotte", "national stadium", "queen elizabeth sports",
    "british colonial", "margaritaville", "bahamar", "sandyport", "love beach",
    "saunders beach", "compass point", "old fort bay", "lyford cay",
]

# Keywords that clearly place an event on ANOTHER island (exclusion signal)
OTHER_ISLAND_KEYWORDS = [
    "freeport", "grand bahama", "exuma", "eleuthera", "abaco", "bimini",
    "andros", "cat island", "long island", "harbour island", "spanish wells",
    "san salvador", "inagua", "ragged island", "acklins", "crooked island",
    "mayaguana", "berry islands", "marsh harbour", "george town", "rock sound",
    "governor's harbour", "port lucaya",
]

# Category inference: first matching keyword group wins (order matters).
# Plain entries match as substrings; "re:" entries are regexes — use those for
# short words ("fair") that would otherwise fire inside longer ones ("affair").
CATEGORY_RULES: list[tuple[str, list[str]]] = [
    ("Culture / Heritage",   ["junkanoo", "heritage", "cultural", "independence",
                              "emancipation", "goombay", "rake and scrape",
                              "rake n scrape", "rake 'n' scrape", "majority rule"]),
    ("Regatta / Maritime",   ["regatta", "sailing", "boat ride", "boat cruise",
                              "yacht", "catamaran", "sloop"]),
    ("Farmers / Craft Market", ["farmers market", "farmer's market", "farmers' market",
                              "market day", "craft market", "flea market",
                              "vendor market", "vendors market", "pop-up market",
                              "popup market", "artisan market", "green market",
                              "fresh market", "island market", "makers market"]),
    ("Conference / Expo",    ["conference", "summit", "convention", "trade show",
                              "tradeshow", "symposium", "congress", "job fair",
                              "career fair", "recruitment fair", "college fair",
                              r"re:\bexpo(?:sition)?s?\b"]),
    ("Fair / Popup",         ["funfair", "fun fair", "bazaar", "open house",
                              "pop-up", "popup", "pop up", "sip and shop",
                              "sip & shop", "vendor showcase", "shopping village",
                              r"re:\bfairs?\b"]),
    ("Festival",             ["festival", "fest", "carnival", "fete", "j'ouvert",
                              "jouvert", "crop over", "soca"]),
    ("Concert / Live Music", ["concert", "live music", "album", "in concert",
                              "performing live", "band", "orchestra", "gospel",
                              "jazz", "reggae", "artist", r"re:\btours?\b"]),
    ("Club Promotion",       ["ladies night", "ladies' night", "guest dj",
                              "bottle service", "happy hour", "drink special",
                              "drinks special", "club night", "vip section",
                              "free entry before", "2 for 1", "all inclusive drinks",
                              "open bar"]),
    ("Nightlife / Party",    ["party", "nightlife", "night club", "nightclub",
                              "all white", "day party", "brunch party", "vibes",
                              "link up", "lituation", "after dark", "glow",
                              "rooftop", "dj "]),
    ("Beach Party",          ["beach party", "beach bash", "beach jam",
                              "pool party", "wet fete"]),
    ("Comedy",               ["comedy", "comedian", "stand-up", "stand up"]),
    ("Pageant",              ["pageant", "miss ", "queen show", "crowning"]),
    ("Food & Drink",         ["food", "wine", "beer", "brunch", "tasting",
                              "culinary", "cook", "chef", "seafood", "rum"]),
    ("Sports & Fitness",     ["marathon", "5k", "10k", "run", "race", "fitness",
                              "yoga", "basketball", "softball", "soccer",
                              "football", "boxing", "golf", "tennis", "swim",
                              "tournament", "fishing", "wahoo", "billfish",
                              "marlin", "bonefish", "shootout"]),
    ("Arts & Theatre",       ["theatre", "theater", "art ", "exhibit", "gallery",
                              "play", "musical", "dance", "ballet", "poetry",
                              "spoken word"]),
    ("Business / Networking", ["networking", "seminar", "workshop", "awards",
                               "mixer", "masterclass", "master class"]),
    ("Faith & Community",    ["church", "worship", "prayer", "revival",
                              "community", "charity", "fundraiser", "gala"]),
]

DEFAULT_CATEGORY = "General"

USER_AGENTS = [
    # A modest, realistic desktop/mobile UA pool — rotated per request.
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36 Edg/125.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:127.0) Gecko/20100101 "
    "Firefox/127.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
]

MONTHS_RX = (
    "January|February|March|April|May|June|July|August|September|October|"
    "November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec"
)

# "Fri January 15, 2027", "January 15th 2026", "15 January 2026", "Jan. 5, 2026"
DATE_RX = re.compile(
    rf"(?:(?:Mon|Tues?|Wed(?:nes)?|Thur?s?|Fri|Sat(?:ur)?|Sun)\.?(?:day)?,?\s+)?"
    rf"(?:(?P<month1>{MONTHS_RX})\.?\s+(?P<day1>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<year1>20\d{{2}})"
    rf"|(?P<day2>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<month2>{MONTHS_RX})\.?,?\s+(?P<year2>20\d{{2}}))",
    re.IGNORECASE,
)
TIME_RX = re.compile(r"\b(\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?))\b", re.IGNORECASE)
PRICE_RX = re.compile(r"(?:USD?\s*)?\$\s*(\d{1,4}(?:,\d{3})*(?:\.\d{2})?)")
FREE_RX = re.compile(r"\b(free(?:\s+(?:entry|admission|event))?|no\s+cover)\b", re.IGNORECASE)

# Aggregators geo-tag online events to Nassau; these are noise for a
# location-based app and get parked in Needs Review instead of the master.
ONLINE_EVENT_RX = re.compile(
    r"\b(webinar|online|virtual|zoom|livestream|live\s*stream|remote\s+session)\b",
    re.IGNORECASE)

TITLE_NOISE_WORDS = {
    "the", "a", "an", "at", "in", "of", "and", "&", "with", "presents",
    "present", "tickets", "ticket", "event", "official", "live", "edition",
    "annual", "1st", "2nd", "3rd", "4th", "5th", "6th", "7th", "8th", "9th",
    "10th", "nassau", "bahamas", "2026",
}

SIMILARITY_THRESHOLD = 0.83  # fuzzy title match cutoff within a date block


# =============================================================================
# DATA MODEL
# =============================================================================

@dataclass
class Event:
    """One raw event record as captured from a single source."""

    name: str = ""
    date: str = ""            # ISO yyyy-mm-dd once parsed; "" if unknown
    time: str = ""            # e.g. "8:00 PM" or "8:00 PM - 11:45 PM"
    venue: str = ""
    price: str = ""           # "$50.00", "$20.00 - $34.99", "Free", ""
    category: str = ""
    source_url: str = ""
    description: str = ""
    source_name: str = ""
    raw_date: str = ""        # original date text, kept for auditability
    lat: Optional[float] = None   # venue coordinates when the source has them
    lng: Optional[float] = None
    country_text: str = ""    # country name or ISO code the source stated (G5: market gate)
    organiser: str = ""       # who is putting the event on, when the source says (confidence.py)
    end_date: str = ""        # ISO last day of a multi-day run; "" = one-day event (run_end)

    def completeness(self) -> int:
        return sum(
            1
            for v in (self.name, self.date, self.time, self.venue,
                      self.price, self.category, self.source_url, self.description)
            if v
        )

    def is_plausible(self) -> bool:
        return bool(self.name and len(self.name.strip()) >= 3 and self.source_url)


@dataclass
class SourceStatus:
    name: str
    ok: bool = False
    events_found: int = 0
    pages_fetched: int = 0
    note: str = ""


# =============================================================================
# REQUEST ENGINEERING
# =============================================================================

class _CappedRetry(Retry):
    """Honour Retry-After, but never sleep longer than MAX_RETRY_AFTER: a
    WordPress site in maintenance (503, Retry-After: 600) or a 429 asking for
    an hour would otherwise stall the whole run on one URL."""
    MAX_RETRY_AFTER = 30.0

    def get_retry_after(self, response):
        after = super().get_retry_after(response)
        return None if after is None else min(after, self.MAX_RETRY_AFTER)


class RequestEngine:
    """
    Polite, ban-resistant HTTP layer.

    - Rotating User-Agent per request (realistic desktop pool)
    - urllib3 Retry with exponential backoff on 429/5xx
    - Per-domain jittered delay so no host is hammered
    - Honors Retry-After on 429s
    """

    def __init__(self, base_delay: float = 2.0, timeout: int = 25):
        self.base_delay = base_delay
        self.timeout = timeout
        self._last_hit: dict[str, float] = {}

        self.session = requests.Session()
        retry = _CappedRetry(
            total=3,
            connect=3,
            read=2,
            backoff_factor=1.5,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=("GET", "HEAD"),
            respect_retry_after_header=True,
        )
        adapter = HTTPAdapter(max_retries=retry, pool_connections=10, pool_maxsize=10)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

    def _headers(self, referer: Optional[str] = None) -> dict:
        headers = {
            "User-Agent": random.choice(USER_AGENTS),
            "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
                       "image/avif,image/webp,*/*;q=0.8"),
            "Accept-Language": "en-US,en;q=0.9",
            # NOTE: never hard-code Accept-Encoding here. urllib3 advertises
            # exactly the codecs it can decode (br/zstd only when installed);
            # forcing "br" without a brotli decoder yields undecodable bytes.
            "Connection": "keep-alive",
            "Upgrade-Insecure-Requests": "1",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Cache-Control": "max-age=0",
        }
        if referer:
            headers["Referer"] = referer
            headers["Sec-Fetch-Site"] = "same-origin"
        return headers

    def _throttle(self, url: str) -> None:
        domain = urlparse(url).netloc
        elapsed = time.time() - self._last_hit.get(domain, 0.0)
        wait = self.base_delay + random.uniform(0.3, 1.4) - elapsed
        if wait > 0:
            time.sleep(wait)
        self._last_hit[domain] = time.time()

    def get(self, url: str, referer: Optional[str] = None,
            as_json: bool = False, quiet: bool = False,
            params: Optional[dict] = None):
        """GET a URL. Returns Response (or parsed JSON if as_json) or None."""
        self._throttle(url)
        try:
            resp = self.session.get(url, headers=self._headers(referer),
                                    params=params,
                                    timeout=self.timeout, allow_redirects=True)
            if resp.status_code == 404:
                if not quiet:
                    log.debug("404: %s", url)
                return None
            resp.raise_for_status()
            if as_json:
                ctype = resp.headers.get("Content-Type", "")
                if "json" not in ctype and not resp.text.lstrip().startswith(("{", "[")):
                    return None
                return resp.json()
            return resp
        except requests.RequestException as exc:
            if not quiet:
                log.warning("Request failed [%s]: %s", url, exc)
            return None
        except ValueError:
            return None

    def soup(self, url: str, referer: Optional[str] = None) -> Optional[BeautifulSoup]:
        resp = self.get(url, referer=referer)
        if resp is None:
            return None
        return make_soup(resp.text)


def make_soup(html: str) -> BeautifulSoup:
    # lxml silently truncates some malformed real-world markup (observed on
    # eticketslive.com, where it drops the entire event grid but keeps the
    # nav). Parse with both parsers and keep whichever tree recovered more
    # anchors — network latency dwarfs the double-parse cost at this scale.
    soup = BeautifulSoup(html, "html.parser")
    try:
        alt = BeautifulSoup(html, "lxml")
        if len(alt.find_all("a")) > len(soup.find_all("a")):
            return alt
    except Exception:
        pass
    return soup


# =============================================================================
# PARSING HELPERS
# =============================================================================

def clean_text(value) -> str:
    if not value:
        return ""
    # Embedded-JSON fields are not always plain strings: Eventbrite ships
    # {'text': ...} rich-text wrappers, JSON-LD allows single-element lists.
    if isinstance(value, list):
        value = value[0] if value else ""
    if isinstance(value, dict):
        value = value.get("text") or value.get("name") or value.get("@value") or ""
    return re.sub(r"\s+", " ", htmllib.unescape(str(value))).strip()


def strip_html(value: Optional[str]) -> str:
    """Drop markup + entities from rich-text fields (event descriptions
    scraped from embedded JSON frequently arrive as raw HTML)."""
    if not value:
        return ""
    text = htmllib.unescape(str(value))
    text = re.sub(r"<br\s*/?>|</p>|</div>|</li>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\s*\n\s*", "\n", text).strip()


# Countries whose sites write numeric dates month first; everywhere else is
# day first. A market file can override with "date_order": "dmy" | "mdy".
MONTH_FIRST_COUNTRIES = {"US", "BS", "PR", "VI", "GU", "AS", "MP", "UM",
                         "FM", "MH", "PW", "PH"}

# Set per run from the market (run_pipeline, discovery); False = month first,
# the launch market's convention.
DATE_DAYFIRST = False


def parse_date_iso(text: str) -> tuple[str, str]:
    """Extract the FIRST date in free text. Returns (iso_date, raw_match)."""
    if not text:
        return "", ""
    text = english_dates(text)
    m = DATE_RX.search(text)
    if m:
        raw = m.group(0)
        try:
            dt = dateparser.parse(raw, fuzzy=True)
            if dt:
                return dt.strftime("%Y-%m-%d"), raw
        except (ValueError, OverflowError):
            pass
    # Numeric fallbacks: 2026-07-04, 2026-08-15T12:00:00, and N/N/YYYY in the
    # current market's order (DATE_DAYFIRST: 05/12/2026 is 5 December in
    # Kingston or London, 12 May in Miami or Nassau).
    # NOTE: no trailing \b — ISO datetimes continue with 'T', a word char.
    m2 = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})", text)
    if m2:
        try:
            dt = datetime(int(m2.group(1)), int(m2.group(2)), int(m2.group(3)))
            return dt.strftime("%Y-%m-%d"), m2.group(0)
        except ValueError:
            pass
    # 07.12.2026: dotted numeric dates are day first wherever they are used.
    m4 = re.search(r"\b(\d{1,2})\.(\d{1,2})\.(20\d{2})\b", text)
    if m4:
        try:
            dt = datetime(int(m4.group(3)), int(m4.group(2)), int(m4.group(1)))
            return dt.strftime("%Y-%m-%d"), m4.group(0)
        except ValueError:
            pass
    m3 = re.search(r"\b(\d{1,2})/(\d{1,2})/(20\d{2})\b", text)
    if m3:
        a, b = int(m3.group(1)), int(m3.group(2))
        # A part above 12 settles the order; otherwise the market's convention.
        dayfirst = a > 12 or (b <= 12 and DATE_DAYFIRST)
        day, month = (a, b) if dayfirst else (b, a)
        try:
            dt = datetime(int(m3.group(3)), month, day)
            return dt.strftime("%Y-%m-%d"), m3.group(0)
        except ValueError:
            pass
    return "", ""


def parse_time(text: str) -> str:
    """Extract start (and optionally end) time from free text."""
    if not text:
        return ""
    matches = TIME_RX.findall(text)
    matches = [clean_text(m).upper().replace(".", "") for m in matches]
    if not matches:
        return ""
    if len(matches) >= 2:
        return f"{matches[0]} - {matches[1]}"
    return matches[0]


def parse_price(text: str) -> str:
    """Extract a price or price range in USD from free text."""
    if not text:
        return ""
    amounts = PRICE_RX.findall(text)
    values: list[float] = []
    for a in amounts:
        try:
            values.append(float(a.replace(",", "")))
        except ValueError:
            continue
    if values:
        lo, hi = min(values), max(values)
        if lo == hi:
            return f"${lo:,.2f}"
        return f"${lo:,.2f} - ${hi:,.2f}"
    if FREE_RX.search(text):
        return "Free"
    return ""


@lru_cache(maxsize=None)
def _category_matcher(kw: str):
    if kw.startswith("re:"):
        return re.compile(kw[3:], re.IGNORECASE).search
    return lambda blob, _kw=kw: _kw in blob


def infer_category(*texts: str) -> str:
    """Earlier texts are more authoritative: callers pass the event NAME first,
    so 'X Festival' stays a festival even when its description name-drops an
    expo, and descriptions/tags only decide when the name says nothing."""
    for text in texts:
        if not text:
            continue
        blob = str(text).lower()
        for category, keywords in CATEGORY_RULES:
            if any(_category_matcher(kw)(blob) for kw in keywords):
                return category
    return DEFAULT_CATEGORY


def location_verdict(*texts: str) -> str:
    """'np' = New Providence, 'other' = another island, 'unknown' otherwise."""
    blob = " ".join(t.lower() for t in texts if t)
    venue = (texts[0] or "").lower() if texts else ""
    # The venue field is the strongest signal: "Smith's Point Fish Fry, Freeport"
    # must not become New Providence because "fish fry" is an NP keyword.
    if venue and any(kw in venue for kw in OTHER_ISLAND_KEYWORDS)             and not any(kw in venue for kw in NEW_PROVIDENCE_KEYWORDS):
        return "other"
    if any(kw in blob for kw in NEW_PROVIDENCE_KEYWORDS):
        return "np"
    if any(kw in blob for kw in OTHER_ISLAND_KEYWORDS):
        return "other"
    return "unknown"


# ---- JSON-LD ----------------------------------------------------------------

def extract_json_ld_events(soup: BeautifulSoup) -> list[dict]:
    """Pull every schema.org Event object out of ld+json blocks (handles
    @graph wrappers, ItemLists, and top-level arrays)."""
    found: list[dict] = []

    def walk(node) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            node_type = node.get("@type", "")
            types = node_type if isinstance(node_type, list) else [node_type]
            if any(isinstance(t, str) and t.endswith("Event") for t in types):
                found.append(node)
            for key in ("@graph", "itemListElement", "item", "subEvent", "events"):
                if key in node:
                    walk(node[key])

    for script in soup.find_all("script", type=re.compile(r"application/ld\+json", re.I)):
        raw = script.string or script.get_text() or ""
        raw = raw.strip()
        if not raw:
            continue
        try:
            walk(json.loads(raw))
        except json.JSONDecodeError:
            # Some sites emit multiple concatenated JSON objects or trailing
            # commas; try a lenient line-by-line rescue.
            try:
                walk(json.loads(re.sub(r",\s*([}\]])", r"\1", raw)))
            except json.JSONDecodeError:
                continue
    return found


_ZONED_ISO_RX = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s*(?:Z|[+-]\d{2}:?\d{2})$", re.I)


def zoned_start_local(value) -> tuple[str, str] | None:
    """(date, time label) in the market's wall clock for an ISO timestamp that
    carries a zone ("2026-12-07T01:00:00Z" is 6 December, 8:00 PM in Nassau).
    None when the value has no zone (already local) or does not parse, so the
    caller keeps its own reading. Midnight UTC exactly is how many sites write
    a bare date: kept as that date, with no time."""
    s = str(value or "").strip()
    if not _ZONED_ISO_RX.match(s):
        return None
    try:
        dt = dateparser.isoparse(s)
    except (ValueError, OverflowError):
        return None
    if dt.tzinfo is None:
        return None
    if dt.utcoffset() == timedelta(0) and (dt.hour, dt.minute, dt.second) == (0, 0, 0):
        return dt.strftime("%Y-%m-%d"), ""
    local = _to_local(dt, FEED_TZ)
    label = local.strftime("%I:%M %p").lstrip("0") if (local.hour or local.minute) else ""
    return local.strftime("%Y-%m-%d"), label


def local_wall(dt: Optional[datetime]) -> Optional[datetime]:
    """A parsed timestamp as naive market wall-clock time (aware -> FEED_TZ).
    Midnight UTC exactly stays as is: it is how many sites write a bare date."""
    if dt is not None and dt.tzinfo is not None:
        if dt.utcoffset() == timedelta(0) and (dt.hour, dt.minute, dt.second) == (0, 0, 0):
            return dt.replace(tzinfo=None)
        return _to_local(dt, FEED_TZ).replace(tzinfo=None)
    return dt


def event_from_json_ld(node: dict, source_name: str, fallback_url: str) -> Event:
    ev = Event(source_name=source_name)
    ev.name = clean_text(node.get("name"))
    start = node.get("startDate") or node.get("startTime") or ""
    zoned = zoned_start_local(start)
    if zoned:
        ev.date, ev.time = zoned
        ev.raw_date = str(start)
    elif start:
        ev.date, ev.raw_date = parse_date_iso(str(start))
        try:
            dt = dateparser.parse(str(start))
            if dt and (dt.hour or dt.minute):
                ev.time = dt.strftime("%I:%M %p").lstrip("0")
        except (ValueError, OverflowError):
            pass

    loc = node.get("location")
    if isinstance(loc, list) and loc:
        loc = loc[0]
    if isinstance(loc, dict):
        parts = [clean_text(loc.get("name"))]
        addr = loc.get("address")
        if isinstance(addr, dict):
            parts.append(clean_text(addr.get("streetAddress")))
            parts.append(clean_text(addr.get("addressLocality")))
            # "Hamilton" is Bermuda or Ontario: the country field decides.
            ev.country_text = clean_text(addr.get("addressCountry"))
        elif isinstance(addr, str):
            parts.append(clean_text(addr))
        ev.venue = ", ".join(p for p in parts if p)
    elif isinstance(loc, str):
        ev.venue = clean_text(loc)

    offers = node.get("offers")
    if isinstance(offers, dict):
        offers = [offers]
    if isinstance(offers, list):
        prices = []
        for off in offers:
            if isinstance(off, dict):
                p = off.get("price") or off.get("lowPrice") or off.get("highPrice")
                if p not in (None, ""):
                    prices.append(str(p))
        if prices:
            ev.price = parse_price(" ".join(f"${p}" for p in prices)) or ""

    ev.source_url = clean_text(node.get("url")) or fallback_url
    ev.description = clean_text(node.get("description"))[:600]
    ev.category = infer_category(ev.name, ev.description, str(node.get("@type", "")))
    ev.organiser = organiser_name(node.get("organizer"))
    end = node.get("endDate") or ""
    if end and ev.date:
        zoned_end = zoned_start_local(end)        # market-local (date, "3:00 AM")
        if zoned_end:
            end_iso, end_hour = zoned_end[0], _hour_of(zoned_end[1])
        else:
            end_iso, end_hour = parse_date_iso(str(end))[0], _hour_of(end)
        ev.end_date = run_end(ev.date, end_iso, end_hour)
    return ev


def organiser_name(value) -> str:
    """Organiser from a schema.org `organizer` / Eventbrite `primary_organizer`
    value: a string, a {"name": ...} object, or a list of either."""
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, dict):
        value = value.get("name")
    return clean_text(value)[:120] if isinstance(value, str) else ""


# ---- Multi-day runs ----------------------------------------------------------
MAX_RUN_DAYS = 120   # anything longer is a standing attraction, not a run


def _hour_of(value) -> Optional[int]:
    """Hour of a date-time string, or None when it carries no time."""
    text = str(value or "")
    if ":" not in text:
        return None
    try:
        return dateparser.parse(text).hour
    except (ValueError, OverflowError, AttributeError):
        return None


def run_end(start_iso: str, end_iso: str, end_hour: Optional[int] = None) -> str:
    """Last day of a multi-day run ("" for a one-day event). A party that ends
    after midnight is still one night, so an end on the next calendar day
    before 08:00 does not count; runs over MAX_RUN_DAYS are ignored."""
    try:
        start = datetime.strptime(str(start_iso)[:10], "%Y-%m-%d")
        end = datetime.strptime(str(end_iso)[:10], "%Y-%m-%d")
    except ValueError:
        return ""
    days = (end - start).days
    if days <= 0 or days > MAX_RUN_DAYS:
        return ""
    if days == 1 and end_hour is not None and end_hour < 8:
        return ""
    return end.strftime("%Y-%m-%d")


# ---- Sitemap harvesting -----------------------------------------------------

def harvest_sitemap_urls(engine: RequestEngine, base_url: str,
                         keyword: str = "event", limit: int = 150) -> list[str]:
    """Fetch /sitemap.xml (and one level of sitemap indexes); return URLs
    whose path contains `keyword`."""
    candidates = ["/sitemap.xml", "/sitemap_index.xml", "/wp-sitemap.xml",
                  "/sitemap-index.xml"]
    urls: list[str] = []
    for path in candidates:
        resp = engine.get(urljoin(base_url, path), quiet=True)
        if resp is None or "<" not in resp.text[:200]:
            continue
        soup = BeautifulSoup(resp.text, "xml")
        locs = [clean_text(loc.get_text()) for loc in soup.find_all("loc")]
        # One level of recursion into child sitemaps
        child_maps = [u for u in locs if u.endswith(".xml")][:8]
        page_urls = [u for u in locs if not u.endswith(".xml")]
        for child in child_maps:
            child_resp = engine.get(child, quiet=True)
            if child_resp is not None:
                child_soup = BeautifulSoup(child_resp.text, "xml")
                page_urls.extend(clean_text(l.get_text())
                                 for l in child_soup.find_all("loc"))
        urls = [u for u in page_urls if keyword in urlparse(u).path.lower()]
        if urls:
            break
    return urls[:limit]


# ---- Recursive JSON event mining (for XHR/API payloads) ---------------------

def mine_event_dicts(obj, depth: int = 0) -> list[dict]:
    """Recursively find dicts that look like event records inside an arbitrary
    JSON payload (used on __SERVER_DATA__ blobs and probed API responses)."""
    results: list[dict] = []
    if depth > 8:
        return results
    if isinstance(obj, dict):
        keys = set(obj.keys())
        if ("name" in keys or "title" in keys or "event_name" in keys) and (
            keys & {"start_date", "startDate", "start_time", "startTime",
                    "date", "start", "event_date", "when"}
        ):
            results.append(obj)
        for v in obj.values():
            results.extend(mine_event_dicts(v, depth + 1))
    elif isinstance(obj, list):
        for item in obj:
            results.extend(mine_event_dicts(item, depth + 1))
    return results


def _fmt_24h(value) -> str:
    """'18:00:00' / '18:00' -> '6:00 PM'; returns '' if not a bare 24h time."""
    m = re.match(r"^(\d{1,2}):(\d{2})(?::\d{2})?$", str(value or "").strip())
    if not m:
        return ""
    hour, minute = int(m.group(1)), int(m.group(2))
    if hour > 23 or minute > 59:
        return ""
    return datetime(2000, 1, 1, hour, minute).strftime("%I:%M %p").lstrip("0")


def event_from_mined_dict(d: dict, source_name: str, base_url: str) -> Event:
    ev = Event(source_name=source_name)
    ev.name = clean_text(d.get("name") or d.get("title") or d.get("event_name"))
    raw_start = (d.get("start_date") or d.get("startDate") or d.get("date")
                 or d.get("event_date") or d.get("start") or d.get("when") or "")
    if isinstance(raw_start, dict):
        raw_start = raw_start.get("date") or raw_start.get("utc") or ""
    zoned = zoned_start_local(raw_start)
    if zoned:
        ev.date, ev.raw_date = zoned[0], str(raw_start)
    else:
        ev.date, ev.raw_date = parse_date_iso(str(raw_start))
    raw_time = str(d.get("start_time") or d.get("startTime") or "")
    if zoned and not raw_time:
        ev.time = zoned[1]
    else:
        raw_time = raw_time or str(raw_start)
        ev.time = parse_time(raw_time) or _fmt_24h(d.get("start_time"))
    if ev.time and _fmt_24h(d.get("end_time")):
        ev.time = f"{ev.time} - {_fmt_24h(d.get('end_time'))}"
    if not ev.time:
        try:
            dt = dateparser.parse(str(raw_start))
            if dt and (dt.hour or dt.minute):
                ev.time = dt.strftime("%I:%M %p").lstrip("0")
        except (ValueError, OverflowError):
            pass

    venue = d.get("venue") or d.get("location") or d.get("primary_venue") or ""
    if isinstance(venue, dict):
        bits = [clean_text(venue.get("name")),
                clean_text(venue.get("address", {}).get("localized_address_display")
                           if isinstance(venue.get("address"), dict) else venue.get("address"))]
        ev.venue = ", ".join(b for b in bits if b)
    else:
        ev.venue = clean_text(venue)
    # Flat locality fields (Eventmie/Laravel-style records)
    locality = [clean_text(str(d[k])) for k in ("address", "city", "state")
                if d.get(k) and clean_text(str(d[k])).lower() not in
                ev.venue.lower()]
    if locality:
        ev.venue = ", ".join(b for b in ([ev.venue] + locality) if b)

    price_bits = []
    for key in ("price", "ticket_price", "min_price", "max_price", "price_range",
                "ticket_availability"):
        val = d.get(key)
        if isinstance(val, dict):
            for sub in ("minimum_ticket_price", "maximum_ticket_price"):
                sv = val.get(sub)
                if isinstance(sv, dict) and sv.get("major_value"):
                    price_bits.append(f"${sv['major_value']}")
        elif val not in (None, ""):
            price_bits.append(f"${val}" if not str(val).startswith("$") else str(val))
    ev.price = parse_price(" ".join(price_bits))
    if not ev.price and (d.get("is_free") or d.get("isFree")):
        ev.price = "Free"

    url = clean_text(d.get("url") or d.get("link") or d.get("event_url") or "")
    if not url and d.get("slug"):
        url = f"/events/{clean_text(str(d['slug']))}"
    ev.source_url = urljoin(base_url, url) if url else base_url
    ev.description = strip_html(d.get("summary") or d.get("description") or "")[:600]
    ev.category = infer_category(ev.name, ev.description,
                                 str(d.get("category") or d.get("tags") or ""))
    ev.organiser = organiser_name(d.get("primary_organizer") or d.get("organizer")
                                  or d.get("organiser"))
    return ev


def events_from_embedded_json(html_text: str, source_name: str,
                              base_url: str) -> list[Event]:
    """
    Extract event records that a server-rendered SPA embeds as JSON inside
    the page (Vue/React component props, often HTML-entity-encoded — e.g.
    Eventmie Pro on ticket-flare.com emits &quot;start_date&quot;:...).

    Approach: unescape entities, then attempt a strict JSON raw_decode at
    every '{"id":' anchor and keep any decoded object that mines as an event.
    """
    text = htmllib.unescape(html_text)
    decoder = json.JSONDecoder()
    events: list[Event] = []
    consumed_until = -1
    for m in re.finditer(r'\{"id"\s*:', text):
        start = m.start()
        if start < consumed_until:
            continue
        try:
            obj, span = decoder.raw_decode(text[start:start + 60000])
        except json.JSONDecodeError:
            continue
        consumed_until = start + span
        for d in mine_event_dicts(obj):
            ev = event_from_mined_dict(d, source_name, base_url)
            if ev.is_plausible():
                events.append(ev)
    return events


# ---- Optional Playwright rendering ------------------------------------------

def render_page_html(url: str, wait_ms: int = 6000) -> Optional[str]:
    """Render a JS-heavy page with Playwright if available; else None."""
    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError:
        log.info("Playwright not installed — skipping JS render for %s "
                 "(pip install playwright && playwright install chromium)", url)
        return None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(user_agent=random.choice(USER_AGENTS))
            page.goto(url, timeout=45000, wait_until="domcontentloaded")
            page.wait_for_timeout(wait_ms)
            # Nudge lazy/infinite-scroll content
            for _ in range(4):
                page.mouse.wheel(0, 2500)
                page.wait_for_timeout(1200)
            html = page.content()
            browser.close()
            return html
    except Exception as exc:  # noqa: BLE001 — isolate render failures
        log.warning("Playwright render failed for %s: %s", url, exc)
        return None


# =============================================================================
# SCRAPERS
# =============================================================================

class BaseScraper:
    """Contract: subclasses implement scrape() -> list[Event]. run() provides
    total error isolation and a status record for the summary sheet."""

    name = "base"
    enabled_by_default = True

    def __init__(self, engine: RequestEngine, max_pages: int = 6,
                 fetch_details: bool = True, detail_cap: int = 40,
                 allow_js: bool = False, market: "Optional[Market]" = None,
                 params: Optional[dict] = None):
        self.engine = engine
        self.max_pages = max_pages
        self.fetch_details = fetch_details
        self.detail_cap = detail_cap
        self.allow_js = allow_js
        self.market = market or DEFAULT_MARKET
        self.params = params or {}
        self.status = SourceStatus(name=self.name)

    def scrape(self) -> list[Event]:  # pragma: no cover - abstract
        raise NotImplementedError

    def run(self) -> list[Event]:
        log.info("=== [%s] starting ===", self.name)
        try:
            events = [e for e in self.scrape() if e.is_plausible()]
            self.status.ok = True
            self.status.events_found = len(events)
            log.info("=== [%s] finished: %d event(s) ===", self.name, len(events))
            return events
        except Exception as exc:  # noqa: BLE001 — hard isolation by design
            self.status.ok = False
            self.status.note = f"{type(exc).__name__}: {exc}"
            log.error("=== [%s] FAILED (isolated): %s ===", self.name, exc,
                      exc_info=log.isEnabledFor(logging.DEBUG))
            return []

    # -- shared helpers -------------------------------------------------------

    def enrich_from_detail_pages(self, events: list[Event]) -> None:
        """Visit up to detail_cap event pages, upgrading records with JSON-LD
        or page text (dates, venues, prices, descriptions)."""
        if not self.fetch_details:
            return
        visited = 0
        for ev in events:
            if visited >= self.detail_cap:
                break
            if not ev.source_url or (ev.date and ev.venue and ev.price and ev.description):
                continue
            soup = self.engine.soup(ev.source_url)
            visited += 1
            if soup is None:
                continue
            ld_events = extract_json_ld_events(soup)
            if ld_events:
                rich = event_from_json_ld(ld_events[0], self.name, ev.source_url)
                ev.date = ev.date or rich.date
                ev.raw_date = ev.raw_date or rich.raw_date
                ev.time = ev.time or rich.time
                ev.venue = ev.venue or rich.venue
                ev.price = ev.price or rich.price
                ev.description = ev.description or rich.description
                continue
            page_text = clean_text(soup.get_text(" "))[:4000]
            if not ev.date:
                ev.date, ev.raw_date = parse_date_iso(page_text)
            ev.time = ev.time or parse_time(page_text)
            ev.price = ev.price or parse_price(page_text)
            if not ev.description:
                meta = soup.find("meta", attrs={"name": "description"})
                if meta and meta.get("content"):
                    ev.description = clean_text(meta["content"])[:600]

    def parse_listing_cards(self, soup: BeautifulSoup, base_url: str,
                            href_marker: str) -> list[Event]:
        """Generic card parser: find anchors whose href contains href_marker,
        climb to the card container, and regex the card text for fields.
        Works across most server-rendered listing layouts."""
        events: list[Event] = []
        seen_urls: set[str] = set()
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if href_marker not in href:
                continue
            full_url = urljoin(base_url, href.strip().split("#")[0])
            if full_url in seen_urls or full_url.rstrip("/") == base_url.rstrip("/"):
                continue
            # Climb to a reasonable card container for context text
            card = a
            for _ in range(4):
                if card.parent is None:
                    break
                card = card.parent
                text = clean_text(card.get_text(" "))
                if len(text) > 40:
                    break
            card_text = clean_text(card.get_text(" "))[:800]
            title = clean_text(a.get_text(" "))
            if not title or len(title) < 4:
                heading = card.find(re.compile(r"^h[1-6]$"))
                title = clean_text(heading.get_text(" ")) if heading else ""
            if not title or len(title) < 4:
                continue
            seen_urls.add(full_url)
            date_iso, raw = parse_date_iso(card_text)
            ev = Event(
                name=title[:200],
                date=date_iso,
                raw_date=raw,
                time=parse_time(card_text),
                price=parse_price(card_text),
                source_url=full_url,
                source_name=self.name,
            )
            ev.category = infer_category(ev.name, card_text)
            events.append(ev)
        return events


# -----------------------------------------------------------------------------
# 1. TICKET FLARE  (custom PHP ticketing platform, server-rendered)
# -----------------------------------------------------------------------------

class TicketFlareScraper(BaseScraper):
    """Eventmie Pro (Laravel + Vue). The listing HTML embeds the full event
    records as entity-encoded JSON in the Vue component props — richest
    strategy first, then JSON-LD, then generic cards."""

    name = "ticket-flare"
    BASE = "https://ticket-flare.com"

    def scrape(self) -> list[Event]:
        events: list[Event] = []
        for page in range(1, self.max_pages + 1):
            url = f"{self.BASE}/events" if page == 1 else f"{self.BASE}/events?page={page}"
            resp = self.engine.get(url, referer=self.BASE)
            if resp is None:
                break
            self.status.pages_fetched += 1
            # Strategy A: embedded Vue-prop JSON (full Eventmie records)
            page_events = events_from_embedded_json(resp.text, self.name, self.BASE)
            if not page_events:
                soup = make_soup(resp.text)
                page_events = [event_from_json_ld(n, self.name, url)
                               for n in extract_json_ld_events(soup)]
                if not page_events:
                    page_events = self.parse_listing_cards(soup, self.BASE, "/events/")
            if not page_events:
                break
            before = len({e.source_url for e in events})
            events.extend(page_events)
            if len({e.source_url for e in events}) == before:
                break   # pagination exhausted / repeating page
        events = dedupe_by_url(events)
        self.enrich_from_detail_pages(events)
        for ev in events:
            if not ev.venue:
                ev.venue = "Nassau, Bahamas"   # platform is Nassau-centric
        return events


# -----------------------------------------------------------------------------
# 2. ETICKETS LIVE  (WordPress events plugin, server-rendered)
# -----------------------------------------------------------------------------

class ETicketsLiveScraper(BaseScraper):
    name = "eticketslive"
    BASE = "https://eticketslive.com"
    LISTING = "https://eticketslive.com/event_loc/bahamas/"

    def scrape(self) -> list[Event]:
        events: list[Event] = []
        for page in range(1, self.max_pages + 1):
            url = self.LISTING if page == 1 else f"{self.LISTING}page/{page}/"
            soup = self.engine.soup(url, referer=self.BASE)
            if soup is None:
                break
            self.status.pages_fetched += 1
            page_events = self.parse_listing_cards(soup, self.BASE, "/event/")
            ld = [event_from_json_ld(n, self.name, url)
                  for n in extract_json_ld_events(soup)]
            page_events.extend(ld)
            if not page_events:
                break
            before = len({e.source_url for e in events})
            events.extend(page_events)
            if len({e.source_url for e in events}) == before:
                break
        events = dedupe_by_url(events)
        self.enrich_from_detail_pages(events)
        for ev in events:
            if not ev.venue:
                ev.venue = "Bahamas"
        return events


# -----------------------------------------------------------------------------
# 3. BAHAEVENTS  (JavaScript SPA — layered fallback strategy)
# -----------------------------------------------------------------------------

class BahaEventsScraper(BaseScraper):
    name = "bahaevents"
    BASE = "https://bahaevents.com"
    API_PROBES = [
        "/api/events", "/api/v1/events", "/api/events?limit=100",
        "/events.json", "/api/event/list", "/_next/data/events.json",
        "/wp-json/tribe/events/v1/events?per_page=50",
        "/wp-json/wp/v2/tribe_events?per_page=50",
    ]

    def scrape(self) -> list[Event]:
        events: list[Event] = []

        # Layer 1: probe likely JSON/XHR endpoints (cheap, no JS needed)
        for probe in self.API_PROBES:
            payload = self.engine.get(urljoin(self.BASE, probe),
                                      as_json=True, quiet=True)
            if payload:
                mined = mine_event_dicts(payload)
                if mined:
                    log.info("[%s] JSON endpoint hit: %s (%d records)",
                             self.name, probe, len(mined))
                    events = [event_from_mined_dict(d, self.name, self.BASE)
                              for d in mined]
                    break

        # Layer 2: sitemap harvesting -> JSON-LD on detail pages
        if not events:
            urls = harvest_sitemap_urls(self.engine, self.BASE, "event",
                                        limit=self.detail_cap)
            log.info("[%s] sitemap harvest found %d event URL(s)", self.name, len(urls))
            for u in urls:
                soup = self.engine.soup(u)
                if soup is None:
                    continue
                for node in extract_json_ld_events(soup):
                    events.append(event_from_json_ld(node, self.name, u))

        # Layer 3: optional Playwright render of the hydrated SPA
        if not events and self.allow_js:
            html = render_page_html(self.BASE + "/events") or render_page_html(self.BASE)
            if html:
                soup = make_soup(html)
                events = [event_from_json_ld(n, self.name, self.BASE)
                          for n in extract_json_ld_events(soup)]
                if not events:
                    events = self.parse_listing_cards(soup, self.BASE, "event")

        if not events:
            self.status.note = ("No events found (JSON probes, sitemap, and "
                                "JS render all empty)." if self.allow_js else
                                "JS-rendered SPA: install Playwright or pass "
                                "--js to enable browser rendering.")
        return dedupe_by_url(events)


# -----------------------------------------------------------------------------
# 4. BID BAHAMAS  (marketplace events vertical — layered fallback strategy)
# -----------------------------------------------------------------------------

class BidBahamasScraper(BaseScraper):
    name = "bid-bahamas"
    BASE = "https://bid-bahamas.com"
    API_PROBES = [
        "/api/events", "/api/v1/events", "/events.json",
        "/api/listings?category=events", "/api/listings?type=event",
        "/wp-json/tribe/events/v1/events?per_page=50",
    ]

    def scrape(self) -> list[Event]:
        events: list[Event] = []

        # Layer 0: the /events page may still be server-rendered in part
        soup = self.engine.soup(f"{self.BASE}/events")
        if soup is not None:
            self.status.pages_fetched += 1
            events = [event_from_json_ld(n, self.name, f"{self.BASE}/events")
                      for n in extract_json_ld_events(soup)]
            if not events:
                events = self.parse_listing_cards(soup, self.BASE, "/event")

        # Layer 1: JSON endpoint probes
        if not events:
            for probe in self.API_PROBES:
                payload = self.engine.get(urljoin(self.BASE, probe),
                                          as_json=True, quiet=True)
                if payload:
                    mined = mine_event_dicts(payload)
                    if mined:
                        log.info("[%s] JSON endpoint hit: %s (%d records)",
                                 self.name, probe, len(mined))
                        events = [event_from_mined_dict(d, self.name, self.BASE)
                                  for d in mined]
                        break

        # Layer 2: sitemap harvesting
        if not events:
            urls = harvest_sitemap_urls(self.engine, self.BASE, "event",
                                        limit=self.detail_cap)
            for u in urls:
                s = self.engine.soup(u)
                if s is None:
                    continue
                for node in extract_json_ld_events(s):
                    events.append(event_from_json_ld(node, self.name, u))

        # Layer 3: optional Playwright render
        if not events and self.allow_js:
            html = render_page_html(f"{self.BASE}/events")
            if html:
                s = make_soup(html)
                events = [event_from_json_ld(n, self.name, f"{self.BASE}/events")
                          for n in extract_json_ld_events(s)]
                if not events:
                    events = self.parse_listing_cards(s, self.BASE, "/event")

        if not events:
            self.status.note = ("JS-rendered marketplace: no JSON endpoint or "
                                "sitemap events found. Re-run with --js after "
                                "installing Playwright.")
        return dedupe_by_url(events)


# -----------------------------------------------------------------------------
# 5. EVENTBRITE  (embedded __SERVER_DATA__ JSON == their internal search XHR)
# -----------------------------------------------------------------------------

class EventbriteScraper(BaseScraper):
    name = "eventbrite"
    BASE = "https://www.eventbrite.com"
    # Both regional slugs resolve; the first is what their nav links to.
    LISTINGS = [
        "https://www.eventbrite.com/d/bahamas/events/",
        "https://www.eventbrite.com/d/the-bahamas/all-events/",
    ]
    # Category listings surface conferences/expos/fairs that sit too deep in
    # the general feed to reach within max_pages. Single page each, optional.
    EXTRA_LISTINGS = [
        "https://www.eventbrite.com/d/bahamas/business--events/",
        "https://www.eventbrite.com/d/bahamas/conferences/",
    ]

    def scrape(self) -> list[Event]:
        events: list[Event] = []

        # Per-market listing: markets/<id>.json gives the Eventbrite location
        # slug ("fl--miami", "jamaica--kingston"); the Bahamas defaults stay.
        slug = str(self.params.get("slug", "")).strip("/")
        if slug:
            self.LISTINGS = [f"{self.BASE}/d/{slug}/events/",
                             f"{self.BASE}/d/{slug}/all-events/"]
            self.EXTRA_LISTINGS = [f"{self.BASE}/d/{slug}/business--events/"]

        # Optional: official API when a private token is provided.
        token = os.environ.get("EVENTBRITE_API_TOKEN", "").strip()
        if token:
            events.extend(self._scrape_via_api(token))

        # Search endpoint first (2026-12-04): it answers datacenter IPs, where
        # the /d/<slug>/ listing pages return 405, so cloud runs no longer
        # depend on a residential machine. When it yields events the HTML
        # listings below are skipped (same inventory, fewer requests).
        api_events = self._scrape_via_search()
        events.extend(api_events)

        listing = None
        for candidate in ([] if api_events else self.LISTINGS):
            html = self._fetch_listing_html(candidate)
            if html is not None:
                listing = candidate
                events.extend(self._parse_listing_response(html, candidate))
                self.status.pages_fetched += 1
                break

        if listing:
            for page in range(2, self.max_pages + 1):
                html = self._fetch_listing_html(f"{listing}?page={page}", referer=listing)
                if html is None:
                    break
                page_events = self._parse_listing_response(html, f"{listing}?page={page}")
                if not page_events:
                    break
                before = len({e.source_url for e in events})
                events.extend(page_events)
                self.status.pages_fetched += 1
                if len({e.source_url for e in events}) == before:
                    break

        for extra in ([] if api_events else self.EXTRA_LISTINGS):
            html = self._fetch_listing_html(extra, referer=self.BASE)
            if html is None:
                continue
            events.extend(self._parse_listing_response(html, extra))
            self.status.pages_fetched += 1

        events = dedupe_by_url(events)
        if self.params.get("cities") or self.params.get("countries"):
            # A city slug with no local inventory (the-bahamas--exuma) falls
            # back to worldwide online events with no venue; a market that
            # names its places keeps only records whose venue text matches.
            events = [e for e in events if keep_for_market(e, self.market, self.params, e.venue)]
        return events

    SEARCH_API = "https://www.eventbrite.com/api/v3/destination/search/"
    SEARCH_PAGE_SIZE = 50

    def _scrape_via_search(self) -> list[Event]:
        """The site's own search XHR, by point and radius around the market.
        Needs only the csrftoken cookie the home page sets; no account, no
        token. Any failure returns what was gathered so far (possibly nothing)
        and the caller falls back to the listing pages."""
        out: list[Event] = []
        session = self.engine.session
        ua = random.choice(USER_AGENTS)
        try:
            self.engine._throttle(self.BASE)
            session.get(self.BASE + "/", timeout=self.engine.timeout,
                        headers={"User-Agent": ua, "Accept-Language": "en-US,en;q=0.9"})
            csrf = session.cookies.get("csrftoken", domain=".eventbrite.com") or \
                session.cookies.get("csrftoken")
        except (requests.RequestException, Exception) as exc:  # cookie conflicts included
            log.debug("[%s] search bootstrap failed: %s", self.name, exc)
            return out
        if not csrf:
            return out
        radius = int(self.params.get("radius_km", self.market.radius_km))
        search = {
            "dates": "current_future", "dedup": True, "online_events_only": False,
            "point_radius": {"latitude": self.market.lat, "longitude": self.market.lng,
                             "radius": f"{radius}km"},
            "page": 1, "page_size": self.SEARCH_PAGE_SIZE,
        }
        headers = {
            "User-Agent": ua, "Accept": "application/json", "Accept-Language": "en-US,en;q=0.9",
            "Content-Type": "application/json", "X-CSRFToken": csrf,
            "X-Requested-With": "XMLHttpRequest", "Origin": self.BASE,
            "Referer": self.BASE + "/d/online/events/",
        }
        for page in range(1, self.max_pages + 1):
            search["page"] = page
            body = {"event_search": search,
                    "expand.destination_event": ["primary_venue", "image",
                                                 "ticket_availability", "primary_organizer"]}
            try:
                self.engine._throttle(self.SEARCH_API)
                resp = session.post(self.SEARCH_API, json=body, headers=headers,
                                    timeout=self.engine.timeout)
                if resp.status_code != 200:
                    log.debug("[%s] search page %d -> HTTP %s", self.name, page, resp.status_code)
                    break
                block = (resp.json().get("events") or {})
            except (requests.RequestException, ValueError) as exc:
                log.debug("[%s] search page %d failed: %s", self.name, page, exc)
                break
            results = block.get("results") or []
            for d in results:
                ev = event_from_mined_dict(d, self.name, self.BASE)
                if ev.is_plausible():
                    out.append(ev)
            self.status.pages_fetched += 1
            pagination = block.get("pagination") or {}
            if not results or page >= int(pagination.get("page_count") or 1):
                break
            if pagination.get("continuation"):
                search["continuation"] = pagination["continuation"]
        if out:
            self.status.note = self.status.note or "search endpoint"
            log.info("[%s] search endpoint yielded %d event(s) within %d km of %s",
                     self.name, len(out), radius, self.market.id)
        return out

    def _fetch_listing_html(self, url: str, referer: Optional[str] = None) -> Optional[str]:
        """Plain GET first; Eventbrite answers datacenter IPs (GitHub runners)
        with 405, so fall back to a rendered browser session, which is what
        already gets Bandsintown through Cloudflare from CI. The rendered DOM
        still carries window.__SERVER_DATA__, so parsing is unchanged."""
        resp = self.engine.get(url, referer=referer)
        if resp is not None:
            return resp.text
        if not self.allow_js:
            return None
        html = render_page_html(url, wait_ms=4000)
        if html and "__SERVER_DATA__" in html:
            self.status.note = (self.status.note or "rendered via Playwright")
            return html
        return None

    def _parse_listing_response(self, html: str, url: str) -> list[Event]:
        events: list[Event] = []

        # Strategy A: window.__SERVER_DATA__ = {...};  (internal search payload)
        marker = "window.__SERVER_DATA__"
        idx = html.find(marker)
        if idx != -1:
            brace = html.find("{", idx)
            if brace != -1:
                try:
                    payload, _ = json.JSONDecoder().raw_decode(html[brace:])
                    mined = mine_event_dicts(payload)
                    for d in mined:
                        ev = event_from_mined_dict(d, self.name, self.BASE)
                        if ev.is_plausible():
                            events.append(ev)
                    if events:
                        log.info("[%s] __SERVER_DATA__ yielded %d event(s) on %s",
                                 self.name, len(events), url)
                        return events
                except (json.JSONDecodeError, ValueError):
                    log.debug("[%s] __SERVER_DATA__ decode failed on %s",
                              self.name, url)

        # Strategy B: JSON-LD blocks
        soup = make_soup(html)
        for node in extract_json_ld_events(soup):
            events.append(event_from_json_ld(node, self.name, url))
        if events:
            return events

        # Strategy C: plain HTML cards
        return self.parse_listing_cards(soup, self.BASE, "/e/")

    def _scrape_via_api(self, token: str) -> list[Event]:
        """Official API. Note: the public /events/search/ endpoint was retired;
        with a personal token you can still pull your organizations' events.
        Kept as an opt-in enrichment path."""
        out: list[Event] = []
        payload = self.engine.get(
            f"{self.BASE.replace('www', 'www')}/api/v3/users/me/events/"
            f"?token={token}&expand=venue,ticket_availability",
            as_json=True, quiet=True)
        if isinstance(payload, dict):
            for d in mine_event_dicts(payload):
                ev = event_from_mined_dict(d, self.name, self.BASE)
                if ev.is_plausible():
                    out.append(ev)
        return out


# -----------------------------------------------------------------------------
# 6. ALLEVENTS.IN  (aggregator, strong JSON-LD coverage)  [bonus source]
# -----------------------------------------------------------------------------

class AllEventsInScraper(BaseScraper):
    name = "allevents.in"
    BASE = "https://allevents.in"
    LISTINGS = [
        "https://allevents.in/nassau",
        "https://allevents.in/nassau/all",
        "https://allevents.in/nassau/parties",
        "https://allevents.in/nassau/concerts",
        "https://allevents.in/nassau/festivals",
        "https://allevents.in/nassau/food-drinks",
        "https://allevents.in/nassau/workshops",
        "https://allevents.in/nassau/sports",
        "https://allevents.in/nassau/art",
        "https://allevents.in/nassau/business",
        # Conference / fair / popup coverage — unknown slugs 404 harmlessly
        # (soup=None -> skipped) under the per-source error isolation.
        "https://allevents.in/nassau/conferences",
        "https://allevents.in/nassau/exhibitions",
        "https://allevents.in/nassau/trade-shows",
    ]

    def scrape(self) -> list[Event]:
        events: list[Event] = []
        # G5: any allevents.in city slug (`bridgetown`, `castries`, `san-juan`)
        # turns this into a global source; the Nassau listing set is the default.
        city = str(self.params.get("city") or "").strip("/").lower()
        listings = self.LISTINGS
        venue_default = clean_text(self.params.get("venue_default") or "") or "Nassau, Bahamas"
        if city:
            listings = [f"{self.BASE}/{city}", f"{self.BASE}/{city}/all",
                        f"{self.BASE}/{city}/parties", f"{self.BASE}/{city}/concerts",
                        f"{self.BASE}/{city}/festivals", f"{self.BASE}/{city}/food-drinks",
                        f"{self.BASE}/{city}/workshops", f"{self.BASE}/{city}/sports",
                        f"{self.BASE}/{city}/business"][: max(self.max_pages, 3)]
            venue_default = clean_text(self.params.get("venue_default") or "") or self.market.name
        for url in listings:
            soup = self.engine.soup(url, referer=self.BASE)
            if soup is None:
                continue
            self.status.pages_fetched += 1
            for node in extract_json_ld_events(soup):
                events.append(event_from_json_ld(node, self.name, url))
            # A city page without JSON-LD has no local inventory: allevents
            # pads it with worldwide picks (Bangalore jewel shows on /exuma,
            # 2026-10-15) whose cards carry no venue, so the card fallback
            # would stamp them with venue_default and pass the market gate.
            if not events and not city:
                events.extend(self.parse_listing_cards(soup, self.BASE, "allevents.in/"))
        for ev in events:
            if not ev.venue:
                ev.venue = venue_default
        events = dedupe_by_url(events)
        if city:
            events = [e for e in events if keep_for_market(e, self.market, self.params, e.venue)]
        return events


# -----------------------------------------------------------------------------
# 7. BAHAMASLOCAL  (directory events section)  [bonus source]
# -----------------------------------------------------------------------------

class BahamasLocalScraper(BaseScraper):
    """bahamaslocal.com community events (nationwide directory, Nassau-heavy).

    Site re-platformed before 2026-10 (the old /events.html and
    /eventsbrowse/ URLs are 404, which is why this source read zero for
    weeks). What the site serves now:

    * ``/json-events.php`` — the FullCalendar feed behind the "Monthly
      Calendar" widget: every upcoming event (~3 months out) with ``start``
      / ``end`` datetimes and the detail URL. Titles are truncated to ~27
      chars and ``end`` is often junk (``0000-00-00``, ``1969-12-31``).
    * ``/events/`` — "this week's events" cards (``div.media`` → ``h6 a``,
      ``<strong><i>Saturday 17th October 2026</i></strong>``, ``<i>7:00 PM</i>``,
      then the description) for the next ~2 weeks.
    * ``/event/<id>/<slug>.html`` — detail page with the same block under
      ``.cblock h4``.

    The feed is the record of truth for *which* events exist and *when*; the
    listing and (capped) detail pages supply the full title and description.
    No structured venue: ``location_verdict`` reads the island from the text,
    so a Freeport fish fry still lands in the right bucket.
    """
    name = "bahamaslocal"
    BASE = "https://www.bahamaslocal.com"
    LISTING = "https://www.bahamaslocal.com/events/"
    FEED = "https://www.bahamaslocal.com/json-events.php"
    VENUE_DEFAULT = "Nassau, Bahamas"

    @staticmethod
    def _split_block(block) -> tuple[str, str, str]:
        """(raw_date, time, description) from a card / detail text block."""
        raw_date, time_txt, time_raw = "", "", ""
        strong_i = block.find("strong")
        if strong_i and strong_i.find("i"):
            raw_date = clean_text(strong_i.get_text(" "))
        for i_tag in block.find_all("i"):
            t = clean_text(i_tag.get_text(" "))
            if TIME_RX.search(t) and len(t) <= 24:
                time_txt, time_raw = parse_time(t), t
                break
        text = clean_text(block.get_text(" "))
        for frag in (raw_date, time_raw):
            if frag:
                text = text.replace(frag, "", 1)
        return raw_date, time_txt, clean_text(text)[:600]

    def _parse_cards(self, soup) -> dict[str, Event]:
        found: dict[str, Event] = {}
        for h6 in soup.select("div.media h6"):
            a = h6.find("a", href=True)
            if not a or "/event/" not in a["href"]:
                continue
            url = urljoin(self.BASE, a["href"].split("#")[0])
            body = h6.find_next_sibling("p") or h6.parent
            raw_date, time_txt, desc = self._split_block(body) if body else ("", "", "")
            date_iso, _ = parse_date_iso(raw_date) if raw_date else ("", "")
            ev = Event(name=clean_text(a.get_text(" "))[:200], date=date_iso, raw_date=raw_date,
                       time=time_txt, description=desc, source_url=url, source_name=self.name)
            ev.price = parse_price(desc)
            found[url] = ev
        return found

    def _parse_detail(self, soup) -> Optional[Event]:
        block = soup.select_one("#content .cblock")
        if block is None:
            return None
        h4 = block.find("h4")
        body = block.select_one(".media-content") or block
        raw_date, time_txt, desc = self._split_block(body)
        date_iso, _ = parse_date_iso(raw_date) if raw_date else ("", "")
        return Event(name=clean_text(h4.get_text(" "))[:200] if h4 else "", date=date_iso,
                     raw_date=raw_date, time=time_txt, description=desc,
                     price=parse_price(desc), source_name=self.name)

    def scrape(self) -> list[Event]:
        # 1. Listing cards: full title + description for the next two weeks.
        cards: dict[str, Event] = {}
        soup = self.engine.soup(self.LISTING, referer=self.BASE)
        if soup is not None:
            self.status.pages_fetched += 1
            cards = self._parse_cards(soup)

        # 2. Calendar feed: every upcoming event with its datetime.
        feed = self.engine.get(self.FEED, referer=self.LISTING, as_json=True) or []
        if feed:
            self.status.pages_fetched += 1
        events: list[Event] = []
        seen: set[str] = set()
        for rec in feed if isinstance(feed, list) else []:
            url = urljoin(self.BASE, str(rec.get("url") or "").split("#")[0])
            if not url or "/event/" not in url or url in seen:
                continue
            seen.add(url)
            start = str(rec.get("start") or "")
            date_iso, _ = parse_date_iso(start[:10]) if start[:4].isdigit() else ("", "")
            time_txt = ""
            if len(start) >= 16 and start[11:16] not in ("", "00:00"):
                try:
                    time_txt = datetime.strptime(start[11:16], "%H:%M").strftime("%I:%M %p").lstrip("0")
                    end = str(rec.get("end") or "")
                    if end[:10] == start[:10] and end[11:16] > start[11:16]:
                        time_txt += " - " + datetime.strptime(end[11:16], "%H:%M").strftime("%I:%M %p").lstrip("0")
                except ValueError:
                    time_txt = ""
            title = clean_text(str(rec.get("title") or "")).split(":")[0]
            ev = cards.get(url) or Event(name=title.rstrip(". ")[:200], source_url=url, source_name=self.name)
            ev.date = ev.date or date_iso
            ev.raw_date = ev.raw_date or start[:10]
            # The feed carries the end time; a card only shows the start.
            ev.time = time_txt if " - " in time_txt else (ev.time or time_txt)
            if url not in cards or title.endswith("...") and len(ev.name) < 8:
                ev._needs_detail = True  # type: ignore[attr-defined]
            events.append(ev)
        # Listing cards the feed does not carry (should not happen, but cheap).
        for url, ev in cards.items():
            if url not in seen:
                events.append(ev)

        # 3. Detail pages for feed-only records (truncated title, no text).
        if self.fetch_details:
            visited = 0
            for ev in events:
                if not getattr(ev, "_needs_detail", False) or visited >= self.detail_cap:
                    continue
                dsoup = self.engine.soup(ev.source_url, referer=self.LISTING)
                visited += 1
                if dsoup is None:
                    continue
                self.status.pages_fetched += 1
                rich = self._parse_detail(dsoup)
                if rich is None:
                    continue
                ev.name = rich.name or ev.name
                ev.date = ev.date or rich.date
                ev.raw_date = rich.raw_date or ev.raw_date
                ev.time = ev.time or rich.time
                ev.description = ev.description or rich.description
                ev.price = ev.price or rich.price
        for ev in events:
            ev.venue = ev.venue or self.VENUE_DEFAULT
            ev.category = ev.category or infer_category(ev.name, ev.description)
        return dedupe_by_url(events)


# -----------------------------------------------------------------------------
# 8. BANDSINTOWN  (Cloudflare-guarded; Playwright renders the Nassau city page
#    + a Caribbean-artist watchlist. JSON-LD MusicEvent markup throughout.)
# -----------------------------------------------------------------------------

class BandsintownScraper(BaseScraper):
    name = "bandsintown"
    CITY_URL = "https://www.bandsintown.com/c/nassau-bahamas"
    # Artists who tour the Caribbean circuit; their pages surface Bahamas
    # dates (often before local ticketing platforms list them).
    ARTIST_WATCHLIST = [
        "https://www.bandsintown.com/a/20663-sizzla",
        "https://www.bandsintown.com/a/8788-capleton",
        "https://www.bandsintown.com/a/19495",          # Anthony B
        "https://www.bandsintown.com/a/1035-buju-banton",
        "https://www.bandsintown.com/a/6404-beres-hammond",
        "https://www.bandsintown.com/a/64937-machel-montano",
        "https://www.bandsintown.com/a/512150-popcaan",
        "https://www.bandsintown.com/a/12554337-shenseea",
    ]

    def scrape(self) -> list[Event]:
        if not HAVE_PLAYWRIGHT:
            self.status.note = ("Playwright not installed — Bandsintown is "
                                "Cloudflare-guarded and needs a real browser.")
            return []
        events: list[Event] = []

        # City page: everything geo-tagged to Nassau
        html = render_page_html(self.CITY_URL)
        if html:
            self.status.pages_fetched += 1
            for node in extract_json_ld_events(make_soup(html)):
                events.append(event_from_json_ld(node, self.name, self.CITY_URL))

        # Artist watchlist: keep only Bahamas dates
        for artist_url in self.ARTIST_WATCHLIST:
            html = render_page_html(artist_url, wait_ms=4000)
            if not html:
                continue
            self.status.pages_fetched += 1
            for node in extract_json_ld_events(make_soup(html)):
                ev = event_from_json_ld(node, self.name, artist_url)
                blob = f"{ev.venue} {ev.name}".lower()
                if "bahamas" in blob or "nassau" in blob:
                    events.append(ev)
        return dedupe_by_url(events)


# -----------------------------------------------------------------------------
# 9. SONGKICK  (Nassau metro area; server-delivered event markup)
# -----------------------------------------------------------------------------

class SongkickScraper(BaseScraper):
    name = "songkick"
    BASE = "https://www.songkick.com"
    METRO = "https://www.songkick.com/metro-areas/27337-bahamas-nassau"

    def scrape(self) -> list[Event]:
        events: list[Event] = []
        for page in range(1, self.max_pages + 1):
            url = self.METRO if page == 1 else f"{self.METRO}?page={page}"
            soup = self.engine.soup(url, referer=self.BASE)
            if soup is None:
                break
            self.status.pages_fetched += 1
            found = [event_from_json_ld(n, self.name, url)
                     for n in extract_json_ld_events(soup)]
            if not found:
                found = self.parse_listing_cards(soup, self.BASE, "/concerts/")
            if not found:
                break
            before = len({e.source_url for e in events})
            events.extend(found)
            if len({e.source_url for e in events}) == before:
                break
        for ev in events:
            if not ev.venue:
                ev.venue = "Nassau, Bahamas"
        return dedupe_by_url(events)


# -----------------------------------------------------------------------------
# 10. REGGAEVILLE  (reggae-scene tour tracker; plain requests work)
# -----------------------------------------------------------------------------

class ReggaevilleScraper(BaseScraper):
    name = "reggaeville"
    BASE = "https://www.reggaeville.com"
    LISTINGS = [
        "https://www.reggaeville.com/dates/",
        "https://www.reggaeville.com/dates/festivals/",
    ]

    def scrape(self) -> list[Event]:
        events: list[Event] = []
        for url in self.LISTINGS:
            soup = self.engine.soup(url, referer=self.BASE)
            if soup is None:
                continue
            self.status.pages_fetched += 1
            found = [event_from_json_ld(n, self.name, url)
                     for n in extract_json_ld_events(soup)]
            if not found:
                found = self.parse_listing_cards(soup, self.BASE, "/dates/")
            # Reggaeville is worldwide — keep only Bahamas dates
            for ev in found:
                blob = f"{ev.venue} {ev.name} {ev.description}".lower()
                if "bahamas" in blob or "nassau" in blob:
                    events.append(ev)
        return dedupe_by_url(events)


# -----------------------------------------------------------------------------
# BAHAMAS OFFICIAL / VENUE CALENDARS  (added 2026-09-25 — see docs/SOURCES_BS.md)
# Shared helpers for listings that print dates without a year ("Sep 26",
# "Sunday, October 11", "October 21 – 25") and for recurring weekday events.
# -----------------------------------------------------------------------------

_EN_MONTH = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|"
             r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)")
# Month first ("Oct 21", "October 21st, 2026"; year in group 1) or day first
# ("21 Oct", "21st October 2026"; year in group 2), as most markets outside
# the US and the Bahamas write it.
DATE_NOYEAR_RX = re.compile(
    rf"\b{_EN_MONTH}\b\.?\s+"
    r"\d{1,2}(?:st|nd|rd|th)?\b(?:,?\s*(20\d{2}))?"
    rf"|\b\d{{1,2}}(?:st|nd|rd|th)?\s+{_EN_MONTH}\b\.?(?:,?\s*(20\d{{2}}))?", re.IGNORECASE)


def _noyear_year(m: re.Match) -> Optional[str]:
    return m.group(1) or m.group(2)


# Month names in the markets' other languages -> English, so one parser reads
# "7 de diciembre de 2026", "Samstag, 7. Dezember", "7 décembre", "7. prosinca".
# Only rewritten next to a day number, and words that are also common English
# words ("ago", "out", "set", "me") are left out.
_FOREIGN_MONTHS = {
    "Jan": "enero ene janeiro janvier janv januar jänner jaenner januari gennaio siječanj siječnja sijecanj sijecnja janvye",
    "Feb": "febrero febr fevereiro fev février fevrier févr fevr februar februari febbraio veljača veljače veljaca veljace fevriye",
    "Mar": "marzo março marco mars märz maerz maart mrt ožujak ožujka ozujak ozujka",
    "Apr": "abril abr avril avr aprile travanj travnja",
    "May": "mayo maio mai mei maggio svibanj svibnja",
    "Jun": "junio junho juin juni giugno lipanj lipnja jen",
    "Jul": "julio julho juillet juil juli luglio srpanj srpnja jiyè jiye",
    "Aug": "agosto août aout augustus kolovoz kolovoza",
    "Sep": "septiembre setiembre setembro septembre settembre rujan rujna septanm",
    "Oct": "octubre outubro octobre oktober okt ottobre listopad listopada oktòb oktob",
    "Nov": "noviembre novembro novembre november studeni studenoga studenog novanm",
    "Dec": "diciembre dic dezembro dez décembre decembre déc dezember december dicembre prosinac prosinca desanm",
}
_FOREIGN_TO_EN = {w: en for en, words in _FOREIGN_MONTHS.items() for w in words.split()}
_FOREIGN_RX = re.compile(
    r"\b(\d{1,2})(?:\.|º|°|er)?\s*(?:de\s+)?(" + "|".join(
        sorted((re.escape(w) for w in _FOREIGN_TO_EN), key=len, reverse=True))
    + r")\b\.?(?:,?\s*(?:de\s+|del\s+)?(20\d{2}))?", re.IGNORECASE)
_EN_DOTTED_RX = re.compile(rf"\b(\d{{1,2}})\.\s*({_EN_MONTH})\b", re.IGNORECASE)
_DAY_RANGE_RX = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s*-\s*(\d{{1,2}})(?:st|nd|rd|th)?\s+({_EN_MONTH})\b",
                           re.IGNORECASE)
_MONTH_RANGE_RX = re.compile(rf"\b({_EN_MONTH})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*-\s*(\d{{1,2}})\b"
                             r"(?!\s*(?:[ap]\.?m\b|:|\d))", re.IGNORECASE)


def english_dates(text: str) -> str:
    """Rewrite foreign month names and day-first punctuation into the forms
    the English parsers read; ranges "7 - 9 Dec" / "Dec 7 - 9" get the month
    on both ends."""
    if not text:
        return text
    text = _FOREIGN_RX.sub(
        lambda m: f"{m.group(1)} {_FOREIGN_TO_EN[m.group(2).lower()]}" + (f" {m.group(3)}" if m.group(3) else ""),
        text)
    text = _EN_DOTTED_RX.sub(r"\1 \2", text)
    text = _DAY_RANGE_RX.sub(r"\1 \3 - \2 \3", text)
    text = _MONTH_RANGE_RX.sub(r"\1 \2 - \1 \3", text)
    return text

_WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
             "friday": 4, "saturday": 5, "sunday": 6}


def _next_weekday_date(names: str) -> str:
    """'thursday,friday,saturday' -> ISO date of the next matching weekday
    (today counts). Empty when nothing parses."""
    wanted = {_WEEKDAYS[n.strip().lower()] for n in (names or "").split(",")
              if n.strip().lower() in _WEEKDAYS}
    if not wanted:
        return ""
    today = market_now().date()
    for delta in range(7):
        d = today + timedelta(days=delta)
        if d.weekday() in wanted:
            return d.isoformat()
    return ""


def _parse_noyear(token: str, year_hint: Optional[int]) -> Optional[datetime]:
    token = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", token)
    try:
        return dateparser.parse(
            token, fuzzy=True,
            default=datetime(year_hint or datetime.now().year, 1, 1))
    except (ValueError, OverflowError):
        return None


def span_dates(text: str) -> tuple[str, str]:
    """Resolve a listing date or date range that may lack a year.

    Rules: a single date more than 45 days in the past rolls to next year;
    a range whose end has passed rolls a year; a range already underway
    resolves to today (the next occurrence a reader can attend).
    Returns (iso_date, raw_match)."""
    if not text:
        return "", ""
    text = english_dates(text.replace("–", "-").replace("—", "-"))
    matches = list(DATE_NOYEAR_RX.finditer(text))
    if not matches:
        return parse_date_iso(text)
    today = market_now().replace(hour=0, minute=0, second=0, microsecond=0)
    first, last = matches[0], matches[-1]
    fy, ly = _noyear_year(first), _noyear_year(last)
    year_hint = int(ly) if ly else (int(fy) if fy else None)
    start = _parse_noyear(first.group(0), year_hint)
    if start is None:
        return "", ""
    raw = text[first.start():last.end()].strip()
    explicit_year = bool(fy or ly)
    if len(matches) > 1:
        end = _parse_noyear(last.group(0), year_hint) or start
        if end < start:                      # "Dec 30 - Jan 2"
            end = _plus_year(end)
        if not explicit_year and (today - end).days > 0:
            start = _plus_year(start)
            end = _plus_year(end)
        if start < today <= end:
            return today.strftime("%Y-%m-%d"), raw
        return start.strftime("%Y-%m-%d"), raw
    if not explicit_year and (today - start).days > 45:
        start = _plus_year(start)
    return start.strftime("%Y-%m-%d"), raw


def _weekday_fallback(text: str) -> str:
    """Next occurrence when a listing only names weekdays ('Friday & Saturday')."""
    names = re.findall(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)s?\b",
                       (text or "").lower())
    return _next_weekday_date(",".join(names)) if names else ""


def _dedupe_name_date(events: list[Event]) -> list[Event]:
    seen: set[tuple[str, str, str]] = set()
    out: list[Event] = []
    for ev in events:
        key = (normalize_title(ev.name), ev.date, ev.source_url)
        if key in seen:
            continue
        seen.add(key)
        out.append(ev)
    return out


# -----------------------------------------------------------------------------
# 12. BAHAMAS.COM  (Ministry of Tourism national events calendar, Tambourine
#     CMS). The listing page is empty HTML; one POST returns every approved
#     event as a JSON object keyed by timestamp. Records carry the island/area
#     ("name"), venue, price, recurrence and a seo_name for the detail URL.
# -----------------------------------------------------------------------------

class BahamasComScraper(BaseScraper):
    name = "bahamas.com"
    BASE = "https://www.bahamas.com"
    ENDPOINT = "https://www.bahamas.com/ajax/functions.php?operation=search_events"

    def scrape(self) -> list[Event]:
        headers = self.engine._headers(referer=f"{self.BASE}/events")
        headers["X-Requested-With"] = "XMLHttpRequest"
        self.engine._throttle(self.ENDPOINT)
        resp = self.engine.session.post(
            self.ENDPOINT, data={"data[0][page]": "1"}, headers=headers,
            timeout=getattr(self.engine, "timeout", 25))
        resp.raise_for_status()
        payload = resp.json()
        self.status.pages_fetched = 1
        records = [v for v in (payload.values() if isinstance(payload, dict) else payload)
                   if isinstance(v, dict) and v.get("event_name")]
        areas = [a.lower() for a in (self.params.get("areas") or [])]
        events: list[Event] = []
        for r in records:
            area = strip_html(r.get("name") or "")
            place = strip_html(r.get("venue") or r.get("location") or "")
            if place.upper() == "TBD":
                place = ""
            if not area and not place:
                continue        # national holidays and other venue-less filler
            venue = ", ".join(dict.fromkeys(b for b in (place, area) if b))
            if areas and not any(a in f"{venue} {area}".lower() for a in areas):
                continue
            ev = Event(source_name=self.name, name=strip_html(r.get("event_name") or "")[:200],
                       venue=venue)
            start_raw = clean_text(r.get("event_start"))
            end_raw = clean_text(r.get("event_end"))
            rtype = clean_text(r.get("recurrent_type")).lower()
            ev.date, ev.raw_date = parse_date_iso(start_raw)
            if not ev.date and end_raw and end_raw.lower() != "none":
                ev.date, ev.raw_date = parse_date_iso(end_raw)
            if rtype == "weekly":
                nxt = _next_weekday_date(clean_text(r.get("recurrent_date")))
                if nxt and (not ev.date or ev.date < nxt):
                    ev.date = nxt
                ev.raw_date = ev.raw_date or f"weekly {clean_text(r.get('recurrent_date'))}".strip()
            elif rtype == "daily" and not ev.date:
                ev.date = market_now().strftime("%Y-%m-%d")
                ev.raw_date = "daily"
            elif rtype == "yearly" and not ev.raw_date:
                ev.raw_date = f"annually {start_raw}".strip()
            ev.time = parse_time(" ".join(clean_text(r.get(k)) for k in
                                          ("recurrent_from_time", "recurrent_until_time", "dates")))
            price_raw = clean_text(r.get("price"))
            ev.price = parse_price(price_raw) or ("Free" if price_raw.lower() == "free" else "")
            seo = clean_text(r.get("seo_name"))
            website = clean_text(r.get("website"))
            if seo:
                ev.source_url = f"{self.BASE}/events/{seo}"
            elif website and website not in ("http://", "https://"):
                ev.source_url = website
            else:
                ev.source_url = f"{self.BASE}/events"
            ev.description = strip_html(r.get("short_description") or r.get("description") or "")[:600]
            ev.category = infer_category(ev.name, ev.description, area)
            events.append(ev)
        return _dedupe_name_date(events)


# -----------------------------------------------------------------------------
# 13. TOURISM TODAY  (Ministry of Tourism industry site, Drupal views listing.
#     Family-Island heavy: homecomings, regattas, boating flings. Exposed
#     filter `island` — 34 = Nassau & Paradise Island, 6 = Bimini,
#     28 = Eleuthera & Harbour Island, All = everything.)
# -----------------------------------------------------------------------------

_RANGE_START_RX = re.compile(
    r"\b([A-Z][a-z]{2,8})\s+(\d{1,2})(?:\s*-\s*(?:[A-Z][a-z]{2,8}\s+)?\d{1,2})?,\s*(20\d{2})")


def _range_start_iso(raw: str) -> tuple[str, str]:
    m = _RANGE_START_RX.search(raw or "")
    if m:
        try:
            dt = dateparser.parse(f"{m.group(1)} {m.group(2)}, {m.group(3)}")
            return dt.strftime("%Y-%m-%d"), m.group(0)
        except (ValueError, OverflowError):
            pass
    return parse_date_iso(raw)


class TourismTodayScraper(BaseScraper):
    name = "tourismtoday"
    BASE = "https://www.tourismtoday.com"

    def scrape(self) -> list[Event]:
        island = str(self.params.get("island", "All"))
        events: list[Event] = []
        for page in range(0, self.max_pages):
            url = f"{self.BASE}/events?island={island}&page={page}"
            soup = self.engine.soup(url, referer=self.BASE)
            if soup is None:
                break
            self.status.pages_fetched += 1
            found: list[Event] = []
            for row in soup.select(".views-row"):
                a = row.select_one(".teaser-title a[href], h3 a[href*='/events/']")
                if not a:   # fall back to any text-bearing link (the first is often the image)
                    a = next((x for x in row.select("a[href*='/events/']")
                              if clean_text(x.get_text(" "))), None)
                if not a:
                    continue
                title = clean_text(a.get_text(" "))
                if len(title) < 3:
                    continue
                date_el = row.select_one(".teaser-date")
                raw = clean_text(date_el.get_text(" ")) if date_el else clean_text(row.get_text(" "))
                iso, _ = _range_start_iso(raw)
                body = row.select_one(".teaser-content")
                ev = Event(name=title[:200], date=iso, raw_date=raw,
                           source_url=urljoin(self.BASE, a["href"]),
                           source_name=self.name,
                           description=clean_text(body.get_text(" "))[:600] if body else "")
                found.append(ev)
            known = {e.source_url for e in events}
            new = [e for e in found if e.source_url not in known]
            if not new:
                break
            events.extend(new)
        events = dedupe_by_url(events)
        self._enrich(events)
        for ev in events:
            ev.category = ev.category or infer_category(ev.name, ev.description)
        return events

    def _enrich(self, events: list[Event]) -> None:
        if not self.fetch_details:
            return
        visited = 0
        for ev in events:
            if visited >= self.detail_cap:
                break
            soup = self.engine.soup(ev.source_url, referer=self.BASE)
            visited += 1
            if soup is None:
                continue

            def field(cls: str) -> str:
                node = soup.select_one(f".field--name-{cls} .field__item, .field--name-{cls}")
                if not node:
                    return ""
                text = clean_text(node.get_text(" "))
                return re.sub(r"^(Venue|Address|Date|Organization / Contact|Website)\s*",
                              "", text, flags=re.IGNORECASE).strip()

            venue = field("field-event-venue")
            address = field("field-event-address")
            island = field("field-event-island")
            seen_bits: dict[str, str] = {}
            for bit in (venue, address, island):
                if bit and bit.lower() not in seen_bits:
                    seen_bits[bit.lower()] = bit
            ev.venue = ", ".join(seen_bits.values())
            date_text = field("field-date")
            if date_text:
                iso, raw = _range_start_iso(date_text)
                ev.date = ev.date or iso
                ev.time = ev.time or parse_time(date_text)
            cat = field("field-event-category")
            ev.category = infer_category(cat, ev.name, ev.description)
            body = soup.select_one(".field--name-body")
            body_text = clean_text(body.get_text(" ")) if body else ""
            if not ev.description:
                ev.description = body_text[:600]
            # Price only from the event body: the site footer says "Toll-Free"
            ev.price = ev.price or parse_price(body_text)


# -----------------------------------------------------------------------------
# 14. NASSAU PARADISE ISLAND  (Promotion Board calendar, Drupal, server-
#     rendered <article class="event card"> — resort activities, culinary,
#     sporting and cultural dates on New Providence.)
# -----------------------------------------------------------------------------

class NassauParadiseIslandScraper(BaseScraper):
    name = "nassauparadiseisland"
    BASE = "https://www.nassauparadiseisland.com"
    URL = "https://www.nassauparadiseisland.com/experiences/calendar-of-events"

    def scrape(self) -> list[Event]:
        soup = self.engine.soup(self.URL, referer=self.BASE)
        if soup is None:
            return []
        self.status.pages_fetched = 1
        events: list[Event] = []
        for art in soup.select("article.event"):
            heading = art.select_one("h4")
            if not heading:
                continue
            title = clean_text(heading.get_text(" "))
            if len(title) < 3:
                continue
            date_div = art.select_one(".date")
            spans = [clean_text(s.get_text(" ")) for s in date_div.select("span")] if date_div else []
            raw = ""
            if len(spans) >= 4:
                raw = f"{spans[0]} {spans[1]} - {spans[2]} {spans[3]}"
            elif len(spans) >= 2:
                raw = f"{spans[0]} {spans[1]}"
            iso, _ = span_dates(raw)
            time_el = art.select_one(".time")
            if not iso and time_el:
                iso = _weekday_fallback(time_el.get_text(" "))
            loc = art.select_one(".location")
            body = art.select_one(".body")
            tag = art.select_one(".tagline")
            link = art.select_one(".links a[href]")
            venue = clean_text(loc.get_text(" ")) if loc else ""
            if venue and "nassau" not in venue.lower() and "paradise island" not in venue.lower():
                venue = f"{venue}, Nassau"
            ev = Event(
                name=title[:200], date=iso, raw_date=raw,
                time=parse_time(time_el.get_text(" ")) if time_el else "",
                venue=venue or "Nassau & Paradise Island",
                source_url=(link["href"] if link else urljoin(self.BASE, art.get("about") or self.URL)),
                source_name=self.name,
                description=clean_text(body.get_text(" "))[:600] if body else "",
            )
            ev.category = infer_category(ev.name, clean_text(tag.get_text(" ")) if tag else "",
                                         ev.description)
            events.append(ev)
        return _dedupe_name_date(events)


# -----------------------------------------------------------------------------
# 15. ATLANTIS PARADISE ISLAND  (Nuxt, server-rendered event cards: headline,
#     weekday date without year, time span, venue row.)
# -----------------------------------------------------------------------------

_WEEKDAY_DATE_RX = re.compile(
    r"\b(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day,?\s+"
    r"(?:January|February|March|April|May|June|July|August|September|October|"
    r"November|December)\s+\d{1,2}(?:,\s*20\d{2})?", re.IGNORECASE)


class AtlantisScraper(BaseScraper):
    name = "atlantis"
    BASE = "https://www.atlantisbahamas.com"
    URL = "https://www.atlantisbahamas.com/events"

    def scrape(self) -> list[Event]:
        resp = self.engine.get(self.URL, referer=self.BASE)
        if resp is None:
            return []
        self.status.pages_fetched = 1
        soup = make_soup(resp.text)
        events: list[Event] = []
        for head in soup.select("div[class*='headline-3']"):
            title = clean_text(head.get_text(" "))
            if len(title) < 3:
                continue
            card = head.parent
            for _ in range(3):
                if card is None or len(clean_text(card.get_text(" "))) > len(title) + 12:
                    break
                card = card.parent
            if card is None:
                continue
            rows = [clean_text(r.get_text(" ")) for r in card.select("div.flex.items-center")]
            text = " ".join(rows) or clean_text(card.get_text(" "))
            m = _WEEKDAY_DATE_RX.search(text)
            iso, raw = span_dates(m.group(0)) if m else ("", "")
            time_txt = parse_time(text)
            venue_rows = [r for r in rows
                          if r and not _WEEKDAY_DATE_RX.search(r) and not parse_time(r)]
            venue = venue_rows[0] if venue_rows else ""
            link = head.find_parent("a", href=True) or card.find("a", href=True)
            outer = card
            for _ in range(4):
                if link is not None or outer is None:
                    break
                outer = outer.parent
                link = outer.find("a", href=True) if outer is not None else None
            url = urljoin(self.BASE, link["href"]) if link else self.URL
            ev = Event(name=title[:200], date=iso, raw_date=raw, time=time_txt,
                       venue=(f"{venue}, Atlantis Paradise Island" if venue and
                              "atlantis" not in venue.lower() else venue or "Atlantis Paradise Island"),
                       source_url=url, source_name=self.name)
            ev.price = parse_price(text)
            ev.category = infer_category(ev.name, text)
            events.append(ev)
        return _dedupe_name_date(events)


# -----------------------------------------------------------------------------
# 16. BAHA MAR  (WordPress special-events page: callout cards with a headline,
#     description, "October 21 – 25"-style date span and a Learn More link.)
# -----------------------------------------------------------------------------

class BahaMarScraper(BaseScraper):
    name = "bahamar"
    BASE = "https://bahamar.com"
    URL = "https://bahamar.com/special-events/"

    def scrape(self) -> list[Event]:
        soup = self.engine.soup(self.URL, referer=self.BASE)
        if soup is None:
            return []
        self.status.pages_fetched = 1
        events: list[Event] = []
        for card in soup.select(".callout-text-container"):
            head = card.select_one(".cal-healdine, .cal-headline, h3, h4")
            if not head:
                continue
            title = clean_text(head.get_text(" "))
            if len(title) < 3:
                continue
            date_el = card.select_one(".date")
            raw = clean_text(date_el.get_text(" ")) if date_el else ""
            iso, _ = span_dates(raw)
            if not iso:
                iso = _weekday_fallback(raw)
            desc = card.select_one(".description")
            link = card.select_one("a[href]")
            text = clean_text(card.get_text(" "))
            ev = Event(name=title[:200], date=iso, raw_date=raw,
                       time=parse_time(raw) or parse_time(text),
                       venue="Baha Mar, Cable Beach, Nassau",
                       source_url=urljoin(self.BASE, link["href"]) if link else self.URL,
                       source_name=self.name,
                       description=clean_text(desc.get_text(" "))[:600] if desc else "")
            ev.category = infer_category(ev.name, ev.description)
            events.append(ev)
        return _dedupe_name_date(events)


# -----------------------------------------------------------------------------
# 17. TIKKETS  (Bahamas ticketing start-up; clean public JSON at /api/events
#     with ISO start/end, venue, city, price, category, slug.)
# -----------------------------------------------------------------------------

class TikketsScraper(BaseScraper):
    name = "tikkets"
    BASE = "https://bahamas.tikkets.com"
    API = "https://bahamas.tikkets.com/api/events"
    EVENT_URL = "https://bahamas.tikkets.com/events/{slug}"

    def scrape(self) -> list[Event]:
        # One deployment per country: bahamas / jamaica / trinidad / guyana
        base = str(self.params.get("base") or self.BASE).rstrip("/")
        self.BASE, self.API = base, f"{base}/api/events"
        self.EVENT_URL = f"{base}/events/{{slug}}"
        payload = self.engine.get(self.API, referer=self.BASE, as_json=True)
        if not payload:
            return []
        self.status.pages_fetched = 1
        records = payload.get("data") if isinstance(payload, dict) else payload
        city = str(self.params.get("city") or "").lower()   # e.g. "freeport"
        events: list[Event] = []
        for d in records or []:
            if not isinstance(d, dict):
                continue
            if city and city not in f"{d.get('city', '')} {d.get('location', '')}".lower():
                continue
            ev = event_from_mined_dict(d, self.name, self.BASE)
            ev.time = clean_text(d.get("time")) or ev.time
            if d.get("end_date") and ev.time and " - " not in ev.time:
                try:
                    end = dateparser.parse(str(d["end_date"]))
                    if end and (end.hour or end.minute):
                        ev.time = f"{ev.time} - {end.strftime('%I:%M %p').lstrip('0')}"
                except (ValueError, OverflowError):
                    pass
            if d.get("price") in (None, 0, "0", "0.00"):
                ev.price = ""
            elif d.get("price"):
                ev.price = parse_price(f"${d['price']}")
            ev.venue = ", ".join(dict.fromkeys(
                b for b in (clean_text(d.get("venue_name")), clean_text(d.get("city")),
                            clean_text(d.get("country"))) if b)) or ev.venue
            slug = clean_text(d.get("slug"))
            ev.source_url = self.EVENT_URL.format(slug=slug) if slug else self.BASE
            events.append(ev)
        return _dedupe_name_date(events)


# =============================================================================
# CARIBBEAN-WIDE SOURCES  (added 2026-09-25 — see docs/SOURCES_CARIBBEAN.md)
#
# Two kinds of adapter live here:
#   * generic, config-driven readers (tribe, wp-posts, jsonld) that a market
#     file points at a site with `base` / `urls` params — no code per island;
#   * regional platforms that list many countries at once (TriniJungleJuice,
#     Caribtix, Ticketpal, Island E-Tickets, TicketsPlus, Beats To Rap On).
#     Each record is kept for a market only if it passes `keep_for_market`:
#     coordinates inside the market radius when the source has them, else the
#     market file's `countries` / `cities` substring filters.
# =============================================================================

_TZ_FALLBACK_HOURS = {
    "America/Jamaica": -5, "America/Cayman": -5, "America/Panama": -5,
    "America/Port_of_Spain": -4, "America/Barbados": -4, "America/Antigua": -4,
    "America/St_Lucia": -4, "America/Grenada": -4, "America/St_Kitts": -4,
    "America/Dominica": -4, "America/St_Vincent": -4, "America/Aruba": -4,
    "America/Curacao": -4, "America/Kralendijk": -4, "America/Lower_Princes": -4,
    "America/Guyana": -4, "America/Santo_Domingo": -4, "America/Puerto_Rico": -4,
    "America/St_Thomas": -4, "America/Tortola": -4, "America/Montserrat": -4,
    "America/Anguilla": -4, "Atlantic/Bermuda": -3, "America/Nassau": -4,
    "America/Grand_Turk": -4, "America/New_York": -4, "America/Belize": -6,
    "America/Port-au-Prince": -4, "America/Havana": -4,
}


def _to_local(dt: datetime, tz_name: str) -> datetime:
    """Convert an aware/UTC datetime to the venue's local time. Falls back to a
    fixed offset table when the OS has no zoneinfo database."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    try:
        from zoneinfo import ZoneInfo  # noqa: WPS433 — stdlib, may lack tzdata
        return dt.astimezone(ZoneInfo(tz_name))
    except Exception:  # noqa: BLE001 — missing tzdata on Windows
        hours = _TZ_FALLBACK_HOURS.get(tz_name, -4)
        return dt.astimezone(timezone(timedelta(hours=hours)))


def market_now() -> datetime:
    """Wall-clock time (naive) in the market being scraped. The runner's clock
    is UTC: at the 00:00 UTC run it is already "tomorrow" in Nassau, and a
    naive datetime.now() dropped tonight's events from the feed."""
    return _to_local(datetime.now(timezone.utc), FEED_TZ).replace(tzinfo=None)


def _plus_year(d: datetime) -> datetime:
    """Same day next year; 29 Feb becomes 28 Feb instead of raising."""
    try:
        return d.replace(year=d.year + 1)
    except ValueError:
        return d.replace(year=d.year + 1, day=28)


def _iso_local(value: str, tz_name: str) -> tuple[str, str, Optional[datetime]]:
    """ISO timestamp -> (date, time_label, local_dt) in the venue zone."""
    if not value:
        return "", "", None
    try:
        dt = dateparser.parse(str(value))
    except (ValueError, OverflowError):
        return "", "", None
    if dt is None:
        return "", "", None
    if dt.tzinfo is not None:
        dt = _to_local(dt, tz_name)
    label = dt.strftime("%I:%M %p").lstrip("0") if (dt.hour or dt.minute) else ""
    return dt.strftime("%Y-%m-%d"), label, dt


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    import math
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def keep_for_market(ev: Event, market: Market, params: dict,
                    country_text: str = "", city_text: str = "") -> bool:
    """Multi-country sources: keep a record for this market when its
    coordinates fall inside the market radius (x1.5 slack), or — without
    coordinates — when the market file's `countries` / `cities` substrings
    match the record's country / city / venue text; `exclude_title` is a
    regex that drops records by name. No filters = keep. The exclusions run
    first: they hold for geolocated records too."""
    exclude = [str(c).lower() for c in (params.get("exclude") or [])]
    blob = f"{country_text} {city_text} {ev.venue} {ev.country_text}".lower()
    if exclude and any(c in blob for c in exclude):
        return False        # "Trinidad and Tobago" must not drag Tobago into Port of Spain
    title_rx = params.get("exclude_title")
    if title_rx and re.search(str(title_rx), ev.name or "", re.I):
        return False        # an organisation's internal calendar (Rotary committee meetings) is not a listing
    if ev.lat is not None and ev.lng is not None and market is not None:
        try:
            return _haversine_km(float(ev.lat), float(ev.lng),
                                 market.lat, market.lng) <= market.radius_km * 1.5
        except (TypeError, ValueError):
            pass
    countries = [str(c).lower() for c in (params.get("countries") or [])]
    cities = [str(c).lower() for c in (params.get("cities") or [])]
    # A source that states the country as an ISO code ("CA", "BM") is matched
    # on the code alone — two letters must never be substring-matched.
    code_ok = (market is not None and ev.country_text.strip().lower() == market.country.lower())
    if countries and not (code_ok or any(c in blob for c in countries if len(c) > 2)):
        return False
    if cities and not any(c in blob for c in cities):
        return False
    return True


def _flight_blob(html_text: str) -> str:
    """Join a Next.js App-Router flight payload (self.__next_f.push chunks)
    back into one decoded string so embedded JSON can be regexed."""
    chunks = re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', html_text, re.S)
    out = []
    for c in chunks:
        try:
            out.append(json.loads('"' + c + '"'))
        except ValueError:
            continue
    return "".join(out)


# -----------------------------------------------------------------------------
# G1. TRIBE  (WordPress "The Events Calendar" REST — puregrenada.com,
#     visitmontserrat.com, bonaireisland.com, bahamascarnival.com, …)
# -----------------------------------------------------------------------------

class TribeEventsScraper(BaseScraper):
    name = "tribe"

    def scrape(self) -> list[Event]:
        base = str(self.params.get("base", "")).rstrip("/")
        if not base:
            self.status.note = "params.base required (site root)"
            return []
        start = market_now().strftime("%Y-%m-%d")
        events: list[Event] = []
        for page in range(1, self.max_pages + 1):
            url = (f"{base}/wp-json/tribe/events/v1/events?per_page=50&page={page}"
                   f"&start_date={start}&status=publish")
            payload = self.engine.get(url, referer=base, as_json=True, quiet=page > 1)
            if not isinstance(payload, dict):
                break
            self.status.pages_fetched += 1
            for r in payload.get("events") or []:
                if isinstance(r, dict):
                    events.append(self._event(r))
            if page >= int(payload.get("total_pages") or 1):
                break
        kept = []
        for ev in _dedupe_name_date(events):
            if keep_for_market(ev, self.market, self.params, ev.venue):
                kept.append(ev)
        return kept

    def _event(self, r: dict) -> Event:
        ev = Event(source_name=self.name, name=strip_html(r.get("title") or "")[:200])
        start = str(r.get("start_date") or "")
        end = str(r.get("end_date") or "")
        ev.date, ev.raw_date = parse_date_iso(start)
        if not r.get("all_day"):
            try:
                sdt = local_wall(dateparser.parse(start))
                edt = local_wall(dateparser.parse(end)) if end else None
                if sdt and _ZONED_ISO_RX.match(start.strip()):
                    ev.date = sdt.strftime("%Y-%m-%d")
                if sdt and (sdt.hour or sdt.minute):
                    ev.time = sdt.strftime("%I:%M %p").lstrip("0")
                    if edt and edt.date() == sdt.date() and (edt.hour or edt.minute):
                        ev.time += " - " + edt.strftime("%I:%M %p").lstrip("0")
            except (ValueError, OverflowError):
                pass
        if end and ev.date:
            ev.end_date = run_end(ev.date, parse_date_iso(end)[0],
                                  None if r.get("all_day") else _hour_of(end))
        venue = r.get("venue")
        if isinstance(venue, dict):
            bits = [clean_text(venue.get(k)) for k in ("venue", "address", "city", "country")]
            seen: dict[str, str] = {}
            for b in bits:
                if b and b.lower() not in seen:
                    seen[b.lower()] = b
            ev.venue = ", ".join(seen.values())
            try:
                if venue.get("geo_lat") and venue.get("geo_lng"):
                    ev.lat, ev.lng = float(venue["geo_lat"]), float(venue["geo_lng"])
            except (TypeError, ValueError):
                pass
        cost = clean_text(r.get("cost"))
        ev.price = parse_price(cost) or ("Free" if cost.lower() == "free" else "")
        ev.source_url = clean_text(r.get("url") or r.get("website") or "")
        ev.description = strip_html(r.get("excerpt") or r.get("description") or "")[:600]
        cats = " ".join(clean_text(c.get("name")) for c in (r.get("categories") or [])
                        if isinstance(c, dict))
        ev.category = infer_category(ev.name, cats, ev.description)
        return ev


# -----------------------------------------------------------------------------
# G2. WP-POSTS  (WordPress REST custom post types that carry a start date in
#     meta/ACF — visitantiguabarbuda.com `events_festivals` (_piecal_*),
#     discoversvg.com `events`. Falls back to the first date in the text.)
# -----------------------------------------------------------------------------

class WpPostsScraper(BaseScraper):
    """`wp-posts`: any WordPress event post type over the core REST API.
    Dates come from exposed meta (`date_keys`), else the title / body. Modern
    Events Calendar (`mec-events`, bahtcianglican.org) keeps its dates in
    hidden meta and renders them only on the single page, so those posts get
    a detail visit (own cap `mec_detail_cap`, default 30, newest posts first,
    posts older than `mec_max_post_age_days` = 400 skipped) that reads
    `.mec-start-date-label` / `.mec-single-event-time` / `-location`."""
    name = "wp-posts"
    DATE_KEYS = ("_piecal_start_date", "_EventStartDate", "event_start_date",
                 "start_date", "event_date", "date", "_event_start")
    VENUE_KEYS = ("venue", "location", "event_venue", "event_location",
                  "_EventVenue", "_piecal_location")

    def scrape(self) -> list[Event]:
        base = str(self.params.get("base", "")).rstrip("/")
        ptype = str(self.params.get("type", "events")).strip("/")
        if not base:
            self.status.note = "params.base required (site root)"
            return []
        date_keys = list(self.params.get("date_keys") or self.DATE_KEYS)
        venue_keys = list(self.params.get("venue_keys") or self.VENUE_KEYS)
        events: list[Event] = []
        for page in range(1, self.max_pages + 1):
            url = f"{base}/wp-json/wp/v2/{ptype}?per_page=100&page={page}&orderby=date&order=desc"
            resp = self.engine.get(url, referer=base, quiet=page > 1)
            if resp is None:
                break
            text = resp.text
            start = text.find("[{")
            if start < 0:
                break
            try:
                records = json.loads(text[start:])
            except ValueError:
                break
            self.status.pages_fetched += 1
            if not isinstance(records, list) or not records:
                break
            for r in records:
                if isinstance(r, dict):
                    events.append(self._event(r, date_keys, venue_keys))
            if len(records) < 100:
                break
        self._enrich_mec(events)
        return [e for e in _dedupe_name_date(events)
                if keep_for_market(e, self.market, self.params, ev_country(e, self.params))]

    def _enrich_mec(self, events: list[Event]) -> None:
        undated = [e for e in events if e.source_url and not e.date and getattr(e, "_mec", False)]
        if not undated:
            return
        cap = int(self.params.get("mec_detail_cap", 30))
        max_age = int(self.params.get("mec_max_post_age_days", 400))
        cutoff = (datetime.now() - timedelta(days=max_age)).strftime("%Y-%m-%d")
        visited = 0
        for ev in undated:
            if visited >= cap:
                break
            if getattr(ev, "_posted", "") and ev._posted < cutoff:
                continue
            soup = self.engine.soup(ev.source_url)
            visited += 1
            if soup is None:
                continue
            self.status.pages_fetched += 1
            label = soup.select_one(".mec-single-event-date .mec-start-date-label, .mec-start-date-label")
            if label:
                ev.date, ev.raw_date = parse_date_iso(clean_text(label.get_text(" ")))
            if not ev.date:
                ld = extract_json_ld_events(soup)
                if ld:
                    ev.date, ev.raw_date = parse_date_iso(str(ld[0].get("startDate") or ""))
            tnode = soup.select_one(".mec-single-event-time .mec-events-abbr, .mec-single-event-time")
            if tnode and not ev.time:
                ev.time = parse_time(clean_text(tnode.get_text(" ")))
            lnode = soup.select_one(".mec-single-event-location dd, .mec-single-event-location")
            if lnode:
                loc = clean_text(lnode.get_text(" "))
                loc = re.sub(r"^(location|venue)\s*", "", loc, flags=re.I).strip()
                if loc and (not ev.venue or ev.venue == clean_text(self.params.get("venue_default") or "")):
                    ev.venue = loc[:160]
            if not ev.description:
                meta = soup.find("meta", attrs={"name": "description"})
                if meta and meta.get("content"):
                    ev.description = clean_text(meta["content"])[:600]

    def _event(self, r: dict, date_keys: list[str], venue_keys: list[str]) -> Event:
        title = r.get("title")
        ev = Event(source_name=self.name,
                   name=strip_html(title.get("rendered") if isinstance(title, dict) else title or "")[:200])
        meta = {}
        for holder in ("meta", "acf"):
            h = r.get(holder)
            if isinstance(h, dict):
                meta.update({k: v for k, v in h.items() if v not in (None, "", [], {})})
        for k in date_keys:
            if meta.get(k):
                raw = str(meta[k])
                ev.date, ev.raw_date = parse_date_iso(raw)
                if ev.date:
                    t = parse_time(raw)
                    if not t and "T" in raw:
                        t = _fmt_24h(raw.split("T", 1)[1][:5])
                    ev.time = t
                    break
        excerpt = r.get("excerpt", {})
        content = r.get("content", {})
        body = strip_html((excerpt.get("rendered") if isinstance(excerpt, dict) else "") or "") \
            or strip_html((content.get("rendered") if isinstance(content, dict) else "") or "")
        if not ev.date:
            ev.date, ev.raw_date = parse_date_iso(ev.name + " " + body[:1500])
        ev.time = ev.time or parse_time(body[:1500])
        for k in venue_keys:
            if meta.get(k) and isinstance(meta[k], (str, int, float)):
                ev.venue = clean_text(str(meta[k]))
                break
        ev.venue = ev.venue or clean_text(self.params.get("venue_default") or "")
        ev.price = parse_price(body[:1500])
        ev.source_url = clean_text(r.get("link") or "")
        ev.description = body[:600]
        ev.category = infer_category(ev.name, ev.description)
        if "mec_category" in r or str(r.get("type") or "").startswith("mec-"):
            ev._mec = True                                   # noqa: SLF001 (reader-private marker)
            ev._posted = str(r.get("date") or "")[:10]
        return ev


def ev_country(ev: Event, params: dict) -> str:
    return str(params.get("country") or "")


# -----------------------------------------------------------------------------
# G3. JSON-LD  (any page that embeds schema.org Event nodes, including
#     ItemList wrappers — visitcaymanislands.com/en-us/events, …)
# -----------------------------------------------------------------------------

class JsonLdPagesScraper(BaseScraper):
    name = "jsonld"

    def scrape(self) -> list[Event]:
        urls = [str(u) for u in (self.params.get("urls") or []) if u]
        if not urls:
            self.status.note = "params.urls required"
            return []
        events: list[Event] = []
        for url in urls[: self.max_pages]:
            soup = self.engine.soup(url)
            if soup is None:
                continue
            self.status.pages_fetched += 1
            venue_default = clean_text(self.params.get("venue_default") or "")
            for node in self._nodes(soup):
                ev = event_from_json_ld(node, self.name, url)
                if ev.name:
                    ev.venue = ev.venue or venue_default
                    events.append(ev)
        return [e for e in _dedupe_name_date(events)
                if keep_for_market(e, self.market, self.params, e.venue)]

    @staticmethod
    def _nodes(soup: BeautifulSoup) -> list[dict]:
        found = extract_json_ld_events(soup)
        if found:
            return found
        out: list[dict] = []

        def walk(obj) -> None:
            if isinstance(obj, dict):
                if str(obj.get("@type", "")).lower().endswith("event"):
                    out.append(obj)
                for v in obj.values():
                    walk(v)
            elif isinstance(obj, list):
                for v in obj:
                    walk(v)

        for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
            try:
                walk(json.loads(tag.string or ""))
            except (ValueError, TypeError):
                continue
        return out


# -----------------------------------------------------------------------------
# R1. TRINI JUNGLE JUICE  (region-wide fete/carnival calendar; the Next.js
#     site reads a public Laravel API with venue coordinates and timezone.)
# -----------------------------------------------------------------------------

class TriniJungleJuiceScraper(BaseScraper):
    name = "trinijunglejuice"
    API_BASE = "https://staging.trinijunglejuice.com/api"   # what the live site calls
    SITE = "https://trinijunglejuice.com"

    def scrape(self) -> list[Event]:
        api = str(self.params.get("api_base") or self.API_BASE).rstrip("/")
        events: list[Event] = []
        page = 1
        while page <= self.max_pages:
            url = (f"{api}/events?page={page}&items=100&type=all"
                   f"&orderDirection=asc&timestamped=true")
            resp = self.engine.get(url, referer=f"{self.SITE}/events", quiet=page > 1)
            if resp is None:
                break
            try:
                payload = resp.json()
            except ValueError:
                break
            self.status.pages_fetched += 1
            groups = payload.get("events") or payload.get("data") or []
            for g in groups:
                recs = g.get("events") if isinstance(g, dict) and "events" in g else [g]
                for r in recs or []:
                    if isinstance(r, dict) and r.get("title"):
                        events.append(self._event(r))
            if page >= int(payload.get("last_page") or 1):
                break
            page += 1
        return [e for e in _dedupe_name_date(events)
                if keep_for_market(e, self.market, self.params,
                                   getattr(e, "_country", ""), getattr(e, "_city", ""))]

    def _event(self, r: dict) -> Event:
        loc = r.get("location") or {}
        tz_name = clean_text(loc.get("timezone")) or self.market.tz
        ev = Event(source_name=self.name, name=strip_html(r.get("title") or "")[:200])
        ev.date, start_label, sdt = _iso_local(str(r.get("start_datetime") or ""), tz_name)
        ev.raw_date = str(r.get("start_datetime") or "")
        _, end_label, edt = _iso_local(str(r.get("end_datetime") or ""), tz_name)
        if r.get("is_whole_day_event"):
            ev.time = ""
        else:
            ev.time = start_label
            if end_label and sdt and edt and (edt - sdt) <= timedelta(hours=18):
                ev.time = f"{start_label} - {end_label}" if start_label else ""
        bits = [clean_text(loc.get("address")), clean_text(loc.get("city")),
                clean_text(loc.get("country"))]
        seen: dict[str, str] = {}
        for b in bits:
            if b and b.lower() not in seen and not any(b.lower() in s for s in seen):
                seen[b.lower()] = b
        ev.venue = ", ".join(seen.values())
        try:
            if loc.get("latitude") and loc.get("longitude"):
                ev.lat, ev.lng = float(loc["latitude"]), float(loc["longitude"])
        except (TypeError, ValueError):
            pass
        cost = str(r.get("cost_per_person") or "").strip()
        try:
            ev.price = f"${float(cost):,.2f}" if cost and float(cost) > 0 else ""
        except ValueError:
            ev.price = parse_price(cost)
        slug = clean_text(r.get("slug"))
        ev.source_url = f"{self.SITE}/events/{slug}" if slug else self.SITE
        ev.description = strip_html(r.get("description") or "")[:600]
        cats = " ".join(clean_text(c.get("title")) for c in (r.get("event_categories") or [])
                        if isinstance(c, dict))
        tags = " ".join(clean_text(t.get("name")) for t in (r.get("tags") or []) if isinstance(t, dict))
        ev.category = infer_category(ev.name, cats, tags, ev.description)
        ev._country = clean_text(loc.get("country"))   # type: ignore[attr-defined]
        ev._city = clean_text(loc.get("city"))         # type: ignore[attr-defined]
        return ev


# -----------------------------------------------------------------------------
# R2. CARIBTIX  (Jamaica-centred ticketing, also Bahamas / TCI / South
#     Florida. The home page is a Next.js flight payload carrying every
#     listed event with venue coordinates, UTC times and prices.)
# -----------------------------------------------------------------------------

class CaribtixScraper(BaseScraper):
    name = "caribtix"
    BASE = "https://www.caribtix.com"
    _HEAD_RX = re.compile(r'"id":(\d+),"title":"((?:[^"\\]|\\.)*)"')

    def scrape(self) -> list[Event]:
        resp = self.engine.get(self.BASE + "/", referer=self.BASE)
        if resp is None:
            return []
        self.status.pages_fetched = 1
        blob = _flight_blob(resp.text)
        if "startDateTime" not in blob:
            self.status.note = "no flight payload with events"
            return []
        events: list[Event] = []
        heads = list(self._HEAD_RX.finditer(blob))
        for idx, m in enumerate(heads):
            end = heads[idx + 1].start() if idx + 1 < len(heads) else len(blob)
            seg = blob[m.start():end]
            if '"startDateTime"' not in seg:
                continue

            def grab(key: str) -> str:
                mm = re.search(r'"%s":"((?:[^"\\]|\\.)*)"' % re.escape(key), seg)
                return json.loads('"' + mm.group(1) + '"') if mm else ""

            def num(key: str) -> Optional[float]:
                mm = re.search(r'"%s":(-?\d+(?:\.\d+)?)' % re.escape(key), seg)
                return float(mm.group(1)) if mm else None

            title = json.loads('"' + m.group(2) + '"')
            tz_name = grab("eventTimezone") or self.market.tz
            ev = Event(source_name=self.name, name=clean_text(title)[:200])
            ev.date, start_label, sdt = _iso_local(grab("startDateTime"), tz_name)
            ev.raw_date = grab("startDateTime")
            _, end_label, edt = _iso_local(grab("endDateTime"), tz_name)
            ev.time = start_label
            if end_label and sdt and edt and (edt - sdt) <= timedelta(hours=18):
                ev.time = f"{start_label} - {end_label}"
            venue = grab("venueName") or grab("name")
            city, country = grab("city"), grab("country")
            addr = grab("formattedAddress")
            seen: dict[str, str] = {}
            for b in (venue, city, country):
                if b and b.lower() not in seen:
                    seen[b.lower()] = b
            ev.venue = ", ".join(seen.values()) or addr
            ev.lat, ev.lng = num("lat"), num("lng")
            price = num("minPrice")
            cur = grab("currencyCode")
            if price and price > 0:
                ev.price = f"${price:,.2f}" if cur in ("USD", "", None) else f"${price:,.2f} {cur}"
            ev.source_url = grab("buyUrl") or f"{self.BASE}/event/{grab('slug')}"
            ev.category = infer_category(ev.name)
            ev._country, ev._city = country, city   # type: ignore[attr-defined]
            events.append(ev)
        return [e for e in _dedupe_name_date(events)
                if keep_for_market(e, self.market, self.params,
                                   getattr(e, "_country", ""), getattr(e, "_city", ""))]


# -----------------------------------------------------------------------------
# R3. TICKETPAL  (Eastern Caribbean box office: secure.ticketpal.com lists
#     Barbados / SVG / Dominica / Grenada … ; secure.ticketpaljamaica.com is
#     the Jamaica spin-off. Server-rendered `.singleEvent` rows.)
# -----------------------------------------------------------------------------

class TicketpalScraper(BaseScraper):
    name = "ticketpal"
    BASE = "https://secure.ticketpal.com"

    def scrape(self) -> list[Event]:
        base = str(self.params.get("base") or self.BASE).rstrip("/")
        soup = self.engine.soup(base + "/", referer=base)
        if soup is None:
            return []
        self.status.pages_fetched = 1
        events: list[Event] = []
        for row in soup.select(".singleEvent"):
            a = row.select_one(".eventTitle a[href]")
            if not a:
                continue
            title = clean_text(a.get_text(" "))
            date_el = row.select_one(".eventDate")
            date_text = clean_text(date_el.get_text(" ")) if date_el else ""
            price_el = row.select_one(".priceRangeBlock")
            where_el = row.select_one(".eventShortDescription")
            where = clean_text(where_el.get_text(" ")) if where_el else ""
            iso, raw = parse_date_iso(date_text)
            if not iso and row.get("data-start-date"):
                try:
                    iso = datetime.fromtimestamp(int(row["data-start-date"]), tz=timezone.utc).strftime("%Y-%m-%d")
                    raw = row["data-start-date"]
                except (ValueError, OverflowError):
                    pass
            ev = Event(name=title[:200], date=iso, raw_date=raw or date_text,
                       time=parse_time(date_text),
                       price=parse_price(clean_text(price_el.get_text(" ")) if price_el else ""),
                       venue=where, source_url=urljoin(base, a["href"]),
                       source_name=self.name)
            ev.category = infer_category(ev.name)
            ev._country = where   # type: ignore[attr-defined]
            events.append(ev)
        events = [e for e in _dedupe_name_date(events)
                  if keep_for_market(e, self.market, self.params, getattr(e, "_country", ""))]
        self.enrich_from_detail_pages(events)
        return events


# -----------------------------------------------------------------------------
# R4. ISLAND E-TICKETS  (Trinidad-based promoter platform used across TT /
#     Barbados / Curaçao / Miami. The home list gives titles and links; each
#     event page carries a schema.org Event with dates and address.)
# -----------------------------------------------------------------------------

class IslandETicketsScraper(BaseScraper):
    name = "islandetickets"
    BASE = "https://islandetickets.com"
    DETAIL_CAP = 60      # the home list is ~300 links in date order

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.detail_cap = max(self.detail_cap, self.DETAIL_CAP)

    def scrape(self) -> list[Event]:
        soup = self.engine.soup(self.BASE + "/", referer=self.BASE)
        if soup is None:
            return []
        self.status.pages_fetched = 1
        stubs: list[Event] = []
        for a in soup.select("a.event-list-item[href]"):
            h = a.select_one("h5")
            title = clean_text(h.get_text(" ")) if h else clean_text(a.get_text(" "))
            if len(title) < 3:
                continue
            sec = a.select_one(".secondary")
            sec_text = clean_text(sec.get_text(" ")) if sec else ""
            venue = ""
            m = re.search(r"@\s*([^@]{2,80}?)\s*(?:\d{1,2}(?::\d{2})?\s*[ap]m|$)", sec_text, re.I)
            if m:
                venue = clean_text(m.group(1)).strip(" -|,")
            ev = Event(name=title[:200], venue=venue, time=parse_time(sec_text),
                       source_url=urljoin(self.BASE, a["href"]), source_name=self.name)
            stubs.append(ev)
        stubs = dedupe_by_url(stubs)
        events: list[Event] = []
        visited = 0
        for ev in stubs:
            if visited >= self.detail_cap:
                break
            page = self.engine.soup(ev.source_url, referer=self.BASE)
            visited += 1
            if page is None:
                continue
            # The site's ld+json block is broken by leaked PHP template code
            # inside "offers", so json.loads fails; pull the fields by regex.
            raw = " ".join((t.string or t.get_text() or "")
                           for t in page.find_all("script", attrs={"type": "application/ld+json"}))
            if '"startDate"' not in raw:
                continue

            def field(key: str, text: str = raw) -> str:
                m = re.search(r'"%s"\s*:\s*"((?:[^"\\]|\\.)*)"' % re.escape(key), text)
                try:
                    return clean_text(json.loads('"' + m.group(1) + '"')) if m else ""
                except ValueError:
                    return clean_text(m.group(1)) if m else ""

            loc_m = re.search(r'"location"\s*:\s*\{(.*?)\}', raw, re.S)
            loc_text = loc_m.group(1) if loc_m else ""
            place = field("name", loc_text)
            address = field("address", loc_text)
            ev.date, ev.raw_date = parse_date_iso(field("startDate"))
            start_dt = None
            try:
                start_dt = local_wall(dateparser.parse(field("startDate")))
                end_dt = local_wall(dateparser.parse(field("endDate"))) if field("endDate") else None
                if start_dt and _ZONED_ISO_RX.match(field("startDate").strip()):
                    ev.date = start_dt.strftime("%Y-%m-%d")
                if start_dt and (start_dt.hour or start_dt.minute):
                    ev.time = start_dt.strftime("%I:%M %p").lstrip("0")
                    if end_dt and (end_dt - start_dt) <= timedelta(hours=18) and (end_dt.hour or end_dt.minute):
                        ev.time += " - " + end_dt.strftime("%I:%M %p").lstrip("0")
            except (ValueError, OverflowError, TypeError):
                pass
            seen_bits: dict[str, str] = {}
            for b in (ev.venue, place, address):
                for part in b.split(","):        # "Barbados, Barbados" collapses
                    part = clean_text(part)
                    if part and part.lower() not in seen_bits:
                        seen_bits[part.lower()] = part
            ev.venue = ", ".join(seen_bits.values())
            price = field("price")
            ev.price = parse_price("$" + price) if price and price not in ("0", "0.00") else ""
            ev.description = strip_html(field("description"))[:600]
            ev.category = infer_category(ev.name, ev.description)
            country = f"{place} {address}"
            if keep_for_market(ev, self.market, self.params, country, ev.venue):
                events.append(ev)
        return events


# -----------------------------------------------------------------------------
# R5. TICKETSPLUS  (Cayman Islands box office, also Antigua / Barbados /
#     Grenada / Saint Lucia. Server-rendered hero slides on the home page.)
# -----------------------------------------------------------------------------

class TicketsPlusScraper(BaseScraper):
    name = "ticketsplus"
    BASE = "https://www.ticketsplus.ky"

    def scrape(self) -> list[Event]:
        soup = self.engine.soup(self.BASE + "/en", referer=self.BASE)
        if soup is None:
            return []
        self.status.pages_fetched = 1
        events: list[Event] = []
        seen_urls: set[str] = set()
        for a in soup.select("a[href^='/en/event/']"):
            url = urljoin(self.BASE, a["href"])
            if url in seen_urls:
                continue
            card = a
            for _ in range(5):
                if card.parent is None:
                    break
                card = card.parent
                if card.find(re.compile(r"^h[1-5]$")) and len(clean_text(card.get_text(" "))) > 30:
                    break
            text = clean_text(card.get_text(" "))
            head = card.find(re.compile(r"^h[1-4]$"))
            title = clean_text(head.get_text(" ")) if head else ""
            if len(title) < 3:
                continue
            venue = ""
            for h5 in card.find_all("h5"):
                t = clean_text(h5.get_text(" "))
                if h5.find("i", class_=re.compile("map")) or ("," in t and not parse_date_iso(t)[0]):
                    venue = t
                    break
            iso, raw = parse_date_iso(text)
            ev = Event(name=title[:200], date=iso, raw_date=raw, time=parse_time(text),
                       venue=venue, price=parse_price(text), source_url=url,
                       source_name=self.name)
            ev.category = infer_category(ev.name, text)
            seen_urls.add(url)
            events.append(ev)
        events = [e for e in events if keep_for_market(e, self.market, self.params, e.venue)]
        self.enrich_from_detail_pages(events)
        return events


# -----------------------------------------------------------------------------
# R6. BEATS TO RAP ON  (per-country concert/party listings with ISO dates and
#     Plus-Code addresses: /events/jm/, /events/tt/ have inventory.)
# -----------------------------------------------------------------------------

class BeatsToRapOnScraper(BaseScraper):
    name = "beatstorapon"
    BASE = "https://beatstorapon.com"

    def scrape(self) -> list[Event]:
        cc = str(self.params.get("cc") or self.market.country).lower()
        url = f"{self.BASE}/events/{cc}/"
        soup = self.engine.soup(url, referer=self.BASE)
        if soup is None:
            return []
        self.status.pages_fetched = 1
        events: list[Event] = []
        for a in soup.select("a.event-card[href]"):
            h = a.select_one("h3")
            title = clean_text(h.get_text(" ")) if h else ""
            if len(title) < 3:
                continue
            text = clean_text(a.get_text(" "))
            m = re.search(r"Date:\s*(20\d{2}-\d{2}-\d{2})", text)
            loc = re.search(r"Location:\s*(.+?)(?:\s{2,}|$)", text)
            venue = clean_text(loc.group(1)) if loc else ""
            venue = re.sub(r"^[A-Z0-9]{4,8}\+[A-Z0-9]{2,3},?\s*", "", venue)   # drop Plus Codes
            desc = ""
            paras = [clean_text(p.get_text(" ")) for p in a.select("p")]
            for p in paras:
                if not p.startswith(("Date:", "Location:")):
                    desc = p
                    break
            ev = Event(name=title[:200], date=m.group(1) if m else "",
                       raw_date=m.group(0) if m else "", time=parse_time(desc),
                       venue=venue, source_url=urljoin(self.BASE, a["href"]),
                       source_name=self.name, description=desc[:600])
            ev.category = infer_category(ev.name, desc)
            events.append(ev)
        return [e for e in _dedupe_name_date(events)
                if keep_for_market(e, self.market, self.params, "", e.venue)]


# -----------------------------------------------------------------------------
# 11. MANUAL EVENTS  (curated hand-entries: word-of-mouth / social-media-only
#     promotions that no indexable site lists yet. Edit manual_events.json.)
# -----------------------------------------------------------------------------

# -----------------------------------------------------------------------------
# GLOBAL API SOURCES (official, keyed; skip cleanly when the key is absent)
# -----------------------------------------------------------------------------

def _api_category(segment: str, genre: str, fallback_text: str) -> str:
    """Map Ticketmaster/SeatGeek taxonomy onto the 0 FOMO categories; keyword
    inference wins when it finds something specific (comedy, festival)."""
    inferred = infer_category(fallback_text)
    if inferred != DEFAULT_CATEGORY:
        return inferred
    seg, gen = segment.lower(), genre.lower()
    if "comedy" in gen or "comedy" in seg:
        return "Comedy"
    if "music" in seg or "concert" in seg:
        return "Festival" if "festival" in gen else "Concert / Live Music"
    if "sport" in seg:
        return "Sports & Fitness"
    if "theat" in seg or "arts" in seg or "dance" in gen or "opera" in gen:
        return "Arts & Theatre"
    if "family" in seg or "fair" in gen:
        return "Fair / Popup"
    return DEFAULT_CATEGORY


class TicketmasterScraper(BaseScraper):
    """Ticketmaster Discovery API v2 — free key, geo search, US/CA/UK/IE/EU/
    AU/NZ/MX coverage. Env TICKETMASTER_API_KEY; 5,000 calls/day default."""
    name = "ticketmaster"
    URL = "https://app.ticketmaster.com/discovery/v2/events.json"

    def scrape(self) -> list[Event]:
        key = os.environ.get("TICKETMASTER_API_KEY", "").strip()
        if not key:
            self.status.note = "skipped: TICKETMASTER_API_KEY not set"
            return []
        events: list[Event] = []
        radius = int(self.params.get("radius_km", self.market.radius_km))
        page, size = 0, 200
        while page < max(self.max_pages, 10):
            resp = self.engine.get(self.URL, params={
                "apikey": key,
                "latlong": f"{self.market.lat},{self.market.lng}",
                "radius": radius, "unit": "km",
                "size": size, "page": page, "sort": "date,asc",
                "startDateTime": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            })
            if resp is None:
                break
            self.status.pages_fetched += 1
            data = resp.json()
            items = (data.get("_embedded") or {}).get("events") or []
            for it in items:
                ev = self._to_event(it)
                if ev is not None:
                    events.append(ev)
            total_pages = int((data.get("page") or {}).get("totalPages") or 0)
            page += 1
            if page >= total_pages or not items:
                break
        return events

    def _to_event(self, it: dict) -> Optional[Event]:
        start = (it.get("dates") or {}).get("start") or {}
        date = str(start.get("localDate") or "")
        t = str(start.get("localTime") or "")
        venue = ((it.get("_embedded") or {}).get("venues") or [{}])[0]
        venue_name = clean_text(venue.get("name"))
        city = clean_text((venue.get("city") or {}).get("name"))
        loc = venue.get("location") or {}
        price = ""
        pr = (it.get("priceRanges") or [{}])[0]
        if pr.get("min") is not None:
            lo, hi = float(pr["min"]), float(pr.get("max") or pr["min"])
            price = f"${lo:.2f}" if hi <= lo else f"${lo:.2f} - ${hi:.2f}"
        cls = (it.get("classifications") or [{}])[0]
        seg = str((cls.get("segment") or {}).get("name") or "")
        gen = str((cls.get("genre") or {}).get("name") or "")
        name = clean_text(it.get("name"))
        desc = clean_text(it.get("info") or it.get("pleaseNote") or "")
        ev = Event(
            name=name[:200], date=date, raw_date=date,
            time=_fmt_24h(t) if t else "",
            venue=", ".join(x for x in (venue_name, city) if x),
            price=price,
            category=_api_category(seg, gen, f"{name} {gen} {desc}"),
            source_url=str(it.get("url") or ""),
            description=desc[:600],
            source_name=self.name,
            lat=float(loc["latitude"]) if loc.get("latitude") else None,
            lng=float(loc["longitude"]) if loc.get("longitude") else None,
        )
        return ev if ev.is_plausible() else None


class SeatGeekScraper(BaseScraper):
    """SeatGeek Platform API — free client id, geo search, US/CA/UK.
    Env SEATGEEK_CLIENT_ID (+ optional SEATGEEK_CLIENT_SECRET)."""
    name = "seatgeek"
    URL = "https://api.seatgeek.com/2/events"
    TYPE_CATEGORY = {
        "concert": "Concert / Live Music", "music_festival": "Festival",
        "comedy": "Comedy", "theater": "Arts & Theatre", "dance_performance_tour":
        "Arts & Theatre", "classical": "Arts & Theatre", "family": "Fair / Popup",
    }

    def scrape(self) -> list[Event]:
        cid = os.environ.get("SEATGEEK_CLIENT_ID", "").strip()
        if not cid:
            self.status.note = "skipped: SEATGEEK_CLIENT_ID not set"
            return []
        events: list[Event] = []
        radius = int(self.params.get("radius_km", self.market.radius_km))
        page, per_page = 1, 100
        while page <= max(self.max_pages, 10):
            params = {
                "client_id": cid, "lat": self.market.lat, "lon": self.market.lng,
                "range": f"{radius}km", "per_page": per_page, "page": page,
                "sort": "datetime_local.asc",
            }
            secret = os.environ.get("SEATGEEK_CLIENT_SECRET", "").strip()
            if secret:
                params["client_secret"] = secret
            resp = self.engine.get(self.URL, params=params)
            if resp is None:
                break
            self.status.pages_fetched += 1
            data = resp.json()
            items = data.get("events") or []
            for it in items:
                ev = self._to_event(it)
                if ev is not None:
                    events.append(ev)
            total = int((data.get("meta") or {}).get("total") or 0)
            if page * per_page >= total or not items:
                break
            page += 1
        return events

    def _to_event(self, it: dict) -> Optional[Event]:
        dt = str(it.get("datetime_local") or "")
        date, t = (dt.split("T") + [""])[:2] if dt else ("", "")
        if it.get("time_tbd"):
            t = ""
        venue = it.get("venue") or {}
        loc = venue.get("location") or {}
        stats = it.get("stats") or {}
        price = ""
        if stats.get("lowest_price"):
            lo = float(stats["lowest_price"]); hi = float(stats.get("highest_price") or lo)
            price = f"${lo:.2f}" if hi <= lo else f"${lo:.2f} - ${hi:.2f}"
        name = clean_text(it.get("title"))
        typ = str(it.get("type") or "")
        seg = "sports" if typ not in self.TYPE_CATEGORY and typ else ""
        cat = self.TYPE_CATEGORY.get(typ) or _api_category(seg, typ, name)
        ev = Event(
            name=name[:200], date=date, raw_date=dt,
            time=_fmt_24h(t[:5]) if t else "",
            venue=", ".join(x for x in (clean_text(venue.get("name")),
                                        clean_text(venue.get("city"))) if x),
            price=price, category=cat,
            source_url=str(it.get("url") or ""),
            description=clean_text(it.get("description") or "")[:600],
            source_name=self.name,
            lat=float(loc["lat"]) if loc.get("lat") is not None else None,
            lng=float(loc["lon"]) if loc.get("lon") is not None else None,
        )
        return ev if ev.is_plausible() else None


class CommunityEventsScraper(BaseScraper):
    """Events forwarded by users through "Share to 0 FOMO", extracted by
    inbox/extract.py and approved by inbox/review.py into
    inbox/approved/<market>.json (docs/GLOBAL_DESIGN.md §3)."""
    name = "community"

    def scrape(self) -> list[Event]:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "inbox", "approved", f"{self.market.id}.json")
        if not os.path.exists(path):
            self.status.note = "no approved submissions yet"
            return []
        with open(path, encoding="utf-8") as fh:
            rows = json.load(fh)
        events: list[Event] = []
        for d in rows:
            date_iso, raw = parse_date_iso(str(d.get("date", "")))
            t = _fmt_24h(d.get("time_start") or "")
            t_end = _fmt_24h(d.get("time_end") or "")
            ev = Event(
                name=clean_text(d.get("name")),
                date=date_iso or str(d.get("date", "")),
                raw_date=raw or str(d.get("date", "")),
                time=(f"{t} - {t_end}" if t and t_end else t),
                venue=clean_text(d.get("venue")),
                price=clean_text(d.get("price")),
                category=(CATEGORY_SLUG_TO_LABEL.get(str(d.get("category") or "").upper())
                          or infer_category(str(d.get("name")), str(d.get("description")))),
                source_url=clean_text(d.get("source_url"))
                    or f"community://{d.get('submission', '')}",
                description=clean_text(d.get("description")),
                # Read from a news article rather than forwarded by a person
                source_name="news" if d.get("via") == "news" else self.name,
                organiser=organiser_name(d.get("organiser") or d.get("organizer")),
            )
            if ev.is_plausible():
                events.append(ev)
        return events


# Slug -> label so approved community rows (app taxonomy) map back onto the
# pipeline's labels; the feed exporter re-slugs them.
CATEGORY_SLUG_TO_LABEL = {
    re.sub(r"[^A-Za-z0-9]+", "_", label).strip("_").upper(): label
    for label, _ in CATEGORY_RULES
}
CATEGORY_SLUG_TO_LABEL.setdefault("GENERAL", DEFAULT_CATEGORY)
CATEGORY_SLUG_TO_LABEL.setdefault("JUNKANOO_CULTURAL", "Culture / Heritage")   # retired slug


class ManualEventsScraper(BaseScraper):
    name = "manual"
    FILENAME = "manual_events.json"

    def scrape(self) -> list[Event]:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            self.FILENAME)
        if not os.path.exists(path):
            self.status.note = f"{self.FILENAME} not found — nothing curated."
            return []
        with open(path, encoding="utf-8") as fh:
            entries = json.load(fh)
        events: list[Event] = []
        for d in entries:
            date_iso, raw = parse_date_iso(str(d.get("date", "")))
            ev = Event(
                name=clean_text(d.get("name")),
                date=date_iso or str(d.get("date", "")),
                raw_date=raw or str(d.get("date", "")),
                time=clean_text(d.get("time")),
                venue=clean_text(d.get("venue")),
                price=clean_text(d.get("price")),
                category=clean_text(d.get("category"))
                    or infer_category(str(d.get("name")), str(d.get("description"))),
                source_url=clean_text(d.get("source_url"))
                    or f"manual://{normalize_title(str(d.get('name', ''))).replace(' ', '-')}",
                description=clean_text(d.get("description")),
                source_name=self.name,
                organiser=organiser_name(d.get("organiser")),
            )
            ev.end_date = run_end(ev.date, parse_date_iso(str(d.get("date_end") or ""))[0])
            if ev.is_plausible():
                events.append(ev)
        return events


# =============================================================================
# DEDUPLICATION
# =============================================================================

def dedupe_by_url(events: list[Event]) -> list[Event]:
    """Cheap intra-source dedup on canonical URL, keeping the richest record."""
    best: dict[str, Event] = {}
    for ev in events:
        key = ev.source_url.rstrip("/").lower() or ev.name.lower()
        if key not in best or ev.completeness() > best[key].completeness():
            best[key] = ev
    return list(best.values())


def normalize_title(title: str) -> str:
    text = title.lower()
    text = text.translate(str.maketrans("", "", string.punctuation))
    tokens = [t for t in text.split() if t not in TITLE_NOISE_WORDS]
    return " ".join(sorted(tokens))  # token-sort => word order irrelevant


def title_similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if HAVE_RAPIDFUZZ:
        return _rapidfuzz.token_set_ratio(a, b) / 100.0
    return SequenceMatcher(None, a, b).ratio()


class Deduplicator:
    """
    Cross-source dedup: promoters cross-list the same party on Ticket Flare,
    ETickets Live AND Eventbrite. Two records melt into one master record when:

        same date (block key)  AND  normalized-title similarity >= threshold
        (records with no date compare globally at a stricter threshold)

    Merge policy: field-by-field, richest wins (longest description, any
    non-empty date/time/venue/price); all contributing sources are retained.
    """

    def __init__(self, threshold: float = SIMILARITY_THRESHOLD):
        self.threshold = threshold
        self.merged_away = 0

    def dedupe(self, events: list[Event]) -> list[tuple[Event, list[str], int]]:
        # Sort richest-first so cluster representatives start strong
        ordered = sorted(events, key=lambda e: e.completeness(), reverse=True)
        clusters: list[dict] = []   # {event, norm, sources, count}

        for ev in ordered:
            norm = normalize_title(ev.name)
            target = None
            for cl in clusters:
                rep: Event = cl["event"]
                if ev.date and rep.date:
                    if ev.date != rep.date:
                        continue
                    threshold = self.threshold
                else:
                    threshold = 0.92  # stricter when either date is unknown
                if title_similarity(norm, cl["norm"]) >= threshold:
                    target = cl
                    break
            if target is None:
                clusters.append({
                    "event": ev,
                    "norm": norm,
                    "sources": [f"{ev.source_name}: {ev.source_url}"],
                    "count": 1,
                })
            else:
                self._merge(target["event"], ev)
                target["sources"].append(f"{ev.source_name}: {ev.source_url}")
                target["count"] += 1
                self.merged_away += 1

        return [(c["event"], c["sources"], c["count"]) for c in clusters]

    @staticmethod
    def _merge(master: Event, other: Event) -> None:
        master.date = master.date or other.date
        master.raw_date = master.raw_date or other.raw_date
        master.time = master.time or other.time
        master.venue = master.venue or other.venue
        master.price = master.price or other.price
        if len(other.description) > len(master.description):
            master.description = other.description
        if master.category == DEFAULT_CATEGORY and other.category != DEFAULT_CATEGORY:
            master.category = other.category
        if len(other.name) > len(master.name):
            master.name = other.name
        if master.lat is None and other.lat is not None:
            master.lat, master.lng = other.lat, other.lng
        master.organiser = master.organiser or other.organiser
        master.end_date = master.end_date or other.end_date


# =============================================================================
# TRANSFORMATION + EXPORT
# =============================================================================

MASTER_COLUMNS = ["Event Name", "Date", "Time", "Venue/Location",
                  "Ticket Price (USD)", "Category", "Source URL", "Description"]


class TransformEngine:
    def __init__(self, horizon_days: int, strict_island_filter: bool,
                 market: Optional[Market] = None):
        self.window_start = market_now().strftime("%Y-%m-%d")
        self.window_end = (market_now()
                           + pd.Timedelta(days=horizon_days)).strftime("%Y-%m-%d")
        self.strict_island_filter = strict_island_filter
        self.market = market or DEFAULT_MARKET
        # Event confidence (confidence.py): registry per country, and per
        # market the earliest date each title was listed for.
        self.registry = CONF.load_registry(self.market.country)
        self.history = CONF.History(os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "feeds", "health", "seen",
            f"{self.market.id}.json"))
        self.place_words = set(re.findall(r"[a-z0-9]+", self.market.name.lower()))

    def confidence(self, ev: Event, sources: list[str]) -> dict:
        """Score one deduplicated event; `sources` are "name: url" strings."""
        names = [s.split(": ", 1)[0] for s in sources]
        return CONF.score(
            name=ev.name, date_iso=ev.date, time_label=ev.time, venue=ev.venue,
            price_label=ev.price, description=ev.description, source_url=ev.source_url,
            organiser=ev.organiser,
            source_classes=[CONF.source_class(n, self.market.sources.get(n)) for n in names],
            source_names=names, registry=self.registry, history=self.history,
            norm_title=normalize_title(ev.name), today=self.window_start,
            place_words=self.place_words)

    def build_frames(
        self, clusters: list[tuple[Event, list[str], int]]
    ) -> tuple[pd.DataFrame, pd.DataFrame]:
        """Returns (master_2026_df, needs_review_df)."""
        master_rows, review_rows = [], []
        for ev, sources, count in clusters:
            # The New Providence verdict only makes sense for the Bahamas
            # market; API-sourced markets are geo-bounded at the source.
            running = bool(ev.end_date) and ev.date < self.window_start <= ev.end_date
            verdict = (location_verdict(ev.venue, ev.description, ev.name)
                       if self.market.island_filter else "np")
            row = {
                "Event Name": ev.name,
                # A run under way is listed under today (the next day a
                # reader can go); Start Date keeps the opening day.
                "Date": self.window_start if running else ev.date,
                "Start Date": ev.date,
                "End Date": ev.end_date,
                "Time": ev.time,
                "Venue/Location": ev.venue,
                "Ticket Price (USD)": ev.price,
                "Category": ev.category or DEFAULT_CATEGORY,
                "Source URL": ev.source_url,
                "Description": ev.description,
                "All Sources": " | ".join(sources),
                "Listings Merged": count,
                "Island Match": ({"np": "New Providence", "other": "Other Island",
                                  "unknown": "Unverified"}[verdict]
                                 if self.market.island_filter else self.market.name),
                # Scraped rows rarely carry coordinates; outside the Bahamas
                # (where islands stand in for geography) the market centroid
                # keeps them inside the app's "Near <city>" radius filter.
                "Lat": ev.lat if ev.lat is not None or self.market.island_filter
                       else self.market.lat,
                "Lng": ev.lng if ev.lng is not None or self.market.island_filter
                       else self.market.lng,
            }
            # ISO date strings compare lexicographically == chronologically
            in_window = bool(ev.date) and (
                running or self.window_start <= ev.date <= self.window_end)
            wrong_island = verdict == "other"
            is_online = bool(ONLINE_EVENT_RX.search(f"{ev.name} {ev.description}"))
            if wrong_island and self.strict_island_filter:
                continue  # confidently another island — drop
            if in_window and not wrong_island and not is_online:
                conf = self.confidence(ev, sources)
                row["Confidence"] = conf["level"]
                row["Confidence Track"] = conf["track"]
                row["Confidence Score"] = conf["score"]
                row["Confidence Reasons"] = ",".join(conf["reasons"])
                row["Organiser"] = conf["organiser"]
                # Recorded after scoring, so an event never vouches for itself.
                self.history.record(normalize_title(ev.name), ev.date)
                master_rows.append(row)
            else:
                reason = []
                if not ev.date:
                    reason.append("no parseable date")
                elif ev.date < self.window_start:
                    reason.append("event already past")
                elif not in_window:
                    reason.append(f"beyond {self.window_end} horizon")
                if wrong_island:
                    reason.append("appears to be another island")
                if is_online:
                    reason.append("online/virtual event")
                row["Review Reason"] = "; ".join(reason) or "unclassified"
                review_rows.append(row)

        try:
            self.history.save()
        except OSError as exc:      # bookkeeping never fails a run
            log.warning("confidence history not saved: %s", exc)
        master = pd.DataFrame(master_rows)
        review = pd.DataFrame(review_rows)
        if not master.empty:
            master = master.sort_values(["Date", "Event Name"]).reset_index(drop=True)
        if not review.empty:
            review = review.sort_values(["Date", "Event Name"]).reset_index(drop=True)
        return master, review


def _slugify_category(label: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", str(label or "General")).strip("_").upper()


def _split_time_label(label) -> tuple[Optional[str], Optional[str]]:
    """'8:00 PM - 1:00 AM' -> ('20:00', '01:00'); '' / NaN -> (None, None)."""
    if label is None or (isinstance(label, float) and pd.isna(label)):
        return None, None
    parts = [p.strip() for p in str(label).split(" - ") if p.strip()]
    out: list[Optional[str]] = []
    for p in parts[:2]:
        try:
            out.append(datetime.strptime(p.upper().replace(".", ""), "%I:%M %p")
                       .strftime("%H:%M"))
        except ValueError:
            out.append(None)
    while len(out) < 2:
        out.append(None)
    return out[0], out[1]


def _split_price_label(label) -> tuple[Optional[float], Optional[float], bool]:
    """'$30.00 - $50.00' -> (30.0, 50.0, False); 'Free' -> (None, None, True)."""
    if label is None or (isinstance(label, float) and pd.isna(label)):
        return None, None, False
    text = str(label)
    if text.strip().lower() == "free":
        return None, None, True
    amounts = [float(a.replace(",", "")) for a in PRICE_RX.findall(text)]
    if not amounts:
        return None, None, False
    return min(amounts), max(amounts), False


# Market identity stamped on every feed record (schema_version 2). One
# pipeline run = one market; the global layout (docs/GLOBAL_DESIGN.md) runs
# this per market with these three overridden.
FEED_COUNTRY = "BS"
FEED_MARKET = "bs-nassau"
FEED_TZ = "America/Nassau"
FEED_SCHEMA_VERSION = 3


def _feed_record(row: dict) -> dict:
    """One master-sheet row -> one app-feed event (the 0 FOMO contract)."""
    name = str(row.get("Event Name") or "")
    date = str(row.get("Date") or "")
    t_start, t_end = _split_time_label(row.get("Time"))
    p_min, p_max, is_free = _split_price_label(row.get("Ticket Price (USD)"))
    island = ("NEW_PROVIDENCE"
              if FEED_COUNTRY == "BS" and
              str(row.get("Island Match") or "") == "New Providence" else None)

    def _num(v) -> Optional[float]:
        try:
            return None if v is None or pd.isna(v) else round(float(v), 5)
        except (TypeError, ValueError):
            return None
    def _text(key: str) -> str:
        v = row.get(key)
        return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip()

    # Multi-day run: the id hangs on the opening day so it stays the same
    # (and a saved event stays saved) while "date" moves forward each day.
    start = _text("Start Date")[:10] or date
    end = _text("End Date")[:10]
    description = "" if pd.isna(row.get("Description", "")) else strip_html(
        row.get("Description") or "")
    if end:
        def _day(iso: str) -> str:
            d = datetime.strptime(iso, "%Y-%m-%d")
            return f"{d.day} {d.strftime('%b %Y')}"
        # Clients that do not read date_end still tell the reader the run.
        description = f"Runs {_day(start)} to {_day(end)}. {description}".strip()
    level = _text("Confidence")
    confidence = ({
        "track": _text("Confidence Track"),
        "level": level,
        "reasons": [c for c in _text("Confidence Reasons").split(",") if c],
    } if level else None)
    return {
        "id": hashlib.sha1(f"{normalize_title(name)}|{start}".encode()).hexdigest()[:12],
        "name": name,
        "date": date,
        "time_start": t_start,
        "time_end": t_end,
        "venue": str(row.get("Venue/Location") or "") if not pd.isna(
            row.get("Venue/Location", "")) else "",
        "island": island,
        "lat": _num(row.get("Lat")),
        "lng": _num(row.get("Lng")),
        "price_min": p_min,
        "price_max": p_max,
        "is_free": is_free,
        "category": _slugify_category(row.get("Category")),
        # Only real links reach the app (manual:// placeholders would make
        # the Get Tickets button crash on an unresolvable scheme)
        "source_url": (str(row.get("Source URL") or "")
                       if str(row.get("Source URL") or "").startswith("http") else ""),
        "description": description,
        # schema_version 2: market identity (docs/GLOBAL_DESIGN.md)
        "country": FEED_COUNTRY,
        "market": FEED_MARKET,
        "tz": FEED_TZ,
        # schema_version 3: event confidence (docs/EVENT_CONFIDENCE.md). Older
        # clients ignore both keys.
        "organiser": _text("Organiser"),
        # A multi-day run: opening day and last day (null for one-day events)
        "date_start": start if end else None,
        "date_end": end or None,
        "confidence": confidence,
    }


class Exporter:
    def __init__(self, out_dir: str, basename: str, workbook: bool = True):
        os.makedirs(out_dir, exist_ok=True)
        self.workbook = workbook
        self.xlsx_path = os.path.join(out_dir, f"{basename}.xlsx")
        self.csv_path = os.path.join(out_dir, f"{basename}.csv")
        self.json_path = os.path.join(out_dir, f"{basename}.json")

    def export(self, master: pd.DataFrame, review: pd.DataFrame,
               per_source: pd.DataFrame, summary: pd.DataFrame) -> None:
        def ordered(df: pd.DataFrame) -> pd.DataFrame:
            if df.empty:
                return pd.DataFrame(columns=MASTER_COLUMNS)
            extras = [c for c in df.columns if c not in MASTER_COLUMNS]
            return df[[c for c in MASTER_COLUMNS if c in df.columns] + extras]

        if not self.workbook:
            # Per-market runs: feed JSON + a CSV for humans, no workbook.
            ordered(master).to_csv(self.csv_path, index=False, encoding="utf-8-sig")
            self.export_json(master)
            log.info("Wrote %s and %s (app feed)", self.csv_path, self.json_path)
            return

        with pd.ExcelWriter(self.xlsx_path, engine="openpyxl") as writer:
            ordered(master).to_excel(writer, sheet_name="Events", index=False)
            ordered(review).to_excel(writer, sheet_name="Needs Review", index=False)
            per_source.to_excel(writer, sheet_name="By Source", index=False)
            summary.to_excel(writer, sheet_name="Run Summary", index=False)
            for sheet in writer.sheets.values():
                for col_cells in sheet.columns:
                    width = max((len(str(c.value)) for c in col_cells
                                 if c.value is not None), default=10)
                    letter = col_cells[0].column_letter
                    sheet.column_dimensions[letter].width = min(max(width + 2, 12), 60)

        ordered(master).to_csv(self.csv_path, index=False, encoding="utf-8-sig")
        self.export_json(master)
        log.info("Wrote %s, %s and %s (app feed)",
                 self.xlsx_path, self.csv_path, self.json_path)

    def export_json(self, master: pd.DataFrame) -> None:
        """Emit the 0 FOMO app feed (schema_version 2; v1 clients ignore the
        extra keys). Upload this file as events.json to the static host."""
        records = ([] if master.empty
                   else [_feed_record(r) for r in master.to_dict(orient="records")])
        feed = {
            "schema_version": FEED_SCHEMA_VERSION,
            "market": FEED_MARKET,
            "country": FEED_COUNTRY,
            "tz": FEED_TZ,
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "events": records,
        }
        with open(self.json_path, "w", encoding="utf-8") as fh:
            json.dump(feed, fh, ensure_ascii=False, indent=1)


# =============================================================================
# G5. CONFIG-ONLY READERS + GLOBAL PLATFORMS (2026-10-01) — what the discovery
#     engine (discover_sources.py) adopts without anyone writing code.
# =============================================================================

def _today_iso() -> str:
    return market_now().strftime("%Y-%m-%d")


def _unfold_ics(text: str) -> list[str]:
    """RFC 5545 line unfolding: a line starting with SPACE/TAB continues the
    previous one. Handles CRLF, LF and the odd CR."""
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def _ics_unescape(value: str) -> str:
    return (value.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",")
            .replace("\\;", ";").replace("\\\\", "\\"))


def parse_ics_events(text: str, source_name: str, fallback_url: str,
                     tz_name: str) -> list[Event]:
    """Minimal iCalendar reader (stdlib only): one Event per VEVENT. Handles
    DATE and DATE-TIME values, TZID / UTC, GEO, URL, LOCATION; recurring
    events contribute their DTSTART only (the next instance is what a feed
    reader can attend; past masters are dropped)."""
    events: list[Event] = []
    cur: Optional[dict] = None
    for line in _unfold_ics(text):
        if line == "BEGIN:VEVENT":
            cur = {}
            continue
        if line == "END:VEVENT":
            if cur is not None:
                ev = _ics_to_event(cur, source_name, fallback_url, tz_name)
                if ev is not None:
                    events.append(ev)
            cur = None
            continue
        if cur is None or ":" not in line:
            continue
        head, _, value = line.partition(":")
        name, _, params = head.partition(";")
        cur[name.upper()] = (params.upper(), value)
    return events


def _ics_datetime(entry: Optional[tuple[str, str]], tz_name: str) -> tuple[str, str]:
    """(params, value) -> (iso_date, time_label)."""
    if not entry:
        return "", ""
    params, value = entry
    value = value.strip()
    if "VALUE=DATE" in params or re.fullmatch(r"\d{8}", value):
        try:
            return datetime.strptime(value[:8], "%Y%m%d").strftime("%Y-%m-%d"), ""
        except ValueError:
            return "", ""
    try:
        dt = datetime.strptime(value[:15], "%Y%m%dT%H%M%S")
    except ValueError:
        iso, raw = parse_date_iso(value)
        return iso, parse_time(value)
    if value.endswith("Z"):
        dt = _to_local(dt.replace(tzinfo=timezone.utc), tz_name)
    label = dt.strftime("%I:%M %p").lstrip("0") if (dt.hour or dt.minute) else ""
    return dt.strftime("%Y-%m-%d"), label


def _ics_to_event(props: dict, source_name: str, fallback_url: str,
                  tz_name: str) -> Optional[Event]:
    name = clean_text(_ics_unescape(props.get("SUMMARY", ("", ""))[1]))
    if not name:
        return None
    date, t_start = _ics_datetime(props.get("DTSTART"), tz_name)
    if not date:
        return None
    end_date, t_end = _ics_datetime(props.get("DTEND"), tz_name)
    if "RRULE" in props and date < _today_iso():
        return None     # recurring master in the past; instances are not expanded
    ev = Event(source_name=source_name, name=name[:200], date=date, raw_date=date)
    ev.time = t_start
    if t_start and t_end and end_date == date:
        ev.time = f"{t_start} - {t_end}"
    if end_date and end_date != date and "RRULE" not in props:
        end_hour = None
        try:
            if t_end:
                end_hour = datetime.strptime(t_end, "%I:%M %p").hour
            elif not t_start:       # all-day: DTEND is the day after the last day
                end_date = (datetime.strptime(end_date, "%Y-%m-%d")
                            - timedelta(days=1)).strftime("%Y-%m-%d")
            ev.end_date = run_end(date, end_date, end_hour)
        except ValueError:
            pass
    ev.venue = clean_text(_ics_unescape(props.get("LOCATION", ("", ""))[1]))
    ev.description = clean_text(_ics_unescape(props.get("DESCRIPTION", ("", ""))[1]))[:600]
    url = clean_text(props.get("URL", ("", ""))[1])
    if not url.startswith("http"):
        m = re.search(r"https?://\S+", ev.description)
        url = m.group(0).rstrip(").,") if m else fallback_url
    ev.source_url = url
    geo = props.get("GEO", ("", ""))[1]
    if geo and ";" in geo:
        try:
            ev.lat, ev.lng = float(geo.split(";")[0]), float(geo.split(";")[1])
        except ValueError:
            pass
    ev.price = parse_price(ev.description)
    ev.category = infer_category(ev.name, ev.description)
    return ev


class IcsFeedScraper(BaseScraper):
    """`ics`: public iCalendar feeds (Google Calendar public ICS, WordPress
    `?ical=1`, Modern Events Calendar, tourism boards). params: urls[],
    venue_default, countries/cities/exclude (keep_for_market)."""
    name = "ics"

    def scrape(self) -> list[Event]:
        urls = [str(u) for u in (self.params.get("urls") or []) if u]
        if not urls:
            self.status.note = "params.urls required"
            return []
        today = _today_iso()
        venue_default = clean_text(self.params.get("venue_default") or "")
        events: list[Event] = []
        for url in urls[: max(self.max_pages, 4)]:
            resp = self.engine.get(url)
            if resp is None or "BEGIN:VCALENDAR" not in resp.text[:2000]:
                continue
            self.status.pages_fetched += 1
            for ev in parse_ics_events(resp.text, self.name, url, self.market.tz):
                if ev.date < today:
                    continue
                ev.venue = ev.venue or venue_default
                events.append(ev)
        return [e for e in _dedupe_name_date(events)
                if keep_for_market(e, self.market, self.params, e.venue)]


_RSS_VENUE_RX = re.compile(r"(?:venue|location|where|place)\s*[:\-]\s*([^\n|•]{3,80})", re.I)
# Same shape as the Reddit bridge's strict prefilter: an item must announce
# something (event word) rather than ask about it (question / recommendation
# request), or a forum feed turns every "visiting next month?" into an event.
_RSS_EVENT_RX = re.compile(
    r"\b(events?|concerts?|festivals?|fest|tickets?|rsvp|doors (open|at)|line-?up|dj|live music|"
    r"open mic|comedy|stand-?up|meet-?up|pop-?up|market|fair|expo|parade|party|brunch|"
    r"happy hour|karaoke|trivia|gala|fundraiser|workshop|screening|premiere|tournament|"
    r"5k|10k|marathon|regatta|junkanoo|carnival|fete|soca|exhibition|opening night|launch|"
    r"tour|showcase|conference|summit|hackathon|free (admission|entry)|performing|performs?|"
    r"headlin(er|ing)|hosted by|featuring|feat\.?|show|competition|giveaway|grand opening|"
    r"open house|game ?night|movie night|what'?s on|agenda|evento|événement|evenement)\b", re.I)
_RSS_ASK_RX = re.compile(r"\?\s*$|\b(recommend|anyone know|where (can|do|should) i|any (good|suggestions?)|"
                         r"looking for|does anyone|is there a|what are some|best place)\b", re.I)


class RssFeedScraper(BaseScraper):
    """`rss`: RSS 2.0 / Atom feeds whose items announce events (Discourse and
    phpBB forum categories, WordPress event categories, radio-station
    what's-on pages). An item counts when its title or body carries a date on
    or after today; pubDate is never the event date. params: urls[],
    venue_default, keywords[] (any must appear; default = none)."""
    name = "rss"
    MAX_ITEMS = 120
    NOYEAR_HORIZON_DAYS = 120

    def scrape(self) -> list[Event]:
        urls = [str(u) for u in (self.params.get("urls") or []) if u]
        if not urls:
            self.status.note = "params.urls required"
            return []
        import xml.etree.ElementTree as ET
        today = _today_iso()
        venue_default = clean_text(self.params.get("venue_default") or "")
        keywords = [str(k).lower() for k in (self.params.get("keywords") or [])]
        events: list[Event] = []
        for url in urls[: max(self.max_pages, 4)]:
            resp = self.engine.get(url)
            if resp is None:
                continue
            try:
                root = ET.fromstring(resp.content)
            except ET.ParseError:
                continue
            self.status.pages_fetched += 1
            for item in self._items(root)[: self.MAX_ITEMS]:
                title, link, body = item
                if not title:
                    continue
                blob = f"{title} {body}"
                if keywords and not any(k in blob.lower() for k in keywords):
                    continue
                if _RSS_ASK_RX.search(title) or not _RSS_EVENT_RX.search(blob[:2000]):
                    continue
                date, raw = span_dates(title)
                if not date:
                    date, raw = span_dates(body[:1500])
                if not date or date < today:
                    continue
                # A blog post titled "Aug 11, Anguilla's off season" carries a
                # date without a year; span_dates rolls past ones a year ahead,
                # which is right for a listing and wrong for an archive. Without
                # an explicit year, only the next few months count as an event.
                if not re.search(r"\b20\d{2}\b", raw or "") and date > (
                        market_now() + timedelta(days=self.NOYEAR_HORIZON_DAYS)).strftime("%Y-%m-%d"):
                    continue
                ev = Event(source_name=self.name, name=title[:200], date=date, raw_date=raw)
                ev.time = parse_time(blob[:1500])
                ev.price = parse_price(blob[:1500])
                m = _RSS_VENUE_RX.search(body)
                ev.venue = clean_text(m.group(1)) if m else venue_default
                ev.source_url = link or url
                ev.description = body[:600]
                ev.category = infer_category(ev.name, ev.description)
                events.append(ev)
        return [e for e in _dedupe_name_date(events)
                if keep_for_market(e, self.market, self.params, e.venue)]

    @staticmethod
    def _items(root) -> list[tuple[str, str, str]]:
        """Normalise RSS <item> and Atom <entry> to (title, link, text)."""
        out: list[tuple[str, str, str]] = []

        def local(tag: str) -> str:
            return tag.rsplit("}", 1)[-1].lower()

        for node in root.iter():
            if local(node.tag) not in ("item", "entry"):
                continue
            title = link = ""
            body_parts: list[str] = []
            for child in node:
                tag = local(child.tag)
                text = (child.text or "").strip()
                if tag == "title":
                    title = clean_text(strip_html(text))
                elif tag == "link":
                    link = text or (child.get("href") or "")
                elif tag in ("description", "summary", "content", "encoded"):
                    body_parts.append(strip_html(text))
            out.append((title, link.strip(), "\n".join(p for p in body_parts if p)))
        return out


class HtmlCardsScraper(BaseScraper):
    """`html-cards`: any server-rendered listing where event links share a
    path marker (`/event/`, `/events/`, `/whats-on/`). Cards are regexed for
    date/time/price; JSON-LD on the listing page wins when present; detail
    pages are visited (own cap, independent of --no-details) because listing
    cards often omit the year. params: urls[], href_marker, venue_default,
    detail_cap (default 25), countries/cities/exclude."""
    name = "html-cards"

    def scrape(self) -> list[Event]:
        urls = [str(u) for u in (self.params.get("urls") or []) if u]
        marker = str(self.params.get("href_marker") or "/event")
        if not urls:
            self.status.note = "params.urls required"
            return []
        venue_default = clean_text(self.params.get("venue_default") or "")
        events: list[Event] = []
        for url in urls[: max(self.max_pages, 4)]:
            soup = self.engine.soup(url)
            if soup is None:
                continue
            self.status.pages_fetched += 1
            base = f"{urlparse(url).scheme}://{urlparse(url).netloc}"
            ld = [event_from_json_ld(n, self.name, url) for n in extract_json_ld_events(soup)]
            ld = [e for e in ld if e.name and e.date]
            if ld:
                events.extend(ld)
                continue
            for ev in self.parse_listing_cards(soup, base, marker):
                if not ev.date:
                    ev.date, ev.raw_date = span_dates(ev.raw_date or ev.name)
                ev.name = clean_card_title(ev.name)[:200]
                if ev.name:
                    events.append(ev)
        events = dedupe_by_url(events)
        # Detail enrichment with its own cap: this reader is adopted by the
        # discovery engine for sites nobody has looked at, so it must not
        # depend on the scheduled run's --no-details economy.
        saved = (self.fetch_details, self.detail_cap)
        self.fetch_details, self.detail_cap = True, int(self.params.get("detail_cap", 25))
        try:
            self.enrich_from_detail_pages([e for e in events if not e.date or not e.venue])
        finally:
            self.fetch_details, self.detail_cap = saved
        today = _today_iso()
        kept: list[Event] = []
        for ev in events:
            if not ev.date or ev.date < today:
                continue
            ev.venue = ev.venue or venue_default
            if keep_for_market(ev, self.market, self.params, ev.venue):
                kept.append(ev)
        return _dedupe_name_date(kept)


# -----------------------------------------------------------------------------
# DATED LIST  (`dated-list`): prose calendars. Tourism boards, cruising guides
# and island newspapers publish a year's events as paragraphs that *start with
# a date* rather than as cards or feeds — Waterway Guide's Abaco / Eleuthera /
# Bimini calendars, the Abaco Sun month table, parish newsletters. Three
# shapes are read:
#   "January 8-12, 2026 -- Back to Da' Cay Regatta, Cupid's Cay. Native sloop…"
#   "January 21st-27th, 2027" (a line of its own) then "Golf Classic -- Winding Bay"
#   "Jan 1st — New Years Day"  (the next paragraphs describe it)
# plus a month heading ("September 2026") followed by day-led rows ("18, 11am-7pm,
# Merrymakers Art Show, Community Center"). Exact dates only: "Mid-February",
# "October TBD" and "Easter Weekend" are skipped rather than guessed; "Every
# Friday" / "Every 2nd & 4th Saturday" resolve to the next occurrence.
# params: urls[], venue_default, container (CSS selector, optional), year (int
# hint when the page carries none; default: a 20xx in the title / URL, else this
# year), countries / cities / exclude / exclude_title (keep_for_market).
# -----------------------------------------------------------------------------

_DL_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DL_DAY = r"\d{1,2}(?:st|nd|rd|th)?"
_DL_SEP = r"(?:\s*(?:--|—|–|:|\|)\s*|\s+-\s+|\s*$)"
_DL_DATE_RX = re.compile(
    rf"^\s*(?P<m1>{_DL_MONTH})\s+(?P<d1>{_DL_DAY})"
    rf"(?:\s*[-–—]\s*(?:(?P<m2>{_DL_MONTH})\s+)?(?P<d2>{_DL_DAY}))?"
    rf"(?:,?\s*(?P<year>20\d{{2}}))?\.?{_DL_SEP}", re.IGNORECASE)
_DL_DAYONLY_RX = re.compile(
    rf"^\s*(?P<d1>{_DL_DAY})(?:\s*[-–—/]\s*(?P<d2>{_DL_DAY}))?(?:,|{_DL_SEP})", re.IGNORECASE)
_DL_TIMEONLY_RX = re.compile(
    r"^\s*\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)?\s*(?:-|–|to)?\s*(?:\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?))?\s*$",
    re.IGNORECASE)
_DL_MONTH_HEAD_RX = re.compile(rf"^\s*(?P<m1>{_DL_MONTH})\s*(?P<year>20\d{{2}})?\s*$", re.IGNORECASE)
_DL_EVERY_RX = re.compile(
    r"^\s*every\s+(?P<ord>(?:(?:1st|2nd|3rd|4th|5th|first|second|third|fourth|last)\s*(?:&|and|,)?\s*)*)"
    r"(?P<day>monday|tuesday|wednesday|thursday|friday|saturday|sunday)s?"
    rf"(?:\s+(?:of\s+the\s+month|night|evening|morning))?{_DL_SEP}", re.IGNORECASE)
_DL_TITLE_SEP_RX = re.compile(r"\s*(?:--|—|–)\s*")
_DL_ORDINALS = {"1st": 1, "first": 1, "2nd": 2, "second": 2, "3rd": 3, "third": 3,
                "4th": 4, "fourth": 4, "5th": 5, "last": -1}


def _dl_month_number(token) -> int:
    """'January' / 'Sept.' / 11 / '11' -> month number (0 when unknown)."""
    if isinstance(token, int) or str(token).strip().isdigit():
        n = int(token)
        return n if 1 <= n <= 12 else 0
    try:
        return dateparser.parse(f"{re.sub(r'[^a-z]', '', str(token).lower())[:3]} 1 2000").month
    except (ValueError, OverflowError):
        return 0


def _dl_resolve(m1, d1: str, m2: str, d2: str, year: str, hint: int) -> str:
    """ISO start date for a leading date expression. The span_dates policy
    applies when the page states no year: a range whose end has passed rolls a
    year, one already underway resolves to today, a single date more than 45
    days gone rolls forward (the calendar is annual)."""
    mon1 = _dl_month_number(m1)
    if not mon1:
        return ""
    y = int(year) if year else hint
    try:
        start = datetime(y, mon1, int(re.sub(r"\D", "", d1)))
    except ValueError:
        return ""
    end = start
    if d2:
        mon2 = _dl_month_number(m2) if m2 else mon1
        try:
            end = datetime(y, mon2 or mon1, int(re.sub(r"\D", "", d2)))
        except ValueError:
            end = start
        if end < start:
            if (mon2 or mon1) == mon1:
                return ""           # "Oct 31-27": a calendar grid, not a range
            end = _plus_year(end)
    today = market_now().replace(hour=0, minute=0, second=0, microsecond=0)
    if not year:
        if d2 and (today - end).days > 0:
            start, end = _plus_year(start), _plus_year(end)
        elif not d2 and (today - start).days > 45:
            start = _plus_year(start)
    if start < today <= end:
        return today.strftime("%Y-%m-%d")
    return start.strftime("%Y-%m-%d")


def _dl_next_weekday(day: str, ordinals: str) -> str:
    """'saturday', '2nd & 4th' -> ISO date of the next matching occurrence
    (today counts); plain 'every friday' is the next Friday."""
    wanted = _WEEKDAYS.get(day.lower())
    if wanted is None:
        return ""
    ords = {_DL_ORDINALS[o] for o in re.findall(r"1st|2nd|3rd|4th|5th|first|second|third|fourth|last",
                                                 ordinals or "", re.I) if o.lower() in _DL_ORDINALS}
    today = market_now().date()
    for delta in range(70):
        d = today + timedelta(days=delta)
        if d.weekday() != wanted:
            continue
        if not ords:
            return d.isoformat()
        nth = (d.day - 1) // 7 + 1
        is_last = (d + timedelta(days=7)).month != d.month
        if nth in ords or (-1 in ords and is_last):
            return d.isoformat()
    return ""


def dated_list_lines(soup: BeautifulSoup, container: Optional[str] = None) -> list[str]:
    """Visible text lines of the page's content blocks in document order
    (<br> and block boundaries split lines). Shared by the reader and the
    discovery probe, which counts how many start with a date."""
    root = soup.select_one(container) if container else None
    root = root or soup.body or soup
    for tag in root.find_all(["script", "style", "nav", "header", "footer", "form", "noscript"]):
        tag.decompose()
    lines: list[str] = []
    blocks = root.find_all(["p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "dt", "dd", "div"])
    for el in blocks:
        if el.find(["p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "dt", "dd", "div"]):
            continue    # a wrapper; its leaves are visited on their own
        text = el.get_text("\n") if el.name != "tr" else "\n".join(
            td.get_text(" ") for td in el.find_all(["td", "th"]))
        for raw in text.split("\n"):
            line = clean_text(raw)
            if line:
                lines.append(line)
    return lines


def dated_line_count(lines: list[str]) -> int:
    return sum(1 for ln in lines if _DL_DATE_RX.match(ln) or _DL_EVERY_RX.match(ln))


class DatedListScraper(BaseScraper):
    name = "dated-list"

    def scrape(self) -> list[Event]:
        urls = [str(u) for u in (self.params.get("urls") or []) if u]
        if not urls:
            self.status.note = "params.urls required"
            return []
        venue_default = clean_text(self.params.get("venue_default") or "") or self.market.name
        island = venue_default.split(",")[-1].strip()
        container = str(self.params.get("container") or "") or None
        events: list[Event] = []
        for url in urls[: max(self.max_pages, 4)]:
            soup = self.engine.soup(url)
            if soup is None:
                continue
            self.status.pages_fetched += 1
            title_el = soup.find("title")
            page_title = clean_text(title_el.get_text(" ")) if title_el else ""
            hint = int(self.params.get("year") or 0)
            if not hint:
                m = re.search(r"\b(20\d{2})\b", f"{page_title} {url}")
                hint = int(m.group(1)) if m else datetime.now().year
            events.extend(self._read(dated_list_lines(soup, container), url, hint, venue_default, island))
        today = _today_iso()
        kept: list[Event] = []
        for ev in events:
            if not ev.name or not ev.date or ev.date < today:
                continue
            if keep_for_market(ev, self.market, self.params, ev.venue):
                kept.append(ev)
        return _dedupe_name_date(kept)

    def _read(self, lines: list[str], url: str, hint: int, venue_default: str,
              island: str) -> list[Event]:
        out: list[Event] = []
        pending: tuple[str, str] = ("", "")       # (iso, raw) from a date-only line
        pending_time = ""
        month_ctx = 0
        current: Optional[Event] = None

        def flush() -> None:
            nonlocal current
            if current is not None:
                current.time = current.time or parse_time(current.description)
                current.price = current.price or parse_price(current.description)
                current.category = current.category or infer_category(current.name, current.description)
                current.description = current.description[:600]
                out.append(current)
            current = None

        for line in lines:
            head = _DL_MONTH_HEAD_RX.match(line)
            if head:
                month_ctx = _dl_month_number(head.group("m1"))
                if head.group("year"):
                    hint = int(head.group("year"))
                continue
            iso, raw, rest = "", "", ""
            m = _DL_DATE_RX.match(line)
            if m:
                iso = _dl_resolve(m.group("m1"), m.group("d1"), m.group("m2") or "",
                                  m.group("d2") or "", m.group("year") or "", hint)
                raw, rest = line[:m.end()].strip(" -–—:|."), line[m.end():]
            else:
                m = _DL_EVERY_RX.match(line)
                if m:
                    iso = _dl_next_weekday(m.group("day"), m.group("ord"))
                    raw, rest = line[:m.end()].strip(" -–—:|."), line[m.end():]
                elif month_ctx:
                    m = _DL_DAYONLY_RX.match(line)
                    if m:
                        iso = _dl_resolve(month_ctx, m.group("d1"), "", m.group("d2") or "", str(hint), hint)
                        raw, rest = line[:m.end()].strip(" -–—:|,."), line[m.end():]
            if m and iso:
                rest = rest.strip(" -–—:|,")
                if rest:
                    flush()
                    current = self._event(rest, iso, raw, url, venue_default, island)
                else:
                    flush()
                    pending = (iso, raw)
                continue
            if m and not iso:
                flush()                 # a dated line the reader cannot place ("Mid-February")
                pending = ("", "")
                continue
            if pending[0]:
                if _DL_TIMEONLY_RX.match(line) and parse_time(line):
                    pending_time = parse_time(line)      # "11am-4pm" on its own row
                    continue
                current = self._event(line, pending[0], pending[1], url, venue_default, island)
                current.time = current.time or pending_time
                pending, pending_time = ("", ""), ""
                continue
            if current is not None:
                # The first line under a title is the place when it reads like
                # one ("Marsh Harbour Community Center", "New Plymouth, Green
                # Turtle Cay"): short, no sentence punctuation.
                if (current.venue == venue_default and not current.description
                        and len(line) <= 60 and not re.search(r"[.!?]", line)):
                    current.venue = line if island.lower() in line.lower() else f"{line}, {island}"
                    continue
                if len(current.description) < 600:
                    current.description = clean_text(f"{current.description} {line}")
        flush()
        return out

    def _event(self, title_line: str, iso: str, raw: str, url: str,
               venue_default: str, island: str) -> Event:
        text = title_line.strip().rstrip(".")
        parts = _DL_TITLE_SEP_RX.split(text, 1)
        if len(parts) == 2 and parts[0].strip() and parts[1].strip():
            title, venue = parts[0].strip(), parts[1].strip()
        elif ", " in text and len(text.split(", ", 1)[1]) <= 80:
            title, venue = text.split(", ", 1)
        else:
            title, venue = text, ""
        title, venue = title.strip(" ,.-"), venue.strip(" ,.-")
        if not clean_card_title(title):
            title = ""              # "Thursday - Thursday": a calendar grid cell
        if venue and island and island.lower() not in venue.lower():
            venue = f"{venue}, {island}"
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48]
        return Event(name=title[:200], date=iso, raw_date=raw, venue=venue or venue_default,
                     source_url=f"{url}#{slug}-{iso}", source_name=self.name,
                     time=parse_time(title_line), price=parse_price(title_line))


_DATEWORD_RX = re.compile(
    r"\b(mon|tue|wed|thu|fri|sat|sun)[a-z]*\b|\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b"
    r"|\b(today|tomorrow|tonight)\b|\d+|[,.\-–:/@|•]|(st|nd|rd|th)\b", re.I)
_CARD_PREFIX_RX = re.compile(
    r"^\s*(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s+)?\d{1,2}(?:st|nd|rd|th)?\s+"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?(?:\s+\d{4})?\s*[-–:|]?\s*", re.I)


def clean_card_title(name: str) -> str:
    """Card text often starts with the date ("Fri 2 Oct Friday Night @ …") and
    runs on into a pin / venue line ("… 📍 The Lounge"); keep the title. A
    name that is nothing but date words ("Monday Mon, Oct 5" — a day header
    scraped as a card) comes back empty so the caller drops it."""
    text = _CARD_PREFIX_RX.sub("", name or "")
    text = re.split(r"\s*(?:📍|🗓|⏰|\s{2,}\|)", text, 1)[0].strip(" -–|")
    if len(re.sub(r"\W", "", _DATEWORD_RX.sub("", text))) < 3:
        return ""
    return text


def _next_data(html_text: str) -> Optional[dict]:
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
                  html_text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except ValueError:
        return None


class MeetupScraper(BaseScraper):
    """`meetup`: the public "find events" page embeds an Apollo cache with the
    first ~12 in-person events for a location (`us--fl--Miami`,
    `bb--Bridgetown`, `jm--Kingston`). No login, no GraphQL key. Venues carry
    city/state/country text, not coordinates, so markets filter by
    countries/cities. params: location (required), extra_locations[]."""
    name = "meetup"
    BASE = "https://www.meetup.com"

    def scrape(self) -> list[Event]:
        locations = [str(self.params.get("location") or "")] + \
            [str(x) for x in (self.params.get("extra_locations") or [])]
        locations = [l for l in locations if l]
        if not locations:
            self.status.note = "params.location required (e.g. us--fl--Miami)"
            return []
        events: list[Event] = []
        for loc in locations[: max(self.max_pages, 3)]:
            for variant in ("&eventType=inPerson", ""):
                url = f"{self.BASE}/find/?location={loc}&source=EVENTS{variant}"
                resp = self.engine.get(url, referer=self.BASE)
                if resp is None:
                    continue
                data = _next_data(resp.text)
                apollo = ((data or {}).get("props") or {}).get("pageProps", {}).get("__APOLLO_STATE__") or {}
                if not apollo:
                    continue
                self.status.pages_fetched += 1
                found = 0
                for key, rec in apollo.items():
                    if not str(key).startswith("Event:") or not isinstance(rec, dict):
                        continue
                    ev = self._event(rec, apollo)
                    if ev is not None:
                        events.append(ev)
                        found += 1
                if found:
                    break
        today = _today_iso()
        kept = []
        for ev in _dedupe_name_date(events):
            if ev.date and ev.date >= today and keep_for_market(
                    ev, self.market, self.params, ev.venue, ev.venue):
                kept.append(ev)
        return dedupe_by_url(kept)

    def _event(self, rec: dict, apollo: dict) -> Optional[Event]:
        if str(rec.get("eventType") or "").upper() == "ONLINE":
            return None
        name = clean_text(rec.get("title"))
        url = str(rec.get("eventUrl") or "")
        if not name or not url:
            return None
        date, label, _ = _iso_local(str(rec.get("dateTime") or ""), self.market.tz)
        venue = rec.get("venue")
        if isinstance(venue, dict) and "__ref" in venue:
            venue = apollo.get(venue["__ref"]) or {}
        venue_text = ""
        country_text = ""
        if isinstance(venue, dict):
            # Meetup silently falls back to a global listing when it does not
            # know the location slug (bb--Bridgetown answered with Bogotá), so
            # the venue country is a hard gate, not a hint.
            cc = str(venue.get("country") or "").strip().upper()
            if cc and cc != self.market.country.upper():
                return None
            country_text = cc
            bits = [clean_text(venue.get(k)) for k in ("name", "address", "city")]
            seen: dict[str, str] = {}
            for b in bits:
                if b and b.lower() not in seen:
                    seen[b.lower()] = b
            venue_text = ", ".join(seen.values())
        group = rec.get("group")
        if isinstance(group, dict) and "__ref" in group:
            group = apollo.get(group["__ref"]) or {}
        desc = clean_text(re.sub(r"[*_#\[\]]+", " ", str(rec.get("description") or "")))[:600]
        fee = rec.get("feeSettings")
        price = ""
        if isinstance(fee, dict) and fee.get("amount") is not None:
            try:
                price = f"${float(fee['amount']):.2f}"
            except (TypeError, ValueError):
                price = ""
        ev = Event(source_name=self.name, name=name[:200], date=date, raw_date=date,
                   time=label, venue=venue_text, price=price, source_url=url,
                   description=desc, country_text=country_text)
        host = clean_text((group or {}).get("name")) if isinstance(group, dict) else ""
        ev.category = infer_category(ev.name, f"{host} {desc}")
        return ev


class LumaScraper(BaseScraper):
    """`luma`: luma.com city discovery pages (`luma.com/<slug>`) embed the
    upcoming public events with UTC start, timezone, address and coordinates.
    Tech, community and creator events in ~150 launched cities. params:
    slug (required; `miami`, `kingston-jm`…), extra_slugs[]."""
    name = "luma"
    BASE = "https://luma.com"

    def scrape(self) -> list[Event]:
        slugs = [str(self.params.get("slug") or "")] + \
            [str(x) for x in (self.params.get("extra_slugs") or [])]
        slugs = [s.strip("/") for s in slugs if s]
        if not slugs:
            self.status.note = "params.slug required (luma.com/<slug>)"
            return []
        events: list[Event] = []
        for slug in slugs[: max(self.max_pages, 3)]:
            resp = self.engine.get(f"{self.BASE}/{slug}", referer=self.BASE)
            if resp is None:
                continue
            data = _next_data(resp.text)
            init = ((data or {}).get("props") or {}).get("pageProps", {}).get("initialData") or {}
            entries = (init.get("data") or {}).get("events") or []
            if not entries:
                continue
            self.status.pages_fetched += 1
            for entry in entries:
                ev = self._event(entry)
                if ev is not None:
                    events.append(ev)
        today = _today_iso()
        return [e for e in dedupe_by_url(events)
                if e.date >= today and keep_for_market(e, self.market, self.params, e.venue)]

    def _event(self, entry: dict) -> Optional[Event]:
        e = entry.get("event") or {}
        if str(e.get("location_type") or "offline") != "offline":
            return None
        name = clean_text(e.get("name"))
        if not name:
            return None
        tz = str(e.get("timezone") or self.market.tz)
        date, label, _ = _iso_local(str(e.get("start_at") or entry.get("start_at") or ""), tz)
        if not date:
            return None
        _, end_label, _ = _iso_local(str(e.get("end_at") or ""), tz)
        geo = e.get("geo_address_info") or {}
        venue = ", ".join(x for x in (clean_text(geo.get("address")),
                                      clean_text(geo.get("city_state") or geo.get("city")),
                                      clean_text(geo.get("country"))) if x)
        coord = e.get("coordinate") or (geo.get("place_coordinate") or {})
        ticket = entry.get("ticket_info") or {}
        price = ""
        if ticket.get("is_free"):
            price = "Free"
        elif ticket.get("price") is not None:
            try:
                p = ticket["price"]
                lo = float(p.get("cents", 0)) / 100 if isinstance(p, dict) else float(p)
                price = f"${lo:.2f}"
            except (TypeError, ValueError, AttributeError):
                price = ""
        hosts = ", ".join(clean_text(f"{h.get('first_name', '')} {h.get('last_name', '')}")
                          for h in (entry.get("hosts") or []) if isinstance(h, dict))[:120]
        ev = Event(source_name=self.name, name=name[:200], date=date, raw_date=date,
                   time=f"{label} - {end_label}" if label and end_label else label,
                   venue=venue, price=price,
                   source_url=f"{self.BASE}/{str(e.get('url') or '').lstrip('/')}",
                   description=(f"Hosted by {hosts}" if hosts else "")[:600],
                   country_text=clean_text(geo.get("country_code") or geo.get("country")))
        try:
            if coord.get("latitude") is not None:
                ev.lat, ev.lng = float(coord["latitude"]), float(coord["longitude"])
        except (TypeError, ValueError):
            pass
        ev.category = infer_category(ev.name, ev.description)
        return ev



# -----------------------------------------------------------------------------
# G6. SEASON-PAGE  (one seasonal attraction with its own page and a date range
#     in the text: a Christmas carnival, a holiday village, an exhibition run.
#     nassaucarnival.com: "Dec 4 2026 - through Jan 17 2027".)
# -----------------------------------------------------------------------------
_SP_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_SP_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
_SP_RANGE_RX = re.compile(
    rf"\b({_SP_MONTH})\s+{_SP_DAY},?\s*(20\d{{2}})?\s*"
    rf"(?:[^\w\s]{{1,3}}|to|through|thru|until)\s*(?:through\s+|thru\s+|to\s+|until\s+)?"
    rf"({_SP_MONTH})\s+{_SP_DAY},?\s*(20\d{{2}})?", re.IGNORECASE)


def season_range(text: str, today_iso: str) -> tuple[str, str, str]:
    """First "<month> <day> [year] - <month> <day> [year]" in the text as
    (start_iso, end_iso, raw). A missing year is taken from the other end of
    the range, else from today (a range that has fully passed rolls a year)."""
    for m in _SP_RANGE_RX.finditer(text or ""):
        m1, d1, y1, m2, d2, y2 = m.groups()
        mo1, mo2 = _dl_month_number(m1), _dl_month_number(m2)
        if not mo1 or not mo2:
            continue
        try:
            if y1 or y2:
                end_year = int(y2) if y2 else int(y1) + (1 if mo2 < mo1 else 0)
                start_year = int(y1) if y1 else end_year - (1 if mo2 < mo1 else 0)
                start = datetime(start_year, mo1, int(d1))
                end = datetime(end_year, mo2, int(d2))
            else:
                year = int(today_iso[:4])
                start = datetime(year, mo1, int(d1))
                end = datetime(year + (1 if mo2 < mo1 else 0), mo2, int(d2))
                if end.strftime("%Y-%m-%d") < today_iso:
                    start, end = _plus_year(start), _plus_year(end)
        except ValueError:
            continue
        if end < start:
            continue
        return start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"), clean_text(m.group(0))
    return "", "", ""


class SeasonPageScraper(BaseScraper):
    """`season-page`: params: url, name (default: the page <title> up to the
    first '|'), venue, category, price, time, description. Emits one event
    for the run; nothing once the run is over or when the page shows no
    date range (the organiser has not posted the new season yet)."""
    name = "season-page"

    def scrape(self) -> list[Event]:
        url = clean_text(self.params.get("url") or "")
        if not url:
            self.status.note = "params.url required"
            return []
        soup = self.engine.soup(url)
        if soup is None:
            # Some small hosts drop browser-looking clients and answer a
            # plainly identified one (nassaucarnival.com does).
            try:
                resp = requests.get(url, timeout=20, headers={
                    "User-Agent": "ZeroFomo/1.0 (+https://0fomo.app)"})
                if resp.status_code == 200:
                    # No charset header: requests would assume Latin-1 and
                    # turn every dash in a date range into mojibake.
                    resp.encoding = resp.apparent_encoding or "utf-8"
                    soup = make_soup(resp.text)
                    self.status.note = "plain fetch"
            except requests.RequestException as exc:
                log.debug("[%s] plain fetch failed: %s", self.name, exc)
        if soup is None:
            return []
        self.status.pages_fetched += 1
        title_el = soup.find("title")
        title = clean_text(title_el.get_text(" ")) if title_el else ""
        for junk in soup(["script", "style", "noscript"]):
            junk.decompose()
        today = _today_iso()
        start, end, raw = season_range(soup.get_text(" "), today)
        if not start:
            self.status.note = "no date range on the page"
            return []
        if end < today:
            self.status.note = f"season over ({raw})"
            return []
        name = clean_text(self.params.get("name") or "") or title.split("|")[0].strip()
        meta = soup.find("meta", attrs={"name": "description"})
        description = clean_text(self.params.get("description") or "") or \
            clean_text(meta.get("content") if meta else "")
        ev = Event(
            source_name=self.name, name=name[:200], date=start, raw_date=raw,
            time=clean_text(self.params.get("time") or ""),
            venue=clean_text(self.params.get("venue") or self.params.get("venue_default") or "")
                or self.market.name,
            price=parse_price(str(self.params.get("price") or "")),
            source_url=url, description=description[:600],
            organiser=clean_text(self.params.get("organiser") or ""),
        )
        ev.end_date = run_end(start, end)
        ev.category = clean_text(self.params.get("category") or "") or \
            infer_category(ev.name, ev.description)
        return [ev] if ev.is_plausible() else []


# =============================================================================
# PIPELINE ORCHESTRATION
# =============================================================================

SCRAPER_REGISTRY: dict[str, type[BaseScraper]] = {
    "ics": IcsFeedScraper,
    "rss": RssFeedScraper,
    "html-cards": HtmlCardsScraper,
    "dated-list": DatedListScraper,
    "season-page": SeasonPageScraper,
    "meetup": MeetupScraper,
    "luma": LumaScraper,
    "ticket-flare": TicketFlareScraper,
    "eticketslive": ETicketsLiveScraper,
    "bahaevents": BahaEventsScraper,
    "bid-bahamas": BidBahamasScraper,
    "eventbrite": EventbriteScraper,
    "allevents.in": AllEventsInScraper,
    "bahamaslocal": BahamasLocalScraper,
    "bandsintown": BandsintownScraper,
    "songkick": SongkickScraper,
    "reggaeville": ReggaevilleScraper,
    "bahamas.com": BahamasComScraper,
    "tourismtoday": TourismTodayScraper,
    "nassauparadiseisland": NassauParadiseIslandScraper,
    "atlantis": AtlantisScraper,
    "bahamar": BahaMarScraper,
    "tikkets": TikketsScraper,
    "tribe": TribeEventsScraper,
    "wp-posts": WpPostsScraper,
    "jsonld": JsonLdPagesScraper,
    "trinijunglejuice": TriniJungleJuiceScraper,
    "caribtix": CaribtixScraper,
    "ticketpal": TicketpalScraper,
    "islandetickets": IslandETicketsScraper,
    "ticketsplus": TicketsPlusScraper,
    "beatstorapon": BeatsToRapOnScraper,
    "ticketmaster": TicketmasterScraper,
    "seatgeek": SeatGeekScraper,
    "community": CommunityEventsScraper,
    "manual": ManualEventsScraper,
}


def registry_key(source_key: str) -> str:
    """'tribe#puregrenada' -> 'tribe' (the reader class); plain keys unchanged."""
    return source_key.split("#", 1)[0].strip().lower()


def build_scraper(key: str, engine: RequestEngine, market: "Optional[Market]",
                  max_pages: int = 6, fetch_details: bool = True, detail_cap: int = 40,
                  allow_js: bool = False, params: Optional[dict] = None) -> BaseScraper:
    """Instantiate one source for a market (also used by discover_sources.py to
    ground-truth a candidate before adopting it). Params default to the market
    file's entry for `key`; `_auto` provenance keys are ignored by readers."""
    cls = SCRAPER_REGISTRY[registry_key(key)]
    if params is None and market is not None:
        params = market.sources.get(key)
    scraper = cls(engine, max_pages=max_pages, fetch_details=fetch_details,
                  detail_cap=detail_cap, allow_js=allow_js, market=market,
                  params=params)
    scraper.name = key
    scraper.status.name = key
    return scraper


def write_run_status(out_dir: str, market: "Optional[Market]", wanted: list[str],
                     statuses: list[SourceStatus], raw: int, unique: int,
                     exported: int, review: int) -> None:
    """Machine-readable twin of the console summary: feeds/<market>/status.json.
    source_health.py rolls these into history + dead-source alerts."""
    payload = {
        "market": market.id if market else FEED_MARKET,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sources_run": wanted,
        "raw": raw, "unique": unique, "exported": exported, "review": review,
        "sources": [{"name": s.name, "ok": s.ok, "events": s.events_found,
                     "pages": s.pages_fetched, "note": s.note} for s in statuses],
    }
    try:
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, "status.json"), "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1)
    except OSError as exc:  # never let bookkeeping fail a run
        log.warning("status.json not written: %s", exc)


def run_pipeline(args: argparse.Namespace) -> int:
    global FEED_COUNTRY, FEED_MARKET, FEED_TZ, DATE_DAYFIRST
    here = os.path.dirname(os.path.abspath(__file__))
    engine = RequestEngine(base_delay=args.delay)

    # Market mode: markets/<id>.json chooses sources, geo centre and feed dir.
    # No --market = the legacy Nassau run with its workbook outputs at the root.
    market: Optional[Market] = None
    root_run = not args.market          # workbook outputs at the repo root
    if args.market:
        try:
            market = load_market(args.market)
        except FileNotFoundError:
            log.error("Unknown market %r. Available: %s",
                      args.market, ", ".join(list_markets()) or "(none)")
            return 2
        FEED_COUNTRY, FEED_MARKET, FEED_TZ = market.country, market.id, market.tz
        DATE_DAYFIRST = market.dayfirst
        out_dir = os.path.join(here, market.feed_dir)
        output_basename = "events"
        min_events = args.min_events if args.min_events is not None else market.min_events
    else:
        out_dir = here
        output_basename = args.output
        min_events = args.min_events if args.min_events is not None else 15
        # The legacy root run (workbook + New_Providence_Events.json, what the
        # daily task runs first) takes its source list and params from
        # markets/bs-nassau.json when that file exists, so hand-written and
        # discovered Nassau sources (jsonld#stayhappening, tribe#rotarybahamas,
        # ...) reach the workbook too; DEFAULT_MARKET is only the fallback.
        try:
            market = load_market(DEFAULT_MARKET.id)
            log.info("Root run: sources from markets/%s.json", market.id)
        except (OSError, KeyError, ValueError):
            market = None

    if args.sources:
        wanted = [s.strip().lower() for s in args.sources.split(",")]
    elif market is not None:
        wanted = list(market.sources)
    else:
        wanted = list(SCRAPER_REGISTRY)
    # G5: a market may carry the same reader several times — "tribe#puregrenada",
    # "ics#nagb" — the part before '#' picks the class, the whole key names the
    # instance in status.json (so source_health tracks each site separately).
    unknown = [s for s in wanted if registry_key(s) not in SCRAPER_REGISTRY]
    if unknown:
        log.error("Unknown source(s): %s. Valid: %s",
                  ", ".join(unknown), ", ".join(SCRAPER_REGISTRY))
        return 2

    allow_js = args.js or HAVE_PLAYWRIGHT   # auto-enable when installed
    if allow_js and not HAVE_PLAYWRIGHT:
        log.warning("--js requested but Playwright is not installed")
    all_events: list[Event] = []
    statuses: list[SourceStatus] = []
    for key in wanted:
        scraper = build_scraper(
            key, engine, market,
            max_pages=args.max_pages,
            fetch_details=not args.no_details,
            detail_cap=args.detail_cap,
            allow_js=allow_js,
        )
        all_events.extend(scraper.run())   # error-isolated internally
        statuses.append(scraper.status)

    log.info("Raw events captured across all sources: %d", len(all_events))

    dedup = Deduplicator(threshold=args.similarity)
    clusters = dedup.dedupe(all_events)
    log.info("After cross-source dedup: %d unique event(s) "
             "(%d duplicate listing(s) merged)", len(clusters), dedup.merged_away)

    transform = TransformEngine(args.horizon_days,
                                strict_island_filter=args.strict_island,
                                market=market)
    master, review = transform.build_frames(clusters)

    per_source = pd.DataFrame([{
        "Source": s.name,
        "Status": "OK" if s.ok else "FAILED",
        "Events Found": s.events_found,
        "Pages Fetched": s.pages_fetched,
        "Notes": s.note,
    } for s in statuses])

    summary = pd.DataFrame([
        {"Metric": "Run timestamp", "Value": datetime.now().strftime("%Y-%m-%d %H:%M:%S")},
        {"Metric": "Window", "Value": f"{transform.window_start} -> {transform.window_end}"},
        {"Metric": "Raw records captured", "Value": len(all_events)},
        {"Metric": "Unique events after dedup", "Value": len(clusters)},
        {"Metric": "Duplicate listings merged", "Value": dedup.merged_away},
        {"Metric": "Events in window", "Value": len(master)},
        {"Metric": "Records needing review", "Value": len(review)},
        {"Metric": "Similarity threshold", "Value": args.similarity},
        {"Metric": "Sources run", "Value": ", ".join(wanted)},
        {"Metric": "Market", "Value": FEED_MARKET},
    ])

    Exporter(out_dir, output_basename, workbook=root_run).export(
        master, review, per_source, summary)
    write_run_status(out_dir, market, wanted, statuses, len(all_events),
                     len(clusters), len(master), len(review))

    print("\n" + "=" * 62)
    print(f" PIPELINE COMPLETE  [{FEED_MARKET}]")
    print("=" * 62)
    print(per_source.to_string(index=False))
    print("-" * 62)
    print(f" Window: {transform.window_start} -> {transform.window_end}")
    print(f" Unique events exported     : {len(master)}")
    print(f" Records parked for review  : {len(review)}")
    print(f" Feed: {os.path.join(out_dir, output_basename + '.json')}")
    print("=" * 62)

    # Dead-man's switch: per-source error isolation means a broken parser
    # exits 0 with an empty payload — the floor makes that failure loud so
    # a stale feed can't ship silently for weeks.
    zero_sources = [s.name for s in statuses if s.ok and s.events_found == 0]
    if zero_sources:
        logging.warning("Sources returning ZERO events: %s",
                        ", ".join(zero_sources))
    if len(master) < min_events:
        logging.error(
            "FLOOR BREACH: only %d event(s) exported (floor %d) — refusing "
            "to bless this run. Feed files were still written for inspection.",
            len(master), min_events)
        return 2
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="New Providence, Bahamas 2026 events aggregation pipeline")
    ap.add_argument("--sources", default="",
                    help=f"Comma list of sources ({', '.join(SCRAPER_REGISTRY)}). "
                         "Default: all")
    ap.add_argument("--horizon-days", type=int, default=HORIZON_DAYS,
                    help="Rolling window length from today (default 730 = 2 years)")
    ap.add_argument("--output", default=OUTPUT_BASENAME,
                    help="Output basename (default New_Providence_Events)")
    ap.add_argument("--max-pages", type=int, default=6,
                    help="Max listing pages per source (default 6)")
    ap.add_argument("--detail-cap", type=int, default=40,
                    help="Max detail pages fetched per source (default 40)")
    ap.add_argument("--delay", type=float, default=2.0,
                    help="Base per-domain delay in seconds (default 2.0)")
    ap.add_argument("--similarity", type=float, default=SIMILARITY_THRESHOLD,
                    help="Dedup title similarity threshold (default 0.83)")
    ap.add_argument("--no-details", action="store_true",
                    help="Skip detail-page enrichment (faster, sparser data)")
    ap.add_argument("--js", action="store_true",
                    help="Allow Playwright rendering for JS-heavy sites")
    ap.add_argument("--strict-island", action="store_true",
                    help="Hard-drop events confidently on other islands "
                         "(default: park them in Needs Review)")
    ap.add_argument("--min-events", type=int, default=None,
                    help="Exit 2 if fewer unique events are exported "
                         "(dead-man's switch; default 15, or the market's "
                         "min_events when --market is given)")
    ap.add_argument("--market", default="",
                    help="Run one market from markets/<id>.json (sources, geo "
                         "centre, tz); writes feeds/<id>/events.json. "
                         f"Available: {', '.join(list_markets()) or '(none)'}")
    ap.add_argument("--list-markets", action="store_true",
                    help="Print the market ids and exit")
    ap.add_argument("--verbose", "-v", action="store_true",
                    help="Debug logging")
    args = ap.parse_args()
    if args.list_markets:
        print("\n".join(list_markets()))
        return 0

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s  %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )
    return run_pipeline(args)


if __name__ == "__main__":
    sys.exit(main())
