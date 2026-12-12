"""Alert rules (pure functions) and Windows notifications."""
import os
import subprocess
import sys

ACTIVE_FOR = 60 * 60  # only alert about sessions used in the last hour
REMIND_EVERY = 12 * 60 * 60
READING_LIMIT = 6 * 60 * 60  # an older reading would overstate what is unused

# Fixed script. Title and body arrive through environment variables and are
# added as text nodes, so they can never be run or parsed as markup.
_TOAST = r"""
$ErrorActionPreference = 'Stop'
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$text = $xml.GetElementsByTagName('text')
$null = $text.Item(0).AppendChild($xml.CreateTextNode($env:EMBER_TITLE))
$null = $text.Item(1).AppendChild($xml.CreateTextNode($env:EMBER_BODY))
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""


def send(title, body):
    """Show a Windows notification. Return True on success."""
    if sys.platform != "win32":
        return False
    powershell = os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"),
        "System32", "WindowsPowerShell", "v1.0", "powershell.exe",
    )
    try:
        done = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", _TOAST],
            env=dict(os.environ, EMBER_TITLE=title[:100], EMBER_BODY=body[:200]),
            capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def window_size(model, tokens, sizes):
    """Context window for a model, matched by name prefix."""
    size = next((value for prefix, value in sizes.items() if model.startswith(prefix)), 200_000)
    # A session already past the configured size proves the window is larger.
    return max(size, 1_000_000) if tokens > size else size


def level(percent, thresholds):
    """The highest threshold reached, or 0."""
    return max((t for t in thresholds if percent >= t), default=0)


def with_fill(sessions, settings):
    result = []
    for session in sessions:
        size = window_size(session["model"], session["tokens"], settings["context_windows"])
        percent = session["tokens"] / size * 100
        result.append(dict(
            session, window=size, pct=percent,
            level=level(percent, settings["context_thresholds"]),
        ))
    return result


def evaluate(sessions, five_hour, settings, state, now, weekly=None, next_task=""):
    """Return (alerts to send, new state). Each threshold alerts once."""
    alerts = []
    context = dict(state.get("context", {}))
    thresholds = settings["context_thresholds"]
    top = max(thresholds)
    for session in sessions:
        if now - session["last_ts"] > ACTIVE_FOR:
            continue
        key, reached = session["session"], session["level"]
        if not reached:
            context.pop(key, None)  # compacted or cleared: may alert again
        elif reached > context.get(key, 0):
            context[key] = reached
            advice = "Start a new session now." if reached >= top else "Plan to start a new session soon."
            alerts.append({
                "title": f"Context {session['pct']:.0f}% full: {session['project']}",
                "body": f"{session['title']}. {advice}",
            })

    limit = dict(state.get("five_hour", {}))
    if five_hour and five_hour["resets_at"] > now:
        if limit.get("resets_at") != five_hour["resets_at"]:
            limit = {"resets_at": five_hour["resets_at"], "level": 0}
        used = five_hour.get("shown", five_hour["pct"])
        reached = level(used, settings["limit_thresholds"])
        if reached > limit["level"]:
            limit["level"] = reached
            minutes = int((five_hour["resets_at"] - now) // 60)
            alerts.append({
                "title": f"5-hour limit {used:.0f}% used",
                "body": f"Save a handoff now. Resets in {minutes // 60} h {minutes % 60} min.",
            })
    reminded = state.get("reminded_at", 0)
    if weekly and weekly.get("state") == "ok" and now - reminded >= REMIND_EVERY:
        hours = (weekly["resets_at"] - now) / 3600
        left = weekly["average"]["left"]
        if (hours < settings["reminder_hours"] and left >= settings["reminder_unused"]
                and weekly["age"] <= READING_LIMIT):
            reminded = now
            body = f"Resets in {hours:.0f} h."
            alerts.append({
                "title": f"{left:.0f}% of this week would go unused",
                "body": f"{body} Next: {next_task}" if next_task else f"{body} Open the Planner.",
            })
    return alerts, {"version": 1, "context": context, "five_hour": limit, "reminded_at": reminded}
