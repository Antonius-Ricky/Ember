"""Insights from the logs: costly sessions, tips and a weekly report.

Everything here counts tokens. Claude Code doesn't say how tokens map to
plan limits, so treat the results as hints, not exact limit cost.
"""
from datetime import datetime

from . import logs
from .redact import mask

DAY = 24 * 3600
LONG_CONTEXT = 200_000   # average context per reply that makes a session "long"
LONG_REPLIES = 20
SHORT_REPLIES = 15
CACHE_WRITE_SHARE = 0.10
UNUSED_SHARE = 20


def tokens(value):
    for size, unit in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if value >= size:
            return f"{value / size:.1f}{unit}"
    return str(int(value))


def main_model(session):
    models = session["models"]
    return max(models, key=models.get) if models else ""


def average_context(session):
    return session["context_total"] / session["main_replies"] if session["main_replies"] else 0


def summary(session):
    return {
        **{k: session[k] for k in ("session", "title", "project", "last_ts", "tokens",
                                   "cache_read", "responses", "peak")},
        "avg_context": average_context(session),
        "model": main_model(session),
    }


def expensive(sessions, since, count=10):
    found = [s for s in sessions if s["last_ts"] >= since and s["responses"]]
    return [summary(s) for s in sorted(found, key=lambda s: -s["tokens"])[:count]]


def tips(sessions, board, weekly, week_total, now):
    """Advice for the last 7 days, most useful first."""
    found = []
    recent = [s for s in sessions if s["last_ts"] >= now - 7 * DAY]

    long = sorted((s for s in recent if s["main_replies"] >= LONG_REPLIES
                   and average_context(s) >= LONG_CONTEXT), key=lambda s: -average_context(s))
    if long:
        worst = long[0]
        found.append({
            "level": "warning",
            "title": f"{len(long)} long session{'s' if len(long) > 1 else ''} this week",
            "detail": (f"In \"{worst['title']}\" each reply re-sent about {tokens(average_context(worst))} "
                       "tokens of context. When you switch tasks, build a handoff on the History page "
                       "and start a new session."),
        })

    weekly_ok = weekly and weekly.get("state") == "ok" and weekly.get("average")
    if weekly_ok and weekly["resets_at"] - now < 3 * DAY and weekly["average"]["left"] >= UNUSED_SHARE:
        found.append({
            "level": "info",
            "title": f"About {weekly['average']['left']:.0f}% of this week may go unused",
            "detail": "It resets in under 3 days. Pick a task, or a spare-allowance job in the Planner.",
        })

    short = [s for s in recent if 0 < s["main_replies"] <= SHORT_REPLIES
             and main_model(s).startswith("claude-opus")]
    if short:
        found.append({
            "level": "info",
            "title": f"{len(short)} short session{'s' if len(short) > 1 else ''} used Opus",
            "detail": ("For small, clear tasks, Sonnet or Haiku usually use less of your allowance. "
                       "Switch with /model before you start."),
        })

    small = [t for t in board["tasks"] if t["status"] != "done" and t["size"] == "S"
             and t["model_hint"] in ("", "opus")]
    if small:
        found.append({
            "level": "info",
            "title": f"{len(small)} small task{'s' if len(small) > 1 else ''} without a lighter model",
            "detail": "Set Sonnet or Haiku as the suggested model on small tasks in the Planner.",
        })

    cached = week_total["cache_read"] + week_total["cache_write"]
    if cached > 1_000_000 and week_total["cache_write"] / cached > CACHE_WRITE_SHARE:
        share = week_total["cache_write"] / cached * 100
        found.append({
            "level": "info",
            "title": f"Cache writes are {share:.0f}% of cached tokens",
            "detail": ("Context is written to the cache again after a long pause, /compact or a model "
                       "switch. Fewer of those mid-task keeps more of it as cheaper cache reads."),
        })
    return found


def _date(epoch):
    return datetime.fromtimestamp(epoch).strftime("%a %d %b")


def report(week, weekly, rows, sessions, board):
    """A markdown report for one weekly window from App.history."""
    start, end = week["start"], week["end"]
    inside = [r for r in rows if start <= r[1][0] < end]
    data = logs.aggregate(inside)
    total = data["total"]
    used_tokens = total["input"] + total["output"] + total["cache_write"]
    lines = [f"# Weekly report: {_date(start)} to {_date(end)}", ""]

    if week["pct"] is None:
        lines.append("- Used: not recorded (Ember wasn't running then)")
    else:
        lines.append(f"- Used: {week['pct']:.0f}% (last reading {_date(week['read_at'])})")
        if not week["current"]:
            lines.append(f"- Unused: about {max(0, 100 - week['pct']):.0f}%")
    if week["current"] and weekly and weekly.get("average"):
        lines.append(f"- Forecast: about {weekly['average']['left']:.0f}% left at reset")
    worked = [s for s in sessions if start <= s["last_ts"] < end]
    lines.append(f"- Tokens: {tokens(used_tokens)} plus {tokens(total['cache_read'])} cache reads, "
                 f"in {total['responses']:,} replies across {len(worked)} sessions")
    if total["responses"]:
        mix = ", ".join(f"{m['key']} {m['responses'] / total['responses'] * 100:.0f}%"
                        for m in sorted(data["models"], key=lambda m: -m["responses"]))
        lines.append(f"- Models by replies: {mix}")

    if data["projects"]:
        lines += ["", "## Top projects"]
        for project in data["projects"][:5]:
            amount = project["input"] + project["output"] + project["cache_write"]
            lines.append(f"- {project['name']}: {tokens(amount)} tokens")
    costly = sorted(worked, key=lambda s: -s["tokens"])[:3]
    if costly:
        lines += ["", "## Most expensive sessions"]
        lines += [f"- {s['title']} ({s['project']}): {tokens(s['tokens'])} tokens" for s in costly]
    done = [t for t in board["tasks"] if t["status"] == "done" and t["done_at"]
            and start <= t["done_at"] < end]
    lines += ["", f"## Tasks finished ({len(done)})"]
    lines += [f"- {t['title']}" for t in done] or ["- None recorded"]
    return mask("\n".join(lines))
