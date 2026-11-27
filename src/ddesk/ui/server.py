"""Hardened, zero-dependency Control Plane HTTP server (`ddesk board`).

Supports both:
  - Local mode (default: 127.0.0.1:8765, per-session CSRF token)
  - Self-hosted / Docker mode (--host 0.0.0.0, optional DDESK_AUTH_TOKEN or --read-only)

Security guarantees:
  - Strict Content-Security-Policy (zero external scripts/CDNs; vendored D3 only)
  - Per-session `X-Desk-Token` CSRF protection on POST endpoints
  - Allowlisted safe runners only (never executes orders or broker writes)
  - Optional custom widgets loaded strictly from `<VAULT>/Desk/widgets/*.js`
"""
from __future__ import annotations

import errno
import hmac
import http.server
import json
import os
import secrets
import threading
import webbrowser
from pathlib import Path

from ..common import VaultPaths
from ..config import DeskConfig, load_config
from ..ledger import run_reconcile
from ..pipeline import run_pipeline
from .board import build_board_payload, build_symbol_detail

STATIC_DIR = Path(__file__).resolve().parent / "static"
CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "frame-ancestors 'self'"
)

SAFE_ACTIONS = ("rebuild_offline", "refresh_prices", "reconcile", "ingest")


class DeskServerState:
    def __init__(self, vault: VaultPaths, cfg: DeskConfig, *, read_only: bool = False):
        self.vault = vault
        self.cfg = cfg
        self.read_only = read_only
        self.csrf_token = secrets.token_urlsafe(24)
        self.auth_token = os.environ.get("DDESK_AUTH_TOKEN", "").strip()
        self.lock = threading.Lock()
        self._payload_cache: dict | None = None

    def get_payload(self, force: bool = False) -> dict:
        with self.lock:
            if force or self._payload_cache is None:
                self.cfg = load_config(self.vault.config_file)
                self._payload_cache = build_board_payload(self.vault, self.cfg)
            return self._payload_cache

    def run_safe_action(self, action: str) -> dict:
        if action not in SAFE_ACTIONS:
            raise ValueError(f"Unknown action {action!r}; allowed: {SAFE_ACTIONS}")
        with self.lock:
            self.cfg = load_config(self.vault.config_file)
            if action == "reconcile":
                res = run_reconcile(self.vault, self.cfg, write=True)
                self._payload_cache = build_board_payload(self.vault, self.cfg)
                return {"action": action, "status": res.status, "matched": res.matched}
            if action == "rebuild_offline":
                pipe = run_pipeline(self.vault, self.cfg, offline=True, ingest=False, quiet=True)
            elif action == "refresh_prices":
                pipe = run_pipeline(self.vault, self.cfg, offline=False, ingest=False, quiet=True)
            else:  # ingest
                pipe = run_pipeline(self.vault, self.cfg, offline=False, ingest=True, quiet=True)
            self._payload_cache = build_board_payload(self.vault, self.cfg)
            return {
                "action": action,
                "status": "failed" if pipe.has_failures else "ok",
                "stages": [{"stage": s.stage, "status": s.status, "note": s.note} for s in pipe.stages],
            }


