#!/usr/bin/env bash
# Install / update the 0 FOMO scrape job on the inbox node. Idempotent; run as a
# sudoer:  ssh fie-worker 'sudo bash /opt/zerofomo/repo/infra/node/install.sh'
# (first time: clone https://github.com/arctechnology-hq/zero-fomo.git to
# /opt/zerofomo/repo as user zerofomo, then run this).
set -euo pipefail
ROOT=/opt/zerofomo
REPO=$ROOT/repo

id -u zerofomo >/dev/null 2>&1 || useradd --system --home /var/lib/zerofomo-inbox --shell /usr/sbin/nologin zerofomo
install -d -o zerofomo -g zerofomo -m 0755 "$ROOT"
install -d -o zerofomo -g zerofomo -m 0750 /var/lib/zerofomo-inbox/export
[ -d "$REPO/.git" ] || sudo -u zerofomo git clone -q https://github.com/arctechnology-hq/zero-fomo.git "$REPO"
[ -x "$ROOT/venv/bin/python" ] || sudo -u zerofomo python3 -m venv "$ROOT/venv"
sudo -u zerofomo "$ROOT/venv/bin/pip" -q install --upgrade pip
sudo -u zerofomo "$ROOT/venv/bin/pip" -q install requests beautifulsoup4 lxml pandas python-dateutil openpyxl rapidfuzz playwright
# Browser for the sources that sit behind a JavaScript challenge. Best effort:
# those sources report "failed" without it and every other source still runs.
apt-get install -y -q libatomic1 >/dev/null 2>&1 || true
"$ROOT/venv/bin/playwright" install-deps chromium >/dev/null 2>&1 || echo "playwright system packages not installed"
sudo -u zerofomo env HOME="$ROOT" "$ROOT/venv/bin/playwright" install chromium >/dev/null 2>&1 || echo "playwright chromium not installed"

[ -f /etc/zerofomo-scrape.env ] || { install -m 0600 /dev/null /etc/zerofomo-scrape.env; echo "created empty /etc/zerofomo-scrape.env - add the API keys"; }
install -m 0644 "$REPO/infra/node/zerofomo-scrape.service" /etc/systemd/system/zerofomo-scrape.service
install -m 0644 "$REPO/infra/node/zerofomo-scrape.timer" /etc/systemd/system/zerofomo-scrape.timer
systemctl daemon-reload
systemctl enable --now zerofomo-scrape.timer
systemctl list-timers zerofomo-scrape.timer --no-pager | sed -n 1,3p
echo "the run serves its result at https://inbox.0fomo.app/export.tgz (inbox/server.py); redeploy the inbox if that route is missing"
