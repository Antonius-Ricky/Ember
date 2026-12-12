"""Alerts, the web server's protections and the no-network rule."""
import ast
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from ember.app import App
from ember.server import Server

from .fixtures import DAY, HOUR, NOW, SECRET, claude_json, response, write_log

ROOT = Path(__file__).resolve().parent.parent


class AppCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.log = self.root / "claude" / "projects" / "p" / "s1.jsonl"
        self.now = NOW
        self.sent = []
        claude_json(self.root / "claude.json")
        self.app = self.make_app()

    def make_app(self):
        return App(self.root / "data", self.root / "claude", self.root / "claude.json",
                   clock=lambda: self.now, send=lambda title, body: self.sent.append(title))


class AlertTests(AppCase):
    def add(self, number, context, sidechain=False):
        write_log(self.log, [response(number, when=self.now - 60, tokens=(0, 0, 0, context),
                                      sidechain=sidechain)], mode="a")

    def titles(self):
        return [alert["title"] for alert in self.app.check_alerts()]

    def test_context_alerts_once_per_threshold(self):
        self.add(1, 700_000)
        self.assertEqual(self.titles(), [])
        self.add(2, 760_000)
        self.assertEqual(self.titles(), ["Context 76% full: demo"])
        self.add(3, 800_000)
        self.assertEqual(self.titles(), [])
        self.add(4, 910_000)
        self.assertEqual(self.titles(), ["Context 91% full: demo"])
        self.add(5, 100_000)  # compacted
        self.assertEqual(self.titles(), [])
        self.add(6, 770_000)
        self.assertEqual(self.titles(), ["Context 77% full: demo"])

    def test_subagents_do_not_alert(self):
        self.add(1, 100)
        self.add(2, 990_000, sidechain=True)
        self.assertEqual(self.titles(), [])

    def test_five_hour_alert_is_not_repeated_after_restart(self):
        claude_json(self.root / "claude.json", five=80)
        self.assertEqual(self.titles(), ["5-hour limit 80% used"])
        self.assertEqual(self.sent, ["5-hour limit 80% used"])
        self.app = self.make_app()
        self.assertEqual(self.titles(), [])
        claude_json(self.root / "claude.json", five=95, fetched=NOW)
        self.assertEqual(self.titles(), ["5-hour limit 95% used"])

    def test_snapshots_are_recorded_once(self):
        self.app.refresh(force=True)
        self.app.refresh(force=True)
        self.assertEqual(len(self.make_app().snapshots), 2)

    def test_burn_chart_keeps_one_reading_per_half_hour(self):
        for offset, percent in ((-3600, 30), (-3540, 31), (-60, 40)):
            claude_json(self.root / "claude.json", weekly=percent, fetched=NOW + offset)
            self.app.refresh(force=True)
        burn = self.app.state()["burn"]
        self.assertEqual([p[1] for p in burn["points"]], [31, 40])
        self.assertEqual(burn["end"] - burn["start"], 7 * DAY)
        self.now = NOW + 3 * DAY  # the window has reset
        self.assertIsNone(self.app.state()["burn"])

    def test_state_and_history(self):
        write_log(self.log, [response(1), response(2, when=NOW - 8 * DAY)])
        state = self.app.state()
        self.assertEqual(state["weekly"]["pct"], 40.0)
        self.assertEqual(state["history"][0]["pct"], 40.0)
        self.assertIsNone(state["history"][1]["pct"])
        self.assertEqual(state["usage"]["7"]["total"]["responses"], 1)
        self.assertEqual(state["usage"]["all"]["total"]["responses"], 2)
        self.assertNotIn(SECRET, json.dumps(state))
        self.assertNotIn("person@example.com", json.dumps(state))


