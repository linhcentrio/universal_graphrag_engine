"""
universal_graphrag/web_server.py
================================
Standalone Multi-Threaded HTTP Q&A & Graph Explorer Server.
Refactored from `trach_nhat_master_graph.py` (`serve()`) — zero external web framework dependencies.
Endpoints:
  - `GET /`         : Interactive Web UI for querying 5-Layer Evidence Packs
  - `GET /health`   : Database & Graph telemetry JSON
  - `POST /ask`     : `{"question": "...", "k": 8}` -> 5-Layer Evidence Pack JSON
"""
from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict

from .engine import UniversalGraphRAGEngine

_WEB_UI_HTML = """<!doctype html>
<html lang="vi">
<head>
<meta charset="utf-8">
<title>Universal GraphRAG Explorer — AGY Evidence Pack</title>
<style>
  body { font-family: system-ui, -apple-system, sans-serif; max-width: 960px; margin: 24px auto; padding: 0 16px; background: #0f172a; color: #f8fafc; }
  h2 { color: #38bdf8; }
  #log div { margin: 12px 0; padding: 14px; border-radius: 8px; white-space: pre-wrap; line-height: 1.5; }
  .q { background: #1e293b; border-left: 4px solid #38bdf8; }
  .a { background: #0f291e; border-left: 4px solid #10b981; font-family: ui-monospace, monospace; font-size: 13px; }
  .bar { display: flex; gap: 8px; margin-top: 16px; }
  input { flex: 1; padding: 12px; border-radius: 6px; border: 1px solid #334155; background: #1e293b; color: #fff; }
  button { padding: 12px 20px; border-radius: 6px; border: 0; background: #0284c7; color: #fff; font-weight: 600; cursor: pointer; }
</style>
</head>
<body>
<h2>🕸️ Universal GraphRAG — Hybrid 5-Layer Evidence Explorer</h2>
<div id="log"></div>
<div class="bar">
  <input id="q" placeholder="Nhập câu hỏi nghiệp vụ / thực thể / công thức bảng tính..." autofocus>
  <button onclick="ask()">Truy xuất Bằng chứng</button>
</div>
<script>
const q = document.getElementById('q');
q.addEventListener('keydown', e => { if (e.key === 'Enter') ask(); });
async function ask() {
  const t = q.value.trim();
  if (!t) return;
  q.value = '';
  const log = document.getElementById('log');
  log.insertAdjacentHTML('beforeend', '<div class="q"></div>');
  log.lastChild.textContent = '❓ ' + t;
  log.insertAdjacentHTML('beforeend', '<div class="a">⏳ Đang truy xuất đồ thị...</div>');
  const a = log.lastChild;
  try {
    const r = await fetch('/ask', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({question: t, k: 8})
    });
    const j = await r.json();
    a.textContent = j.markdown + '\\n\\n⏱ Latency: ' + j.retrieval_ms + ' ms';
  } catch (e) {
    a.textContent = 'Lỗi: ' + e;
  }
}
</script>
</body>
</html>"""


def serve_graphrag_http(engine: UniversalGraphRAGEngine, host: str = "127.0.0.1", port: int = 18090) -> None:
    """Start the standalone ThreadingHTTPServer for interactive GraphRAG querying."""
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: str | bytes, ctype: str = "application/json; charset=utf-8") -> None:
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def do_GET(self) -> None:
            if self.path == "/health":
                with lock:
                    st = engine.status()
                self._send(200, json.dumps({"status": "ok", "pid": os.getpid(), **st}, ensure_ascii=False))
            elif self.path in ("/", "/index.html"):
                self._send(200, _WEB_UI_HTML, "text/html; charset=utf-8")
            else:
                self._send(404, json.dumps({"error": "not found"}))

        def do_POST(self) -> None:
            if self.path != "/ask":
                self._send(404, json.dumps({"error": "not found"}))
                return
            try:
                n = int(self.headers.get("Content-Length", 0))
                body: Dict[str, Any] = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
                question = (body.get("question") or "").strip()
                if not question:
                    self._send(400, json.dumps({"error": "empty question"}))
                    return
                with lock:
                    res = engine.context(question, k=int(body.get("k", 8)))
                self._send(200, json.dumps(res, ensure_ascii=False))
            except Exception as ex:
                self._send(500, json.dumps({"error": str(ex)}, ensure_ascii=False))

    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"🚀 Universal GraphRAG Server listening on http://{host}:{port}", flush=True)
    httpd.serve_forever()
