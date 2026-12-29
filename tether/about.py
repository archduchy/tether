"""The window's name, version, app id and icon. The name is written here; overarch-entry.json and
the phone page (static/) have to repeat it, and tests/test_tether.py checks that they agree."""
from __future__ import annotations

import json
import re
from pathlib import Path

NAME = "Tether"
APP_ID = "PhoneRemote.Window"
ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = "Tether.pyw"
ICON = "icon/tether-1.ico"  # a new icon needs a new file name: Windows remembers the old picture by it
ICON_PHONE = "icon/tether-1-phone.ico"  # beside the clock while a phone is connected: the same with a green dot (tools/make-phone-ico.py)


def version(root: Path = ROOT) -> str:
    try:
        v = json.loads((root / "version.json").read_text(encoding="utf-8-sig"))["version"]
        return v if type(v) is str and re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", v) else ""
    except (OSError, ValueError, KeyError, TypeError):
        return ""
