"""Daily recap and project handoff, built from the logs. No tokens are used."""
import os
from datetime import datetime
from pathlib import Path

from . import logs
from .redact import mask

AI_PROMPT = (
    "Before we finish, write HANDOFF.md in the project root with these sections: Goal, Done, "
    "Decisions (and why), Open problems, Next steps. Keep it under 60 lines, name the files that "
    "matter, and leave out any secrets."
)
SESSIONS_SHOWN = 5
FILES_SHOWN = 25
MAX_NOTES = 20_000


def _day(epoch):
    return datetime.fromtimestamp(epoch).strftime("%Y-%m-%d")


def _same(left, right):
    return os.path.normcase(os.path.normpath(left)) == os.path.normcase(os.path.normpath(right))


def _relative(path, root):
    """The path inside the project, or None (scratch files, plans and so on)."""
    try:
        relative = os.path.relpath(path, root)
    except ValueError:  # another drive
        return None
    return None if relative.startswith("..") else Path(relative).as_posix()


def _edited(events, root):
    """Files changed in the project, most recent first."""
    latest = {}
    for _, _, when, kind, value in events:
        if kind == "file" and (name := _relative(value, root)):
            latest[name] = max(when, latest.get(name, 0))
    return sorted(latest, key=lambda name: -latest[name])


def recap(index, board, now):
    today = _day(now)
    events = [e for e in logs.events(index) if _day(e[2]) == today]
    worked = [s for s in logs.sessions(index) if _day(s["last_ts"]) == today]
    done = [t for t in board["tasks"] if t["status"] == "done" and _day(t["done_at"]) == today]
    lines = [f"# Work recap, {today}"]
    for path in dict.fromkeys(s["path"] for s in worked):
        lines += ["", f"## {logs.project_name(path)}"]
        lines += [f"- {s['title']}" for s in worked if s["path"] == path]
        changed = _edited([e for e in events if _same(e[1], path)], path)
        if changed:
            more = f" and {len(changed) - 10} more" if len(changed) > 10 else ""
            lines.append(f"- Files changed ({len(changed)}): {', '.join(changed[:10])}{more}")
    if done:
        lines += ["", "## Tasks finished"] + [f"- {t['title']}" for t in done]
    if len(lines) == 1:
        lines += ["", "Nothing recorded today."]
    return mask("\n".join(lines))


def handoff(index, board, root):
    """A markdown summary to paste at the start of a fresh session."""
    name = logs.project_name(root)
    found = [s for s in logs.sessions(index) if _same(s["path"], root)][:SESSIONS_SHOWN]
    lines = [f"# Handoff: {name}", f"Folder: {root}", "",
             "This is a summary of earlier work. Read it, then wait for my instructions."]
    if found:
        lines += ["", "## Recent sessions"]
        for number, session in enumerate(found):
            lines.append(f"- {_day(session['last_ts'])}: {session['title']}")
            if number < 2:  # prompts only for the latest, to keep it short
                lines += [f'  - I asked: "{text}"' for _, text in session["prompts"][-3:]]
    changed = _edited([e for e in logs.events(index) if _same(e[1], root)], root)
    if changed:
        lines += ["", "## Recently edited files"] + [f"- {f}" for f in changed[:FILES_SHOWN]]
    mine = [t for t in board["tasks"] if t["project"].casefold() == name.casefold()]
    open_tasks = [f"- [{t['status']}] {t['title']}" for t in mine if t["status"] != "done"]
    finished = sorted((t for t in mine if t["status"] == "done"), key=lambda t: -t["done_at"])
    if open_tasks:
        lines += ["", "## Open tasks"] + open_tasks
    if finished:
        lines += ["", "## Recently finished"] + [f"- {t['title']}" for t in finished[:5]]
    text = mask("\n".join(lines))
    notes = Path(root) / "HANDOFF.md"
    if notes.is_file() and not notes.is_symlink():
        try:
            with open(notes, encoding="utf-8-sig", errors="replace") as handle:
                written = handle.read(MAX_NOTES).strip()
        except OSError:
            written = ""
        if written:
            text += f"\n\n## HANDOFF.md\n\n{mask(written)}"
    return text
