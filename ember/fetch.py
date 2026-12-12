"""Ask Claude Code to run /usage, which saves a fresh reading.

This is the only place Ember starts Claude Code, and only when you click the button.
The command is fixed: nothing from the web page goes into it. Claude Code itself
contacts Anthropic with your sign-in; Ember never sees your login.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .store import InputError

# No tools, no MCP servers, no project settings (so no project hooks) and no saved
# session: it only has to print usage.
ARGS = ("-p", "/usage", "--no-session-persistence", "--tools", "", "--strict-mcp-config",
        "--setting-sources", "user", "--output-format", "json")
TIMEOUT = 60
EDITORS = (".vscode", ".vscode-insiders", ".cursor", ".antigravity")
# Set inside a running Claude Code session; they would confuse a new one.
SESSION_VARIABLES = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_SSE_PORT")


def on_path(name="claude"):
    """Look through PATH only. shutil.which also searches the current folder on
    Windows, where a planted claude.cmd would be run."""
    endings = (".exe", ".cmd", ".bat") if sys.platform == "win32" else ("",)
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if not os.path.isabs(folder):
            continue
        for ending in endings:
            candidate = os.path.join(folder, name + ending)
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def find_claude(home=None):
    """The `claude` command, or the newest one bundled with an editor extension."""
    found = on_path() if home is None else None
    if found:
        return found
    home = Path(home or Path.home())
    bundled = []
    for editor in EDITORS:
        pattern = "anthropic.claude-code-*/resources/native-binary/claude*"
        for path in (home / editor / "extensions").glob(pattern):
            version = re.search(r"claude-code-(\d+(?:\.\d+)*)", path.as_posix())
            if version and path.name in ("claude", "claude.exe"):
                bundled.append((tuple(int(n) for n in version.group(1).split(".")), str(path)))
    return max(bundled)[1] if bundled else None


def run_usage(folder):
    """Run /usage once and return Claude Code's JSON reply."""
    claude = find_claude()
    if not claude:
        raise InputError("Claude Code wasn't found. Open /usage in VS Code instead.")
    environment = {k: v for k, v in os.environ.items() if k not in SESSION_VARIABLES}
    try:
        done = subprocess.run(
            [claude, *ARGS], cwd=folder, env=environment, stdin=subprocess.DEVNULL,
            capture_output=True, timeout=TIMEOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        reply = json.loads(done.stdout.decode("utf-8", "replace"))
    except (OSError, subprocess.SubprocessError, ValueError):
        raise InputError("Claude Code didn't answer. Open /usage in VS Code instead.") from None
    if not isinstance(reply, dict):
        raise InputError("Claude Code gave an unexpected reply.")
    return reply


def used_tokens(reply):
    """True if the reply shows /usage was sent to the model instead of run locally."""
    usage = reply.get("usage") or {}
    return bool(reply.get("num_turns") or usage.get("input_tokens") or usage.get("output_tokens"))
