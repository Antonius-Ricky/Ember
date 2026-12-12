"""Small JSON storage with atomic writes. Callers handle locking."""
import json
import os
import time
from pathlib import Path


class InputError(ValueError):
    """A write request held values the dashboard cannot accept."""


def read_json(path, default):
    """Return the file's JSON object, or `default`. A damaged file is set aside."""
    path = Path(path)
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return default
    except (ValueError, UnicodeDecodeError):
        data = None
    if not isinstance(data, dict):
        # Keep the damaged copy so nothing is lost silently.
        os.replace(path, path.with_name(f"{path.name}.damaged-{int(time.time())}"))
        return default
    return data


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, separators=(",", ":"))
    _replace(temp, path)


def _replace(source, target):
    # Windows can briefly refuse the swap while antivirus or an editor holds the file.
    for attempt in range(5):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05 * (attempt + 1))


def append_line(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(data, separators=(",", ":")) + "\n")


def read_lines(path):
    rows = []
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except FileNotFoundError:
        pass
    return rows