class ServerCase(AppCase):
    """A running server and helpers to talk to it."""

    def setUp(self):
        super().setUp()
        self.server = Server(self.app, 0)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]
        self.host = f"127.0.0.1:{self.port}"

    def call(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(connection.close)
        connection.request(method, path, body=body, headers=headers or {})
        reply = connection.getresponse()
        return reply.status, dict(reply.getheaders()), reply.read()

    def write(self, body=None, path="/api/manual-reading", **override):
        headers = {"Origin": f"http://{self.host}", "X-CSRF-Token": self.server.token,
                   "Content-Type": "application/json"}
        headers.update({k.replace("_", "-"): v for k, v in override.items()})
        body = {"weekly_pct": 55} if body is None else body
        payload = body if isinstance(body, str) else json.dumps(body)
        return self.call("POST", path, payload, {k: v for k, v in headers.items() if v is not None})

class ServerTests(ServerCase):
    def test_listens_on_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_page_carries_token_and_security_headers(self):
        status, headers, body = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(self.server.token.encode(), body)
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_unknown_host_is_refused(self):
        for path in ("/", "/api/state"):
            self.assertEqual(self.call("GET", path, headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.write(Host="evil.example")[0], 403)

    def test_only_listed_files_are_served(self):
        for path in ("/../dashboard.py", "/data/settings.json", "/index.html"):
            self.assertEqual(self.call("GET", path)[0], 404)

    def test_writes_need_origin_token_and_json(self):
        self.assertEqual(self.write(Origin=None)[0], 403)
        self.assertEqual(self.write(Origin="http://evil.example")[0], 403)
        self.assertEqual(self.write(X_CSRF_Token=None)[0], 403)
        self.assertEqual(self.write(X_CSRF_Token="wrong")[0], 403)
        self.assertEqual(self.write(Content_Type="text/plain")[0], 415)
        self.assertEqual(self.write("x" * 70_000)[0], 413)
        self.assertEqual(self.write("{")[0], 400)
        self.assertFalse((self.root / "data" / "settings.json").exists())

    def test_manual_reading_is_saved_and_checked(self):
        self.assertEqual(self.write({"weekly_pct": 55})[0], 200)
        self.assertEqual(self.app.state()["weekly"]["source"], "manual")
        self.assertEqual(self.write({"weekly_pct": 101})[0], 400)
        self.assertEqual(self.write({"weekly_pct": 5, "weekly_resets_at": NOW - HOUR})[0], 400)
        self.assertEqual(self.write({})[0], 400)

    def test_settings_are_checked(self):
        good = {"context_thresholds": [60, 85], "context_windows": {"claude-haiku": 300_000}}
        self.assertEqual(self.write(good, "/api/settings")[0], 200)
        self.assertEqual(self.app.settings["context_thresholds"], [60, 85])
        self.assertEqual(self.app.settings["context_windows"]["claude-opus"], 1_000_000)
        for bad in ({"context_thresholds": [90, 75]}, {"context_windows": {"other": 5000}},
                    {"notifications": "yes"}):
            self.assertEqual(self.write(bad, "/api/settings")[0], 400)


class NoNetworkTests(unittest.TestCase):
    def test_app_code_cannot_make_outgoing_requests(self):
        banned = {"socket", "urllib", "http.client", "ftplib", "smtplib", "poplib", "imaplib",
                  "telnetlib", "xmlrpc", "asyncio", "ssl", "requests", "httpx"}
        for path in [ROOT / "dashboard.py", *(ROOT / "ember").glob("*.py")]:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    names = [node.module]
                else:
                    continue
                for name in names:
                    self.assertFalse(name in banned or name.split(".")[0] in banned, f"{path.name}: {name}")

    def test_page_loads_nothing_external(self):
        for path in (ROOT / "web").iterdir():
            text = path.read_text(encoding="utf-8").replace("http://www.w3.org/2000/svg", "")
            self.assertNotRegex(text, r"https?://|innerHTML|outerHTML|insertAdjacentHTML", path.name)


if __name__ == "__main__":
    unittest.main()


class QuitTests(ServerCase):
    def test_quit_needs_the_token_and_stops_the_server(self):
        self.assertEqual(self.write({}, "/api/quit", X_CSRF_Token="no")[0], 403)
        self.assertEqual(self.write({}, "/api/quit", Origin="http://evil.example")[0], 403)
        self.assertEqual(self.write({}, "/api/quit")[0], 200)
        self.thread.join(5)
        self.assertFalse(self.thread.is_alive(), "the server kept running")


class LauncherTests(ServerCase):
    def test_probe_tells_ember_from_other_programs(self):
        import importlib.util
        import socket
        spec = importlib.util.spec_from_file_location("launcher", ROOT / "Ember.pyw")
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        self.assertEqual(launcher.probe(self.port), "ember")
        other = socket.socket()
        other.bind(("127.0.0.1", 0))
        other.listen()
        self.addCleanup(other.close)
        def answer():
            connection = other.accept()[0]
            with connection:
                connection.recv(1024)
                connection.sendall(b"HTTP/1.0 200 OK\r\nServer: Other\r\nContent-Length: 0\r\n\r\n")
        threading.Thread(target=answer, daemon=True).start()
        self.assertEqual(launcher.probe(other.getsockname()[1]), "other")
        free = socket.socket()
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
        free.close()
        self.assertIsNone(launcher.probe(port))
        wildcard = socket.socket()  # another program listening on all addresses
        wildcard.bind(("0.0.0.0", 0))
        wildcard.listen()
        self.addCleanup(wildcard.close)
        self.assertFalse(launcher.port_free(wildcard.getsockname()[1]))
