import json
import unittest

from ember import insights, logs, planner

from . import test_app
from .fixtures import DAY, HOUR, NOW, response, write_log


def session(title="s", replies=30, context=300_000, model="claude-opus-x", last=NOW - HOUR, tokens=1000):
    return {"session": title, "title": title, "project": "demo", "last_ts": last, "tokens": tokens,
            "cache_read": 0, "cache_write": 0, "responses": replies, "models": {model: replies},
            "main_replies": replies, "context_total": context * replies, "peak": context}


NO_CACHE = {"cache_read": 0, "cache_write": 0}


class TipTests(unittest.TestCase):
    def titles(self, sessions=(), board=None, weekly=None, total=NO_CACHE):
        return [t["title"] for t in insights.tips(list(sessions), board or planner.new_board(), weekly, total, NOW)]

    def test_long_and_short_sessions(self):
        found = self.titles([session("long"), session("old", last=NOW - 8 * DAY),
                             session("quick", replies=5, context=10_000),
                             session("sonnet", replies=5, model="claude-sonnet-x")])
        self.assertEqual(found, ["1 long session this week", "1 short session used Opus"])

    def test_small_tasks_cache_and_unused_week(self):
        board = planner.new_board()
        planner.create(board, {"title": "a", "size": "S"}, NOW)
        planner.create(board, {"title": "b", "size": "S", "model_hint": "haiku"}, NOW)
        weekly = {"state": "ok", "resets_at": NOW + DAY, "average": {"left": 40}}
        found = self.titles(board=board, weekly=weekly, total={"cache_read": 2_000_000, "cache_write": 500_000})
        self.assertEqual(found, ["About 40% of this week may go unused",
                                 "1 small task without a lighter model", "Cache writes are 20% of cached tokens"])

    def test_nothing_to_flag(self):
        self.assertEqual(self.titles([session(replies=40, context=50_000)]), [])


class SessionStatTests(test_app.AppCase):
    def test_context_counts_main_replies_only(self):
        write_log(self.log, [response(1, tokens=(0, 5, 100, 900)), response(2, tokens=(0, 5, 0, 3000))])
        write_log(self.log.parent / "s1" / "subagents" / "a.jsonl",
                  [response(3, tokens=(0, 5, 0, 900_000), sidechain=True)])
        index = logs.new_index()
        logs.scan(self.root / "claude" / "projects", index)
        item = logs.sessions(index)[0]
        self.assertEqual((item["responses"], item["main_replies"], item["peak"]), (3, 2, 3000))
        self.assertEqual(insights.average_context(item), 2000)
        self.assertEqual(insights.expensive([item], 0)[0]["model"], "claude-sonnet-x")


class ReportTests(test_app.ServerCase):
    def test_weekly_report(self):
        write_log(self.log, [{"type": "ai-title", "aiTitle": "Fix login", "sessionId": "s1"},
                             response(1), response(2, when=NOW - 8 * DAY)])
        task = planner.create(self.app.board, {"title": "Ship cart"}, NOW - DAY)
        task.update(status="done", done_at=NOW - HOUR)
        status, _, raw = self.write({"week": 0}, "/api/report")
        self.assertEqual(status, 200, raw)
        text = json.loads(raw)["text"]
        for wanted in ("Used: 40%", "Forecast:", "- demo:", "Fix login (demo)", "Tasks finished (1)", "- Ship cart"):
            self.assertIn(wanted, text)
        last = json.loads(self.write({"week": 1}, "/api/report")[2])["text"]
        self.assertIn("Used: not recorded", last)
        self.assertIn("- None recorded", last)
        for bad in (5, -1, "0", True, None):
            self.assertEqual(self.write({"week": bad}, "/api/report")[0], 400)

    def test_state_carries_insights(self):
        write_log(self.log, [response(1)])
        state = self.app.state()
        self.assertEqual(len(state["expensive"]["7"]), 1)
        self.assertIsInstance(state["tips"], list)


if __name__ == "__main__":
    unittest.main()
