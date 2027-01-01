#!/usr/bin/env bash
# =============================================================================
# scrape_and_publish.sh - the daily cloud run for 0 FOMO (2026-12-04).
#
# Replaces the Windows scheduled task "ZeroFomoFeedScrape" (scrape_and_publish.ps1
# on a desk machine). Runs on the inbox node as user `zerofomo` from the systemd
# timer zerofomo-scrape.timer, so no personal or office computer is involved:
#
#   1. Community inbox: extract + auto-review the submissions already on this
#      node (no copy step any more), 90-day retention.
#   2. Every market in markets/*.json -> feeds/<id>/events.json + manifest.
#   3. Source health roll-up (weekly: watchlist re-probe).
#   4. Weekly source discovery; bridge maps refreshed locally.
#   5. Export: feeds (events.json per market) and the pending discovery changes
#      (a patch against main) are packed into $EXPORT, which inbox/server.py
#      serves at GET /export.tgz. The Pages workflow downloads it, merges the
#      feeds per market (merge_feeds.py) and commits the discovery patch.
#      Approved community events travel too (approved/<market>.json).
#
# The node holds no GitHub credential: it only reads the public repository.
# (The organisation has deploy keys disabled, so nothing here pushes.)
#
#   scrape_and_publish.sh [--no-export] [--export-only] [--discover] [--no-discover]
#                         [--markets "id id ..."]
# =============================================================================
set -uo pipefail

ROOT=/opt/zerofomo
REPO=$ROOT/repo
PY=$ROOT/venv/bin/python
LOG=$ROOT/scrape.log
STAMP=$ROOT/.last-discovery
export HOME=$ROOT
export INBOX_DATA_DIR=${INBOX_DATA_DIR:-/var/lib/zerofomo-inbox}
EXPORT=$INBOX_DATA_DIR/export/node-export.tgz
export PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8
DISCOVERY_PATHS="markets sources_watchlist.json inbox/bridges"

NO_EXPORT=0; EXPORT_ONLY=0; DISCOVER=0; NO_DISCOVER=0; ONLY_MARKETS=""
while [ $# -gt 0 ]; do
  case "$1" in
    --no-export) NO_EXPORT=1 ;;
    --export-only) EXPORT_ONLY=1 ;;
    --discover) DISCOVER=1 ;;
    --no-discover) NO_DISCOVER=1 ;;
    --markets) ONLY_MARKETS="$2"; shift ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done

# One run at a time; keep the log under ~5 MB.
exec 9>"$ROOT/.scrape.lock"
flock -n 9 || { echo "another run holds the lock" >&2; exit 0; }
[ -f "$LOG" ] && [ "$(stat -c %s "$LOG")" -gt 5000000 ] && mv -f "$LOG" "$LOG.1"
exec >>"$LOG" 2>&1

say() { echo "$(date -u +%FT%TZ) $*"; }
notify() {  # status text only
  [ -n "${FIE_NTFY_TOPIC:-}" ] || return 0
  curl -fsS -m 15 -H "Title: $1" -H "Priority: ${3:-default}" -d "$2" "https://ntfy.sh/$FIE_NTFY_TOPIC" >/dev/null || true
}
fail() { say "=== Scrape FAILED: $* ==="; notify "0 FOMO scrape FAILED" "$*" high; exit 1; }

say "=== Scrape started on $(hostname) ==="
cd "$REPO" || fail "repository clone missing at $REPO"

# Pipeline code and market files come from main. The only local edits are
# discovery's own files that the workflow has not committed yet: they are set
# aside, the clone is moved to main, and they are put back on top. Once main
# carries them the put-back is a no-op.
if git fetch -q origin main; then
  # shellcheck disable=SC2086
  if [ -n "$(git status --porcelain -- $DISCOVERY_PATHS)" ]; then
    git stash push -q -u -- $DISCOVERY_PATHS
    git reset -q --hard origin/main
    if ! git stash pop -q; then
      say "pending discovery changes conflict with main - dropped (rediscovered next week)"
      git reset -q --hard origin/main; git stash drop -q || true
    fi
  else
    git reset -q --hard origin/main
  fi
else
  say "fetch failed - running the code already here"
fi