def make_handler(state: DeskServerState):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: A002 - quiet clean server logs
            pass

        def _send_bytes(self, body: bytes, content_type: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Security-Policy", CSP_HEADER)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, obj: dict, status: int = 200) -> None:
            self._send_bytes(json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", status)

        def _check_auth(self) -> bool:
            if state.cfg.server.auth_mode == "bearer_env" and state.auth_token:
                hdr = self.headers.get("Authorization", "")
                if not hdr.startswith("Bearer ") or not hmac.compare_digest(hdr[7:], state.auth_token):
                    self._send_json({"error": "Unauthorized"}, status=401)
                    return False
            return True

        def do_GET(self) -> None:  # noqa: N802
            if not self._check_auth():
                return
            path = self.path.split("?", 1)[0]

            if path in ("/", "/index.html"):
                html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
                html = html.replace("__DDESK_TOKEN__", state.csrf_token)
                html = html.replace("__DDESK_READ_ONLY__", "true" if state.read_only else "false")
                self._send_bytes(html.encode("utf-8"), "text/html; charset=utf-8")
                return

            if path == "/api/board":
                force = "refresh=1" in self.path
                self._send_json(state.get_payload(force=force))
                return

            if path.startswith("/api/section/"):
                section = path.removeprefix("/api/section/")
                payload = state.get_payload(force=("refresh=1" in self.path))
                if section not in ("home", "researcher", "trader", "auditor", "desk"):
                    self._send_json({"error": "Unknown section"}, status=404)
                    return
                self._send_json({"generated_at": payload["generated_at"], "vault": payload["vault"], section: payload[section]})
                return

            if path.startswith("/api/stock/"):
                sym = path.removeprefix("/api/stock/").strip("/").upper()
                if not sym or "/" in sym or ".." in sym:
                    self._send_json({"error": "Invalid symbol"}, status=400)
                    return
                self._send_json(build_symbol_detail(state.vault, state.cfg, sym))
                return

            if path.startswith("/static/"):
                rel = path.removeprefix("/static/")
                target = (STATIC_DIR / rel).resolve()
                if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
                    self._send_json({"error": "Not found"}, status=404)
                    return
                ctype = (
                    "application/javascript; charset=utf-8"
                    if target.suffix == ".js"
                    else "text/css; charset=utf-8"
                    if target.suffix == ".css"
                    else "application/octet-stream"
                )
                self._send_bytes(target.read_bytes(), ctype)
                return

            if path.startswith("/widgets/"):
                rel = path.removeprefix("/widgets/")
                wdir = (state.vault.desk / "widgets").resolve()
                target = (wdir / rel).resolve()
                if not wdir.is_dir() or not str(target).startswith(str(wdir)) or target.suffix != ".js" or not target.is_file():
                    self._send_json({"error": "Widget not found"}, status=404)
                    return
                self._send_bytes(target.read_bytes(), "application/javascript; charset=utf-8")
                return

            self._send_json({"error": "Not found"}, status=404)

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_auth():
                return
            if state.read_only:
                self._send_json({"error": "Server is running in read-only mode"}, status=403)
                return
            tok = self.headers.get("X-Desk-Token", "")
            if not hmac.compare_digest(tok, state.csrf_token):
                self._send_json({"error": "Invalid or missing X-Desk-Token"}, status=403)
                return

            path = self.path.split("?", 1)[0]
            if path != "/api/refresh":
                self._send_json({"error": "Not found"}, status=404)
                return

            length = int(self.headers.get("Content-Length", "0") or 0)
            body = self.rfile.read(min(length, 65536)).decode("utf-8", errors="replace")
            try:
                req = json.loads(body) if body else {}
                action = str(req.get("action") or "rebuild_offline")
                out = state.run_safe_action(action)
                self._send_json(out)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=400)

    return Handler


class _ReusableHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True


def create_server(
    vault: VaultPaths,
    cfg: DeskConfig,
    *,
    host: str | None = None,
    port: int | None = None,
    read_only: bool = False,
) -> tuple[http.server.ThreadingHTTPServer, DeskServerState]:
    bind_host = host or cfg.server.host
    explicit_port = port is not None
    bind_port = port if explicit_port else cfg.server.port
    state = DeskServerState(vault, cfg, read_only=read_only)
    handler = make_handler(state)

    if explicit_port or bind_port == 0:
        httpd = _ReusableHTTPServer((bind_host, bind_port), handler)
        return httpd, state

    for candidate in range(bind_port, bind_port + 20):
        try:
            httpd = _ReusableHTTPServer((bind_host, candidate), handler)
            if candidate != bind_port:
                print(f"Note: port {bind_port} is in use; switched to port {candidate}.")
            return httpd, state
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
    raise OSError(errno.EADDRINUSE, f"Ports {bind_port}-{bind_port + 19} are all in use; pass --port <PORT>.")


def serve_board(
    vault: VaultPaths,
    cfg: DeskConfig,
    *,
    host: str | None = None,
    port: int | None = None,
    open_browser: bool = False,
    read_only: bool = False,
) -> None:
    httpd, _ = create_server(vault, cfg, host=host, port=port, read_only=read_only)
    bind_host, bind_port = httpd.server_address[:2]
    url = f"http://{bind_host}:{bind_port}"
    print(f"d-desk Control Plane serving {vault.root} at {url} (Ctrl+C to stop)")
    if open_browser and bind_host in ("127.0.0.1", "localhost"):
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
