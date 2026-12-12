import json
import unittest

from ember import planner, todos
from ember.notify import evaluate
from ember.store import InputError

from .fixtures import DAY, HOUR, NOW, SECRET, claude_json, response, write_log
from . import test_app
from .test_data import TempCase


def reading(weekly, five=10, fetched=NOW, weekly_reset=NOW + 3 * DAY, five_reset=NOW + 4 * HOUR):
    return {
        "weekly": {"pct": weekly, "resets_at": weekly_reset, "fetched_at": fetched},
        "five_hour": {"pct": five, "resets_at": five_reset, "fetched_at": fetched},
    }


def board(*tasks):
    result = planner.new_board()
    for number, fields in enumerate(tasks):
        planner.create(result, {"title": f"t{number}", **fields}, NOW - DAY + number)
    return result


def run(made, task, before, after, start=NOW, end=NOW + HOUR):
    planner.update(made, {"id": task["id"], "status": "doing"}, reading(before, fetched=start), start)
    planner.update(made, {"id": task["id"], "status": "done"}, reading(after, fetched=end), end)


class CostTests(unittest.TestCase):
    def test_median_after_three_samples(self):
        made = board({}, {}, {})
        for task, used in zip(made["tasks"], (2, 9, 4)):
            self.assertFalse(planner.estimates(made)["M"]["weekly"]["measured"])
            run(made, task, 10, 10 + used)
        self.assertEqual(planner.estimates(made)["M"]["weekly"],
                         {"value": 4, "samples": 3, "measured": True})

    def test_untrustworthy_samples_are_ignored(self):
        made = board({}, {}, {}, {})
        stale, reset, first, second = made["tasks"]
        planner.update(made, {"id": stale["id"], "status": "doing"}, reading(10, fetched=NOW - HOUR), NOW)
        planner.update(made, {"id": stale["id"], "status": "done"}, reading(20, fetched=NOW + HOUR), NOW + HOUR)
        self.assertIsNone(planner.cost(stale, "weekly"))
        planner.update(made, {"id": reset["id"], "status": "doing"}, reading(90), NOW)
        planner.update(made, {"id": reset["id"], "status": "done"},
                       reading(95, fetched=NOW + HOUR, weekly_reset=NOW + 10 * DAY), NOW + HOUR)
        self.assertIsNone(planner.cost(reset, "weekly"))
        for task in (first, second):  # two tasks in Doing at once
            planner.update(made, {"id": task["id"], "status": "doing"}, reading(10), NOW)
        for task in (first, second):
            planner.update(made, {"id": task["id"], "status": "done"}, reading(20, fetched=NOW + HOUR), NOW + HOUR)
            self.assertIsNone(planner.cost(task, "weekly"))

    def test_later_reading_completes_a_finished_task(self):
        made = board({})
        task = made["tasks"][0]
        run(made, task, 10, 10, end=NOW + HOUR)
        task["usage_at_done"] = reading(10)  # nothing newer was cached at "Done"
        self.assertIsNone(planner.cost(task, "weekly"))
        self.assertTrue(planner.settle(made, reading(13, fetched=NOW + HOUR + 60), NOW + HOUR + 60))
        self.assertEqual(planner.cost(task, "weekly"), 3)
        self.assertFalse(planner.settle(made, reading(30, fetched=NOW + 2 * HOUR), NOW + 2 * HOUR))


class SuggestTests(unittest.TestCase):
    def pick(self, made, weekly=None, five=None):
        result = planner.suggest(made, weekly, five, NOW)
        found = [t["title"] for t in made["tasks"] if t["id"] == result["pick"]]
        return (found[0] if found else None), result

    def test_size_follows_pace(self):
        made = board({"size": "S"}, {"size": "L"})
        self.assertEqual(self.pick(made, {"behind": 20, "remaining": 80})[0], "t1")
        self.assertEqual(self.pick(made, {"behind": -20, "remaining": 80})[0], "t0")

    def test_deadline_beats_priority(self):
        made = board({"priority": "high"}, {"priority": "low", "due": "2030-01-09"})
        self.assertEqual(self.pick(made)[0], "t1")

    def test_skips_what_does_not_fit_and_says_when_to_return(self):
        made = board({"size": "L"}, {"size": "S"})
        self.assertEqual(self.pick(made, {"behind": 20, "remaining": 50}, {"remaining": 20})[0], "t1")
        title, result = self.pick(made, {"behind": 0, "remaining": 50}, {"remaining": 1, "resets_at": NOW + HOUR})
        self.assertIsNone(title)
        self.assertEqual(result["wait_until"], NOW + HOUR)

    def test_large_prompts_start_with_plan(self):
        made = board({"size": "L", "prompt": "Build it"}, {"size": "S", "prompt": "Fix it"},
                     {"size": "L", "prompt": "/review"})
        self.assertEqual([planner.copy_text(t) for t in made["tasks"]], ["/plan Build it", "Fix it", "/review"])

    def test_bad_fields_are_refused(self):
        for bad in ({"title": " "}, {"size": "XL"}, {"due": "tomorrow"}, {"due": None},
                    {"prompt": "x" * 20_000}, {"todo_ref": "<b>"}, {"title": 5}):
            with self.assertRaises(InputError):
                planner.create(planner.new_board(), {"title": "ok", **bad}, NOW)


