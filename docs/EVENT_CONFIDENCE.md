# Event confidence

Every event in the feed carries a confidence level: **high**, **medium** or
**low**. It says how much public information stands behind the listing. It is
not a statement that 0 FOMO checked the event, and it is not a judgement of the
organiser. Each level is published with the reasons that produced it, and the
app shows those reasons.

Owner decisions (15 Dec 2026):

- Three levels, worded high / medium / low. No "verified" wording anywhere:
  0 FOMO does not verify events.
- A low-confidence paid event stays in the feed with a warning. Nothing is
  hidden or held back on confidence alone.
- Established organisers and venues come from a curated list per country
  (`registry/<CC>.json`) plus history the feed builds up by itself.

## Two tracks

| Track | When | Judged hardest on |
|---|---|---|
| `paid` | a price is stated, the link goes to a ticketing platform, or the listing talks about tickets or money | where the money goes: ticket path, venue, organiser |
| `free` | the listing says free and nothing contradicts it | who is hosting, and whether it has happened before |
| `unknown` | no price information at all | scored on the paid rules, the strict ones |

Most scraped listings state no price (123 of 135 in the Nassau feed of
6 Oct 2026), so `unknown` is the common case today. Better price capture moves
events onto the right track; it does not need a change here.

## Signals

| Signal | Reason code | Paid | Free |
|---|---|---|---|
| Listed by 0 FOMO by hand | `src_curated` | 55 | 55 |
| Government or tourism-board calendar | `src_official` | 52 | 52 |
| The venue's own calendar | `src_venue` | 52 | 52 |
| Contracted ticketing (Ticketmaster, SeatGeek) | `src_major_ticketing` | 52 | 52 |
| Self-serve ticketing (Eventbrite, Ticket Flare, ...) | `src_ticketing` | 28 | 28 |
| An organisation's own website | `src_organiser_site` | 28 | 38 |
| Listing site or social mirror | `src_listing_site` | 20 | 22 |
| Forwarded by a user or chat group | `src_community` | 10 | 12 |
| Two / three independent sources | `multi_source` | 8 / 12 | 8 / 12 |
| Only listing sites agree with each other | `multi_source` | 4 | 4 |
| Organiser is in the registry | `organiser_known` | 20 | 24 |
| An organiser is named, but not one in the registry | `organiser_named` | 5 | 5 |
| A registered annual event | `annual_known` | 18 | 18 |
| Same title seen in this feed 300+ days earlier | `track_record` | 12 | 18 |
| The listing itself says "annual" / "12th" | `annual_claimed` | 5 | 10 |
| Venue named | `venue_named` | 10 | 10 |
| Venue is in the registry | `venue_known` | 18 | 18 |
| Link goes to a ticketing platform | `ticket_platform` | 8 | - |
| Time, price, description present | `details_complete` | up to 8 | up to 5 |

**High** is 50 points or more, **medium** 35 or more, **low** below that.

Flags (shown as reasons, no points): `venue_undisclosed`, `venue_missing`,
`organiser_unknown`, `pay_direct`, `first_edition`, `price_unknown`.

## Rules that points cannot outvote

1. **High needs someone accountable.** A source that stands behind its
   listings (curated, official, venue, contracted ticketing, the organiser's
   own site), a known organiser, a track record, or two independent solid
   sources. A self-serve ticketing page, a listing site or a forwarded post
   stops at medium on its own. A free event may also reach high as a
   registered annual event.
2. **Undisclosed venue** ("secret location", "location sent after payment"):
   low when paid or price unknown; at most medium when free.
3. **No venue** (blank or only the town) on a listing site or forwarded post:
   low when paid or price unknown.
4. **Money sent directly** (cash app, e-transfer, "DM for tickets") on a
   listing site or forwarded post: low.
5. **Borrowed names.** An organiser or festival name carried only by a
   forwarded post never lifts a paid event; on a free event it earns points
   but never makes the listing accountable.

Rules 2 to 4 never apply to an accountable source or a known organiser.

## Feed contract (schema_version 3)

```json
"organiser": "Rotary Clubs of The Bahamas",
"confidence": {"track": "paid", "level": "high",
               "reasons": ["src_organiser_site", "organiser_known", "venue_named", "details_complete"]}
```

Both keys are additive; older app versions ignore them. `confidence` is null
on a record produced before the feature. The numeric score stays in the
per-market `events.csv` (columns Confidence, Confidence Track, Confidence
Score, Confidence Reasons, Organiser) and is not published.

## Where things live

| File | Role |
|---|---|
| `confidence.py` | source classes, weights, thresholds, caps, registry and history classes |
| `registry/<CC>.json` | organisers, venues and annual events for one country |
| `feeds/health/seen/<market>.json` | earliest date each title was listed for; written by each scrape run on the node, not in git |
| `comprehensive_bahamas_scraper.py` | `TransformEngine.confidence()` scores each deduplicated event; `_feed_record()` publishes it |
| `inbox/extract.py` | asks the model for the organiser a flyer names |
| `tests/test_confidence.py` | the owner's examples and every cap |

A market source can be reclassified in its market file:
`"jsonld#somecouncil": {"class": "official", ...}`. An unlisted reader counts
as a listing site.

## Tuning

```
python confidence.py --market bs-nassau              # split by level, track, source class
python confidence.py --market bs-nassau --show low   # list the events at one level
python -m unittest discover -s tests
```

The report re-scores the last `feeds/<market>/events.csv` without touching
the network or the history file. Nassau feed of 6 Oct 2026: 47 % high,
28 % medium, 24 % low.

## Registry upkeep

`registry/BS.json` is a draft seed list for the owner to edit. `aliases` match
whole words in an organiser field or an event title, so keep them specific.
`hosts` is only for an organiser's own website, never a general calendar: an
event listed on that host is treated as that organiser's event.

Markets without a registry file still work: source class, corroboration,
venue and details decide, and track record builds up from the first scrape
run onward. Expect mostly medium in ticketing-only markets (Kingston, Port of
Spain) until a registry or a year of history exists.

## In the app (v0.11.0, Room v5)

- Feed card: three bars in a small pill (3 filled = high, 2 = medium, 1 = low),
  read out by screen readers as "High confidence" and so on. No text on the
  card, so a day of listings stays quiet.
- Detail page: "High / Medium / Low confidence" with the caption "Listing
  confidence. Tap to see why."; tapping lists the reasons and the fixed line
  "Based on public information about this listing. 0 FOMO does not verify
  events or organisers."
- Low confidence on a paid event: a caution above the ticket link. Free events
  and events with no price information never show it.
- "Hosted by <organiser>" when the feed names one.
- Feed order is unchanged (by date and time). Events are not hidden or moved
  on confidence.
- Wording lives in `res/values/strings_confidence.xml`; es, fr, pt, ht and nl
  are machine drafts (native review owed, like the rest of those locales).
- An event from a feed without the block shows no bars at all.

## Not built yet

- A filter or sort by confidence in the feed.
- Reports from the app's "Report this listing" lowering a level.
- Organisers earning registry standing automatically from repeat listings.
- Inbox auto-approval (`inbox/review.py`) using the level instead of the
  extraction score alone.
- Registries for countries other than the Bahamas.
