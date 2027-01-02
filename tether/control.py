"""What is on, what the page is shown, and what its buttons do. Knows nothing about the window itself.

The codes (PIN, QR rows) are only in Control.codes while the server is on, and in the state handed to the page."""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path

from . import child as ch
from .about import NAME, ROOT, version

START_SECONDS = 90   # a PC that is short on memory takes its time to load the video libraries
STOP_SECONDS = 10    # the server ends itself after 3 at the latest; Windows then takes up to about 4 to clear it away
ID = re.compile(r"[0-9A-Za-z_-]{1,64}")
PHONES = ("iPhone", "iPad", "Android", "Browser")
SETUP = f"{NAME}'s Python folder is missing or incomplete. Run its start file once (\"Start PhoneRemote.bat\" in {NAME}'s folder): it sets that up."
AGAIN = f"{NAME} stopped by itself. Turn it on again."
WHY = {"no_screen": "No screen was found to show. Check that a monitor is on and connected, then turn it on again.",
       "ports": f"Every port {NAME} may use is taken. Close another copy of it, then turn it on again.",
       "libraries": SETUP,
       "certificate": "The certificate that protects the connection couldn't be made. Turn it on again.",
       "cert_place": f"{NAME} was opened from inside another app, where it can't reach this PC's certificate. Close it, "
                     f"then double-click the {NAME} shortcut in its folder. Once is enough.",
       "cert_read": "Windows didn't let it open this PC's certificate files. Nothing was replaced. Restart the PC, then turn it on again.",
       "not_agreed": f"{NAME} found no yes to its first question. Turn it on again: it asks.",
       "other": AGAIN}


def _text(v, most: int, needed=True) -> str:
    if type(v) is not str or len(v) > most or (needed and not v):
        raise ValueError
    return v


def _number(v, low: int, high: int) -> int:
    if type(v) is not int or not low <= v <= high:
        raise ValueError
    return v


def read_codes(m: dict) -> dict:
    """The codes of an "on" or "codes" message, checked. ValueError or KeyError (without their text) when unusable."""
    qr = m["qr"]
    if type(qr) is not list or not (qr == [] or 21 <= len(qr) <= 177):
        raise ValueError
    for row in qr:
        if type(row) is not str or len(row) != len(qr) or row.strip("01"):
            raise ValueError
    url = _text(m["url"], 200)
    if not re.fullmatch(r"https?://[0-9A-Za-z.:\[\]-]+/?", url):  # and so without the key
        raise ValueError
    return {"pin": _text(m["pin"], 64), "digits": _number(m["digits"], 0, 64), "url": url, "qr": list(qr),
            "finger": _text(m["finger"] or "", 200, needed=False), "port": _number(m["port"], 1, 65535),
            "movedFrom": None if m["movedFrom"] is None else _number(m["movedFrom"], 1, 65535),
            "ip": _text(m["ip"], 60), "viewOnly": m["viewOnly"] is True,
            "newCa": m.get("newCa") is True}


def read_phones(phones: list) -> list[dict]:
    out = []
    for p in phones[:100]:
        if not ID.fullmatch(p["id"]):
            raise ValueError
        since = p["since"]
        out.append({"id": p["id"], "name": p["name"] if p["name"] in PHONES else "Browser", "ip": _text(p["ip"], 60),
                    "since": int(since) if type(since) in (int, float) else 0, "watching": p.get("watching") is True})
    return out


