#!/usr/bin/env python3
"""Event confidence: how much stands behind a listing (docs/EVENT_CONFIDENCE.md).

Every event in the feed gets a level - high, medium or low - on one of two
tracks. Paid events are judged hardest on where the money goes (ticket path,
venue, organiser); free events on who is hosting and whether the event has
happened before. An event whose price is not stated is scored on the paid
rules (the strict ones) and reported as track "unknown".

The level describes the listing, never the organiser: it says how much public
information supports the event, not whether anybody checked it. Each level
travels with the reason codes that produced it so the app can show them.

Pure standard library; the pipeline (comprehensive_bahamas_scraper.py) calls
score() once per deduplicated event. Weights, thresholds and caps are the
constants below - tune them there, the tests pin the behaviour.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "inbox"))
from links import TICKET_HOSTS, _FREE_RX, _MONEY_RX, _PAY_RX  # noqa: E402

REGISTRY_DIR = os.path.join(HERE, "registry")

# --------------------------------------------------------------------------
# Source classes: what kind of place listed the event.
# --------------------------------------------------------------------------
OFFICIAL = "official"              # government / tourism-board calendar
VENUE = "venue"                    # the venue's own calendar
MAJOR_TICKETING = "major_ticketing"  # contracted ticketing (venue-side onboarding)
TICKETING = "ticketing"            # self-serve ticketing: anyone can list
ORGANISATION = "organisation"      # an organisation's own website
AGGREGATOR = "aggregator"          # listing sites and social mirrors
COMMUNITY = "community"            # forwarded by app users / chat groups
CURATED = "curated"                # entered by hand by 0 FOMO

# Reader key (the part before '#') -> class. A market file may override one
# source with "class": "<name>" in that source's params.
SOURCE_CLASS = {
    "bahamas.com": OFFICIAL, "tourismtoday": OFFICIAL, "nassauparadiseisland": OFFICIAL,
    "atlantis": VENUE, "bahamar": VENUE,
    "ticketmaster": MAJOR_TICKETING, "seatgeek": MAJOR_TICKETING,
    "eventbrite": TICKETING, "ticket-flare": TICKETING, "eticketslive": TICKETING,
    "tikkets": TICKETING, "caribtix": TICKETING, "ticketpal": TICKETING,
    "islandetickets": TICKETING, "ticketsplus": TICKETING, "trinijunglejuice": TICKETING,
    "bahaevents": TICKETING, "bid-bahamas": TICKETING, "luma": TICKETING,
    "tribe": ORGANISATION, "wp-posts": ORGANISATION, "ics": ORGANISATION,
    "dated-list": ORGANISATION, "html-cards": ORGANISATION, "season-page": ORGANISATION,
    "allevents.in": AGGREGATOR, "bahamaslocal": AGGREGATOR, "jsonld": AGGREGATOR,
    "bandsintown": AGGREGATOR, "songkick": AGGREGATOR, "reggaeville": AGGREGATOR,
    "beatstorapon": AGGREGATOR, "meetup": AGGREGATOR, "rss": AGGREGATOR,
    "community": COMMUNITY,
    "news": AGGREGATOR,        # approved from a local news article (inbox/news_bridge.py)
    "manual": CURATED,
}
ALL_CLASSES = (CURATED, OFFICIAL, VENUE, MAJOR_TICKETING, TICKETING, ORGANISATION,
               AGGREGATOR, COMMUNITY)
# Classes that stand behind a listing on their own: the hard caps never apply.
ANCHOR_CLASSES = (CURATED, OFFICIAL, VENUE, MAJOR_TICKETING)
# Classes where anybody can post anything.
OPEN_CLASSES = (AGGREGATOR, COMMUNITY)

# --------------------------------------------------------------------------
# Weights (points out of roughly 100), thresholds and caps.
# --------------------------------------------------------------------------
PAID, FREE, UNKNOWN = "paid", "free", "unknown"
HIGH, MEDIUM, LOW = "high", "medium", "low"

CLASS_POINTS = {
    PAID: {CURATED: 55, OFFICIAL: 52, VENUE: 52, MAJOR_TICKETING: 52, TICKETING: 28,
           ORGANISATION: 28, AGGREGATOR: 20, COMMUNITY: 10},
    # Free: an organisation's own site is the host speaking for itself.
    FREE: {CURATED: 55, OFFICIAL: 52, VENUE: 52, MAJOR_TICKETING: 52, TICKETING: 28,
           ORGANISATION: 38, AGGREGATOR: 22, COMMUNITY: 12},
}
POINTS = {
    #                      paid  free
    "multi_source_2":      (8, 8),     # two independent sources
    "multi_source_3":      (12, 12),   # three or more
    "multi_source_weak":   (4, 4),     # only listing sites agree with each other
    "venue_named":         (10, 10),
    "venue_known":         (8, 8),     # on top of venue_named: venue is in the registry
    "organiser_known":     (20, 24),
    "organiser_named":     (5, 5),     # an organiser is stated, but not one we know
    "annual_known":        (18, 18),   # a registered annual event
    "track_record":        (12, 18),   # seen in this feed in an earlier year
    "annual_claimed":      (5, 10),    # the listing says "annual" / "12th"
    "ticket_platform":     (8, 0),     # paid: the link goes to a ticketing platform
    "has_time":            (3, 3),
    "has_price":           (3, 0),
    "has_description":     (2, 2),
}
HIGH_MIN = 50
MEDIUM_MIN = 35

SOURCE_REASON = {
    CURATED: "src_curated", OFFICIAL: "src_official", VENUE: "src_venue",
    MAJOR_TICKETING: "src_major_ticketing", TICKETING: "src_ticketing",
    ORGANISATION: "src_organiser_site", AGGREGATOR: "src_listing_site",
    COMMUNITY: "src_community",
}
# Every code score() can emit; the app maps each to one sentence.
REASON_CODES = tuple(SOURCE_REASON.values()) + (
    "multi_source", "venue_named", "venue_known", "organiser_known", "organiser_named",
    "annual_known",
    "track_record", "annual_claimed", "ticket_platform", "details_complete",
    "venue_undisclosed", "venue_missing", "organiser_unknown", "pay_direct",
    "first_edition", "price_unknown",
)

# --------------------------------------------------------------------------
# Text signals
# --------------------------------------------------------------------------
_UNDISCLOSED_RX = re.compile(
    r"\b(?:secret|undisclosed|private|hidden|mystery)\s+(?:location|venue|address|spot)\b"
    r"|\b(?:location|venue|address)\s*(?:[:\-]\s*)?(?:is\s+|will be\s+)?"
    r"(?:tba|tbd|tbc|to be (?:announced|revealed|disclosed|confirmed)|revealed|released|"
    r"dropped|disclosed|sent|shared)\b"
    r"|\b(?:dm|inbox|message|whatsapp|text|pm)\b[^.\n]{0,30}\b(?:location|address|venue)\b",
    re.I)
_VENUE_PLACEHOLDER_RX = re.compile(r"^\W*(?:tba|tbd|tbc|n/?a|various(?: locations?)?|"
                                   r"to be (?:announced|confirmed|determined))\W*$", re.I)
# Money sent person to person, or tickets only by private message.
_PAY_DIRECT_RX = re.compile(
    r"\b(?:cash\s?app|zelle|venmo|e-?transfer|western union|money\s?gram|wire transfer)\b"
    r"|\b(?:dm|inbox|pm|whatsapp|message)\b[^.\n]{0,40}\b(?:tickets?|tix|payment|to pay|"
    r"purchase|tables?)\b",
    re.I)
_EDITION_RX = re.compile(r"\b(\d{1,3})(?:st|nd|rd|th)\s+(?:annual|edition|anniversary|year)\b", re.I)
_ANNUAL_RX = re.compile(r"\b(?:annual|yearly|every year|anniversary)\b", re.I)
_FIRST_RX = re.compile(r"\b(?:1st|first|inaugural)\s+(?:annual|ever|edition)\b|\binaugural\b", re.I)
_WORD_RX = re.compile(r"[a-z0-9]+")


def _host(url: str) -> str:
    try:
        return (urlsplit(str(url or "").strip()).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def _host_matches(host: str, allowed: str) -> bool:
    return bool(host) and (host == allowed or host.endswith("." + allowed))


def _fold(text: str) -> str:
    """Lower-case words joined by single spaces, padded so ' alias ' matches whole words."""
    return " " + " ".join(_WORD_RX.findall(str(text or "").lower())) + " "


def source_class(source_key: str, params: dict | None = None) -> str:
    """Class of one market source ('tribe#rotarybahamas' -> organisation)."""
    override = str((params or {}).get("class") or "").strip().lower()
    if override in ALL_CLASSES:
        return override
    return SOURCE_CLASS.get(str(source_key).split("#", 1)[0].strip().lower(), AGGREGATOR)


def best_class(classes: list[str]) -> str:
    for c in ALL_CLASSES:              # ordered strongest first
        if c in classes:
            return c
    return AGGREGATOR


# --------------------------------------------------------------------------
# Registry: organisers, venues and annual events known per country
# --------------------------------------------------------------------------
class Registry:
    """registry/<CC>.json - curated seeds, grown from history (docs/EVENT_CONFIDENCE.md)."""

    def __init__(self, data: dict | None = None):
        data = data or {}
        self.organisers = self._entries(data.get("organisers"))
        self.venues = self._entries(data.get("venues"))
        self.annual_events = self._entries(data.get("annual_events"))
        self.place_words = {w for p in data.get("place_words") or [] for w in _WORD_RX.findall(p.lower())}

    @staticmethod
    def _entries(rows) -> list[dict]:
        out = []
        for r in rows or []:
            if not isinstance(r, dict) or not r.get("name"):
                continue
            names = [r["name"]] + list(r.get("aliases") or [])
            out.append({
                "name": str(r["name"]),
                "aliases": [a for a in (_fold(n) for n in names) if len(a.strip()) >= 3],
                "hosts": [str(h).lower() for h in r.get("hosts") or []],
            })
        return out

    @staticmethod
    def _match(entries: list[dict], folded: str, host: str = "") -> str:
        for e in entries:
            if host and any(_host_matches(host, h) for h in e["hosts"]):
                return e["name"]
            if any(a in folded for a in e["aliases"]):
                return e["name"]
        return ""

    def organiser(self, *texts: str, host: str = "") -> str:
        return self._match(self.organisers, _fold(" | ".join(t for t in texts if t)), host)

    def venue(self, venue: str) -> str:
        return self._match(self.venues, _fold(venue))

    def annual_event(self, name: str) -> str:
        return self._match(self.annual_events, _fold(name))


_REGISTRY_CACHE: dict[str, Registry] = {}


def load_registry(country: str) -> Registry:
    cc = str(country or "").upper()
    if cc not in _REGISTRY_CACHE:
        data = None
        try:
            with open(os.path.join(REGISTRY_DIR, f"{cc}.json"), encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            pass
        _REGISTRY_CACHE[cc] = Registry(data)
    return _REGISTRY_CACHE[cc]


# --------------------------------------------------------------------------
# History: has this event run before?
# --------------------------------------------------------------------------
class History:
    """Earliest date each (normalised) event title was listed for, per market.
    A title first listed for a date at least MIN_GAP_DAYS before this one,
    and already in the past, is a track record. Kept in
    feeds/health/seen/<market>.json on the machine that runs the scrape."""

    MIN_GAP_DAYS = 300

    def __init__(self, path: str = ""):
        self.path = path
        self.first: dict[str, str] = {}
        self.dirty = False
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    self.first = dict(json.load(fh).get("first") or {})
            except (OSError, ValueError, AttributeError):
                self.first = {}

    def has_track_record(self, norm_title: str, event_date: str, today: str) -> bool:
        first = self.first.get(norm_title)
        if not first or not event_date or first > today:
            return False
        try:
            gap = date.fromisoformat(event_date) - date.fromisoformat(first)
        except ValueError:
            return False
        return gap >= timedelta(days=self.MIN_GAP_DAYS)

    def record(self, norm_title: str, event_date: str) -> None:
        if not norm_title or not event_date:
            return
        if norm_title not in self.first or event_date < self.first[norm_title]:
            self.first[norm_title] = event_date
            self.dirty = True

    def save(self) -> None:
        if not self.path or not self.dirty:
            return
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"updated": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "first": self.first},
                      fh, ensure_ascii=False, sort_keys=True)
        os.replace(tmp, self.path)
        self.dirty = False


# --------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------
def price_track(price_label: str, text: str, url: str) -> str:
    """paid / free / unknown from the price field, then the listing's words."""
    label = str(price_label or "").strip()
    if re.search(r"[1-9]", label):
        return PAID
    if label.lower() == "free":
        return FREE
    host = _host(url)
    if any(_host_matches(host, t) for t in TICKET_HOSTS):
        return PAID
    if _MONEY_RX.search(text):
        return PAID
    free_words = bool(_FREE_RX.search(text))
    if _PAY_RX.search(text) and not free_words:
        return PAID
    return FREE if free_words else UNKNOWN


