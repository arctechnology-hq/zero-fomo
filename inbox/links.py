"""Which links a community event may carry into the public feed.

A forwarded post is attacker-controlled text, and the model that reads it
copies whatever link the post asks it to. So a source_url survives only when
it is an ordinary web link whose host is either a link the sharer actually
forwarded (the post's own URL or a URL written in its text) or a known
ticketing / event platform. Anything else is blanked, and the event still
carries its name, date and venue.
"""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

# Ticketing and event platforms the feed already reads (markets/*.json,
# source_templates.json) plus the social sites people forward from.
KNOWN_HOSTS = (
    "ticketmaster.com", "seatgeek.com", "eventbrite.com", "tikkets.com",
    "caribtix.com", "islandetickets.com", "ticketpal.com", "ticketsplus.net",
    "allevents.in", "meetup.com", "luma.com", "lu.ma", "dice.fm", "axs.com",
    "trinijunglejuice.com", "bahamas.com", "facebook.com", "fb.me",
    "instagram.com", "reddit.com", "t.me", "discord.com", "tiktok.com",
)

_URL_RX = re.compile(r"https?://[^\s<>\"')\]]+", re.I)


def _host(url: str) -> str:
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https") or parts.username or parts.password:
        return ""
    host = (parts.hostname or "").lower().rstrip(".")
    if not host or "." not in host:
        return ""
    try:
        ipaddress.ip_address(host)
        return ""          # bare IPs are never an event page
    except ValueError:
        return host


def _matches(host: str, allowed: str) -> bool:
    return host == allowed or host.endswith("." + allowed)


def forwarded_hosts(submission: dict) -> set[str]:
    """Hosts of the links the sharer actually forwarded."""
    urls = [str(submission.get("url") or "")]
    urls += _URL_RX.findall(str(submission.get("text") or ""))
    return {h for h in (_host(u) for u in urls) if h}


# Ticketing platforms: a link there is a way to pay.
TICKET_HOSTS = (
    "ticketmaster.com", "seatgeek.com", "eventbrite.com", "tikkets.com",
    "caribtix.com", "islandetickets.com", "ticketpal.com", "ticketsplus.net",
    "dice.fm", "axs.com", "trinijunglejuice.com",
)

_FREE_RX = re.compile(r"\b(free|gratis|gratuit[oae]?|kostenlos|grátis|no cover|free entry|"
                      r"entrada libre|entrée libre|besplatn[oa])\b", re.I)
_MONEY_RX = re.compile(
    r"(?:[$€£¥₹]|\b(?:usd|bsd|bds|jmd|ttd|xcd|eur|gbp|cad|kyd|bmd|awg|ang|dop|htg|"
    r"mxn|brl|cop|pen|clp|ars|uyu|pyg|gtq|bzd|hrk|dkk|nok|sek|chf)\b|\b[a-z]{1,3}\$)"
    r"\s?[1-9]|\b[1-9]\d*(?:[.,]\d{2})?\s?(?:usd|bsd|eur|gbp|dollars?|euros?)\b", re.I)
_PAY_RX = re.compile(r"\b(tickets?|admission|entry fee|cover charge|buy now|pay(?:ment)?|"
                     r"pre-?sale|early bird|vip table|boletos?|entradas?|billets?|ingressos?)\b", re.I)


def is_paid(event: dict, submission: dict | None = None) -> bool:
    """Whether the event costs money, judged on both the model's fields and
    the forwarded text (a model can write "free" for "$20 at the door").
    Free events get lighter auto-approval (review.py); paid ones, where a
    reader may hand over money through the link, keep the strict path."""
    price = str(event.get("price") or "")
    if re.search(r"[1-9]", price):          # "$25", "BSD 10-20"; "$0.00" is free
        return True
    host = _host(str(event.get("source_url") or ""))
    if host and any(_matches(host, t) for t in TICKET_HOSTS):
        return True
    text = " ".join(str(x or "") for x in (
        event.get("description"), event.get("name"),
        (submission or {}).get("text")))
    if _MONEY_RX.search(text):
        return True
    if _PAY_RX.search(text) and not _FREE_RX.search(price + " " + text):
        return True
    return False


def safe_source_url(url: str, submission: dict) -> str:
    """The link if it may be published, else ""."""
    url = str(url or "").strip()[:500]
    host = _host(url)
    if not host:
        return ""
    allowed = forwarded_hosts(submission) | set(KNOWN_HOSTS)
    return url if any(_matches(host, a) for a in allowed) else ""
