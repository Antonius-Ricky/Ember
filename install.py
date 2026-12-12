"""Build Ember.exe and add Ember shortcuts to Windows.

    python install.py             Desktop and Start menu shortcuts
    python install.py --startup   also start Ember's server, with no window, when you sign in
    python install.py --remove    remove every shortcut this script made

Ember.exe is a tiny program that runs your installed Python inside it, so Task
Manager shows "Ember" instead of "Python". Windows' own compiler builds it.
Run this again after upgrading Python.
"""
import argparse
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOST = HERE / "Ember.exe"
# Task Manager shows a program's AssemblyTitle as its name.
HOST_SOURCE = r"""
using System;
using System.Reflection;
using System.Runtime.InteropServices;

[assembly: AssemblyTitle("Ember")]
[assembly: AssemblyProduct("Ember")]

static class Host
{
    const string Python = @"__PYTHON__";

    [DllImport("kernel32", CharSet = CharSet.Unicode)]
    static extern IntPtr LoadLibraryExW(string path, IntPtr reserved, uint flags);

    [DllImport("user32", CharSet = CharSet.Unicode)]
    static extern int MessageBoxW(IntPtr window, string text, string title, uint type);

    [DllImport("__DLL__", CharSet = CharSet.Unicode, CallingConvention = CallingConvention.Cdecl)]
    static extern int Py_Main(int count, [MarshalAs(UnmanagedType.LPArray, ArraySubType = UnmanagedType.LPWStr)] string[] values);

    static int Main(string[] args)
    {
        // 8: look for the DLL's own dependencies beside it.
        if (LoadLibraryExW(Python + @"\__DLL__", IntPtr.Zero, 8) == IntPtr.Zero)
        {
            MessageBoxW(IntPtr.Zero, "Python has moved. Run  python install.py  again.", "Ember", 0x30);
            return 1;
        }
        var values = new string[args.Length + 1];
        values[0] = Assembly.GetExecutingAssembly().Location;
        args.CopyTo(values, 1);
        return Py_Main(values.Length, values);
    }
}
"""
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


def host_source():
    """The C# for Ember.exe, pointing at the Python that is running this script."""
    library = f"python{sys.version_info.major}{sys.version_info.minor}.dll"
    return HOST_SOURCE.replace("__PYTHON__", sys.base_prefix).replace("__DLL__", library)


def build(target=HOST):
    """Compile Ember.exe. Return an explanation if that isn't possible."""
    bits = struct.calcsize("P") * 8
    framework = "Framework64" if bits == 64 else "Framework"
    compiler = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / framework / "v4.0.30319/csc.exe"
    if not compiler.exists():
        return "The Windows C# compiler was not found."
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder, "host.cs")
        source.write_text(host_source(), encoding="utf-8-sig")
        done = subprocess.run(
            [str(compiler), "/nologo", "/target:winexe", f"/platform:{'x64' if bits == 64 else 'x86'}",
             "/optimize+", f"/win32icon:{HERE / 'ember.ico'}", f"/out:{target}", str(source)],
            capture_output=True, text=True, errors="replace")
    if done.returncode:
        return f"Could not build it (is Ember still running?). {done.stdout.strip()[-300:]}"
    return None


def shortcut(folder, script):
    program = HOST if HOST.exists() else Path(sys.executable).with_name("pythonw.exe")
    powershell(MAKE, EMBER_FOLDER=folder, EMBER_TARGET=str(program), EMBER_ARGS=f'"{HERE / script}"',
               EMBER_DIR=str(HERE), EMBER_ICON=str(HERE / "ember.ico"))


def main():
    if sys.platform != "win32":
        sys.exit("Shortcuts are only made on Windows.")
    parser = argparse.ArgumentParser(description="Build Ember.exe and add shortcuts to Windows.")
    parser.add_argument("--startup", action="store_true", help="start the server when you sign in")
    parser.add_argument("--remove", action="store_true", help="remove Ember's shortcuts")
    args = parser.parse_args()
    if args.remove:
        powershell(REMOVE)
        return
    problem = build()
    print(f"Task Manager will show Python: {problem}" if problem else f"built {HOST}")
    shortcut("Desktop", "Ember.pyw")
    shortcut("Programs", "Ember.pyw")
    if args.startup:
        shortcut("Startup", "dashboard.py")


if __name__ == "__main__":
    main()
