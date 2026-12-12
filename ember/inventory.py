"""What is installed: skills, commands, subagents, hooks, MCP servers, plugins, CLAUDE.md.

Config files can hold secrets, so only names, types, hosts and program names
ever leave this module. Arguments, headers and env values are never copied.
"""
import hashlib
import json
import os
import re
from pathlib import Path

from .redact import mask

LONG_MEMORY = 200          # lines; longer CLAUDE.md files are flagged
MAX_MEMORY_BYTES = 300_000
HOST = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://(?:[^/@\s]*@)?(\[[^\]]+\]|[^/:?#\s]+)")
PROGRAM = re.compile(r"[A-Za-z0-9_.\-]{1,60}")


def _is_link(path):
    return os.path.islink(path) or os.path.isjunction(path)


def _json(path):
    if _is_link(path):
        return {}
    try:
        with open(path, encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (OSError, ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _dict(value):
    return value if isinstance(value, dict) else {}


def program_name(command):
    """The program a command starts, without its arguments or variables."""
    if not isinstance(command, str):
        return ""
    for quoted, bare in re.findall(r'"([^"]*)"|(\S+)', command):
        word = quoted or bare
        if "=" in word:  # VAR=value in front of the program
            continue
        name = word.replace("\\", "/").rstrip("/").split("/")[-1]
        return mask(name) if PROGRAM.fullmatch(name) else "(script)"
    return ""


def describe_servers(servers, source):
    result = []
    for name, config in _dict(servers).items():
        config = _dict(config)
        url = config.get("url")
        if isinstance(url, str):
            match = HOST.match(url)
            kind, target = str(config.get("type") or "http"), match.group(1) if match else ""
        else:
            kind, target = str(config.get("type") or "stdio"), program_name(config.get("command"))
        result.append({"name": mask(str(name))[:100], "type": mask(kind)[:20],
                       "target": mask(target)[:100], "source": source})
    return result


def servers_from_config(raw):
    """MCP servers recorded in ~/.claude.json."""
    result = describe_servers(raw.get("mcpServers"), "user")
    for path, project in _dict(raw.get("projects")).items():
        label = str(path).replace("\\", "/").rstrip("/").split("/")[-1]
        result += describe_servers(_dict(project).get("mcpServers"), label)
    connected = raw.get("claudeAiMcpEverConnected")
    if isinstance(connected, list):
        result += [{"name": mask(str(name))[:100], "type": "connector", "target": "claude.ai",
                    "source": "claude.ai"} for name in connected]
    return result


def frontmatter(path):
    """Return the name and description from a markdown file's header."""
    if _is_link(path):
        return {}
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as handle:
            lines = handle.read(8000).splitlines()
    except OSError:
        return {}
    if not lines or lines[0].strip() != "---":
        return {}
    found, key = {}, None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        match = re.match(r"(name|description):\s*(.*)", line)
        if match:
            key, value = match.groups()
            value = value.strip()
            if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1].replace('\\"', '"')
            found[key] = "" if value in (">", "|", ">-", "|-") else value
        elif key and line.startswith((" ", "\t")):
            found[key] = f"{found[key]} {line.strip()}".strip()
        else:
            key = None
    return {name: mask(value)[:300] for name, value in found.items()}


def _markdown_items(folder, pattern, source, named_by_folder=False):
    folder = Path(folder)
    if not folder.is_dir() or _is_link(folder):
        return []
    result = []
    for path in sorted(folder.rglob(pattern)):
        relative = path.relative_to(folder)
        if ".trash" in relative.parts or _is_link(path):
            continue
        header = frontmatter(path)
        fallback = path.parent.name if named_by_folder else ":".join(relative.with_suffix("").parts)
        name = header.get("name") if named_by_folder else None
        result.append({"name": name or fallback, "source": source,
                       "description": header.get("description", "")})
    return result


def _hooks(config, source):
    result = []
    for event, groups in _dict(config.get("hooks")).items():
        for group in groups if isinstance(groups, list) else []:
            group = _dict(group)
            for hook in group.get("hooks") if isinstance(group.get("hooks"), list) else []:
                hook = _dict(hook)
                result.append({
                    "event": str(event)[:60], "matcher": mask(str(group.get("matcher") or ""))[:100],
                    "type": str(hook.get("type") or "command")[:20],
                    "program": program_name(hook.get("command")), "source": source,
                })
    return result


def _plugins(claude_dir):
    """(name, info) for each installed plugin whose files are inside ~/.claude."""
    installed = _dict(_json(claude_dir / "plugins" / "installed_plugins.json").get("plugins"))
    root = claude_dir.resolve()
    for key, entries in installed.items():
        for entry in entries if isinstance(entries, list) else [entries]:
            entry = _dict(entry)
            path = entry.get("installPath")
            folder = Path(path).resolve() if isinstance(path, str) else None
            yield str(key), {
                "scope": str(entry.get("scope") or "user")[:20],
                "project": str(entry.get("projectPath") or ""),
                "folder": folder if folder and folder.is_relative_to(root) and folder.is_dir() else None,
            }


def collect(claude_dir, project_folders, config_servers):
    """Gather everything installed for the user, each known project and each plugin."""
    claude_dir = Path(claude_dir)
    found = {"skills": [], "commands": [], "agents": [], "hooks": [],
             "mcp": list(config_servers), "plugins": []}

    def add(base, source):
        found["skills"] += _markdown_items(base / "skills", "SKILL.md", source, named_by_folder=True)
        found["commands"] += _markdown_items(base / "commands", "*.md", source)
        found["agents"] += _markdown_items(base / "agents", "*.md", source)

    add(claude_dir, "user")
    found["hooks"] += _hooks(_json(claude_dir / "settings.json"), "user")
    for path in project_folders:
        path = Path(path)
        label = path.name
        add(path / ".claude", label)
        for name in ("settings.json", "settings.local.json"):
            found["hooks"] += _hooks(_json(path / ".claude" / name), label)
        found["mcp"] += describe_servers(_json(path / ".mcp.json").get("mcpServers"), label)

    enabled = _dict(_json(claude_dir / "settings.json").get("enabledPlugins"))
    for key, info in _plugins(claude_dir):
        plugin = key.split("@")[0]
        where = info["scope"]
        if info["project"]:
            where += f" ({info['project'].replace(chr(92), '/').rstrip('/').split('/')[-1]})"
        found["plugins"].append({"name": key, "source": where,
                                 "enabled": enabled.get(key) is not False})
        folder = info["folder"]
        if not folder:
            continue
        source = f"plugin: {plugin}"
        before = {kind: len(found[kind]) for kind in ("skills", "commands", "agents")}
        add(folder, source)
        for kind, start in before.items():
            for item in found[kind][start:]:
                item["plugin"] = plugin
        found["hooks"] += _hooks(_json(folder / "hooks" / "hooks.json"), source)
        manifest = _json(folder / ".claude-plugin" / "plugin.json") or _json(folder / "plugin.json")
        servers = {**_dict(_json(folder / ".mcp.json").get("mcpServers")),
                   **_dict(manifest.get("mcpServers"))}
        for server in describe_servers(servers, source):
            found["mcp"].append(dict(server, plugin=plugin))
    return found


def memory_files(claude_dir, project_folders):
    """The CLAUDE.md files that exist, each with an ID the browser can send back."""
    candidates = [("user", Path(claude_dir) / "CLAUDE.md")]
    for path in project_folders:
        path = Path(path)
        candidates += [(path.name, path / name)
                       for name in ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md")]
    result = []
    for source, path in candidates:
        try:
            if not path.is_file() or _is_link(path) or path.stat().st_size > MAX_MEMORY_BYTES:
                continue
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        lines = len(text.splitlines())
        result.append({
            "id": hashlib.sha1(os.path.normcase(str(path)).encode()).hexdigest()[:12],
            "source": source, "name": path.relative_to(path.parent.parent).as_posix(),
            "path": str(path), "lines": lines, "long": lines > LONG_MEMORY,
        })
    return result
