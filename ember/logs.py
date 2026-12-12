"""Read Claude Code transcripts into a small index, and total it up.

Each response is written to several lines, so usage is keyed by
(message id, request id) and counted once. The index keeps totals after
Claude Code deletes an old transcript.
"""
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

from .redact import mask

VERSION = 1
# Bumped when entries gain new fields. Old entries are re-read, keeping their rows.
FORMAT = 2
PROMPTS_KEPT = 10
COMMAND = re.compile(r"<command-name>/?([^<\s]+)</command-name>")
FILE_TOOLS = ("Write", "Edit", "NotebookEdit")
# Row layout: [time, model, input, output, cache_write, cache_read, skill]
TOKEN_FIELDS = ("input", "output", "cache_write", "cache_read")


def new_index():
    return {"version": VERSION, "files": {}}


def _timestamp(value):
    try:
        return int(datetime.fromisoformat(value).timestamp())
    except (TypeError, ValueError):
        return None


def _count(value):
    return value if isinstance(value, int) and value > 0 else 0


def _new_entry(key):
    return {
        "mtime_ns": 0, "size": 0, "offset": 0, "skipped": 0,
        "session": None, "cwd": None, "title": None,
        "sub": "/subagents/" in "/" + key,
        "rows": {}, "last_main": None, "format": FORMAT,
        "events": {},   # id -> [time, kind, value]
        "prompts": [],  # latest [time, text] typed by you
    }


def scan(projects_dir, index):
    """Read lines added since the last scan. Return True if anything changed."""
    projects_dir = Path(projects_dir)
    files = index.setdefault("files", {})
    changed = False
    if not projects_dir.is_dir():
        return changed
    for path in projects_dir.rglob("*.jsonl"):
        key = path.relative_to(projects_dir).as_posix()
        try:
            stat = path.stat()
            entry = files.get(key)
            current = entry and entry.get("format") == FORMAT
            if current and entry["mtime_ns"] == stat.st_mtime_ns and entry["size"] == stat.st_size:
                continue
            if not current or stat.st_size < entry["offset"]:
                fresh = _new_entry(key)
                if entry:
                    fresh["rows"] = entry["rows"]  # rows are keyed, so none count twice
                entry = fresh
            with open(path, "rb") as handle:
                handle.seek(entry["offset"])
                for raw in handle:
                    if not raw.endswith(b"\n"):
                        break  # still being written; read it next time
                    entry["offset"] += len(raw)
                    try:
                        _apply(entry, json.loads(raw))
                    except (ValueError, TypeError, AttributeError):
                        entry["skipped"] += 1
        except OSError:
            continue
        entry["mtime_ns"] = stat.st_mtime_ns
        entry["size"] = stat.st_size
        files[key] = entry
        changed = True
    return changed


def _apply(entry, record):
    kind = record.get("type")
    if not entry["session"] and record.get("sessionId"):
        entry["session"] = str(record["sessionId"])
    if not entry["cwd"] and record.get("cwd"):
        entry["cwd"] = str(record["cwd"])
    if kind == "ai-title" and record.get("aiTitle"):
        entry["title"] = mask(str(record["aiTitle"]))[:200]
    if kind == "user":
        _apply_prompt(entry, record)
    if kind != "assistant":
        return

    message = record.get("message") or {}
    _apply_tools(entry, record, message)
    usage = message.get("usage")
    model = message.get("model")
    when = _timestamp(record.get("timestamp"))
    if not usage or not model or model == "<synthetic>" or when is None:
        return

    identity = f"{message.get('id') or record.get('uuid')}|{record.get('requestId')}"
    key = hashlib.sha1(identity.encode()).hexdigest()[:16]
    tokens = [
        _count(usage.get("input_tokens")),
        _count(usage.get("output_tokens")),
        _count(usage.get("cache_creation_input_tokens")),
        _count(usage.get("cache_read_input_tokens")),
    ]
    entry["rows"][key] = [when, str(model)] + tokens + [record.get("attributionSkill")]
    newest = entry["last_main"] is None or when >= entry["last_main"][0]
    if newest and not entry["sub"] and not record.get("isSidechain"):
        # What the next request will carry: how full the context window is.
        entry["last_main"] = [when, str(model), tokens[0] + tokens[2] + tokens[3]]


def _apply_tools(entry, record, message):
    """Remember which skills, agents and MCP servers ran, and which files changed."""
    content = message.get("content")
    when = _timestamp(record.get("timestamp"))
    if not isinstance(content, list) or when is None:
        return
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "tool_use" or not block.get("id"):
            continue
        name = str(block.get("name") or "")
        given = block.get("input") if isinstance(block.get("input"), dict) else {}
        if name == "Skill":
            kind, value = "skill", given.get("skill")
        elif name in ("Agent", "Task"):
            kind, value = "agent", given.get("subagent_type") or "general-purpose"
        elif name.startswith("mcp__"):
            kind, value = "mcp", name.split("__")[1]
        elif name in FILE_TOOLS:
            kind, value = "file", given.get("file_path") or given.get("notebook_path")
        else:
            continue
        if isinstance(value, str) and value:
            entry["events"][str(block["id"])] = [when, kind, value[:400]]


def _apply_prompt(entry, record):
    """Keep what you typed (masked), and note slash commands."""
    if (entry["sub"] or record.get("isSidechain") or record.get("isMeta")
            or record.get("isCompactSummary") or record.get("toolUseResult") is not None):
        return
    content = (record.get("message") or {}).get("content")
    if isinstance(content, str):
        texts = [content]
    else:
        texts = [b.get("text", "") for b in content or []
                 if isinstance(b, dict) and b.get("type") == "text"]
    when = _timestamp(record.get("timestamp"))
    if when is None:
        return
    for text in texts:
        command = COMMAND.search(text)
        if command:
            entry["events"][str(record.get("uuid"))] = [when, "command", command.group(1)[:100]]
            continue
        text = text.strip()
        # Text starting with "<" or "[" is added by Claude Code, not typed.
        if not text or text.startswith(("<", "[Request interrupted", "[Image")):
            continue
        short = mask(" ".join(text.split()))[:300]  # mask first, so a cut can't expose it
        entry["prompts"] = (entry["prompts"] + [[when, short]])[-PROMPTS_KEPT:]


