"""Tasks, "what should I do now?" and learned task cost."""
import re
import secrets
import statistics
from datetime import date, datetime

from .store import InputError

SIZES = ("S", "M", "L")
PRIORITIES = ("high", "medium", "low")
STATUSES = ("todo", "doing", "done")
MODELS = ("", "opus", "sonnet", "haiku")
TEXT_LIMITS = {"title": 200, "project": 100, "prompt": 15_000}
# Used until enough of your own tasks have been measured. Percent of each window.
GUESSES = {
    "S": {"weekly": 1, "five_hour": 5},
    "M": {"weekly": 3, "five_hour": 15},
    "L": {"weekly": 8, "five_hour": 40},
}
MIN_SAMPLES = 3
FRESH = 10 * 60          # a reading this old can still mark a start or an end
EARLY = 2 * 60           # a reading this close before "Done" counts as the end
SETTLE = 15 * 60         # wait this long after "Done" for a newer reading

TEMPLATES = (
    {"key": "tests", "title": "Add missing tests", "size": "M",
     "prompt": "Find the most important code in this project that has no tests. List it, then write "
               "tests for the top items and run them. Do not change behaviour; report any bug you find."},
    {"key": "review", "title": "Review the code for bugs", "size": "M",
     "prompt": "Review this project for correctness bugs. Report each with the file, the line and how "
               "to reproduce it, most serious first. Do not edit anything yet."},
    {"key": "security", "title": "Security review", "size": "L",
     "prompt": "Review this project for security problems: input handling, authentication, secrets in "
               "code and risky dependencies. Report findings by severity before changing anything."},
    {"key": "cleanup", "title": "Clean up dead code", "size": "M",
     "prompt": "Find unused code, files and dependencies in this project. List them with your evidence "
               "and wait for my approval before deleting."},
    {"key": "docs", "title": "Update the documentation", "size": "S",
     "prompt": "Compare the documentation and comments with what the code does now, and fix what is "
               "out of date or missing."},
    {"key": "readme", "title": "Improve the README", "size": "S",
     "prompt": "Rewrite the README so a new reader can install, run and test this project. Check every "
               "command against the code."},
)


def new_board():
    return {"version": 1, "tasks": []}


def _choice(value, allowed, label):
    if value not in allowed:
        raise InputError(f"Unknown {label}.")
    return value


def _clean(body):
    """Validate whichever task fields the request carries."""
    fields = {}
    for name, limit in TEXT_LIMITS.items():
        if name in body:
            if not isinstance(body[name], str) or len(body[name]) > limit:
                raise InputError(f"The {name} must be text of at most {limit:,} characters.")
            fields[name] = body[name].strip()
    if "title" in fields and not fields["title"]:
        raise InputError("Give the task a title.")
    for name, allowed in (("size", SIZES), ("priority", PRIORITIES), ("model_hint", MODELS),
                          ("status", STATUSES)):
        if name in body:
            fields[name] = _choice(body[name], allowed, name.replace("_hint", ""))
    if "due" in body:
        due = body["due"]
        if due != "":
            try:
                date.fromisoformat(due)
            except (TypeError, ValueError):
                raise InputError("The due date is not a date.") from None
        fields["due"] = due
    if "todo_ref" in body:
        if not isinstance(body["todo_ref"], str) or not re.fullmatch(r"[0-9a-f]{0,16}", body["todo_ref"]):
            raise InputError("Unknown TODO reference.")
        fields["todo_ref"] = body["todo_ref"]
    return fields


def find(board, task_id):
    for task in board["tasks"]:
        if task["id"] == task_id:
            return task
    raise InputError("That task no longer exists.")


def create(board, body, now):
    fields = _clean(body)
    if not fields.get("title"):
        raise InputError("Give the task a title.")
    if len(board["tasks"]) >= 2000:
        raise InputError("The board is full. Delete some finished tasks.")
    task = {
        "id": secrets.token_hex(6), "title": "", "project": "", "size": "M", "priority": "medium",
        "due": "", "prompt": "", "model_hint": "", "todo_ref": "", "status": "todo",
        "created_at": now, "started_at": None, "done_at": None,
        "usage_at_start": None, "usage_at_done": None, "overlapped": False,
    }
    fields.pop("status", None)
    task.update(fields)
    board["tasks"].append(task)
    return task


def update(board, body, reading, now):
    task = find(board, body.get("id"))
    fields = _clean(body)
    status = fields.pop("status", None)
    task.update(fields)
    if status:
        _set_status(board, task, status, reading, now)
    return task


def delete(board, task_id):
    board["tasks"].remove(find(board, task_id))


def usage_now(windows, now):
    """The part of the current reading worth remembering with a task."""
    return {
        name: {key: window[key] for key in ("pct", "resets_at", "fetched_at")}
        for name, window in windows.items() if window["resets_at"] > now
    }


