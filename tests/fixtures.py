"""Made-up data for tests. Nothing here comes from a real machine."""
import json
from datetime import datetime, timezone
from pathlib import Path

NOW = datetime(2030, 1, 10, 12, 0, tzinfo=timezone.utc).timestamp()
HOUR = 3600
DAY = 24 * HOUR
SECRET = "sk-test-DO-NOT-SHOW"


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def response(number, when=NOW - HOUR, model="claude-sonnet-x", tokens=(10, 20, 30, 40),
             session="s1", cwd="C:\\work\\demo", sidechain=False):
    return {
        "type": "assistant", "sessionId": session, "cwd": cwd, "isSidechain": sidechain,
        "requestId": f"req{number}", "timestamp": iso(when),
        "message": {"id": f"msg{number}", "model": model, "usage": {
            "input_tokens": tokens[0], "output_tokens": tokens[1],
            "cache_creation_input_tokens": tokens[2], "cache_read_input_tokens": tokens[3]}},
    }


def write_log(path, records, mode="w"):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, mode, encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record) + "\n")


def claude_json(path, weekly=40.0, five=50.0, weekly_reset=NOW + 2 * DAY,
                five_reset=NOW + 2 * HOUR, fetched=NOW - 60):
    Path(path).write_text(json.dumps({
        "oauthAccount": {"emailAddress": "person@example.com"},
        "mcpServers": {"x": {"env": {"KEY": SECRET}}},
        "cachedUsageUtilization": {"fetchedAtMs": int(fetched * 1000), "utilization": {
            "seven_day": {"utilization": weekly, "resets_at": iso(weekly_reset)},
            "five_hour": {"utilization": five, "resets_at": iso(five_reset)},
        }},
        "skillUsage": {"demo-skill": {"usageCount": 3, "lastUsedAt": int(NOW * 1000)}},
    }), encoding="utf-8")
