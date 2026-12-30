"""Makes (or refreshes) the window's shortcut in the program folder. Run: python -m tether.make_shortcut
A shortcut that exists and is not ours is left alone. Nothing is put on the Desktop or in the start menu."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from .about import APP_ID, ICON, LAUNCHER, NAME, ROOT
from .shellprops import set_shortcut_id


def ps(script: str) -> str:
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                          text=True, check=True, stdin=subprocess.DEVNULL, creationflags=0x08000000).stdout.strip()


def q(p) -> str:
    return "'" + str(p).replace("'", "''") + "'"


def ours(lnk: Path, root: Path) -> bool:
    args = ps(f"(New-Object -ComObject WScript.Shell).CreateShortcut({q(lnk)}).Arguments")
    return str(root / LAUNCHER).lower() in args.lower()


def program(root: Path) -> Path:
    """The Python for the window: the one overarch-entry.json starts the window with."""
    try:
        exe = Path(json.loads((root / "overarch-entry.json").read_text(encoding="utf-8-sig"))["run"][0])
        if exe.is_file():
            return exe
    except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
        print(f"overarch-entry.json couldn't be read ({type(e).__name__}); using pythonw")
    return Path(sys.base_prefix) / "pythonw.exe"


def main(root: Path = ROOT) -> Path:
    root = Path(root).resolve()
    lnk, script = root / f"{NAME}.lnk", root / LAUNCHER
    if lnk.exists() and not ours(lnk, root):
        raise SystemExit(f"{lnk} belongs to something else; left as it is.")
    arguments = '"' + str(script) + '"'
    ps("$ErrorActionPreference='Stop';"
       f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut({q(lnk)});$s.TargetPath={q(program(root))};"
       f"$s.Arguments={q(arguments)};$s.WorkingDirectory={q(root)};$s.IconLocation={q(str(root / ICON) + ',0')};"
       f"$s.Description='Show and control this PC on your phone';$s.Save()")
    set_shortcut_id(str(lnk), APP_ID)
    return lnk


if __name__ == "__main__":
    print(main())
