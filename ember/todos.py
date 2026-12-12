"""Find TODO and FIXME comments in project folders. Read-only."""
import hashlib
import os
import re
from pathlib import Path

from .redact import mask

EXTENSIONS = {
    ".py", ".js", ".jsx", ".mjs", ".ts", ".tsx", ".vue", ".svelte", ".java", ".kt", ".go", ".rs",
    ".c", ".h", ".cpp", ".hpp", ".cs", ".php", ".rb", ".swift", ".dart", ".sql", ".html", ".css",
    ".scss", ".sh", ".ps1", ".lua",
}
SKIP_DIRS = {
    "node_modules", "venv", "env", "__pycache__", "dist", "build", "out", "vendor", "target",
    "coverage", "site-packages", "Pods", "bin", "obj",
}
COMMENT = re.compile(r"(?:#|//|/\*|<!--|--|^\s*\*)\s*(TODO|FIXME)\b[\s:\-]*(.*)")
MAX_FILE = 500_000
MAX_FILES = 5_000
MAX_RESULTS = 200


def _is_link(path):
    # Junctions are not reported as links, so check both.
    return os.path.islink(path) or os.path.isjunction(path)


def _files(root):
    for folder, folders, names in os.walk(root):
        folders[:] = sorted(
            name for name in folders
            if not name.startswith(".") and name not in SKIP_DIRS
            and not _is_link(os.path.join(folder, name))
            and not os.path.exists(os.path.join(folder, name, "pyvenv.cfg"))
        )
        for name in sorted(names):
            path = os.path.join(folder, name)
            if (os.path.splitext(name)[1].lower() in EXTENSIONS and ".min." not in name
                    and not _is_link(path)):
                yield path


def scan(folders):
    """`folders` is a list of (project name, path). Return (results, truncated)."""
    found = []
    for project, root in folders:
        for count, path in enumerate(_files(root)):
            if count >= MAX_FILES:
                return found, True
            try:
                if os.path.getsize(path) > MAX_FILE:
                    continue
                with open(path, encoding="utf-8", errors="replace") as handle:
                    lines = handle.read().splitlines()
            except OSError:
                continue
            relative = Path(path).relative_to(root).as_posix()
            for number, line in enumerate(lines, 1):
                match = len(line) <= 500 and COMMENT.search(line)
                if not match:
                    continue
                text = mask(match.group(2).replace("*/", "").replace("-->", "").strip())[:160]
                text = text or f"{match.group(1)} with no description"
                identity = f"{root}|{relative}|{text}"
                found.append({
                    "id": hashlib.sha1(identity.encode()).hexdigest()[:16],
                    "project": project, "file": relative, "line": number,
                    "kind": match.group(1), "text": text,
                })
                if len(found) >= MAX_RESULTS:
                    return found, True
    return found, False