class Control:
    """changed(): called from any thread whenever state() would be different; it must not wait for anything. arrived(): the
    same, when a phone has just connected. consent (consent.py): without its yes nothing is turned on.
    command: the server's command line instead of the usual one (tests). put(text, secret): the clipboard."""

    def __init__(self, data: Path, changed, put, consent, arrived=lambda: None, command=None, folder: Path = ROOT, find=ch.others, log=lambda text: None,
                 start_seconds: float = START_SECONDS, stop_seconds: float = STOP_SECONDS):
        self.changed, self.put, self.command, self.folder = changed, put, command, folder
        self.find, self.log = find, log
        self.consent, self.arrived = consent, arrived
        self.ask = False              # the question of consent.py is open
        self.start_seconds, self.stop_seconds = start_seconds, stop_seconds
        self.server_log = ch.ServerLog(Path(data) / "server.log", log)
        self.lock = threading.Lock()  # held only for looking and noting, never while waiting for something
        self.status, self.child = "off", None
        self.codes = self.net = self.fail = self.guard = None
        self.phones: list[dict] = []
        self.away = 0                 # phones that are signed in but not connected
        self.absent: list[dict] = []  # which those are
        self.others: list[dict] = []
        self.last = (0, set())        # port and processes of the newest server
        self.shut = False             # the window is closing: nothing may be turned on any more
        self.settled = threading.Event()  # no start is between "turn on" and having its process (or none)
        self.settled.set()
        try:
            self.version = version()
        except (OSError, ValueError, KeyError, TypeError) as e:
            self.version = ""
            log(f"version.json couldn't be read ({type(e).__name__})")

    # ---- what the page sees ------------------------------------------------------------------------------------------
    def state(self) -> dict:
        with self.lock:
            return {"status": self.status, "codes": self.codes and dict(self.codes), "net": self.net and dict(self.net),
                    "phones": [dict(p) for p in self.phones], "away": self.away, "absent": [dict(p) for p in self.absent],
                    "ask": self.ask, "guard": self.guard and dict(self.guard), "fail": self.fail and dict(self.fail),
                    "others": [dict(o) for o in self.others], "version": self.version, "name": NAME}

    def pids(self) -> set[int]:
        c = self.child
        return c.pids() if c else set()

    def look(self) -> None:
        """Looks for PhoneRemote servers that aren't this window's."""
        try:
            found = self.find(self.pids())
        except Exception as e:
            self.log(f"looking for other servers failed: {type(e).__name__}")
            return
        with self.lock:
            new, self.others = found != self.others, found
        if new:
            self.changed()

    # ---- buttons -----------------------------------------------------------------------------------------------------
    def turn_on(self) -> bool:
        """False as well while the question from consent.py has no yes yet; the page then asks it (state: ask)."""
        agreed = self.consent.settled()
        with self.lock:
            if self.status != "off" or self.shut:
                return self.status in ("starting", "on")  # a second click changes nothing
            self.ask = not agreed
            if agreed:
                self.status, self.fail = "starting", None
                self.settled.clear()
        self.changed()
        if not agreed:
            return False
        threading.Thread(target=self._start, name="turn-on", daemon=True).start()
        return True

    def agree(self) -> bool:
        'Details left out.'
        if not self.ask or not self.consent.agree():
            return False
        return self.turn_on()

    def decline(self) -> bool:
        with self.lock:
            self.ask = False
        self.changed()
        return True

    def turn_off(self) -> bool:
        """At once, also while it is still starting. The state says when it is done."""
        with self.lock:
            if self.status not in ("starting", "on"):
                return True
            self.status = "stopping"
            self._forget()
            c = self.child
        self.changed()
        if c:  # without one, _start sees the status before it starts any, or right after
            threading.Thread(target=self._stop, args=(c,), name="turn-off", daemon=True).start()
        return True

    def disconnect(self, phone: str) -> bool:
        with self.lock:
            c = self.child if any(p["id"] == phone for p in self.phones + self.absent) else None
        return bool(c) and c.send(do="disconnect", id=phone)

    def disconnect_all(self) -> bool:
        with self.lock:
            c = self.child if self.phones or self.away else None
        return bool(c) and c.send(do="disconnect_all")

    def copy(self, what: str) -> bool:
        with self.lock:
            text = self.codes and self.codes["pin" if what == "pin" else "url"]
        return bool(text) and bool(self.put(text, what == "pin"))

    def close(self, seconds: float | None = None) -> None:
        """Turns off and waits until nothing is left. For the window's end; nothing can be turned on afterwards."""
        with self.lock:
            self.shut = True
            quiet = self.status == "off"
            if not quiet:
                self.status = "stopping"
                self._forget()
        if not quiet:
            self.changed()
        self.settled.wait(3)  # a start that is under way either gives up or has its process now
        with self.lock:
            c = self.child
        if c:
            self._stop(c, seconds)

    # ---- the server's life -------------------------------------------------------------------------------------------
    def _forget(self) -> None:
        self.codes = self.net = self.guard = None
        self.phones, self.away, self.absent = [], 0, []

    def _off(self, why: str = "", text: str = "") -> None:
        """Lock held."""
        self.status, self.child = "off", None
        self._forget()
        self.fail = {"why": why, "text": text or WHY.get(why, AGAIN)} if why else None
        self.server_log.secrets.clear()

    def _wanted(self) -> bool:
        with self.lock:
            return self.status == "starting" and not self.shut

    def _start(self) -> None:
        try:
            ch.wait_for_port(*self.last, wanted=self._wanted)
        except OSError as e:
            self.log(f"couldn't look whether the port is free again: {type(e).__name__}")
        self.look()  # so the page can say that another one runs, and on which port
        command = self.command
        if command is None:
            py = ch.python(self.folder)
            command = [str(py), str(self.folder / "server.py"), "--window", "--agreed", str(self.consent.path)] if py else None
        c, why, text = None, "libraries", ""
        if command and self._wanted():  # it may have been turned off, or the window closed, while this looked around
            self.server_log.add(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} turned on")
            box: list = []  # the child's threads may speak before this one has its name
            go = threading.Event()

            def mine(fn):
                def call(*a):
                    go.wait()
                    if box:
                        fn(box[0], *a)
                return call
            try:
                c = ch.Child(command, self.folder, mine(self._said), self.server_log.add, mine(self._ended))
                box.append(c)
            except Exception as e:
                self.log(f"the server could not be started: {type(e).__name__}: {e}")
                why, text = "other", f"{NAME} couldn't be started. Turn it on again."
        with self.lock:
            if c is None:
                self._off("" if self.status == "stopping" else why, text)
            else:
                self.child = c
            unwanted = self.status == "stopping"
        self.settled.set()
        if c:
            go.set()
        self.changed()
        if not c:
            return
        if unwanted:
            self._stop(c)
            return
        end = time.monotonic() + self.start_seconds
        while time.monotonic() < end and not c.gone.wait(0.25):
            if self.status != "starting" or self.child is not c:
                return
        with self.lock:
            late = self.child is c and self.status == "starting" and not c.gone.is_set()
            if late:
                self.status = "stopping"
                self.fail = {"why": "other", "text": f"{NAME} took too long to start. Turn it on again."}
        if late:
            self.changed()
            self._stop(c)

    def _stop(self, c, seconds: float | None = None) -> None:
        if not c.stop(self.stop_seconds if seconds is None else seconds):
            self.log("the server didn't stop when asked and was ended")
        end = time.monotonic() + 3
        while self.child is c and time.monotonic() < end:  # until _ended has noted it
            time.sleep(0.02)

    def _said(self, c, m: dict) -> None:
        kind, broken = m.get("t"), False
        try:
            if kind in ("on", "codes"):
                codes = read_codes(m)
                self.server_log.secrets.add(codes["pin"])
                with self.lock:
                    if self.child is not c or self.status != ("starting" if kind == "on" else "on"):
                        return
                    self.codes, self.status = codes, "on"
                    self.last = (codes["port"], c.pids())
            elif kind == "net":
                net = {"ok": m["ok"] is True, "why": _text(m["why"], 40, needed=False),
                       "name": None if m["name"] is None else _text(m["name"], 80, needed=False)}
                with self.lock:
                    if self.child is not c or self.status not in ("starting", "on"):
                        return
                    self.net = net
            elif kind == "phones":
                phones, away, absent = read_phones(m["list"]), _number(m.get("away", 0), 0, 10 ** 6), read_phones(m.get("absent", []))
                with self.lock:
                    if self.child is not c or self.status not in ("starting", "on"):
                        return
                    self.phones, self.away, self.absent = phones, away, absent
            elif kind == "guard":
                guard = {"unread": m["unread"] is True, "outside": None if m["outside"] is None else _text(m["outside"], 60)}
                with self.lock:
                    if self.child is not c or self.status not in ("starting", "on"):
                        return
                    self.guard = guard
            elif kind == "arrived":
                if self.child is c:
                    self.arrived()
                return
            elif kind == "fail":
                why = m["why"] if m.get("why") in WHY else "other"
                text = m.get("text")
                with self.lock:
                    if self.child is not c or self.status == "stopping":
                        return
                    text = self.server_log.clean(text)[:400] if type(text) is str else ""
                    self.fail = {"why": why, "text": text or WHY[why]}
            else:
                return
        except (ValueError, KeyError, TypeError, AttributeError):
            broken = kind == "on"  # without its codes nobody could connect
            self.server_log.add(f"[window] a \"{kind}\" message couldn't be used" if kind in ("on", "codes", "net", "phones", "guard")
                                else "[window] a message couldn't be used")
            if not broken:
                return
        if broken:
            with self.lock:
                if self.child is not c or self.status != "starting":
                    return
                self.status = "stopping"
                self.fail = {"why": "other", "text": f"This window and {NAME}'s server don't fit together. "
                                                     "Put the whole program in again."}
            threading.Thread(target=self._stop, args=(c,), name="turn-off", daemon=True).start()
        self.changed()

    def _ended(self, c, code: int) -> None:
        with self.lock:
            if self.child is not c:
                return
            wanted, fail = self.status == "stopping", self.fail
            if fail:  # it said why, or the window ended it for a reason
                self._off(fail["why"], fail["text"])
            elif wanted:
                self._off()
            else:
                self._off("libraries" if code == 3 else "other")
        if not wanted:
            self.log(f"the server ended by itself (code {code})")
        self.changed()
        self.look()
