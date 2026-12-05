# 0 FOMO — Local Events Platform (launch market: Bahamas)

Monorepo for the **0 FOMO** Android events app and its data pipeline,
covering New Providence, Bahamas (rolling two-year window).

```
comprehensive_bahamas_scraper.py   ETL pipeline: 11 sources -> dedup -> feed
manual_events.json                 Hand-curated events (social-media-only promos)
scrape_and_publish.ps1             Retired Windows scrape (manual runs only; see infra/node/)
.github/workflows/                 Cloud scrape + GitHub Pages feed publishing
zero_fomo/                         Android app (Kotlin, Jetpack Compose)
```

## Data pipeline

17 Bahamas sources with per-source error isolation: Ticket Flare (embedded
Vue JSON), ETickets Live, Eventbrite (`__SERVER_DATA__`), AllEvents.in,
Bandsintown (Playwright — Cloudflare-guarded), Songkick, Reggaeville,
BahaEvents, Bid Bahamas, BahamasLocal, curated `manual_events.json`, and
since 2026-09-25 the official/venue calendars: bahamas.com (Ministry of
Tourism JSON endpoint), Tourism Today, Nassau Paradise Island Promotion
Board, Atlantis, Baha Mar and Tikkets — see `docs/SOURCES_BS.md` for the
survey and the rejected candidates. Cross-source fuzzy deduplication melts
cross-listed events into single records. Since 2026-10-15 the Family Islands
are markets of their own — Abaco (`bs-marsh-harbour`), Exuma (`bs-george-town`),
Eleuthera & Harbour Island (`bs-governors-harbour`), Bimini (`bs-alice-town`) —
fed by the Ministry calendars split by island plus the prose year calendars
(Waterway Guide, the Abaco Sun) through the `dated-list` reader.

Since 2026-09-25 the same pipeline covers the wider Caribbean: 33 market
files (Jamaica, Trinidad & Tobago, Barbados, Cayman, the OECS islands, Aruba /
Curaçao / Bonaire, Bermuda, Turks & Caicos, USVI, Puerto Rico, Dominican
Republic, Sint Maarten, Guyana, Belize, Haiti, Cuba, South Florida) fed by
region-wide platforms (TriniJungleJuice API, Caribtix, Ticketpal, Island
E-Tickets, TicketsPlus, Beats To Rap On, Tikkets) plus three generic readers
(`tribe`, `wp-posts`, `jsonld`) that turn a tourism-board site into a source
with one line of market config. Survey, filters and rejects:
`docs/SOURCES_CARIBBEAN.md`.

### Source health (the active watch)

Every market run writes `feeds/<market>/status.json` (per-source ok / events /
pages / note). `source_health.py` rolls those into `feeds/health/history.jsonl`,
flags a source as **dead** (median > 0 over the last 14 runs, now zero for 3
runs), **failed** (2 consecutive exceptions) or **revived**, flags a market
**drop** (exported < 50 % of its 7-run median), writes `feeds/health/report.json`
and pushes the status lines to the phone via ntfy (`FIE_NTFY_TOPIC`). Weekly it
also re-probes `sources_watchlist.json` (parked, seasonal and unverified
candidates such as Bahamas Carnival, Tikkets country deployments, Eventbrite
slugs, Beats To Rap On country pages) so a site that comes alive is named in
the alert with the market key to adopt it under. `scrape_and_publish.ps1` runs
`--record --report --notify` after the market loop; run `--probe` by hand any time.

### Source discovery (self-expanding, since 2026-10-01)

`discover_sources.py` finds sources on its own: it searches the public web in
each market's language(s) (DuckDuckGo lite, Bing RSS), harvests Eventbrite /
allevents.in / Luma slugs, probes every other domain for something readable
(The Events Calendar REST, WordPress event post types, schema.org Event
nodes, iCalendar links, RSS feeds, card listings), runs the matching reader
in-process to count upcoming events for the market, and adopts what yields
≥ 3 into `markets/<id>.json` with `_auto` provenance (thin results go to the
watchlist; `_auto` sources the health watch reports dead are retired). It
also finds subreddits and public Telegram channels for the bridges
(`inbox/bridges/*.json`) and, with `--expand`, opens markets in countries that
have none, keeping a country only when a real source was found. Weekly (first daily
run ≥ 6 days after the last discovery) the task runs the weakest ten markets, ten new countries and retirements,
then commits the market changes to `main`. Readers it can adopt: `ics`,
`rss`, `html-cards`, `dated-list`, `jsonld`, `tribe`, `wp-posts`, `allevents.in`
(any city), `meetup`, `luma`. Full story: `docs/SOURCE_DISCOVERY.md`.

```
python discover_sources.py --market lc-castries --dry-run -v
python discover_sources.py --needy --limit 10 --expand --expand-limit 10 --retire
```

```
pip install requests beautifulsoup4 lxml pandas python-dateutil openpyxl rapidfuzz playwright
playwright install chromium
python comprehensive_bahamas_scraper.py
```

