"""Plan usage readings and forecasts.

The cached reading lives in ~/.claude.json, an undocumented format, so all
knowledge of it stays in this module. Only the usage and counter entries are
kept; everything else in that file (account details, MCP config) is discarded.
"""
import json
import time
from datetime import datetime

from .inventory import servers_from_config

HOUR = 3600
DAY = 24 * HOUR
WINDOWS = {
    # name: (key in the cache, length, minimum elapsed, recent lookback, minimum span)
    "weekly": ("seven_day", 7 * DAY, 6 * HOUR, DAY, 2 * HOUR),
    "five_hour": ("five_hour", 5 * HOUR, 20 * 60, HOUR, 15 * 60),
}
STALE_AFTER = 30 * 60


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _iso(value):
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError):
        return None


def round_reset(epoch):
    """Reset times jitter by fractions of a second between fetches."""
    return int(round(epoch / 60.0) * 60)


def _counters(raw):
    result = []
    if isinstance(raw, dict):
        for name, info in raw.items():
            if not isinstance(info, dict):
                continue
            used = _number(info.get("lastUsedAt"))
            result.append({
                "name": str(name)[:200],
                "count": int(_number(info.get("usageCount")) or 0),
                "last_used": used / 1000 if used else None,
            })
    return sorted(result, key=lambda item: (-item["count"], item["name"]))


def read_cache(path, attempts=3):
    """Return (data, error). `data` holds only whitelisted fields."""
    for attempt in range(attempts):
        try:
            with open(path, encoding="utf-8-sig") as handle:
                raw = json.load(handle)
            break
        except FileNotFoundError:
            return None, "~/.claude.json was not found."
        except (OSError, ValueError, UnicodeDecodeError):
            # Claude Code may be rewriting the file right now.
            if attempt == attempts - 1:
                return None, "~/.claude.json could not be read just now."
            time.sleep(0.2)
    if not isinstance(raw, dict):
        return None, "~/.claude.json has an unexpected format."

    data = {
        "reading": None,
        "skills": _counters(raw.get("skillUsage")),
        "plugins": _counters(raw.get("pluginUsage")),
        "mcp": servers_from_config(raw),  # names, types and hosts only
    }
    cached = raw.get("cachedUsageUtilization")
    if not isinstance(cached, dict):
        return data, "No cached usage yet. Run /usage in Claude Code, or enter it by hand."
    fetched = _number(cached.get("fetchedAtMs"))
    utilization = cached.get("utilization")
    if fetched is None or not isinstance(utilization, dict):
        return data, "The cached usage format has changed. Enter the numbers by hand."

    reading = {}
    for name, spec in WINDOWS.items():
        window = utilization.get(spec[0])
        if not isinstance(window, dict):
            continue
        shown = _number(window.get("utilization"))
        percent = _number(window.get("utilization_precise"))
        if percent is None:
            percent = shown
        resets = _iso(window.get("resets_at"))
        if percent is None or resets is None:
            continue
        reading[name] = {
            "pct": percent,
            "shown": percent if shown is None else shown,
            "resets_at": round_reset(resets),
            "fetched_at": fetched / 1000,
            "source": "cache",
        }
    if not reading:
        return data, "The cached usage holds no weekly or 5-hour numbers."
    data["reading"] = reading
    return data, None


def newest(*readings):
    """Merge readings window by window; the most recently taken one wins."""
    merged = {}
    for reading in readings:
        for name in WINDOWS:
            window = (reading or {}).get(name)
            if window and (name not in merged or window["fetched_at"] > merged[name]["fetched_at"]):
                merged[name] = window
    return merged


def snapshot_rows(merged, existing):
    """Rows to append so every distinct reading is recorded once."""
    seen = {(row.get("window"), row.get("time"), row.get("source")) for row in existing}
    rows = []
    for name, window in merged.items():
        key = (name, int(window["fetched_at"]), window["source"])
        if key not in seen:
            rows.append({
                "version": 1,
                "window": name,
                "time": key[1],
                "pct": window["pct"],
                "shown": window.get("shown", window["pct"]),
                "resets_at": window["resets_at"],
                "source": window["source"],
            })
    return rows


def forecast(name, window, snapshots, now):
    """Describe one window: pace, projection and budget."""
    _, length, min_elapsed, lookback, min_span = WINDOWS[name]
    resets = window["resets_at"]
    fetched = window["fetched_at"]
    result = dict(window, length=length, age=max(0, now - fetched))
    result["stale"] = result["age"] > STALE_AFTER

    if resets <= now:
        result["state"] = "reset"
        return result

    pct = window["pct"]
    elapsed = fetched - (resets - length)
    result["expected_pct"] = min(100.0, max(0.0, elapsed / length * 100))
    result["behind"] = result["expected_pct"] - pct
    result["remaining"] = max(0.0, 100 - pct)
    if name == "weekly":
        result["daily_budget"] = result["remaining"] / max(1.0, (resets - now) / DAY)

    if pct >= 100:
        result["state"] = "at_limit"
        return result
    if elapsed < min_elapsed:
        result["state"] = "too_early"
        return result

    result["state"] = "ok"
    result["average"] = _project(pct, pct / elapsed, fetched, resets)

    recent = [
        row for row in snapshots
        if row.get("window") == name
        and abs(row.get("resets_at", 0) - resets) < HOUR
        and fetched - lookback <= row.get("time", 0) < fetched
    ]
    if recent:
        first = min(recent, key=lambda row: row["time"])
        span = fetched - first["time"]
        if span >= min_span and pct >= first["pct"]:
            result["recent"] = _project(pct, (pct - first["pct"]) / span, fetched, resets)
    return result


def _project(pct, rate, fetched, resets):
    at_reset = pct + rate * (resets - fetched)
    if at_reset >= 100 and rate > 0:
        return {"limit_at": fetched + (100 - pct) / rate, "left": 0.0}
    return {"limit_at": None, "left": 100 - at_reset}
