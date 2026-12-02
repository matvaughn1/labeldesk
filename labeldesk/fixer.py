"""One-click repair: run the root helper through pkexec (the desktop's own
password prompt), so nobody has to open a terminal."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

HELPER = Path(__file__).parent / "resources" / "labeldesk-fix"


def manual_command() -> str:
    return f"sudo bash {HELPER}"


def run_fix() -> tuple[bool, str]:
    """Returns (worked, message for the user)."""
    pkexec = shutil.which("pkexec")
    if not pkexec:
        return False, ("This computer has no graphical password prompt (pkexec). "
                       f"Ask someone to run this once in a terminal:\n\n{manual_command()}")
    try:
        r = subprocess.run([pkexec, "/bin/bash", str(HELPER)], capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return False, "The repair took too long. Unplug the label maker, plug it back in and try again."
    if r.returncode in (126, 127) and "ok" not in r.stdout:
        return False, "The password prompt was closed, so nothing was changed."
    if r.returncode != 0 or "ok" not in r.stdout:
        return False, f"The repair didn't finish:\n{(r.stderr or r.stdout).strip()[-400:]}"
    return True, "Fixed. The label maker is unlocked for good."
