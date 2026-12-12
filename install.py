"""Add Ember shortcuts to Windows.

    python install.py             Desktop and Start menu shortcuts
    python install.py --startup   also start Ember's server, with no window, when you sign in
    python install.py --remove    remove every shortcut this script made
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Paths arrive through environment variables, so nothing is pasted into the script.
MAKE = r"""
$ErrorActionPreference = 'Stop'
$folder = [Environment]::GetFolderPath($env:EMBER_FOLDER)
$link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $folder 'Ember.lnk'))
$link.TargetPath = $env:EMBER_TARGET
$link.Arguments = $env:EMBER_ARGS
$link.WorkingDirectory = $env:EMBER_DIR
$link.IconLocation = $env:EMBER_ICON
$link.Description = 'Ember: Claude Code usage dashboard'
$link.Save()
Join-Path $folder 'Ember.lnk'
"""
REMOVE = r"""
foreach ($name in 'Desktop', 'Programs', 'Startup') {
  $path = Join-Path ([Environment]::GetFolderPath($name)) 'Ember.lnk'
  if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path; "removed $path" }
}
"""


def powershell(script, **env):
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    done = subprocess.run([str(exe), "-NoProfile", "-NonInteractive", "-Command", script],
                          env={**os.environ, **env}, capture_output=True, text=True)
    if done.returncode:
        sys.exit(done.stderr.strip() or "PowerShell failed.")
    print(done.stdout.strip())


def shortcut(folder, script):
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    powershell(MAKE, EMBER_FOLDER=folder, EMBER_TARGET=str(pythonw), EMBER_ARGS=f'"{HERE / script}"',
               EMBER_DIR=str(HERE), EMBER_ICON=str(HERE / "ember.ico"))


def main():
    if sys.platform != "win32":
        sys.exit("Shortcuts are only made on Windows.")
    parser = argparse.ArgumentParser(description="Add Ember shortcuts to Windows.")
    parser.add_argument("--startup", action="store_true", help="start the server when you sign in")
    parser.add_argument("--remove", action="store_true", help="remove Ember's shortcuts")
    args = parser.parse_args()
    if args.remove:
        powershell(REMOVE)
        return
    shortcut("Desktop", "Ember.pyw")
    shortcut("Programs", "Ember.pyw")
    if args.startup:
        shortcut("Startup", "dashboard.py")


if __name__ == "__main__":
    main()
