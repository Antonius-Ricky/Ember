import json
import unittest
from pathlib import Path

from ember import inventory, logs, prompts
from ember.redact import mask
from ember.store import InputError

from . import test_app
from .fixtures import NOW, SECRET, claude_json, response, write_log

KEY = SECRET + "-0123456789"


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def said(number, text, cwd, when="2030-01-10T11:00:00+00:00"):
    return {"type": "user", "uuid": f"u{number}", "sessionId": "s1", "cwd": cwd, "timestamp": when,
            "message": {"role": "user", "content": [{"type": "text", "text": text}]}}


def used(number, cwd, tool, given):
    record = response(number, cwd=cwd)
    record["message"]["content"] = [{"type": "tool_use", "id": f"toolu{number}", "name": tool, "input": given}]
    return record


class SafetyTests(unittest.TestCase):
    def test_masks_common_secret_shapes(self):
        for text in (f"key {KEY}", "API_TOKEN=abc123", "password: hunter22", "Bearer abcdefgh1234",
                     "https://me:pw@host/x", "DB_PWD = s3cret"):
            self.assertIn("[hidden]", mask(text), text)
        self.assertEqual(mask("tokens: 500 in the window"), "tokens: 500 in the window")

    def test_only_program_and_host_are_kept(self):
        self.assertEqual(inventory.program_name(f'API_KEY={KEY} "C:\\Tools\\node.exe" x.js {KEY}'), "node.exe")
        self.assertEqual(inventory.program_name(f"$env:K='{KEY}'; run"), "run")
        servers = inventory.describe_servers({
            "web": {"url": f"https://user:{KEY}@api.example.com/v1?key={KEY}", "headers": {"A": KEY}},
            "local": {"command": "npx", "args": ["--key", KEY], "env": {"K": KEY}},
        }, "user")
        self.assertEqual([s["target"] for s in servers], ["api.example.com", "npx"])
        self.assertNotIn(SECRET, json.dumps(servers))


class LibraryCase(test_app.ServerCase):
    def setUp(self):
        super().setUp()
        claude = self.root / "claude"
        self.work = self.root / "work"
        cwd = str(self.work)
        claude_json(self.root / "claude.json")
        put(claude / "skills" / "synced" / "id" / "tidy" / "SKILL.md",
            f"---\nname: tidy\ndescription: >\n  Tidies up.\n  token={KEY}\n---\nbody {KEY}")
        put(claude / "skills" / ".trash" / "old" / "SKILL.md", "---\nname: old\n---\n")
        put(claude / "settings.json", json.dumps({"env": {"X": KEY}, "hooks": {"Stop": [
            {"matcher": "*", "hooks": [{"type": "command", "command": f"python notify.py --key {KEY}"}]}]}}))
        put(self.work / ".claude" / "commands" / "ship.md", "Ship it")
        put(self.work / ".claude" / "agents" / "tester.md", "---\ndescription: Tests\n---\n")
        put(self.work / ".mcp.json", json.dumps({"mcpServers": {"files": {"command": "node", "env": {"K": KEY}}}}))
        put(self.work / "CLAUDE.md", f"rules\napi_key = {KEY}\n" + "line\n" * 250)
        put(self.work / "HANDOFF.md", f"Next: deploy. secret={KEY}")
        write_log(self.log, [
            {"type": "ai-title", "aiTitle": "Fix login", "sessionId": "s1"},
            said(1, f"deploy with token={KEY} please", cwd),
            said(2, "<ide_opened_file>noise</ide_opened_file>", cwd),
            said(3, "<command-name>/ship</command-name>", cwd),
            used(1, cwd, "Skill", {"skill": "tidy"}),
            used(2, cwd, "Agent", {"subagent_type": "tester"}),
            used(3, cwd, "mcp__files__read", {}),
            used(4, cwd, "Edit", {"file_path": str(self.work / "app.py"), "new_string": KEY}),
            used(5, cwd, "Write", {"file_path": str(self.root / "elsewhere.md")}),
        ])
        self.now = NOW
        self.app = self.make_app()
        self.server.app = self.app

    def post(self, path, body):
        status, _, raw = self.write(body, path)
        return status, json.loads(raw)


