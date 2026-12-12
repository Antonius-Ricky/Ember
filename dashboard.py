"""Start Ember:  python dashboard.py"""
import argparse
import errno
import sys
import threading
import traceback
import webbrowser
from pathlib import Path

from ember import notify
from ember.app import App
from ember.server import Server

CHECK_EVERY = 60


def say(text):
    if sys.stdout:  # pythonw has no console
        print(text, flush=True)


def watch(app, stop):
    while True:
        try:
            app.check_alerts()
        except Exception:
            if sys.stderr:
                traceback.print_exc()
        if stop.wait(CHECK_EVERY):
            return


def main():
    home = Path.home()
    parser = argparse.ArgumentParser(description="Local dashboard for Claude Code.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="open the dashboard in your browser")
    parser.add_argument("--test-notify", action="store_true", help="send a test notification and exit")
    args = parser.parse_args()

    if args.test_notify:
        ok = notify.send("Ember test", "Notifications are working.")
        say("Notification sent." if ok else "Windows refused the notification.")
        return 0 if ok else 1

    app = App(Path(__file__).resolve().parent / "data", home / ".claude", home / ".claude.json")
    try:
        server = Server(app, args.port)
    except OSError as problem:
        # 10048 is Windows' own "address already in use".
        if problem.errno == errno.EADDRINUSE or getattr(problem, "winerror", None) == 10048:
            say(f"Port {args.port} is in use. Ember may already be running, or try --port {args.port + 1}.")
        else:
            say(f"Could not start on port {args.port}: {problem}")
        return 1

    url = f"http://127.0.0.1:{server.server_address[1]}/"
    stop = threading.Event()
    threading.Thread(target=watch, args=(app, stop), daemon=True).start()
    say(f"Ember is running at {url}  (Ctrl+C to stop)")
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
