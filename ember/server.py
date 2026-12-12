"""Local web server. Listens on 127.0.0.1 only."""
import hmac
import json
import secrets
import sys
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .app import InputError

WEB = Path(__file__).resolve().parent.parent / "web"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
}
MAX_BODY = 64 * 1024
HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; base-uri 'none'; form-action 'self'; "
        "frame-ancestors 'none'; object-src 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
}


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows, address reuse would let a second copy share the port.
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, app, port):
        super().__init__(("127.0.0.1", port), Handler)
        self.app = app
        self.token = secrets.token_urlsafe(32)
        port = self.server_address[1]
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}


class Handler(BaseHTTPRequestHandler):
    timeout = 15
    server_version = "Ember"
    sys_version = ""

    def log_message(self, *args):
        pass

    def _send(self, status, body=b"", kind="application/json; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        for name, value in HEADERS.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, data):
        self._send(status, json.dumps(data).encode("utf-8"))

    def _error(self, status, message):
        self._json(status, {"error": message})

    def _host_ok(self):
        return self.headers.get("Host", "") in self.server.hosts

    def do_GET(self):
        if not self._host_ok():
            return self._error(403, "Unknown host.")
        path = self.path.split("?", 1)[0]
        try:
            if path == "/api/state":
                return self._json(200, self.server.app.state())
            if path == "/api/library":
                return self._json(200, self.server.app.library())
            if path in STATIC:
                name, kind = STATIC[path]
                body = (WEB / name).read_bytes()
                if path == "/":
                    body = body.replace(b"__CSRF_TOKEN__", self.server.token.encode())
                return self._send(200, body, kind)
        except Exception:
            return self._crash()
        self._error(404, "Not found.")

    def do_POST(self):
        length = self.headers.get("Content-Length", "")
        length = int(length) if length.isdecimal() else -1
        # Read the body before any refusal, so the client receives the reply.
        raw = self.rfile.read(min(length, MAX_BODY * 4)) if length > 0 else b""
        host = self.headers.get("Host", "")
        if not self._host_ok():
            return self._error(403, "Unknown host.")
        if self.headers.get("Origin") != f"http://{host}":
            return self._error(403, "Request did not come from this dashboard.")
        token = self.headers.get("X-CSRF-Token", "")
        if not hmac.compare_digest(token.encode(), self.server.token.encode()):
            return self._error(403, "Expired page. Reload and try again.")
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            return self._error(415, "Send JSON.")
        if length < 0:
            return self._error(411, "Missing length.")
        if length > MAX_BODY:
            return self._error(413, "Request too large.")

        if self.path == "/api/quit":
            self._json(200, {"ok": True})
            # From another thread: shutdown() waits for the serving loop, which runs this handler.
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        app = self.server.app
        route = {
            "/api/manual-reading": app.save_manual_reading,
            "/api/refresh-usage": app.refresh_usage,
            "/api/settings": app.save_settings,
            "/api/tasks/add": app.add_task,
            "/api/tasks/update": app.update_task,
            "/api/tasks/delete": app.delete_task,
            "/api/todos/scan": app.scan_todos,
            "/api/prompts/save": app.save_prompt,
            "/api/prompts/delete": app.delete_prompt,
            "/api/memory": app.read_memory,
            "/api/recap": app.build_recap,
            "/api/handoff": app.build_handoff,
            "/api/report": app.build_report,
        }.get(self.path)
        if not route:
            return self._error(404, "Not found.")
        try:
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise InputError("Send a JSON object.")
            reply = route(body)
        except InputError as problem:
            return self._error(400, str(problem))
        except (ValueError, RecursionError):
            return self._error(400, "Invalid JSON.")
        except Exception:
            return self._crash()
        self._json(200, {"ok": True, **(reply or {})})

    def _crash(self):
        if sys.stderr:
            traceback.print_exc()
        self._error(500, "Something went wrong. See the terminal running Ember.")
