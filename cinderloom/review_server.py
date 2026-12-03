"""Short-lived local review server and static HTML gallery for UI reviews.

The server binds to localhost only and exists only while a review is open.
It serves a static gallery HTML page and a small JSON API to approve/reject
reviews, which writes results back to the manifest via state.record_ui_review_decision.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .state import StateError, list_ui_reviews, record_ui_review_decision

HOST = "127.0.0.1"
PORT = 0  # let the OS pick a free port

GALLERY_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Cinderloom Review Gallery</title>
<style>
  body {
    font-family: system-ui, sans-serif;
    margin: 24px;
    background: #f5f5f5;
  }
  h1 {
    font-size: 1.5rem;
    margin-bottom: 1rem;
    color: #1a1a1a;
  }
  .gallery {
    display: grid;
    grid-template-columns:
      repeat(auto-fill, minmax(320px, 1fr));
    gap: 16px;
  }
  .card {
    background: #fff;
    border: 1px solid #ddd;
    border-radius: 8px;
    padding: 12px;
    box-shadow: 0 2px 4px rgba(0,0,0,0.05);
  }
  .card img {
    max-width: 100%;
    height: auto;
    border: 1px solid #eee;
    border-radius: 4px;
    display: block;
    margin: 0 auto 8px;
  }
  .card h3 {
    font-size: 1rem;
    margin: 0 0 6px;
    color: #222;
  }
  .meta {
    font-size: 0.85rem;
    color: #555;
    margin-bottom: 8px;
  }
  .meta b {
    color: #111;
  }
  .actions {
    display: flex;
    gap: 8px;
    margin-top: 10px;
  }
  button {
    padding: 6px 12px;
    font-size: 0.85rem;
    border: 1px solid #999;
    border-radius: 4px;
    background: #fff;
    cursor: pointer;
  }
  button.approve {
    background: #2e7d32;
    color: #fff;
    border-color: #1b5e20;
  }
  button.reject {
    background: #c62828;
    color: #fff;
    border-color: #b71c1c;
  }
  button:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
  .status {
    font-size: 0.8rem;
    font-weight: 600;
    margin-top: 6px;
  }
  .status.pending {
    color: #f57c00;
  }
  .status.needs_review {
    color: #1565c0;
  }
  .status.approved {
    color: #2e7d32;
  }
  .status.rejected {
    color: #c62828;
  }
  .empty {
    text-align: center;
    color: #666;
    font-size: 1rem;
    margin-top: 2rem;
  }
  .hint {
    font-size: 0.85rem;
    color: #666;
    margin-bottom: 16px;
  }
</style>
</head>
<body>
<h1>Cinderloom Review Gallery</h1>
<p class="hint">
  Approving an asset writes its approved state to the target manifest.
  Rejected assets are not added to the manifest.
</p>
<div id="gallery"></div>
<script>
async function load() {
  const res = await fetch('/api/reviews');
  const reviews = await res.json();
  const gallery = document.getElementById('gallery');
  if (!reviews || reviews.length === 0) {
    gallery.innerHTML =
      '<div class="empty">No review sessions found.</div>';
    return;
  }
  gallery.innerHTML = reviews.map(r => `
    <div class="card">
      <img src="/file?path="
        + encodeURIComponent(r.screenshot_path || r.mockup_path || '')
        alt="candidate">
      <h3>${escapeHtml(r.asset_id)}</h3>
      <div class="meta">
        <b>Attempt:</b> ${escapeHtml(r.attempt_id)}
      </div>
      <div class="meta">
        <b>Status:</b> <span class="status ${r.status}">
          ${escapeHtml(r.status)}
        </span>
      </div>
      <div class="meta"><b>Iteration:</b> ${r.iteration ?? 0}</div>
      ${r.notes
        ? '<div class="meta">' + escapeHtml(r.notes) + '</div>'
        : ''}
      <div class="actions">
        ${r.status === 'pending' || r.status === 'needs_review'
          ? '<button class="approve" onclick="decide(" + "' + escapeHtml(r.id)
            + '", \\'approved\\')">Approve</button>'
          : ''}
        ${r.status === 'pending' || r.status === 'needs_review'
          ? '<button class="reject" onclick="decide(" + "' + escapeHtml(r.id)
            + '", \\'rejected\\')">Reject</button>'
          : ''}
      </div>
    </div>
  `).join('');
}
function escapeHtml(t) {
  return String(t ?? '').replace(/[&<>\"]/g,
    c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
}
async function decide(id, decision) {
  const res = await fetch('/api/decide', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({review_id: id, decision: decision}),
  });
  const data = await res.json();
  if (res.ok) {
    alert(decision + 'd: ' + data.manifest_asset_id);
    load();
  } else {
    alert('Error: ' + (data.error || 'unknown'));
  }
}
load();
</script>
</body>
</html>"""


class _GalleryHandler(BaseHTTPRequestHandler):
    """HTTP handler for the review gallery."""

    project: Any = None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: ARG002
        """Silence default request logging to keep output clean."""

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/api/reviews":
            self._send_json(list_ui_reviews(self.project))
            return
        if self.path == "/gallery" or self.path == "/":
            self._send_html(GALLERY_HTML)
            return
        if self.path.startswith("/file?"):
            self._serve_file()
            return
        self.send_error(404, "Not found")

    def do_POST(self) -> None:  # noqa: N802
        if self.path == "/api/decide":
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length)
            try:
                payload = json.loads(body)
                review_id = payload["review_id"]
                decision = payload["decision"]
            except Exception:
                self._send_json({"error": "invalid request body"}, 400)
                return
            try:
                result = record_ui_review_decision(self.project, review_id, decision, actor="local")
                self._send_json(result)
            except StateError as exc:
                self._send_json({"error": str(exc)}, 400)
            return
        self.send_error(404, "Not found")

    def _send_json(self, data: Any, status: int = 200) -> None:
        payload = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _send_html(self, html: str, status: int = 200) -> None:
        data = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _serve_file(self) -> None:
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(self.path).query)
        path_str = query.get("path", [""])[0]
        if not path_str:
            self.send_error(400, "missing path")
            return
        file_path = Path(path_str)
        if not file_path.is_file():
            self.send_error(404, "file not found")
            return
        data = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class ReviewServer:
    """A short-lived localhost review server."""

    def __init__(self, project: Any, host: str = HOST, port: int = PORT) -> None:
        self.project = project
        self.server = ThreadingHTTPServer((host, port), _GalleryHandler)
        # Inject project into handler instances created by the server.
        _GalleryHandler.project = project
        self._thread: threading.Thread | None = None
        self._url: str | None = None

    @property
    def url(self) -> str:
        if self._url is None:
            server_address = self.server.server_address
            self._url = f"http://{str(server_address[0])}:{server_address[1]}"
        return self._url

    def start(self) -> None:
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)


def serve_reviews(project: Any, open_browser: bool = False) -> str:
    """Start the review server on localhost and return its URL.

    The server is short-lived: call ``stop()`` when the review is done.
    """
    server = ReviewServer(project)
    server.start()
    return server.url