def events(index):
    """Yield (session, project path, time, kind, value) once per event."""
    info = _session_info(index)
    seen = set()
    for _, entry in sorted(index["files"].items()):
        session = entry["session"] or ""
        project = info.get(session, {}).get("cwd") or entry["cwd"] or "unknown"
        for key, (when, kind, value) in entry.get("events", {}).items():
            if key not in seen:
                seen.add(key)
                yield session, project, when, kind, value


def sessions(index):
    """Every session with its title, project, activity, tokens and latest prompts."""
    info = _session_info(index)
    result = {
        session: {
            "session": session, "title": data["title"] or "Untitled session",
            "path": data["cwd"] or "unknown", "project": project_name(data["cwd"] or "unknown"),
            "last_ts": data["last_main"][0] if data["last_main"] else 0,
            "tokens": 0, "responses": 0, "prompts": [], "cache_read": 0, "cache_write": 0,
            "models": {}, "main_replies": 0, "context_total": 0, "peak": 0,
        }
        for session, data in info.items()
    }
    def age(pair):
        key, entry = pair
        item = result.get(entry["session"] or key)
        return (item["last_ts"] if item else 0, key)

    # A forked session repeats the original's lines; let the original claim them.
    seen = set()
    for key, entry in sorted(index["files"].items(), key=age):
        item = result.get(entry["session"] or key)
        if not item:
            continue
        for identity, row in entry["rows"].items():
            if identity not in seen:
                seen.add(identity)
                item["tokens"] += row[2] + row[3] + row[4]
                item["cache_write"] += row[4]
                item["cache_read"] += row[5]
                item["responses"] += 1
                item["models"][row[1]] = item["models"].get(row[1], 0) + 1
                if not entry["sub"]:
                    # Context sent with this reply: what the conversation had grown to.
                    context = row[2] + row[4] + row[5]
                    item["main_replies"] += 1
                    item["context_total"] += context
                    item["peak"] = max(item["peak"], context)
        item["prompts"] = sorted(item["prompts"] + entry.get("prompts", []))[-PROMPTS_KEPT:]
    for item in result.values():
        item["last_ts"] = max([item["last_ts"], *(when for when, _ in item["prompts"])])
    return sorted((s for s in result.values() if s["last_ts"]), key=lambda s: -s["last_ts"])


def _session_info(index):
    info = {}
    for key, entry in index["files"].items():
        if entry["sub"]:
            continue
        session = entry["session"] or key
        current = info.setdefault(session, {"cwd": None, "title": None, "last_main": None})
        current["cwd"] = current["cwd"] or entry["cwd"]
        current["title"] = entry["title"] or current["title"]
        last = entry["last_main"]
        if last and (not current["last_main"] or last[0] > current["last_main"][0]):
            current["last_main"] = last
    return info


def unique_rows(index):
    """Yield (project path, row) once per response, across all files."""
    info = _session_info(index)
    seen = set()
    for _, entry in sorted(index["files"].items()):
        parent = info.get(entry["session"] or "", {})
        project = parent.get("cwd") or entry["cwd"] or "unknown"
        for key, row in entry["rows"].items():
            if key not in seen:
                seen.add(key)
                yield project, row


def project_name(path):
    return str(path).replace("\\", "/").rstrip("/").split("/")[-1] or str(path)


def _bucket():
    return dict.fromkeys(TOKEN_FIELDS, 0) | {"responses": 0}


def _add(bucket, row):
    for offset, field in enumerate(TOKEN_FIELDS):
        bucket[field] += row[2 + offset]
    bucket["responses"] += 1


def aggregate(rows, since=0):
    """Total tokens overall and by project, model, day and skill."""
    total = _bucket()
    groups = {"project": {}, "model": {}, "day": {}, "skill": {}}
    for project, row in rows:
        when, model, skill = row[0], row[1], row[6]
        if when < since:
            continue
        _add(total, row)
        day = datetime.fromtimestamp(when).strftime("%Y-%m-%d")
        for group, key in (("project", project), ("model", model), ("day", day), ("skill", skill)):
            if key:
                _add(groups[group].setdefault(key, _bucket()), row)

    def ranked(group):
        return sorted(
            ({"key": key, **value} for key, value in groups[group].items()),
            key=lambda item: -(item["input"] + item["output"] + item["cache_write"]),
        )

    projects = ranked("project")
    for item in projects:
        item["name"] = project_name(item["key"])
    return {
        "total": total,
        "projects": projects,
        "models": ranked("model"),
        "skills": ranked("skill"),
        "days": sorted(({"key": k, **v} for k, v in groups["day"].items()), key=lambda d: d["key"]),
    }


def active_sessions(index, since):
    """Sessions whose latest main response is newer than `since`."""
    result = []
    for session, info in _session_info(index).items():
        last = info["last_main"]
        if last and last[0] >= since:
            result.append({
                "session": session,
                "title": info["title"] or "Untitled session",
                "project": project_name(info["cwd"] or "unknown"),
                "last_ts": last[0],
                "model": last[1],
                "tokens": last[2],
            })
    return sorted(result, key=lambda item: -item["last_ts"])


def skipped_lines(index):
    return sum(entry["skipped"] for entry in index["files"].values())
