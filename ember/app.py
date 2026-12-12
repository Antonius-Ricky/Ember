"""Ties the readers together and holds the dashboard's state."""
import hashlib
import os
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import fetch, handoff, insights, inventory, logs, notify, planner, prompts, store, todos, usage
from .redact import mask
from .store import InputError

DEFAULT_SETTINGS = {
    "version": 1,
    "notifications": True,
    "context_thresholds": [75, 90],
    "limit_thresholds": [75, 90],
    "context_windows": {
        "claude-opus": 1_000_000,
        "claude-sonnet": 1_000_000,
        "claude-haiku": 200_000,
    },
    "reminder_hours": 36,
    "reminder_unused": 20,
    "todo_folders": [],
    "manual": {},
}
REFRESH_EVERY = 5  # seconds; page requests reuse a fresher result
CHECK_PAUSE = 30   # seconds between clicks of "Refresh usage"
STILL_CURRENT = 90  # Claude Code keeps a reading about a minute before saving another


class App:
    def __init__(self, data_dir, claude_dir, claude_json, clock=time.time, send=notify.send,
                 run_usage=fetch.run_usage):
        self.data = Path(data_dir)
        self.claude_dir = Path(claude_dir)
        self.projects = self.claude_dir / "projects"
        self.claude_json = Path(claude_json)
        self.clock = clock
        self.send = send
        self.run_usage = run_usage
        self.checking = False
        self.checked_at = 0.0
        self.check_off = False
        self.lock = threading.RLock()

        index = store.read_json(self.data / "log_index.json", None)
        self.index = index if index and index.get("version") == logs.VERSION else logs.new_index()
        self.snapshots = store.read_lines(self.data / "snapshots.jsonl")
        self.alert_state = store.read_json(self.data / "alerts.json", {})
        self.board = store.read_json(self.data / "tasks.json", planner.new_board())
        self.library_data = store.read_json(self.data / "prompts.json", prompts.new_library())
        self.settings = dict(DEFAULT_SETTINGS)
        self.settings.update(store.read_json(self.data / "settings.json", {}))
        self.cache = {"reading": None, "skills": [], "plugins": [], "mcp": []}
        self.error = None
        self.refreshed = 0.0

    def refresh(self, force=False):
        with self.lock:
            now = self.clock()
            if not force and now - self.refreshed < REFRESH_EVERY:
                return
            self.refreshed = now
            if logs.scan(self.projects, self.index):
                store.write_json(self.data / "log_index.json", self.index)
            data, self.error = usage.read_cache(self.claude_json)
            if data:
                # A failed read keeps the last good reading.
                data["reading"] = data["reading"] or self.cache["reading"]
                self.cache = data
            for row in usage.snapshot_rows(self.merged(), self.snapshots):
                store.append_line(self.data / "snapshots.jsonl", row)
                self.snapshots.append(row)
            if planner.settle(self.board, planner.usage_now(self.merged(), now), now):
                self._save_board()

    def merged(self):
        return usage.newest(self.cache["reading"], self.settings.get("manual"))

    def _windows(self, now):
        return {
            name: usage.forecast(name, window, self.snapshots, now)
            for name, window in self.merged().items()
        }

    def _sessions(self, now):
        recent = logs.active_sessions(self.index, now - usage.DAY)
        return notify.with_fill(recent, self.settings)

    def check_alerts(self):
        """Run by the background thread. Return the alerts that were sent."""
        with self.lock:
            self.refresh(force=True)
            now = self.clock()
            windows = self._windows(now)
            weekly = windows.get("weekly")
            pick = planner.suggest(self.board, weekly, windows.get("five_hour"), now)["pick"]
            alerts, state = notify.evaluate(
                self._sessions(now), self.merged().get("five_hour"),
                self.settings, self.alert_state, now, weekly=weekly,
                next_task=planner.find(self.board, pick)["title"] if pick else "",
            )
            if state != self.alert_state:
                self.alert_state = state
                store.write_json(self.data / "alerts.json", state)
            enabled = self.settings["notifications"]
        if enabled:
            for alert in alerts:  # outside the lock: showing a toast is slow
                self.send(alert["title"], alert["body"])
        return alerts

    def state(self):
        with self.lock:
            self.refresh()
            now = self.clock()
            windows = self._windows(now)
            rows = list(logs.unique_rows(self.index))
            midnight = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
            starts = {
                "7": (midnight - timedelta(days=6)).timestamp(),
                "30": (midnight - timedelta(days=29)).timestamp(),
                "all": 0,
            }
            ranges = {key: logs.aggregate(rows, since) for key, since in starts.items()}
            sessions = logs.sessions(self.index)
            return {
                "now": now,
                "error": self.error,
                "weekly": windows.get("weekly"),
                "five_hour": windows.get("five_hour"),
                "sessions": self._sessions(now),
                "tasks": self._tasks(now),
                "suggestion": planner.suggest(self.board, windows.get("weekly"), windows.get("five_hour"), now),
                "estimates": planner.estimates(self.board),
                "templates": planner.TEMPLATES,
                "todo_folders": [
                    {"id": key, "name": logs.project_name(path), "path": path,
                     "ticked": key in self.settings["todo_folders"]}
                    for key, path in self.folders().items()
                ],
                "usage": ranges,
                "recent": [
                    {k: s[k] for k in ("session", "title", "project", "last_ts", "tokens", "responses")}
                    for s in sessions[:40]
                ],
                "expensive": {key: insights.expensive(sessions, since) for key, since in starts.items()},
                "tips": insights.tips(sessions, self.board, windows.get("weekly"), ranges["7"]["total"], now),
                "can_resume": fetch.on_path() is not None,
                "handoff_prompt": handoff.AI_PROMPT,
                "skills": self.cache["skills"],
                "history": self.history(rows, windows.get("weekly"), now),
                "burn": self.burn(windows.get("weekly")),
                "settings": {k: self.settings[k] for k in DEFAULT_SETTINGS if k != "manual"},
                "scan": {"files": len(self.index["files"]), "skipped": logs.skipped_lines(self.index)},
            }

    def _tasks(self, now):
        today = datetime.fromtimestamp(now).date()
        return [
            {**{k: v for k, v in task.items() if not k.startswith("usage_at")},
             "copy_text": planner.copy_text(task),
             "due_state": planner.due_state(task, today),
             "cost": planner.cost(task, "weekly")}
            for task in self.board["tasks"]
        ]

    def folders(self):
        """Project folders seen in the logs, keyed by an ID the browser may send back."""
        home = Path.home()
        found = {}
        for entry in self.index["files"].values():
            if entry["sub"] or not entry["cwd"]:
                continue
            path = Path(entry["cwd"])
            # Never offer a drive root or the home folder: far too much to read.
            if not path.is_dir() or path == path.parent or path == home or path in home.parents:
                continue
            key = hashlib.sha1(os.path.normcase(str(path)).encode()).hexdigest()[:12]
            found[key] = str(path)
        return dict(sorted(found.items(), key=lambda item: item[1].lower()))

    def library(self):
        """Installed tools with how often each was used, plus your prompts."""
        with self.lock:
            self.refresh()
            folders = list(self.folders().values())
            found = inventory.collect(self.claude_dir, folders, self.cache["mcp"])
            _count_usage(found, self.index, self.cache)
            found["memory"] = inventory.memory_files(self.claude_dir, folders)
            found["prompts"] = sorted(self.library_data["prompts"], key=lambda p: p["title"].casefold())
            return found

    def burn(self, weekly):
        """This week's recorded readings, for the chart: one per half hour."""
        if not weekly or weekly["state"] == "reset":
            return None
        end = weekly["resets_at"]
        start = end - weekly["length"]
        points = {}
        for row in sorted(self.snapshots, key=lambda r: r.get("time", 0)):
            if (row.get("window") == "weekly" and abs(row.get("resets_at", 0) - end) < usage.HOUR
                    and start <= row["time"] <= end):
                points[int(row["time"] // 1800)] = [row["time"], row["pct"]]
        return {"start": start, "end": end, "points": list(points.values())}

    def history(self, rows, weekly, now, count=8):
        """Weekly windows, newest first, stepping back from the known reset."""
        if not weekly:
            return []
        week = 7 * usage.DAY
        end = weekly["resets_at"]
        while end <= now:
            end += week
        result = []
        for number in range(count):
            stop = end - number * week
            start = stop - week
            total = logs.aggregate([r for r in rows if start <= r[1][0] < stop])["total"]
            readings = [
                s for s in self.snapshots
                if s.get("window") == "weekly" and abs(s.get("resets_at", 0) - stop) < usage.HOUR
            ]
            last = max(readings, key=lambda s: s["time"], default=None)
            if total["responses"] or last:
                result.append({
                    "start": start, "end": stop, "current": number == 0, "tokens": total,
                    "pct": last.get("shown", last["pct"]) if last else None,
                    "read_at": last["time"] if last else None,
                })
        return result

    # -- writes -----------------------------------------------------------

    def save_manual_reading(self, body):
        with self.lock:
            self.refresh()
            now = self.clock()
            known = self.merged()
            manual = dict(self.settings.get("manual") or {})
            added = False
            for name, spec in usage.WINDOWS.items():
                percent = body.get(f"{name}_pct")
                if percent is None:
                    continue
                if not _is_number(percent) or not 0 <= percent <= 100:
                    raise InputError("Percentages must be between 0 and 100.")
                resets = body.get(f"{name}_resets_at")
                if resets is None and name in known and known[name]["resets_at"] > now:
                    resets = known[name]["resets_at"]
                if not _is_number(resets) or not now < resets <= now + spec[1] + usage.HOUR:
                    raise InputError("Give a reset time in the future, within this window's length.")
                manual[name] = {
                    "pct": float(percent), "resets_at": usage.round_reset(resets),
                    "fetched_at": now, "source": "manual",
                }
                added = True
            if not added:
                raise InputError("Enter at least one percentage.")
            self.settings["manual"] = manual
            self._save_settings()
            self.refresh(force=True)

    def refresh_usage(self, body):
        """The "Refresh usage" button. `body` is ignored: the command never changes."""
        with self.lock:
            now = self.clock()
            if self.check_off:
                raise InputError("The button is off until Ember restarts. Open /usage in VS Code.")
            if self.checking or now - self.checked_at < CHECK_PAUSE:
                raise InputError("Just checked. Try again in a few seconds.")
            self.checking = True
            self.refresh(force=True)  # so a reading already on disk isn't counted as new
            before = self._read_at()
            self.data.mkdir(parents=True, exist_ok=True)
        try:
            reply = self.run_usage(self.data)  # outside the lock: takes a few seconds
        finally:
            with self.lock:
                self.checking = False
                self.checked_at = now
        with self.lock:
            if fetch.used_tokens(reply):
                self.check_off = True
                raise InputError("Claude Code treated /usage as a message, which uses allowance. "
                                 "The button is now off; open /usage in VS Code.")
            self.refresh(force=True)
            read_at = self._read_at()
            if not reply.get("is_error"):
                if read_at > before:
                    return {"message": "Updated."}
                if self.clock() - read_at < STILL_CURRENT:
                    return {"message": "Already up to date: read about a minute ago."}
            raise InputError("No new reading was saved. Open /usage in VS Code instead.")

    def _read_at(self):
        """When Claude Code last saved a reading."""
        windows = (self.cache["reading"] or {}).values()
        return max((w["fetched_at"] for w in windows), default=0)

    def add_task(self, body):
        with self.lock:
            planner.create(self.board, body, self.clock())
            self._save_board()

    def update_task(self, body):
        with self.lock:
            self.refresh(force=True)  # a status change records the latest reading
            now = self.clock()
            planner.update(self.board, body, planner.usage_now(self.merged(), now), now)
            self._save_board()

    def delete_task(self, body):
        with self.lock:
            planner.delete(self.board, body.get("id"))
            self._save_board()

    def scan_todos(self, body):
        with self.lock:
            self.refresh()
            known = self.folders()
            chosen = body.get("folders")
            if (not isinstance(chosen, list) or not chosen
                    or not all(isinstance(c, str) and c in known for c in chosen)):
                raise InputError("Tick at least one project folder.")
            self.settings["todo_folders"] = chosen
            self._save_settings()
            folders = [(logs.project_name(known[c]), known[c]) for c in chosen]
        found, truncated = todos.scan(folders)  # outside the lock: may be slow
        return {"found": found, "truncated": truncated}

    def save_prompt(self, body):
        with self.lock:
            prompts.save(self.library_data, body, self.clock())
            store.write_json(self.data / "prompts.json", self.library_data)

    def delete_prompt(self, body):
        with self.lock:
            prompts.delete(self.library_data, body.get("id"))
            store.write_json(self.data / "prompts.json", self.library_data)

    # -- text built or read on request ------------------------------------

    def read_memory(self, body):
        with self.lock:
            self.refresh()
            files = inventory.memory_files(self.claude_dir, self.folders().values())
        for item in files:
            if item["id"] == body.get("id"):
                text = Path(item["path"]).read_text(encoding="utf-8-sig", errors="replace")
                return {"text": mask(text)}
        raise InputError("That file is no longer there.")

    def build_recap(self, body):
        with self.lock:
            self.refresh(force=True)
            return {"text": handoff.recap(self.index, self.board, self.clock())}

    def build_report(self, body):
        with self.lock:
            self.refresh(force=True)
            now = self.clock()
            weekly = self._windows(now).get("weekly")
            rows = list(logs.unique_rows(self.index))
            weeks = self.history(rows, weekly, now)
            number = body.get("week")
            if not isinstance(number, int) or isinstance(number, bool) or not 0 <= number < len(weeks):
                raise InputError("Choose a week.")
            text = insights.report(weeks[number], weekly, rows, logs.sessions(self.index), self.board)
            return {"text": text}

    def build_handoff(self, body):
        with self.lock:
            self.refresh(force=True)
            folder = self.folders().get(str(body.get("folder")))
            if not folder:
                raise InputError("Choose a project.")
            return {"text": handoff.handoff(self.index, self.board, folder)}

    def save_settings(self, body):
        with self.lock:
            changes = {}
            for key in ("context_thresholds", "limit_thresholds"):
                if key in body:
                    values = body[key]
                    if (not isinstance(values, list) or len(values) != 2
                            or not all(_is_number(v) and 1 <= v <= 100 for v in values)
                            or values[0] >= values[1]):
                        raise InputError("Give two rising percentages between 1 and 100.")
                    changes[key] = values
            if "context_windows" in body:
                sizes = body["context_windows"]
                if (not isinstance(sizes, dict) or not sizes or set(sizes) - set(DEFAULT_SETTINGS["context_windows"])
                        or not all(_is_number(v) and 1000 <= v <= 10_000_000 for v in sizes.values())):
                    raise InputError("Window sizes must be between 1,000 and 10,000,000 tokens.")
                changes["context_windows"] = {**self.settings["context_windows"], **sizes}
            for key, top in (("reminder_hours", 168), ("reminder_unused", 100)):
                if key in body:
                    if not _is_number(body[key]) or not 1 <= body[key] <= top:
                        raise InputError(f"Reminder values must be between 1 and {top}.")
                    changes[key] = body[key]
            if "notifications" in body:
                if not isinstance(body["notifications"], bool):
                    raise InputError("Notifications must be on or off.")
                changes["notifications"] = body["notifications"]
            self.settings.update(changes)
            self._save_settings()

    def _save_board(self):
        store.write_json(self.data / "tasks.json", self.board)

    def _save_settings(self):
        store.write_json(self.data / "settings.json", self.settings)


def _count_usage(found, index, cache):
    """Add "uses" and "last_used" to installed items, from the logs and counters."""
    seen = {}
    for _, _, when, kind, value in logs.events(index):
        uses, last = seen.get((kind, value), (0, 0))
        seen[(kind, value)] = (uses + 1, max(last, when))
    counters = {
        kind: {c["name"]: (c["count"], c["last_used"] or 0) for c in cache[kind]}
        for kind in ("skills", "plugins")
    }

    def total(kind, names, counted=None):
        logged = [seen[(kind, n)] for n in names if (kind, n) in seen]
        uses = sum(u for u, _ in logged)
        last = max((w for _, w in logged), default=0)
        for name in names:
            if counted and name in counted:
                uses, last = max(uses, counted[name][0]), max(last, counted[name][1])
        return {"uses": uses, "last_used": last or None}

    def names_of(item):
        plugin = item.get("plugin")
        return {item["name"], f"{plugin}:{item['name']}"} if plugin else {item["name"]}

    known = {"skills": set(), "commands": set(), "agents": set()}
    for kind, event in (("skills", "skill"), ("commands", "command"), ("agents", "agent")):
        for item in found[kind]:
            names = names_of(item)
            known[kind] |= names
            if kind == "skills":  # a skill typed as /name is a command in the log
                direct = total("command", names)
                item.update(total(event, names, counters["skills"]))
                item["uses"] = max(item["uses"], direct["uses"])
                item["last_used"] = item["last_used"] or direct["last_used"]
            else:
                item.update(total(event, names))
        # Used, but not on disk: built in, or since removed.
        used = {value for k, value in seen if k == event}
        if kind == "skills":
            used |= set(counters["skills"])
        elif kind == "commands":
            used -= known["skills"]
        for name in sorted(used - known[kind]):
            found[kind].append({"name": name, "source": "built-in or removed", "description": "",
                                **total(event, {name}, counters.get(kind))})
        found[kind].sort(key=lambda item: (-item["uses"], item["name"].casefold()))

    for server in found["mcp"]:
        plugin = server.get("plugin")
        name = f"plugin_{plugin}_{server['name']}" if plugin else server["name"]
        server.update(total("mcp", {re.sub(r"[^A-Za-z0-9_-]", "_", name)}))
    for plugin in found["plugins"]:
        count, last = counters["plugins"].get(plugin["name"], (0, 0))
        plugin.update(uses=count, last_used=last or None)


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)
