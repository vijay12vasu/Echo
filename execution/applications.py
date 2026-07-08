"""
Opens a desktop application by name. Uses Windows' own "start" command,
which resolves common app names through the registry (App Paths) the
same way typing them into Win+R would - no hardcoded file paths needed
for well-known apps.

Exception: some commands (like VS Code's "code") are batch/script
wrappers, not real .exe files. Launching those through `start` opens a
console window just to run the wrapper script - that's why VS Code was
popping open a cmd window alongside it. For those, we resolve straight
to the real .exe instead, so no console is ever created.

Limitation: only apps in APP_ALIASES or already resolvable by Windows
(anything on PATH, or registered under App Paths) will actually open.
Apps installed only as Start Menu shortcuts (some Microsoft Store
apps) may not resolve this way.
"""

import os
import subprocess


APP_ALIASES = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "notepad": "notepad",
    "calculator": "calc",
    "calc": "calc",
    "vs code": "vscode",
    "vscode": "vscode",
    "visual studio code": "vscode",
    "word": "winword",
    "excel": "excel",
    "spotify": "spotify",
    "explorer": "explorer",
    "file explorer": "explorer",
    "edge": "msedge",
    "cmd": "cmd",
    "command prompt": "cmd",
    "powershell": "powershell",
    "paint": "mspaint",
}


# Apps that need to be launched as their real .exe, bypassing `start`,
# because their normal command is a console-subsystem script wrapper.
# Checked in order - first path that actually exists on disk wins.
DIRECT_EXE_CANDIDATES = {
    "vscode": [
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe"),
        r"C:\Program Files\Microsoft VS Code\Code.exe",
        r"C:\Program Files (x86)\Microsoft VS Code\Code.exe",
    ],
}


def open_application(app_name: str) -> str:
    """Opens a desktop application by name (e.g. 'chrome', 'notepad',
    'vscode', 'spotify'). Use this whenever the user asks to open,
    launch, or start an application.
    """

    key = app_name.strip().lower()
    target = APP_ALIASES.get(key, key)

    candidates = DIRECT_EXE_CANDIDATES.get(target)

    try:

        if candidates:

            for path in candidates:

                if os.path.exists(path):
                    subprocess.Popen([path])
                    return f"Opening {app_name}."

            return f"Couldn't find {app_name} installed at any known location."

        subprocess.Popen(f'start "" {target}', shell=True)
        return f"Opening {app_name}."

    except Exception as e:
        return f"Couldn't open {app_name}: {e}"