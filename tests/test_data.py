import json
import tempfile
import unittest
from pathlib import Path

from ember import logs, usage

from .fixtures import DAY, HOUR, NOW, SECRET, claude_json, response, write_log


class TempCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)


class LogTests(TempCase):
    def scan(self, index=None):
        index = index or logs.new_index()
        logs.scan(self.root, index)
        return index

    def total(self, index):
        return logs.aggregate(list(logs.unique_rows(index)))["total"]

    def test_repeated_lines_count_once(self):
        write_log(self.root / "p" / "s1.jsonl", [response(1), response(1), response(1), response(2)])
        write_log(self.root / "p" / "copy.jsonl", [response(1)])
        total = self.total(self.scan())
        self.assertEqual(total["responses"], 2)
        self.assertEqual(total["output"], 40)

    def test_only_new_and_complete_lines_are_read(self):
        path = self.root / "p" / "s1.jsonl"
        write_log(path, [response(1)])
        index = self.scan()
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(response(2)))  # no newline yet
        self.scan(index)
        self.assertEqual(self.total(index)["responses"], 1)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("\nnot json\n")
        self.scan(index)
        self.assertEqual(self.total(index)["responses"], 2)
        self.assertEqual(logs.skipped_lines(index), 1)

    def test_totals_survive_a_deleted_log(self):
        path = self.root / "p" / "s1.jsonl"
        write_log(path, [response(1)])
        index = self.scan()
        path.unlink()
        self.scan(index)
        self.assertEqual(self.total(index)["responses"], 1)

    def test_subagents_count_but_do_not_set_context(self):
        write_log(self.root / "p" / "s1.jsonl", [response(1, tokens=(1, 1, 1, 100))])
        write_log(self.root / "p" / "s1" / "subagents" / "a.jsonl",
                  [response(2, when=NOW, tokens=(1, 1, 1, 900_000), sidechain=True, cwd="C:\\elsewhere")])
        index = self.scan()
        self.assertEqual(self.total(index)["responses"], 2)
        session = logs.active_sessions(index, NOW - DAY)[0]
        self.assertEqual(session["tokens"], 102)
        self.assertEqual([p["name"] for p in logs.aggregate(list(logs.unique_rows(index)))["projects"]], ["demo"])


class CacheTests(TempCase):
    def test_reads_only_wanted_fields(self):
        path = self.root / "c.json"
        claude_json(path)
        data, error = usage.read_cache(path)
        self.assertIsNone(error)
        self.assertEqual(data["reading"]["weekly"]["pct"], 40.0)
        self.assertEqual(data["skills"][0]["count"], 3)
        self.assertNotIn(SECRET, json.dumps(data))
        self.assertNotIn("person@example.com", json.dumps(data))

    def test_missing_and_half_written_files(self):
        data, error = usage.read_cache(self.root / "none.json")
        self.assertIsNone(data)
        self.assertIn("not found", error)
        path = self.root / "half.json"
        path.write_text('{"cachedUsage', encoding="utf-8")
        data, error = usage.read_cache(path, attempts=2)
        self.assertIsNone(data)
        self.assertIn("could not be read", error)

    def test_changed_format_is_reported(self):
        path = self.root / "c.json"
        path.write_text('{"cachedUsageUtilization": {"surprise": 1}}', encoding="utf-8")
        data, error = usage.read_cache(path)
        self.assertIsNone(data["reading"])
        self.assertIn("changed", error)


def weekly(pct, resets=NOW + 2 * DAY, fetched=NOW):
    return {"pct": pct, "resets_at": resets, "fetched_at": fetched, "source": "cache"}


class ForecastTests(unittest.TestCase):
    def test_leftover_at_average_rate(self):
        result = usage.forecast("weekly", weekly(40), [], NOW)  # 5 of 7 days gone
        self.assertEqual(result["state"], "ok")
        self.assertAlmostEqual(result["average"]["left"], 44)
        self.assertIsNone(result["average"]["limit_at"])
        self.assertAlmostEqual(result["daily_budget"], 30)

    def test_limit_before_reset(self):
        result = usage.forecast("weekly", weekly(80), [], NOW)
        self.assertAlmostEqual(result["average"]["limit_at"], NOW + 1.25 * DAY)

    def test_edge_states(self):
        early = weekly(1, resets=NOW + 7 * DAY - HOUR)
        self.assertEqual(usage.forecast("weekly", early, [], NOW)["state"], "too_early")
        self.assertEqual(usage.forecast("weekly", weekly(100), [], NOW)["state"], "at_limit")
        self.assertEqual(usage.forecast("weekly", weekly(40, resets=NOW - 1), [], NOW)["state"], "reset")

    def test_recent_rate_uses_snapshots(self):
        history = [{"window": "weekly", "time": NOW - 10 * HOUR, "pct": 30, "resets_at": NOW + 2 * DAY}]
        result = usage.forecast("weekly", weekly(40), history, NOW)
        # 10 points in 10 hours, 48 hours to go: 88% at reset.
        self.assertIsNone(result["recent"]["limit_at"])
        self.assertAlmostEqual(result["recent"]["left"], 12)

    def test_newest_reading_wins_per_window(self):
        manual = {"weekly": weekly(70, fetched=NOW + 5)}
        merged = usage.newest({"weekly": weekly(40), "five_hour": weekly(10)}, manual)
        self.assertEqual(merged["weekly"]["pct"], 70)
        self.assertEqual(merged["five_hour"]["pct"], 10)


if __name__ == "__main__":
    unittest.main()