def venue_state(venue: str, text: str, place_words: set[str]) -> str:
    """'undisclosed' (the listing says so), 'missing' (blank or only the
    town/country) or 'named'."""
    if _UNDISCLOSED_RX.search(f"{venue} . {text}"):
        return "undisclosed"
    v = str(venue or "").strip()
    if not v or _VENUE_PLACEHOLDER_RX.match(v):
        return "missing"
    words = set(_WORD_RX.findall(v.lower()))
    if words and place_words and words <= place_words:
        return "missing"
    return "named"


def score(*, name: str, date_iso: str = "", time_label: str = "", venue: str = "",
          price_label: str = "", description: str = "", source_url: str = "",
          organiser: str = "", source_classes: list[str] | None = None,
          source_names: list[str] | None = None, registry: Registry | None = None,
          history: History | None = None, norm_title: str = "", today: str = "",
          place_words: set[str] | None = None) -> dict:
    """Confidence for one deduplicated event.

    Returns {"track", "level", "score", "reasons", "organiser"}; reasons are
    codes from REASON_CODES, strongest first."""
    registry = registry or Registry()
    classes = list(source_classes or [AGGREGATOR])
    names = list(source_names or [])
    top = best_class(classes)
    text = f"{name} . {description}"
    track = price_track(price_label, text, source_url)
    col = 1 if track == FREE else 0
    table = CLASS_POINTS[FREE if track == FREE else PAID]
    today = today or date.today().isoformat()
    reasons: list[str] = []
    pts = 0

    def add(key: str, reason: str | None = None) -> None:
        nonlocal pts
        pts += POINTS[key][col]
        if reason and reason not in reasons:
            reasons.append(reason)

    # 1. Who listed it
    pts += table[top]
    reasons.append(SOURCE_REASON[top])

    # 2. Independent sources. Listing sites copy each other and the ticketing
    #    platforms, so they only count in full next to a source of another kind.
    distinct = len(set(names)) or len(classes)
    solid = len({n for n, c in zip(names, classes) if c not in OPEN_CLASSES}) if names else \
        sum(1 for c in classes if c not in OPEN_CLASSES)
    if solid >= 3:
        add("multi_source_3", "multi_source")
    elif solid >= 2:
        add("multi_source_2", "multi_source")
    elif distinct >= 2:
        add("multi_source_weak", "multi_source")

    # 3. Organiser. The website a listing lives on cannot be borrowed; a name
    #    in the organiser field or the title can. So a name carried only by a
    #    forwarded post earns points on the free track and nothing else: it
    #    never lifts a paid event and never makes the listing accountable.
    host = _host(source_url)
    org_by_host = registry.organiser(host=host) if host else ""
    org_by_name = registry.organiser(organiser) or registry.organiser(name)
    org_known = bool(org_by_host) or (bool(org_by_name) and top != COMMUNITY)
    org_name = org_by_host or org_by_name
    if org_known or (org_by_name and track == FREE):
        add("organiser_known", "organiser_known")
    elif str(organiser or "").strip():
        add("organiser_named", "organiser_named")

    # 4. Track record
    annual = registry.annual_event(name)
    # A forwarded flyer can borrow a festival's name; other sources may not.
    annual_ok = bool(annual) and (track == FREE or top != COMMUNITY or org_known)
    seen_before = bool(history and history.has_track_record(norm_title, date_iso, today))
    edition = _EDITION_RX.search(text)
    first_edition = bool(_FIRST_RX.search(text)) or bool(edition and int(edition.group(1)) == 1)
    claimed = not first_edition and bool(edition or _ANNUAL_RX.search(text))
    if annual_ok:
        add("annual_known", "annual_known")
    if seen_before:
        add("track_record", "track_record")
    if claimed and not (annual_ok or seen_before):
        add("annual_claimed", "annual_claimed")

    # 5. Venue
    v_state = venue_state(venue, text, (place_words or set()) | registry.place_words)
    if v_state == "named":
        add("venue_named", "venue_named")
        if registry.venue(venue):
            add("venue_known", "venue_known")
            reasons.remove("venue_named")

    # 6. Ticket path (paid): a ticketing platform link from a non-ticketing source
    if track != FREE and top not in (TICKETING, MAJOR_TICKETING) and \
            any(_host_matches(host, t) for t in TICKET_HOSTS):
        add("ticket_platform", "ticket_platform")
    pay_direct = track != FREE and bool(_PAY_DIRECT_RX.search(text))

    # 7. Completeness
    complete = 0
    if time_label:
        add("has_time"); complete += 1
    if track == PAID and re.search(r"[1-9]", str(price_label or "")):
        add("has_price"); complete += 1
    if len(str(description or "")) >= 80:
        add("has_description"); complete += 1
    if complete >= 2:
        reasons.append("details_complete")

    level = HIGH if pts >= HIGH_MIN else MEDIUM if pts >= MEDIUM_MIN else LOW

    # Hard caps: red flags that points cannot outvote. They never apply to an
    # anchor source or a known organiser, and (pay_direct, missing venue) only
    # where money is, or may be, involved.
    capped = top not in ANCHOR_CLASSES and not org_known
    flags: list[str] = []
    if v_state == "undisclosed":
        flags.append("venue_undisclosed")
        if capped and track != FREE:
            level = LOW
        elif capped and level == HIGH:
            level = MEDIUM
    elif v_state == "missing":
        flags.append("venue_missing")
        if capped and track != FREE and top in OPEN_CLASSES:
            level = LOW
    if pay_direct:
        flags.append("pay_direct")
        if capped and top in OPEN_CLASSES:
            level = LOW
    if "organiser_known" not in reasons and "organiser_named" not in reasons \
            and top not in ANCHOR_CLASSES and top != ORGANISATION:
        flags.append("organiser_unknown")
    if first_edition:
        flags.append("first_edition")
    if track == UNKNOWN:
        flags.append("price_unknown")
    # High needs someone accountable: a source that stands behind its
    # listings (or the organiser's own site), an organiser we know, a track
    # record in this feed, or two independent solid sources. A self-serve
    # ticketing page, a listing site or a forwarded post stops at medium on
    # its own. A free event may also get there as a registered annual event.
    accountable = (top in ANCHOR_CLASSES or top == ORGANISATION or org_known
                   or seen_before or solid >= 2)
    if level == HIGH and not accountable and not (track == FREE and annual_ok):
        level = MEDIUM

    return {
        "track": track,
        "level": level,
        "score": pts,
        "reasons": reasons + flags,
        "organiser": (org_name if "organiser_known" in reasons else "") or str(organiser or "").strip(),
    }