class ReminderTests(unittest.TestCase):
    settings = {"context_thresholds": [75, 90], "limit_thresholds": [75, 90],
                "reminder_hours": 36, "reminder_unused": 20}

    def remind(self, hours=30, left=40, age=60, state=None, now=NOW):
        weekly = {"state": "ok", "resets_at": now + hours * HOUR, "average": {"left": left}, "age": age}
        return evaluate([], None, self.settings, state or {}, now, weekly=weekly, next_task="Docs")

    def test_reminds_near_reset_at_most_twice_a_day(self):
        alerts, state = self.remind()
        self.assertEqual(alerts, [{"title": "40% of this week would go unused",
                                   "body": "Resets in 30 h. Next: Docs"}])
        self.assertEqual(self.remind(state=state, now=NOW + 11 * HOUR)[0], [])
        self.assertEqual(len(self.remind(state=state, now=NOW + 12 * HOUR)[0]), 1)

    def test_stays_quiet_otherwise(self):
        for quiet in ({"hours": 40}, {"left": 10}, {"age": 7 * HOUR}):
            self.assertEqual(self.remind(**quiet)[0], [])


class TodoTests(TempCase):
    def test_finds_comments_and_hides_secrets(self):
        (self.root / "a.py").write_text(
            f"x = 'TODO: not a comment'\n# TODO: rotate {SECRET}0000\n// FIXME handle errors */\n", "utf-8")
        for skipped in ("node_modules", ".git", "venv"):
            (self.root / skipped).mkdir()
            (self.root / skipped / "b.js").write_text("// TODO hidden\n", "utf-8")
        (self.root / "notes.md").write_text("<!-- TODO prose -->", "utf-8")
        found, truncated = todos.scan([("demo", str(self.root))])
        self.assertFalse(truncated)
        self.assertEqual([(f["kind"], f["line"]) for f in found], [("TODO", 2), ("FIXME", 3)])
        self.assertNotIn(SECRET, json.dumps(found))


class PlannerServerTests(test_app.ServerCase):
    def test_tasks_survive_a_restart(self):
        status, _, body = self.write({"title": "Ship it", "size": "L"}, "/api/tasks/add")
        self.assertEqual(status, 200, body)
        task = self.make_app().state()["tasks"][0]
        self.assertEqual(task["copy_text"], "/plan Ship it")
        self.assertEqual(self.write({"id": task["id"], "status": "doing"}, "/api/tasks/update")[0], 200)
        self.assertEqual(self.make_app().state()["tasks"][0]["status"], "doing")
        self.assertEqual(self.write({"id": task["id"]}, "/api/tasks/delete")[0], 200)
        self.assertEqual(self.write({"id": task["id"]}, "/api/tasks/delete")[0], 400)

    def test_scan_accepts_only_known_folder_ids(self):
        project = self.root / "work"
        project.mkdir()
        (project / "a.py").write_text("# TODO: one\n", "utf-8")
        write_log(self.log, [response(1, cwd=str(project))])
        for bad in ([str(project)], ["deadbeef"], [], "x"):
            self.assertEqual(self.write({"folders": bad}, "/api/todos/scan")[0], 400)
        folder = self.app.state()["todo_folders"][0]["id"]
        status, _, body = self.write({"folders": [folder]}, "/api/todos/scan")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["found"][0]["text"], "one")

    def test_task_writes_need_the_token(self):
        self.assertEqual(self.write({"title": "x"}, "/api/tasks/add", X_CSRF_Token="no")[0], 403)


if __name__ == "__main__":
    unittest.main()
