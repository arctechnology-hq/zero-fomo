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
#   4. Weekly source discovery -> commit to main, bridge maps refreshed locally.
#   5. feeds/ pushed as the single-commit orphan branch `feed-data`; the Pages
#      workflow merges it per market (merge_feeds.py).
#
# Pushing needs the deploy key at $KEY (write access to this one repository).
# Without it every step still runs and the two pushes are logged as skipped.
#
#   scrape_and_publish.sh [--no-publish] [--publish-only] [--discover] [--no-discover]
#                         [--markets "id id ..."]
# =============================================================================
set -uo pipefail

ROOT=/opt/zerofomo
REPO=$ROOT/repo
PY=$ROOT/venv/bin/python
KEY=$ROOT/.ssh/id_ed25519
LOG=$ROOT/scrape.log
STAMP=$ROOT/.last-discovery
PUSH_URL=git@github.com:arctechnology-hq/zero-fomo.git
export HOME=$ROOT
export INBOX_DATA_DIR=${INBOX_DATA_DIR:-/var/lib/zerofomo-inbox}
export PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8
export GIT_SSH_COMMAND="ssh -i $KEY -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o BatchMode=yes"

NO_PUBLISH=0; PUBLISH_ONLY=0; DISCOVER=0; NO_DISCOVER=0; ONLY_MARKETS=""
while [ $# -gt 0 ]; do
  case "$1" in
    --no-publish) NO_PUBLISH=1 ;;
    --publish-only) PUBLISH_ONLY=1 ;;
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
can_push() { [ -f "$KEY" ]; }

say "=== Scrape started on $(hostname) ==="
cd "$REPO" || fail "repository clone missing at $REPO"

# Pipeline code and market files come from main. Local edits are only ever
# discovery's own files, which are committed below; anything else is dropped.
git fetch -q origin main || say "fetch failed - running the code already here"
if ! git merge -q --ff-only origin/main 2>/dev/null; then
  git rebase -q origin/main 2>/dev/null || { git rebase --abort 2>/dev/null; say "local history diverged from main - continuing on the local copy"; }
fi

if [ "$PUBLISH_ONLY" -eq 0 ]; then
  # 1. Community inbox. Best effort: never blocks the scrape.
  say "--- inbox ---"
  "$PY" inbox/extract.py --data "$INBOX_DATA_DIR" || say "extract step failed ($?)"
  "$PY" inbox/review.py auto || say "review step failed ($?)"
  "$PY" inbox/review.py purge --days 90 || say "purge step failed ($?)"
  # Raw submission folders older than 90 days (site/privacy.html). Market
  # folders only, so bridge maps and state files are never touched.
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

  # 4. Source discovery (weekly, or --discover).
  if [ "$weekly" -eq 1 ] && [ "$NO_DISCOVER" -eq 0 ] && [ -z "$ONLY_MARKETS" ]; then
    say "--- discovery ---"
    date -u +%FT%TZ > "$STAMP"
    "$PY" discover_sources.py --needy --limit "${DISCOVER_LIMIT:-10}" --expand \
      --expand-limit "${EXPAND_LIMIT:-10}" --retire --notify || say "discovery step failed ($?)"
    paths="markets sources_watchlist.json inbox/bridges"
    # shellcheck disable=SC2086
    if [ -n "$(git status --porcelain -- $paths)" ]; then
      git add -- $paths
      git -c user.name="0 FOMO discovery" -c user.email="noreply@0fomo.app" commit -q \
        -m "discovery: sources/markets adopted on $(date -u +%F) (automated weekly run)" -- $paths
      if can_push; then
        git push -q "$PUSH_URL" HEAD:main || say "discovery commit not pushed ($?)"
      else
        say "discovery commit kept locally - no deploy key at $KEY"
      fi
    fi
    # Bridge maps: the bridges re-read them every poll.
    for f in reddit_markets.json telegram_public.json; do
      [ -f "inbox/bridges/$f" ] && install -D -m 0640 "inbox/bridges/$f" "$INBOX_DATA_DIR/bridges/$f"
    done
  fi
fi

# 5. Publish feeds/ as the single-commit orphan branch `feed-data`.
#    Plumbing only: the working tree and main's index are never touched.
if [ "$NO_PUBLISH" -eq 0 ]; then
  [ -d feeds ] || fail "feeds/ missing - nothing to publish"
  idx=$(mktemp)
  rm -f "$idx"
  GIT_INDEX_FILE=$idx git add -f feeds
  tree=$(GIT_INDEX_FILE=$idx git write-tree)
  rm -f "$idx"
  commit=$(git -c user.name="0 FOMO feeds" -c user.email="noreply@0fomo.app" \
    commit-tree "$tree" -m "feeds: $(date -u +%FT%TZ) from $(hostname)")
  [ -n "$tree" ] && [ -n "$commit" ] || fail "feed-data tree/commit not produced"
  if can_push; then
    git push -q -f "$PUSH_URL" "$commit:refs/heads/feed-data" || fail "git push feed-data failed"
    say "Pushed feed-data $commit"
  else
    say "feed-data $commit built but not pushed - no deploy key at $KEY"
  fi
fi

say "=== Scrape finished OK ==="