# --------------------------------------------------------------------------
# Tuning report:  python confidence.py --market bs-nassau [--show low]
# Re-scores an existing feeds/<market>/events.csv (no network) and prints the
# split by level, track and source class. History is read, never written.
# --------------------------------------------------------------------------
def _report(argv: list[str] | None = None) -> int:
    import argparse
    import csv
    from collections import Counter

    import comprehensive_bahamas_scraper as S

    ap = argparse.ArgumentParser(description="Confidence split for one market's last feed")
    ap.add_argument("--market", required=True)
    ap.add_argument("--csv", default="", help="default feeds/<market>/events.csv")
    ap.add_argument("--show", default="", help="list events at this level: high, medium or low")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    market = S.load_market(args.market)
    path = args.csv or os.path.join(HERE, "feeds", market.id, "events.csv")
    engine = S.TransformEngine(S.HORIZON_DAYS, False, market=market)
    levels, tracks, by_class = Counter(), Counter(), Counter()
    shown = []
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            ev = S.Event(name=row.get("Event Name", ""), date=row.get("Date", ""),
                         time=row.get("Time", ""), venue=row.get("Venue/Location", ""),
                         price=row.get("Ticket Price (USD)", ""),
                         source_url=row.get("Source URL", ""),
                         description=row.get("Description", ""),
                         organiser=row.get("Organiser", ""))
            sources = [s for s in (row.get("All Sources") or "").split(" | ") if s]
            c = engine.confidence(ev, sources or ["unknown: "])
            top = best_class([source_class(s.split(": ", 1)[0], market.sources.get(s.split(": ", 1)[0]))
                              for s in sources] or [AGGREGATOR])
            levels[c["level"]] += 1
            tracks[(c["track"], c["level"])] += 1
            by_class[(top, c["level"])] += 1
            if c["level"] == args.show:
                shown.append((c["score"], ev.name[:60], ev.venue[:30], " ".join(c["reasons"])))
    total = sum(levels.values()) or 1
    print(f"{market.id}: {total} events from {path}")
    for lv in (HIGH, MEDIUM, LOW):
        print(f"  {lv:7} {levels[lv]:4}  {100 * levels[lv] / total:5.1f}%")
    print("  by track : " + ", ".join(f"{t}/{lv} {n}" for (t, lv), n in sorted(tracks.items())))
    print("  by source: " + ", ".join(f"{c}/{lv} {n}" for (c, lv), n in sorted(by_class.items())))
    for sc, name, venue, why in sorted(shown, reverse=True):
        print(f"  {sc:3} {name:60} | {venue:30} | {why}")
    return 0


if __name__ == "__main__":
    sys.exit(_report())
