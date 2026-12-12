"""Open Ember in its own window, starting the server first if it isn't running.

Double-click this file, or use the Ember shortcut that install.py creates.
"""
import ctypes
import http.client
import os
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

PORT = 8765
HERE = Path(__file__).resolve().parent
EDGE = [
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft/Edge/Application/msedge.exe",
]


def port_free(port):
    """True if nothing holds the port. Binding is instant; on Windows a refused
    connection takes about 2 s. Both addresses are tried, because Windows lets a
    program on 127.0.0.1 share a port with one listening on all addresses."""
    for host in ("127.0.0.1", "0.0.0.0"):
        trial = socket.socket()
        try:
            trial.bind((host, port))
        except OSError:
            return False
        finally:
            trial.close()
    return True


def probe(port=PORT):
    """Return "ember", "other" (another program has the port) or None (free)."""
    if port_free(port):
        return None
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request("GET", "/icon.svg")
        reply = connection.getresponse()
        reply.read()
        return "ember" if reply.getheader("Server", "").startswith("Ember") else "other"
    except ConnectionRefusedError:
        return None
    except (OSError, http.client.HTTPException):
        return "other"
    finally:
        connection.close()


def start_server(port=PORT):
    """Start dashboard.py with no window. It keeps running after this launcher exits."""
    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe")
    if (HERE / "Ember.exe").exists():  # so Task Manager shows "Ember"
        windowless = HERE / "Ember.exe"
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    subprocess.Popen(
        [str(windowless if windowless.exists() else python), str(HERE / "dashboard.py"), "--port", str(port)],
        cwd=HERE, creationflags=flags, close_fds=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def wait_until_ready(port=PORT, seconds=20):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if probe(port) == "ember":
            return True
        time.sleep(0.3)
    return False


def open_window(port=PORT):
    url = f"http://127.0.0.1:{port}/"
    edge = next((str(p) for p in EDGE if p.exists()), None)
    if edge:
        # An app window: no tabs or address bar.
        subprocess.Popen([edge, f"--app={url}", "--window-size=1280,900"], close_fds=True)
    else:
        webbrowser.open(url)


def tell(text):
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(None, text, "Ember", 0x30)
    else:
        print(text)


def main():
    state = probe()
    if state == "other":
        tell(f"Another program is using port {PORT}, so Ember can't start. Close that program and try again.")
        return 1
    if state is None:
        start_server()
        if not wait_until_ready():
            tell("Ember didn't start. Run  python dashboard.py  in its folder to see why.")
            return 1
    open_window()
    return 0


if __name__ == "__main__":
    sys.exit(main())