def _set_status(board, task, status, reading, now):
    if status == task["status"]:
        return
    if status == "doing":
        others = [t for t in board["tasks"] if t["status"] == "doing"]
        for other in others:
            other["overlapped"] = True  # their usage can't be told apart
        task.update(started_at=now, done_at=None, usage_at_start=reading,
                    usage_at_done=None, overlapped=bool(others))
    elif status == "done":
        task.update(done_at=now, usage_at_done=reading)
    else:
        task.update(started_at=None, done_at=None, usage_at_start=None,
                    usage_at_done=None, overlapped=False)
    task["status"] = status


def settle(board, reading, now):
    """Give a just-finished task the newer reading that arrives after "Done"."""
    changed = False
    for task in board["tasks"]:
        done = task["done_at"]
        if task["status"] != "done" or not done or now - done > SETTLE or not task["usage_at_start"]:
            continue
        ends = dict(task["usage_at_done"] or {})
        for name, window in reading.items():
            have = ends.get(name)
            stale = not have or have["fetched_at"] < done - EARLY
            if stale and done - EARLY <= window["fetched_at"] <= done + SETTLE:
                ends[name] = window
                task["usage_at_done"] = ends
                changed = True
    return changed


def cost(task, window):
    """Percent of a window the task used, or None if it can't be trusted."""
    start = (task.get("usage_at_start") or {}).get(window)
    end = (task.get("usage_at_done") or {}).get(window)
    if task["status"] != "done" or task["overlapped"] or not start or not end:
        return None
    if abs(start["resets_at"] - end["resets_at"]) >= 3600:
        return None  # the window reset in between
    if (start["fetched_at"] < task["started_at"] - FRESH or end["fetched_at"] < task["done_at"] - FRESH
            or end["fetched_at"] <= start["fetched_at"] or end["pct"] < start["pct"]):
        return None
    return end["pct"] - start["pct"]


def estimates(board):
    result = {}
    for size in SIZES:
        result[size] = {}
        for window in ("weekly", "five_hour"):
            found = [c for t in board["tasks"] if t["size"] == size
                     if (c := cost(t, window)) is not None]
            measured = len(found) >= MIN_SAMPLES
            result[size][window] = {
                "value": statistics.median(found) if measured else GUESSES[size][window],
                "samples": len(found),
                "measured": measured,
            }
    return result


def due_state(task, today):
    if not task["due"] or task["status"] == "done":
        return ""
    days = (date.fromisoformat(task["due"]) - today).days
    return "overdue" if days < 0 else "soon" if days <= 2 else ""


def copy_text(task):
    text = task["prompt"] or task["title"]
    if task["size"] == "L" and not text.startswith("/"):
        return f"/plan {text}"
    return text


def suggest(board, weekly, five_hour, now):
    """Pick what to do next from the remaining allowance, pace and deadlines."""
    today = datetime.fromtimestamp(now).date()
    todo = [t for t in board["tasks"] if t["status"] == "todo"]
    doing = sum(t["status"] == "doing" for t in board["tasks"])
    result = {"pick": None, "others": [], "wait_until": None, "mode": "unknown", "doing": doing}

    if weekly and weekly.get("state") == "at_limit":
        return dict(result, reason="The weekly limit is used up.", wait_until=weekly["resets_at"])
    behind = (weekly or {}).get("behind")
    if behind is not None:
        result["mode"] = "behind" if behind > 5 else "ahead" if behind < -5 else "even"
    if not todo:
        return dict(result, reason="No tasks waiting. Add one, or pick a spare-allowance job in the Planner.")

    # An expired or missing reading is treated as a full window.
    room = {
        "weekly": (weekly or {}).get("remaining", 100),
        "five_hour": (five_hour or {}).get("remaining", 100),
    }
    sizes = estimates(board)
    fits = [t for t in todo if all(sizes[t["size"]][w]["value"] <= room[w] for w in room)]
    if not fits:
        if five_hour and five_hour.get("remaining") is not None and any(
                sizes[t["size"]]["weekly"]["value"] <= room["weekly"] for t in todo):
            return dict(result, reason="Nothing fits in what is left of the 5-hour window.",
                        wait_until=five_hour["resets_at"])
        return dict(result, reason="No waiting task fits in what is left this week.")

    def key(task):
        urgency = {"overdue": 0, "soon": 1, "": 2}[due_state(task, today)]
        priority = PRIORITIES.index(task["priority"])
        size = SIZES.index(task["size"])
        if result["mode"] == "behind":
            order = (priority, -size)
        elif result["mode"] == "ahead":
            order = (size, priority)
        else:
            order = (priority, size)
        return (urgency, *order, task["due"] or "9999", task["created_at"])

    fits.sort(key=key)
    best = fits[0]
    state = due_state(best, today)
    if state:
        why = "it is overdue" if state == "overdue" else "its deadline is close"
    else:
        why = {
            "behind": "you are behind pace, so priority comes first, then the bigger job",
            "ahead": "you are ahead of pace, so smaller jobs go first",
            "even": "you are on pace, so priority comes first",
            "unknown": "it has the highest priority; there is no reading to judge pace",
        }[result["mode"]]
    return dict(result, pick=best["id"], others=[t["id"] for t in fits[1:3]],
                reason=f"Chosen because {why}.")
