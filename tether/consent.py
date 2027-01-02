'The question before Tether is turned on for the first time on a PC, in the window and in the console start alike:'
from __future__ import annotations

import json
import os
import time
from pathlib import Path

TEXT = ("Use Tether only on a PC that nobody but you uses, or when everybody who uses it knows that Tether is on and has said yes. "
        "Owning the PC is not enough. Watching somebody without their knowledge is a crime in many countries.")
YES = "Nobody else uses this PC, or everybody who does has agreed"
NO = "Not now"
FILE = "agreed.json"  # in the data folder

# Where the certificate is, and where versions up to 1.1.1 had it (server.py, "HTTPS")
CERT_DIRS = (Path.home() / ".phoneremote" / "certs",
             Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "PhoneRemote" / "certs")
CA = "ca.crt"


def cert_dirs():
    """Where this start's certificate is: with a test certificate only there, as server.py does."""
    test = os.environ.get("PHONEREMOTE_TEST_CERTS")
    return (Path(test),) if test else CERT_DIRS


def used_before(folders) -> bool:
    for folder in folders:
        try:
            if (Path(folder) / CA).exists():
                return True
        except OSError:  # it is there, and Windows doesn't let this look into it
            return True
    return False


class Consent:
    """path: the file that keeps the answer. folders: where a certificate says that Tether was in use before."""

    def __init__(self, path: Path, folders=(), log=print):
        self.path, self.folders, self.log = Path(path), tuple(folders), log

    def settled(self) -> bool:
        try:
            said = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(said, dict) and said.get("agreed") is True:
                return True
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            self.log(f"{self.path.name} couldn't be read ({type(e).__name__})")
        return used_before(self.folders)

    def agree(self) -> bool:
        """False: the answer couldn't be kept, so it doesn't count."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps({"agreed": True, "when": time.strftime("%Y-%m-%d %H:%M:%S")}), encoding="utf-8")
            os.replace(tmp, self.path)
            return True
        except OSError as e:
            self.log(f"{self.path.name} couldn't be written ({type(e).__name__})")
            return False


def ask_in_console(consent: Consent) -> bool:
    """For the start without the window. Only a typed yes counts; no keyboard to type on is a no."""
    print("\n  Before Tether is turned on for the first time on this PC:\n")
    line = "  "
    for word in TEXT.split():
        if len(line) + len(word) > 100:
            print(line)
            line = "  "
        line += word + " "
    print(line + "\n")
    print(f"  Type yes if this is true: {YES}.")
    print("  Anything else, and Tether stays off.\n")
    try:
        said = input("  > ")
    except EOFError:
        return False
    return said.strip().lower() == "yes" and consent.agree()