class LibraryTests(LibraryCase):
    def test_inventory_and_use_counts(self):
        status, _, raw = self.call("GET", "/api/library")
        self.assertEqual(status, 200)
        found = json.loads(raw)
        named = lambda kind: {item["name"]: item for item in found[kind]}
        self.assertEqual(named("skills")["tidy"]["uses"], 1)
        self.assertEqual(named("skills")["demo-skill"]["source"], "built-in or removed")
        self.assertNotIn("old", named("skills"))
        self.assertEqual(named("commands")["ship"]["uses"], 1)
        self.assertEqual(named("agents")["tester"]["uses"], 1)
        self.assertEqual(named("mcp")["files"]["uses"], 1)
        self.assertEqual(found["hooks"][0]["program"], "python")
        self.assertTrue(found["memory"][0]["long"])

    def test_no_secret_leaves_the_server(self):
        folder = self.app.state()["todo_folders"][0]["id"]
        memory = self.app.library()["memory"][0]["id"]
        replies = [
            self.call("GET", "/api/state")[2], self.call("GET", "/api/library")[2],
            self.write({"folder": folder}, "/api/handoff")[2], self.write({}, "/api/recap")[2],
            self.write({"id": memory}, "/api/memory")[2],
        ]
        for reply in replies:
            self.assertNotIn(SECRET.encode(), reply)
        for path in (self.root / "data").iterdir():
            self.assertNotIn(SECRET, path.read_text(encoding="utf-8"), path.name)

    def test_handoff_and_recap(self):
        folder = self.app.state()["todo_folders"][0]["id"]
        self.app.add_task({"title": "Add tests", "project": "Work"})
        status, reply = self.post("/api/handoff", {"folder": folder})
        self.assertEqual(status, 200)
        for wanted in ("Fix login", "deploy with [hidden] please", "- app.py", "Add tests", "Next: deploy"):
            self.assertIn(wanted, reply["text"])
        for unwanted in ("elsewhere", "noise", "command-name"):
            self.assertNotIn(unwanted, reply["text"])
        recap = self.post("/api/recap", {})[1]["text"]
        self.assertIn("Fix login", recap)
        self.assertIn("Files changed (1): app.py", recap)

    def test_files_are_chosen_by_id_only(self):
        for body in ({"id": str(self.work / "CLAUDE.md")}, {"id": "nope"}, {}):
            self.assertEqual(self.post("/api/memory", body)[0], 400)
        self.assertEqual(self.post("/api/handoff", {"folder": str(self.work)})[0], 400)
        self.assertEqual(self.write({"id": "x"}, "/api/memory", X_CSRF_Token="no")[0], 403)

    def test_prompts_are_saved_and_checked(self):
        self.assertEqual(self.post("/api/prompts/save", {"title": "Review", "body": "Look", "tags": ["QA", "qa "]})[0], 200)
        saved = self.make_app().library()["prompts"][0]
        self.assertEqual(saved["tags"], ["qa"])
        self.post("/api/prompts/save", {"id": saved["id"], "title": "Review 2", "body": "Look again"})
        self.assertEqual([p["title"] for p in self.make_app().library()["prompts"]], ["Review 2"])
        self.assertEqual(self.post("/api/prompts/delete", {"id": saved["id"]})[0], 200)
        for bad in ({"title": "", "body": "x"}, {"title": "x", "body": 5},
                    {"title": "x", "body": "y", "tags": "qa"}):
            with self.assertRaises(InputError):
                prompts.save(prompts.new_library(), bad, NOW)


class ForkTests(LibraryCase):
    def test_a_fork_does_not_take_the_originals_tokens(self):
        projects = self.root / "claude" / "projects"
        write_log(projects / "p" / "a.jsonl",
                  [response(50, session="orig"), response(51, session="orig")])
        write_log(projects / "p" / "0-fork.jsonl",  # sorts first by name
                  [response(50, session="fork"), response(51, session="fork"),
                   response(52, when=NOW, session="fork")])
        index = logs.new_index()
        logs.scan(projects, index)
        counts = {s["session"]: s["responses"] for s in logs.sessions(index)}
        self.assertEqual((counts["orig"], counts["fork"]), (2, 1))


class UpgradeTests(LibraryCase):
    def test_older_index_is_reread_without_losing_or_doubling_rows(self):
        index = logs.new_index()
        projects = self.root / "claude" / "projects"
        logs.scan(projects, index)
        before = len(list(logs.unique_rows(index)))
        for entry in index["files"].values():
            del entry["format"], entry["events"], entry["prompts"]
        index["files"]["p/gone.jsonl"] = {"mtime_ns": 1, "size": 1, "offset": 1, "skipped": 0, "session": "g",
                                          "cwd": "C:\\gone", "title": None, "sub": False,
                                          "rows": {"old": [int(NOW), "m", 1, 1, 1, 1, None]}, "last_main": None}
        logs.scan(projects, index)
        self.assertEqual(len(list(logs.unique_rows(index))), before + 1)
        self.assertTrue(list(logs.events(index)))
        self.assertTrue(logs.sessions(index))


if __name__ == "__main__":
    unittest.main()
