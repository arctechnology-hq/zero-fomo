#!/usr/bin/env python3
"""0 FOMO inbox — the "Share to 0 FOMO" receiver (docs/GLOBAL_DESIGN.md §3).

Standard library only so it runs on the OCI Ampere node (or anywhere) with no
pip install. Stores each submission as a folder under DATA_DIR:

    <market>/<submission_id>/submission.json   what the app sent (text, url, hint)
    <market>/<submission_id>/image.<ext>       the shared image, if any

Extraction and review happen elsewhere (inbox/extract.py, inbox/review.py);
this process only receives, validates, rate-limits and stores.

    POST /submit      JSON body, see MAX_* limits below
    GET  /health      {"ok": true, "pending": n}
    GET  /export.tgz  the node run's feeds + discovery patch (token required)

Env:  INBOX_DATA_DIR (default ./data)   INBOX_PORT (default 8787)
      INBOX_TOKEN (required; the app sends it as X-Inbox-Token - it ships in
                   every APK, so treat it as public: the limits below, not
                   the token, are what stop abuse)
      INBOX_EXPORT_TOKEN (secret for GET /export.tgz; falls back to
                   INBOX_TOKEN with a warning until it is set)
      INBOX_BIND (default 127.0.0.1: Apache and the bridges are local)
"""
from __future__ import annotations

import base64
import hmac
import shutil
import json
import os
import re
import secrets
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DATA_DIR = os.environ.get("INBOX_DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
PORT = int(os.environ.get("INBOX_PORT", "8787"))
TOKEN = os.environ.get("INBOX_TOKEN", "").strip()
EXPORT_TOKEN = os.environ.get("INBOX_EXPORT_TOKEN", "").strip()
BIND = os.environ.get("INBOX_BIND", "127.0.0.1")
EXPORT_FILE = os.environ.get("INBOX_EXPORT_FILE", os.path.join(DATA_DIR, "export", "node-export.tgz"))

MAX_BODY = 6 * 1024 * 1024          # 6 MB: a phone photo re-encoded by the app
MAX_TEXT = 8000
MAX_PER_DEVICE_PER_HOUR = 30
MAX_PER_IP_PER_HOUR = int(os.environ.get("INBOX_MAX_PER_IP_PER_HOUR", "60"))
MAX_PUBLIC_PER_HOUR = int(os.environ.get("INBOX_MAX_PUBLIC_PER_HOUR", "600"))
MIN_FREE_BYTES = int(os.environ.get("INBOX_MIN_FREE_MB", "1024")) * 1024 * 1024
MARKET_RX = re.compile(r"^[a-z]{2}-[a-z0-9-]{2,40}$")
KINDS = {"text", "url", "image"}
IMAGE_EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}

_rate_lock = threading.Lock()
_rate: dict[str, list[float]] = {}


def _rate_ok(keys: list[tuple[str, int]]) -> bool:
    """Every (key, limit) must have room in the last hour; only then is one
    hit recorded against each. Keys: device (client-chosen, so weak), the
    client IP and the public total. Old entries are pruned as we go."""
    now = time.time()
    with _rate_lock:
        if len(_rate) > 5000:
            for k in [k for k, v in _rate.items() if not v or now - v[-1] >= 3600]:
                del _rate[k]
        windows = {k: [t for t in _rate.get(k, []) if now - t < 3600] for k, _ in keys}
        ok = all(len(windows[k]) < limit for k, limit in keys)
        for k, _ in keys:
            if ok:
                windows[k].append(now)
            _rate[k] = windows[k]
        return ok


def _token_ok(given: str, expected: str) -> bool:
    return bool(expected) and hmac.compare_digest(given.encode(), expected.encode())


def _disk_ok() -> bool:
    try:
        return shutil.disk_usage(DATA_DIR).free >= MIN_FREE_BYTES
    except OSError:
        return True


_pending_cache: tuple[float, int] = (0.0, 0)


def _pending_count() -> int:
    """Cached for a minute: /health is public and walks the whole tree."""
    global _pending_cache
    if time.time() - _pending_cache[0] < 60:
        return _pending_cache[1]
    n = 0
    if not os.path.isdir(DATA_DIR):
        return 0
    for market in os.listdir(DATA_DIR):
        mdir = os.path.join(DATA_DIR, market)
        if not os.path.isdir(mdir):
            continue
        for sid in os.listdir(mdir):
            sdir = os.path.join(mdir, sid)
            if os.path.isdir(sdir) and not os.path.exists(os.path.join(sdir, "extracted.json")):
                n += 1
    _pending_cache = (time.time(), n)
    return n