if [ "$EXPORT_ONLY" -eq 0 ]; then
  # 1. Community inbox. Best effort: never blocks the scrape.
  say "--- inbox ---"
  # Local news feeds -> submissions (inbox/news_sources.json); extract reads them next.
  "$PY" inbox/news_bridge.py --data "$INBOX_DATA_DIR" || say "news step failed ($?)"
  "$PY" inbox/extract.py --data "$INBOX_DATA_DIR" || say "extract step failed ($?)"
  "$PY" inbox/review.py auto || say "review step failed ($?)"
  "$PY" inbox/review.py purge --days 90 || say "purge step failed ($?)"
  # Raw submission folders older than 90 days (site/privacy.html). Market
  # folders only, so bridge maps, state files and the export are never touched.
  find "$INBOX_DATA_DIR" -mindepth 2 -maxdepth 2 -type d -path "$INBOX_DATA_DIR/[a-z][a-z]-*" -mtime +90 -exec rm -rf {} + || true

  # 2. Every market, best effort: one broken city never blocks the rest.
  failed=""
  markets=${ONLY_MARKETS:-$("$PY" comprehensive_bahamas_scraper.py --list-markets 2>/dev/null)}
  [ -n "$markets" ] || fail "no markets listed"
  for m in $markets; do
    say "--- market $m ---"
    "$PY" comprehensive_bahamas_scraper.py --market "$m" --delay 1.5 --no-details || failed="$failed $m"
  done
  "$PY" build_markets_manifest.py || say "manifest step failed ($?)"
  [ -n "$failed" ] && say "Markets below floor / failed:$failed"

  # Weekly work is age-based: due when the stamp is six or more days old.
  weekly=0
  if [ "$DISCOVER" -eq 1 ] || [ ! -f "$STAMP" ] || [ -n "$(find "$STAMP" -mtime +5 2>/dev/null)" ]; then weekly=1; fi

  # 3. Source health.
  health_args="--record --report --notify"
  [ "$weekly" -eq 1 ] && health_args="$health_args --probe"
  # shellcheck disable=SC2086
  "$PY" source_health.py $health_args || say "source health step failed ($?)"

  # 4. Source discovery (weekly, or --discover). Its edits stay in the working
  #    tree; step 5 exports them as a patch for the workflow to commit.
  if [ "$weekly" -eq 1 ] && [ "$NO_DISCOVER" -eq 0 ] && [ -z "$ONLY_MARKETS" ]; then
    say "--- discovery ---"
    date -u +%FT%TZ > "$STAMP"
    "$PY" discover_sources.py --needy --limit "${DISCOVER_LIMIT:-10}" --expand \
      --expand-limit "${EXPAND_LIMIT:-10}" --retire --notify || say "discovery step failed ($?)"
    # Bridge maps: the bridges re-read them every poll.
    for f in reddit_markets.json telegram_public.json; do
      [ -f "inbox/bridges/$f" ] && install -D -m 0640 "inbox/bridges/$f" "$INBOX_DATA_DIR/bridges/$f"
    done
  fi
fi

# 5. Export for the Pages workflow.
if [ "$NO_EXPORT" -eq 0 ]; then
  [ -d feeds ] || fail "feeds/ missing - nothing to export"
  stage=$(mktemp -d)
  mkdir -p "$stage/feeds"
  n=0
  for d in feeds/*/; do
    id=$(basename "$d")
    [ -f "$d/events.json" ] || continue
    mkdir -p "$stage/feeds/$id" && cp "$d/events.json" "$stage/feeds/$id/events.json" && n=$((n + 1))
  done
  [ "$n" -gt 0 ] || { rm -rf "$stage"; fail "no market feeds to export"; }
  # Approved community events, so the workflow's own scrape lists them too
  # (community_carry.py restore); before this they reached the feed only
  # through the node's feeds and dropped out whenever the node was down.
  if ls inbox/approved/*.json >/dev/null 2>&1; then
    mkdir -p "$stage/approved" && cp inbox/approved/*.json "$stage/approved/"
  fi
  # shellcheck disable=SC2086
  git add -A -- $DISCOVERY_PATHS
  # shellcheck disable=SC2086
  git diff --cached --binary origin/main -- $DISCOVERY_PATHS > "$stage/discovery.patch"
  [ -s "$stage/discovery.patch" ] || rm -f "$stage/discovery.patch"
  printf '{"generated_at":"%s","host":"%s","base":"%s","markets":%d,"discovery_patch":%s}\n' \
    "$(date -u +%FT%TZ)" "$(hostname)" "$(git rev-parse origin/main)" "$n" \
    "$([ -f "$stage/discovery.patch" ] && echo true || echo false)" > "$stage/export.json"
  mkdir -p "$(dirname "$EXPORT")"
  tar -czf "$EXPORT.tmp" -C "$stage" . && mv -f "$EXPORT.tmp" "$EXPORT" || fail "export archive not written"
  rm -rf "$stage"
  say "Exported $n market feed(s) -> $EXPORT ($(stat -c %s "$EXPORT") bytes)"
fi

say "=== Scrape finished OK ==="