Outputs: `New_Providence_Events.xlsx` (+ CSV) for humans,
`New_Providence_Events.json` (schema_version 2) as the app feed —
publish it as `events.json` on any static host.

### Markets (global, since 2026-09-15)

One pipeline run = one market. `markets/<id>.json` declares the sources (with
per-source params such as the Eventbrite location slug), the geo centre and
radius for the API sources, timezone and currency:

```
python comprehensive_bahamas_scraper.py --list-markets
python comprehensive_bahamas_scraper.py --market us-miami          # -> feeds/us-miami/events.json
python build_markets_manifest.py                                    # -> feeds/markets.json
```

Keyed global sources (`ticketmaster`, `seatgeek`) read `TICKETMASTER_API_KEY`
and `SEATGEEK_CLIENT_ID` (+ optional `SEATGEEK_CLIENT_SECRET`) and skip cleanly
when unset. The app fetches `feeds/markets.json` and syncs the nearest markets to
the user's city; see `docs/GLOBAL_DESIGN.md`.

Two producers feed Pages, both in the cloud (since 2026-12-04; no desk machine
is involved). GitHub Actions runs every market every 6 hours. The inbox node
runs `infra/node/scrape_and_publish.sh` daily at 10:00 UTC (systemd timer
`zerofomo-scrape.timer`, installed by `infra/node/install.sh`): it processes the
community inbox where the submissions already are, runs the same markets, the
source health roll-up and the weekly discovery pass, and serves the result at
`https://inbox.0fomo.app/export.tgz` (token-protected). The node holds no GitHub
credential: the workflow downloads the export, merges the feeds per market
(`merge_feeds.py`: richer and not older than 36 h wins) and commits the
discovery patch to main. The old `feed-data` branch is no longer read. Eventbrite is read
through its search endpoint, which answers datacenter IPs (the `/d/<slug>/`
listing pages return 405 there), so neither producer needs a residential IP.
`scrape_and_publish.ps1` is the retired Windows version, kept for manual runs;
its scheduled task `ZeroFomoFeedScrape` should stay unregistered.

### Community inbox ("Share to 0 FOMO")

`inbox/` is the forwarding pipeline (docs/GLOBAL_DESIGN.md §2c, §3): the app's
share target posts flyers, captions and links to `inbox/server.py`
(stdlib, runs on fie-worker-1 as `inbox.0fomo.app`), `inbox/extract.py` turns
them into event records with Gemini (DeepSeek fallback for text), and
`inbox/review.py` approves them into `inbox/approved/<market>.json`, which the
pipeline's `community` source ingests.

```
python inbox/extract.py                 # every pending submission -> extracted.json
python inbox/review.py list             # what is waiting
python inbox/review.py auto             # approve confident, dated, venued events
python inbox/review.py approve <id> --set venue="Fish Fry, Arawak Cay"
```

## Android app

See [`zero_fomo/README.md`](zero_fomo/README.md) for the full architecture
map, build instructions, and scope decisions. Highlights: offline-first
Room cache; offline world gazetteer (252 countries, 12.5k places) plus the
Bahamian island gazetteer; approximate device location matched on-device;
country-tinted mark and accents; date + place + category + keyword filtering;
calendar export (Google / Outlook / .ics); saved-event reminders.

## Cloud feed (live at https://0fomo.app/events.json)

Push this repo to GitHub, enable **Settings → Pages → Source: GitHub Actions**,
and `.github/workflows/scrape-and-publish.yml` scrapes every 6 hours and
publishes the feed to `https://<user>.github.io/<repo>/events.json`.
Then point `FEED_BASE_URL` in `zero_fomo/app/build.gradle.kts` at it.
Note: Pages on a **private** repo requires a paid GitHub plan — either make
the repo public or use another static host.

## Planning docs

| Doc | Contents |
|---|---|
| [`docs/GLOBAL_DESIGN.md`](docs/GLOBAL_DESIGN.md) | Going global: location model, country colours, source matrix (APIs / scraping / forwarding / bots), market model |
| [`docs/ROADMAP.md`](docs/ROADMAP.md) | Phased execution roadmap, framework decision (KMP + Compose Multiplatform) |
| [`docs/CLOUD_ARCHITECTURE.md`](docs/CLOUD_ARCHITECTURE.md) | GCP core + OCI standby/scrapers + Backblaze B2 media, market/region model |
| [`docs/RELEASE_PLAYBOOK.md`](docs/RELEASE_PLAYBOOK.md) | Google Play (publisher ARC Technology) then App Store, step by step |
| [`docs/BRAND.md`](docs/BRAND.md) | Identity brief, palette, generative-AI logo prompt; assets in `branding/` |

CI: `.github/workflows/android-ci.yml` runs unit tests, lint and a debug APK on
every PR/push; a `v*` tag builds the signed AAB and ships it to the Play internal
track.