class Handler(BaseHTTPRequestHandler):
    server_version = "ZeroFomoInbox/1.0"
    timeout = 30          # a client trickling its body cannot hold a thread for hours

    def _client_ip(self) -> str:
        """The caller's address. inbox.0fomo.app is proxied by Cloudflare and
        then the local Apache, so Apache's peer (the last X-Forwarded-For
        entry) is a Cloudflare edge shared by many users: Cloudflare's
        CF-Connecting-IP names the real client. A caller reaching Apache
        directly could forge that header, which only moves it between per-IP
        buckets; the public hourly total still holds. A local caller with no
        forwarding header is a bridge on this node ("" = local)."""
        peer = self.client_address[0]
        if peer not in ("127.0.0.1", "::1"):
            return peer
        cf = self.headers.get("CF-Connecting-IP", "").strip()
        if cf:
            return cf
        fwd = self.headers.get("X-Forwarded-For", "")
        return fwd.split(",")[-1].strip() if fwd else ""

    def log_message(self, fmt, *args):  # quieter default log line
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/") in ("", "/health"):
            self._send(200, {"ok": True, "pending": _pending_count()})
        elif self.path.split("?")[0] == "/export.tgz":
            # The node's daily run (infra/node/scrape_and_publish.sh) leaves its
            # feeds and pending discovery patch here; the Pages workflow pulls it.
            if not _token_ok(self.headers.get("X-Inbox-Token", ""), EXPORT_TOKEN or TOKEN):
                self._send(401, {"ok": False, "error": "bad token"})
                return
            try:
                with open(EXPORT_FILE, "rb") as fh:
                    blob = fh.read()
            except OSError:
                self._send(404, {"ok": False, "error": "no export yet"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/gzip")
            self.send_header("Content-Length", str(len(blob)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(blob)
        else:
            self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if self.path.rstrip("/") != "/submit":
            self._send(404, {"ok": False, "error": "not found"})
            return
        if not _token_ok(self.headers.get("X-Inbox-Token", ""), TOKEN):
            self._send(401, {"ok": False, "error": "bad token"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length <= 0 or length > MAX_BODY:
            self._send(413, {"ok": False, "error": "body size"})
            return
        if not _disk_ok():
            self._send(503, {"ok": False, "error": "inbox full, try later"})
            return
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError, OSError):
            self._send(400, {"ok": False, "error": "invalid json"})
            return
        if not isinstance(body, dict):
            self._send(400, {"ok": False, "error": "invalid json"})
            return

        market = str(body.get("market") or "").lower()
        kind = str(body.get("kind") or "").lower()
        device = str(body.get("device") or "")[:64]
        text = str(body.get("text") or "")[:MAX_TEXT]
        url = str(body.get("url") or "")[:2000]
        hint = str(body.get("source_hint") or "")[:120]
        image_b64 = body.get("image_base64")
        image_type = str(body.get("image_type") or "")

        if not MARKET_RX.match(market) or kind not in KINDS or not device:
            self._send(400, {"ok": False, "error": "market, kind and device are required"})
            return
        if kind == "image" and (not image_b64 or image_type not in IMAGE_EXT):
            self._send(400, {"ok": False, "error": "image_base64 + image_type (jpeg/png/webp) required"})
            return
        if kind in ("text", "url") and not (text or url):
            self._send(400, {"ok": False, "error": "text or url required"})
            return
        raw = b""
        if kind == "image":
            try:
                raw = base64.b64decode(image_b64, validate=True)
            except (ValueError, TypeError):
                self._send(400, {"ok": False, "error": "image_base64 not valid base64"})
                return
        ip = self._client_ip()
        keys = [("dev:" + device, MAX_PER_DEVICE_PER_HOUR)]
        if ip:   # public traffic: per address and in total (bridges are local)
            keys += [("ip:" + ip, MAX_PER_IP_PER_HOUR), ("public", MAX_PUBLIC_PER_HOUR)]
        if not _rate_ok(keys):
            self._send(429, {"ok": False, "error": "slow down"})
            return

        # Validated in full before anything touches the disk.
        sid = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(4)
        sdir = os.path.join(DATA_DIR, market, sid)
        os.makedirs(sdir, exist_ok=True)
        record = {
            "id": sid, "market": market, "kind": kind, "device": device,
            "received_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "text": text, "url": url, "source_hint": hint,
            "app_version": str(body.get("app_version") or "")[:32],
        }
        if kind == "image":
            fn = f"image.{IMAGE_EXT[image_type]}"
            with open(os.path.join(sdir, fn), "wb") as fh:
                fh.write(raw)
            record["image"] = fn
        with open(os.path.join(sdir, "submission.json"), "w", encoding="utf-8") as fh:
            json.dump(record, fh, ensure_ascii=False, indent=1)
        self._send(202, {"ok": True, "id": sid, "status": "queued"})


def main() -> int:
    if not TOKEN:
        print("INBOX_TOKEN is not set - refusing to start an open inbox", file=sys.stderr)
        return 2
    if not EXPORT_TOKEN:
        print("warning: INBOX_EXPORT_TOKEN not set - /export.tgz accepts the app token", file=sys.stderr)
    os.makedirs(DATA_DIR, exist_ok=True)
    srv = ThreadingHTTPServer((BIND, PORT), Handler)
    srv.daemon_threads = True
    print(f"0 FOMO inbox listening on {BIND}:{PORT}, data at {DATA_DIR}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
