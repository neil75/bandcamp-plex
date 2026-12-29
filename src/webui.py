"""Lightweight web UI for approval mode — runs on the Pi, no dependencies."""
from __future__ import annotations

import json
import logging
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path

log = logging.getLogger(__name__)


class _Handler(BaseHTTPRequestHandler):

    state_dir: Path  # set on the class before the server starts

    def do_GET(self) -> None:
        if self.path in ("/", "/review"):
            self._serve_review()
        elif self.path == "/items":
            self._serve_items()
        elif self.path == "/status":
            self._serve_status()
        else:
            self.send_error(404)

    def do_POST(self) -> None:
        if self.path == "/decisions":
            self._accept_decisions()
        elif self.path == "/reset":
            self._reset_decisions()
        else:
            self.send_error(404)

    # ---- endpoints -----------------------------------------------------------

    def _serve_review(self) -> None:
        pending_file = self.state_dir / "pending.json"
        if not pending_file.exists():
            self._send_html(_NO_PENDING_HTML)
            return
        if not pending_file.stat().st_size:
            self._send_html(_NO_PENDING_HTML)
            return
        self._send_html(_REVIEW_TEMPLATE)

    def _serve_items(self) -> None:
        pending_file = self.state_dir / "pending.json"
        if not pending_file.exists():
            data = b"[]"
        else:
            data = pending_file.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _serve_status(self) -> None:
        pending_file = self.state_dir / "pending.json"
        decisions_file = self.state_dir / "decisions.json"
        pending = 0
        if pending_file.exists():
            try:
                pending = len(json.loads(pending_file.read_text()))
            except Exception:
                pass
        has_decisions = decisions_file.exists()
        data = {"pending": pending, "decisions_waiting": has_decisions}
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def _accept_decisions(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        try:
            decisions = json.loads(body)
        except Exception:
            self.send_error(400, "Invalid JSON")
            return
        dl = len(decisions.get("download", []))
        ar = len(decisions.get("archive", []))
        decisions_file = self.state_dir / "decisions.json"
        decisions_file.write_text(json.dumps(decisions, indent=2))
        log.info("Decisions saved via web UI: %d to download, %d to archive", dl, ar)
        html = (_SAVED_HTML
                .replace("{{dl}}", str(dl))
                .replace("{{ar}}", str(ar)))
        self._send_html(html)

    def _reset_decisions(self) -> None:
        decisions_file = self.state_dir / "decisions.json"
        try:
            decisions_file.unlink()
        except FileNotFoundError:
            pass
        log.info("Decisions cleared via web UI")
        self.send_response(302)
        self.send_header("Location", "/")
        self.end_headers()

    # ---- helpers -------------------------------------------------------------

    def _send_html(self, html: str) -> None:
        body = html.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:
        log.debug("WebUI: " + fmt, *args)


def start_webui(state_dir: Path, port: int) -> HTTPServer:
    _Handler.state_dir = state_dir
    server = HTTPServer(("0.0.0.0", port), _Handler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    log.info("Approval web UI running on http://0.0.0.0:%d/", port)
    return server


# --------------------------------------------------------------------------- #
# HTML templates                                                              #
# --------------------------------------------------------------------------- #

_NO_PENDING_HTML = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bandcamp-Plex</title>
<style>
:root { --bg: #fff; --fg: #1a1a1a; --muted: #666; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #1a1a1a; --fg: #eee; --muted: #999; }
}
body { font-family: -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
       background: var(--bg); color: var(--fg); padding: 2rem; text-align: center; }
h1 { margin-bottom: 1rem; }
p { color: var(--muted); }
</style>
</head>
<body>
<h1>Bandcamp-Plex</h1>
<p>No items pending review.</p>
<p>The next sync will check for missing items and populate this page.</p>
</body>
</html>
"""

_SAVED_HTML = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bandcamp-Plex — Saved</title>
<style>
:root { --bg: #fff; --fg: #1a1a1a; --accent: #1db954; --muted: #666; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #1a1a1a; --fg: #eee; --accent: #1db954; --muted: #999; }
}
body { font-family: -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
       background: var(--bg); color: var(--fg); padding: 2rem; text-align: center; }
h1 { color: var(--accent); margin-bottom: 1rem; }
.stat { font-size: 1.2rem; margin: 0.5rem 0; }
p { color: var(--muted); margin-top: 1.5rem; }
</style>
</head>
<body>
<h1>Decisions Saved</h1>
<div class="stat">{{dl}} item(s) approved for download</div>
<div class="stat">{{ar}} item(s) archived (permanently ignored)</div>
<p>Changes will be applied on the next sync cycle.</p>
<p style="margin-top:1rem"><button onclick="resetDecisions()" style="background:var(--skip,#e74c3c);color:#fff;border:none;padding:0.5rem 1rem;border-radius:4px;cursor:pointer;font-size:0.9rem">Clear decisions and start over</button></p>
<script>
function resetDecisions() {
  if (!confirm('Clear all saved decisions? You can re-review items on the next page.')) return;
  fetch('/reset', {method:'POST'}).then(function(){ window.location='/'; });
}
</script>
</body>
</html>
"""

_REVIEW_TEMPLATE = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bandcamp-Plex Review</title>
<style>
:root {
  --bg: #fff; --fg: #1a1a1a; --card: #f5f5f5; --border: #ddd;
  --accent: #1db954; --accent-hover: #1ed760; --archive: #e74c3c;
  --archive-hover: #c0392b; --muted: #666;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #1a1a1a; --fg: #eee; --card: #2a2a2a; --border: #444;
    --accent: #1db954; --accent-hover: #1ed760; --archive: #e74c3c;
    --archive-hover: #c0392b; --muted: #999;
  }
}
* { box-sizing: border-box; margin: 0; padding: 0; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  background: var(--bg); color: var(--fg);
  padding: 1rem; max-width: 900px; margin: 0 auto;
  line-height: 1.5;
}
h1 { margin-bottom: 0.5rem; font-size: 1.5rem; }
.info { color: var(--muted); margin-bottom: 1rem; font-size: 0.9rem; }
.controls { display: flex; gap: 0.5rem; flex-wrap: wrap; margin-bottom: 1rem; }
.controls button, .save-btn {
  padding: 0.5rem 1rem; border: none; border-radius: 4px;
  cursor: pointer; font-size: 0.9rem; font-weight: 500;
}
.controls button { background: var(--card); color: var(--fg); border: 1px solid var(--border); }
.controls button:hover { background: var(--border); }
.save-btn {
  background: var(--accent); color: #fff; font-size: 1rem;
  padding: 0.75rem 1.5rem; margin-top: 1rem; width: 100%;
}
.save-btn:hover { background: var(--accent-hover); }
.save-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.counter { color: var(--muted); font-size: 0.85rem; margin-bottom: 0.5rem; }
.item {
  display: flex; align-items: center; gap: 0.5rem;
  padding: 0.75rem; margin-bottom: 0.5rem;
  background: var(--card); border-radius: 6px;
  border: 1px solid var(--border);
}
.item.state-download { border-left: 3px solid var(--accent); }
.item.state-archive { border-left: 3px solid var(--archive); opacity: 0.6; }
.item-info { flex: 1; display: flex; flex-direction: column; }
.item .artist { font-weight: 600; }
.item .title { color: var(--muted); font-size: 0.9rem; }
.item .type-badge {
  font-size: 0.7rem; text-transform: uppercase; padding: 0.15rem 0.4rem;
  border-radius: 3px; background: var(--border); color: var(--muted);
  align-self: flex-start; margin-top: 0.2rem;
}
.item-actions { display: flex; gap: 0.3rem; flex-shrink: 0; }
.btn-sm {
  padding: 0.3rem 0.6rem; border: 1px solid var(--border); border-radius: 4px;
  cursor: pointer; font-size: 0.75rem; font-weight: 500;
  background: var(--card); color: var(--muted);
}
.btn-sm:hover { background: var(--border); }
.btn-sm.active-dl { background: var(--accent); color: #fff; border-color: var(--accent); }
.btn-sm.active-ar { background: var(--archive); color: #fff; border-color: var(--archive); }
.search { width: 100%; padding: 0.5rem; margin-bottom: 1rem;
  border: 1px solid var(--border); border-radius: 4px;
  background: var(--card); color: var(--fg); font-size: 0.9rem;
}
.toast {
  position: fixed; top: 1rem; left: 50%; transform: translateX(-50%);
  background: var(--accent); color: #fff; padding: 0.75rem 1.5rem;
  border-radius: 6px; font-weight: 500; z-index: 100;
  opacity: 0; transition: opacity 0.3s;
}
.toast.show { opacity: 1; }
</style>
</head>
<body>
<h1>Bandcamp-Plex Review</h1>
<p class="info">
  Items found on Bandcamp but not matched in Plex.
  Mark items for <strong>Download</strong> or <strong>Archive</strong> (ignore permanently).
  Unmarked items stay in the list for the next run.
</p>
<input type="text" class="search" id="search" placeholder="Filter by artist or title...">
<div class="controls">
  <button onclick="bulkSet('download')">All Download</button>
  <button onclick="bulkSet('archive')">All Archive</button>
  <button onclick="bulkSet('')">Clear All</button>
</div>
<div class="counter" id="counter"></div>
<div id="items"></div>
<button class="save-btn" id="saveBtn" onclick="saveDecisions()">Save Decisions</button>
<div class="toast" id="toast"></div>

<script>
var items = [];
var container = document.getElementById('items');
var counter = document.getElementById('counter');
var search = document.getElementById('search');

fetch('/items').then(function(r){ return r.json(); }).then(function(data){
  items = data;
  items.forEach(function(it) { it._state = ''; });
  render();
}).catch(function(){ container.textContent = 'Failed to load items.'; });

function render() {
  var filter = search.value.toLowerCase();
  container.innerHTML = '';
  items.forEach(function(item, i) {
    var text = (item.artist + ' ' + item.title).toLowerCase();
    if (filter && text.indexOf(filter) === -1) return;
    var div = document.createElement('div');
    div.className = 'item' + (item._state ? ' state-' + item._state : '');
    div.innerHTML =
      '<div class="item-info">' +
      '<span class="artist">' + esc(item.artist) + '</span>' +
      '<span class="title">' + esc(item.title) + '</span>' +
      '</div>' +
      '<span class="type-badge">' + esc(item.item_type) + '</span>' +
      '<div class="item-actions">' +
      '<button class="btn-sm' + (item._state === 'download' ? ' active-dl' : '') +
      '" onclick="setState(' + i + ',\\\'download\\\')">Download</button>' +
      '<button class="btn-sm' + (item._state === 'archive' ? ' active-ar' : '') +
      '" onclick="setState(' + i + ',\\\'archive\\\')">Archive</button>' +
      '</div>';
    container.appendChild(div);
  });
  updateCounter();
}

function setState(i, state) {
  items[i]._state = (items[i]._state === state) ? '' : state;
  render();
}

function bulkSet(state) {
  var filter = search.value.toLowerCase();
  items.forEach(function(it) {
    var text = (it.artist + ' ' + it.title).toLowerCase();
    if (!filter || text.indexOf(filter) !== -1) it._state = state;
  });
  render();
}

function updateCounter() {
  var dl = 0, ar = 0, un = 0;
  items.forEach(function(it) {
    if (it._state === 'download') dl++;
    else if (it._state === 'archive') ar++;
    else un++;
  });
  counter.textContent = dl + ' download, ' + ar + ' archive, ' + un + ' undecided (' + items.length + ' total)';
}

function esc(s) {
  var d = document.createElement('div');
  d.textContent = s;
  return d.innerHTML;
}

function showToast(msg) {
  var t = document.getElementById('toast');
  t.textContent = msg;
  t.className = 'toast show';
  setTimeout(function() { t.className = 'toast'; }, 3000);
}

function saveDecisions() {
  var btn = document.getElementById('saveBtn');
  btn.disabled = true;
  btn.textContent = 'Saving...';
  var decisions = { download: [], archive: [] };
  items.forEach(function(item) {
    if (item._state === 'download') decisions.download.push(item.key);
    else if (item._state === 'archive') decisions.archive.push(item.key);
  });
  if (decisions.download.length === 0 && decisions.archive.length === 0) {
    btn.disabled = false;
    btn.textContent = 'Save Decisions';
    showToast('Nothing selected — mark items first');
    return;
  }
  fetch('/decisions', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(decisions)
  }).then(function(resp) {
    if (resp.ok) {
      showToast('Saved! ' + decisions.download.length + ' to download, ' +
                decisions.archive.length + ' to archive. Changes apply next sync.');
      btn.textContent = 'Saved';
    } else {
      btn.disabled = false;
      btn.textContent = 'Save Decisions';
      showToast('Error saving — try again');
    }
  }).catch(function() {
    btn.disabled = false;
    btn.textContent = 'Save Decisions';
    showToast('Connection error — is the service running?');
  });
}

search.addEventListener('input', render);
</script>
</body>
</html>
"""
