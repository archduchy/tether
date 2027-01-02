"""The window: the shared Electron window on the suite's kit (suitewin.py, shellwin.py: frame, colours, place, full screen,
morph; copies, kept in step with the kit's sync.py and never edited here).

The page is one local text (page/index.html with the kit's and Tether's own CSS and JS put into it): no web port, no
network, no other page. It can call the methods Window.allowed names and nothing else; each call's arguments are checked
before anything runs. The other way, Python pushes each new state with window.tether.show(state) and asks before closing
with window.tether.askClose(names)."""
from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from ctypes import wintypes as W
from pathlib import Path

from . import clip, suitewin
from . import consent as co
from . import message as msg
from .about import APP_ID, ICON, ICON_PHONE, LAUNCHER, NAME, ROOT
from .control import ID, Control
from .shellwin import ShellError
from .suiteparts import QUIET

PAGE = Path(__file__).resolve().parent / "page"
LOG_CAP = 200_000
WM_BRING = suitewin.WM_BRING
MIN_SIZE = (340, 420)  # smaller than the kit's: this window stands beside other work
LOOK_EVERY = 5  # seconds between two looks for other PhoneRemote servers
FREE_SECONDS = 105  # a second start waits this long for the first one to end: longer than the kit may take to end the window's program (90 + 10)
WAIT_SECONDS = 120  # so long the icon says that it waits for the Wi-Fi, and so long a start with Windows tries again
AGAIN_SECONDS = 15  # between two of those tries
IN_ORDER = ("turn_on", "turn_off", "copy", "agree", "decline")  # one after another, as clicked: the last one decides

_u = ctypes.WinDLL("user32", use_last_error=True)
_k = ctypes.WinDLL("kernel32", use_last_error=True)
_vp = ctypes.c_void_p
for _n, _a, _r in (
        ("PostMessageW", [W.HWND, W.UINT, W.WPARAM, W.LPARAM], W.BOOL), ("IsIconic", [W.HWND], W.BOOL),
        ("GetForegroundWindow", [], W.HWND), ("AllowSetForegroundWindow", [W.DWORD], W.BOOL),
        ("GetWindowThreadProcessId", [W.HWND, ctypes.POINTER(W.DWORD)], W.DWORD),
        ("GetPropW", [W.HWND, W.LPCWSTR], W.HANDLE), ("ShowWindow", [W.HWND, ctypes.c_int], W.BOOL),
        ("GetWindowLongPtrW", [W.HWND, ctypes.c_int], _vp),
        ("SetWindowPos", [W.HWND, W.HWND] + [ctypes.c_int] * 4 + [W.UINT], W.BOOL), ("EnumWindows", [_vp, W.LPARAM], W.BOOL)):
    _f = getattr(_u, _n)
    _f.argtypes, _f.restype = _a, _r
_k.CreateMutexW.argtypes, _k.CreateMutexW.restype = [_vp, W.BOOL, W.LPCWSTR], W.HANDLE
_k.CloseHandle.argtypes = [W.HANDLE]


class Window(suitewin.Window):
    """One window. data: its own folder (window place, look, logs, the page's profile). hidden: for the self-test, not to
    be seen, never active, no taskbar button; put and more: see Control. The X puts it away beside the clock and the server
    stays on; quit(), a close message from another program and signing out end both."""
    parts = {"tray": True, "startup": True, "text": True, "size": True}

    def __init__(self, data: Path = ROOT / "data", hidden=False, put=None, consent=None, **more):
        self.data, self.hidden = Path(data), hidden
        self.data.mkdir(parents=True, exist_ok=True)
        self.log_lock = threading.Lock()
        self.title = NAME
        self.app_id = APP_ID + (f".Test{os.getpid()}" if hidden else "")
        self.icon = ROOT / ICON
        self.mutex = None
        self.control = None
        self.look_load()
        if hidden and put is None:
            put = lambda _text, _secret: False
        self.messages = msg.Messages(self.log, self.forward)
        self.told: list[str] = []  # the messages a check's window would have shown
        self.opened = 0            # and how often it would have opened the folder
        consent = consent or co.Consent(self.data / co.FILE, () if hidden else co.cert_dirs(), self.log)
        self.control = Control(self.data, self.push, put or self._copy, consent, lambda: self.tell(msg.CONNECTED), log=self.log, **more)
        self.blocked: list[str] = []
        self.refused = 0
        self.push_lock = threading.Lock()
        self.may_close = False
        self.closed = threading.Event()
        self.ready = threading.Event()
        self.icon_due = threading.Event()  # what the icon beside the clock shows may be out of date

    @property
    def going(self) -> bool:
        'Closing for good.'
        return self.may_close or self.closed.is_set()

    # ---- small files -------------------------------------------------------------------------------------------------
    def log(self, text: str) -> None:
        if self.control:  # no code gets into the log, whoever wrote the line
            text = self.control.server_log.clean(text)
        line = f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} [{threading.current_thread().name}]\n{text.rstrip()}\n"
        p = self.data / "app.log"
        with self.log_lock:
            try:
                if p.is_file() and p.stat().st_size > LOG_CAP:
                    p.write_text(p.read_text(encoding="utf-8", errors="replace")[-LOG_CAP // 2:], encoding="utf-8")
                with open(p, "a", encoding="utf-8") as f:
                    f.write(line)
            except OSError as e:
                if sys.stderr:
                    sys.stderr.write(f"app.log couldn't be written ({type(e).__name__})\n{line}")

    def _read(self, name: str) -> dict:
        """Only a missing file is empty. OSError: it is there and can't be read just now, so nothing may be saved over it."""
        p = self.data / name
        for left in range(20, -1, -1):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(d, dict):
                    return d
                raise ValueError("not a list of names and values")
            except FileNotFoundError:
                return {}
            except (OSError, ValueError) as e:
                if left:
                    time.sleep(0.05)
                    continue
                if isinstance(e, OSError):
                    raise
                os.replace(p, self.data / (name + ".damaged"))  # kept, and the next save starts a new one
                self.log(f"{name} was damaged and is kept as {name}.damaged")
                return {}

    def _write(self, name: str, d: dict) -> bool:
        try:
            tmp = self.data / (name + ".tmp")
            tmp.write_text(json.dumps(d), encoding="utf-8")
            for left in range(20, -1, -1):
                try:
                    os.replace(tmp, self.data / name)
                    break
                except PermissionError:  # somebody reads the file just now (a virus scanner): once more in a moment
                    if not left:
                        raise
                    time.sleep(0.05)
            return True
        except OSError:
            self.log(traceback.format_exc())
            return False

    # ---- what the page may call --------------------------------------------------------------------------------------
    def allowed(self, name, args) -> bool:
        if type(name) is not str or type(args) is not list:
            return False
        known = self.win_allowed(name, args)
        if known is not None:
            return known
        if name in ("state", "turn_on", "turn_off", "disconnect_all", "quit", "agree", "decline", "open_folder"):
            return not args
        if len(args) != 1 or type(args[0]) is not str:
            return False
        if name == "disconnect":  # whether there is such a phone is looked up in Control.disconnect
            return ID.fullmatch(args[0]) is not None
        return name == "copy" and args[0] in ("pin", "address")

    def in_order(self, name, args) -> bool:
        """What decides runs one after another, so quick clicks can't overtake each other. The disconnects are not in here:
        they write to the server's pipe, and a server that hangs there would hold up "Turn off"."""
        return name in IN_ORDER

    def page(self) -> str:
        s = self.control.state()  # while it is on the page asks for the state itself: no code gets into the page's text
        return build_page(self.look_class(), s if s["status"] == "off" else None)

    # ---- the state, to the page --------------------------------------------------------------------------------------
    def push(self) -> None:
        """From any thread, waits for nothing. The newest state is taken under the lock, so the last one sent is the newest."""
        self.icon_due.set()
        with self.push_lock:
            if self.shell is None or not self.ready.is_set() or self.closed.is_set():
                return
            self.shell.post("js", code=f"window.tether&&window.tether.show({json.dumps(self.control.state())});0")

    def _copy(self, text: str, secret: bool) -> bool:
        """Only for a click in this window: nothing else in front may make it write to the clipboard."""
        return _u.GetForegroundWindow() == self.hwnd and clip.put(text, secret)

    def tell(self, text: str) -> None:
        """A message of Windows' own, also while the window is put away. Clicking it brings the window: there is "Disconnect"."""
        if self.hidden:
            self.told.append(text)
        else:
            self.messages.show(text)

    def open_folder(self) -> bool:
        """This program's folder in the Explorer, for the start file in it."""
        self.opened += 1
        if not self.hidden:
            os.startfile(str(ROOT) + os.sep)
        return True

    def look_out(self) -> None:
        while not self.closed.wait(LOOK_EVERY):
            if self.control.status in ("off", "on") and not _u.IsIconic(self.hwnd) and not (self.more and self.more.away):
                self.control.look()

    # ---- the icon beside the clock (the kit's; its menu also has Open, Start with Windows and Quit) --------------------
    def watch_icon(self) -> None:
        """A thread of its own, as the kit's put() waits for the window program. No code is ever in what it shows."""
        last = since = None
        while not self.closed.is_set():
            self.icon_due.wait(LOOK_EVERY)  # also without news: the wait for the Wi-Fi has an end
            self.icon_due.clear()
            if not (self.more and self.more.tray and self.ready.is_set()):
                continue
            s = self.control.state()
            since = (since or time.monotonic()) if no_wifi(s) else None
            now = icon_text(s, bool(since) and time.monotonic() - since >= WAIT_SECONDS), ICON_PHONE if s["phones"] else ICON
            if now != last:
                try:
                    if self.more.put(tip=now[0], icon=ROOT / now[1]):
                        last = now
                except ShellError:
                    pass  # the window is going; if not, the next look tries again

    def tray_menu(self) -> list:
        s = self.control.state()
        rows = [{"id": "state", "text": icon_text(s), "off": True}, {"id": "qr", "text": "Show the QR code"},
                {"id": "on", "text": "Turn on"} if s["status"] in ("off", "stopping") else {"id": "off", "text": "Turn off"}]
        return [*rows, {"id": "all", "text": "Disconnect all" + (", also those away" if s["away"] else "")}] if s["phones"] or s["away"] else rows

    def tray_click(self, item: str) -> None:
        if item in ("on", "qr") and not self.control.turn_on() and item == "on" and self.control.ask:
            self.forward()  # the question is in the window
        if item == "qr":
            self.forward()
            self.shell.post("js", code="window.tether&&window.tether.codes();0")
        elif item == "off":
            self.control.turn_off()
        elif item == "all":
            self.control.disconnect_all()

    def started_quietly(self) -> None:
        """Windows has started it at sign-in: only the icon is there, and it turns itself on. The server follows the PC's
        network by itself, so it need not wait for the Wi-Fi; what else isn't ready yet (a screen) gets another try."""
        end = time.monotonic() + WAIT_SECONDS
        while self.control.turn_on():
            while self.control.status == "starting" and not self.closed.wait(0.2):
                pass
            if self.control.status == "on":
                self.tell(msg.STARTED)
            if self.control.status != "off" or not self.control.fail or time.monotonic() > end or self.closed.wait(AGAIN_SECONDS):
                return
            if self.control.status != "off" or not self.control.fail:
                return

    # ---- closing -----------------------------------------------------------------------------------------------------
    def on_close(self) -> bool:
        "The window is asked to end, by anyone (an X that only puts it away doesn't come here)."
        if self.control.status != "off" and not self.may_close:
            names = [p["name"] for p in self.control.state()["phones"]]
            if names:
                self.in_sight()
                if self._ask_page(names):  # the page turns it off and closes again, or leaves everything as it is
                    return False
                if not self.hidden and not self.question(ask_text(names)):
                    return False
            self.control.close()
        self.control.shut = True  # a click on "Turn on" can't start one any more
        self.closed.set()
        return True

    def quit(self) -> None:
        'Details left out.'
        self.control.close()
        super().quit()

    def in_sight(self) -> None:
        """Not minimized and above the other windows, also where Windows keeps the focus with the program in use."""
        h = self.hwnd
        if _u.IsIconic(h):
            _u.ShowWindow(h, 4 if self.hidden else 9)
        self.forward()
        try:
            self.shell.do("state", 2)  # it has come forward by then, if Windows lets it
        except ShellError as e:
            self.log(f"the window didn't answer: {e}")
        if _u.GetForegroundWindow() != h and not (_u.GetWindowLongPtrW(h, -20) or 0) & 8:  # 8: always on top already
            for after in (-1, -2):  # on top, and at once no longer always on top
                _u.SetWindowPos(h, after, 0, 0, 0, 0, 0x0013)  # no size, no move, no focus

    def _ask_page(self, names: list[str]) -> bool:
        """False when the page doesn't answer: then the window's own question is used."""
        try:
            return self.shell.js(f"!!(window.tether&&window.tether.askClose&&window.tether.askClose({json.dumps(names)}))", timeout=3) is True
        except ShellError as e:
            self.log(f"the window didn't answer: {e}")
            return False

    def question(self, text: str) -> bool:
        try:
            return self.shell.do("ask", 86400, options={"type": "question", "title": NAME, "message": text,
                                 "buttons": ["Keep it on", "Turn off and close"], "defaultId": 0, "cancelId": 0, "noLink": True}) == 1
        except ShellError as e:  # no window: nothing to ask
            self.log(f"the window didn't answer: {e}")
            return True

    # ---- window ------------------------------------------------------------------------------------------------------
    def signing_out(self) -> None:
        """Windows signs out or shuts down (the kit calls this and has saved the place): about 5 seconds are left."""
        self.may_close = True
        self.control.close(2.5)

    # ---- one window at a time ----------------------------------------------------------------------------------------
    def first(self) -> bool:
        """True for the first one. A second start brings the first one's window forward and returns False."""
        end = time.time() + FREE_SECONDS
        with suitewin.StillClosing(self.title, self.app_id, quiet=self.hidden) as note:
            while True:
                ctypes.set_last_error(0)
                m = _k.CreateMutexW(None, False, "Local\\" + self.app_id)
                if m and ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
                    self.mutex = m
                    return True
                if m:
                    _k.CloseHandle(m)
                h = find_window(self.app_id)
                if h and QUIET in sys.argv:  # Windows starts it, and it is there already: nothing comes to the front
                    return False
                if h:
                    pid = W.DWORD()
                    _u.GetWindowThreadProcessId(h, ctypes.byref(pid))
                    _u.AllowSetForegroundWindow(pid.value)
                    _u.PostMessageW(h, WM_BRING, 0, 0)
                    return False
                if time.time() > end:
                    break
                note.look()
                time.sleep(0.2)
        self.log("another start holds the lock but has no window")
        if not self.hidden:
            message_box(f"{NAME} is already starting, or it is not responding. Try again in a moment.")
        return False

    # ---- running -----------------------------------------------------------------------------------------------------
    def run(self, then=None) -> int:
        if not self.first():
            return 0
        for f in (self.control.look, self.look_out, self.watch_icon):
            threading.Thread(target=f, name=f.__name__, daemon=True).start()
        try:
            self.show_window(Api(self), html=self.page(), origin="app://tether", size=(400, first_height()), min_size=MIN_SIZE,
                             profile=self.data / ".window", icon=self.icon, relaunch=self._relaunch(), then=then)
        finally:
            self.closed.set()
            self.control.close()  # whatever closed the window
            self.messages.close()
            if self.mutex:
                _k.CloseHandle(self.mutex)
                self.mutex = None
        if self.lost and not self.hidden:
            message_box(f"{NAME}'s window stopped working and has closed. {NAME} is off now; open it "
                        f"again.\n\nDetails: {self.data / 'app.log'}")
        return 0

    def window_event(self, m: dict) -> None:
        """Reader thread: nothing here waits."""
        ev = m.get("ev")
        if ev == "loaded":
            self.ready.set()
            self.push()  # the icon too
        elif ev == "blocked":
            if len(self.blocked) < 50:
                self.blocked.append(m["url"][:80])
        elif ev == "link":
            self.blocked.append("new window")
        elif ev == "page-gone" and not self.going:
            threading.Thread(target=self.redraw, name="redraw", daemon=True).start()

    def window_lost(self, why: str) -> None:
        'The page and with it the title bar are gone:'
        self.log(f"the window is gone: {why}")
        threading.Thread(target=self.control.close, name="window-lost", daemon=True).start()

    def redraw(self) -> None:
        time.sleep(1)
        if self.going:
            return
        self.ready.clear()
        self.shell.post("html", html=self.page())

    def _relaunch(self) -> str:
        """So a pinned window, and Windows at sign-in, start Tether.pyw and not the window program."""
        exe = Path(sys.executable).with_name("pythonw.exe")
        return subprocess.list2cmdline([str(exe if exe.is_file() else sys.executable), str(ROOT / LAUNCHER)])


class Api(suitewin.WinApi):
    """Everything the page can reach (Window.allowed has checked the name and arguments before); win_… is the kit's."""

    def _do(self, fn, *a):
        try:
            return {"ok": bool(fn(*a))}
        except Exception as e:  # its kind only: a code may be in it
            self._win.log(f"{getattr(fn, '__name__', 'action')} failed: {type(e).__name__}")
            return {"ok": False}

    def state(self):
        return self._win.control.state()

    def turn_on(self):
        return self._do(self._win.control.turn_on)

    def turn_off(self):
        return self._do(self._win.control.turn_off)

    def disconnect(self, phone):
        return self._do(self._win.control.disconnect, phone)

    def disconnect_all(self):
        return self._do(self._win.control.disconnect_all)

    def copy(self, what):
        return self._do(self._win.control.copy, what)

    def agree(self):
        return self._do(self._win.control.agree)

    def decline(self):
        return self._do(self._win.control.decline)

    def open_folder(self):
        return self._do(self._win.open_folder)

    def quit(self):
        return self._do(lambda: self._win.quit() or True)


def first_height() -> int:
    """High enough for the codes, a warning and a phone, but no higher than the main screen has room for."""
    area = W.RECT()
    if not _u.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0):  # SPI_GETWORKAREA
        return 620
    return max(420, min(760, int((area.bottom - area.top) * 96 / (_u.GetDpiForSystem() or 96)) - 24))


def find_window(app_id: str) -> int:
    found = []

    def each(h, _lp):
        if _u.GetPropW(h, app_id):
            found.append(int(h))
            return False
        return True
    cb = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)(each)
    _u.EnumWindows(ctypes.cast(cb, _vp), 0)
    return found[0] if found else 0


def phone_steps() -> str:
    """The steps that stop the phone's warning for good, as the phone shows them (static/index.html): one text for both."""
    page = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    text = re.search(r"<!--steps-->(.*?)<!--/steps-->", page, re.S).group(1)
    text = re.sub(r"<!--finger-->.*?<!--/finger-->", '<code class="finger copyable" id="finger"></code>', text, flags=re.S)
    text = re.sub(r"<!--phone-->.*?<!--/phone-->", "", text, flags=re.S)
    return re.sub(r"<a [^>]*>(.*?)</a>", r"<b>\1</b>", text, flags=re.S)


def build_page(look: str, state: dict | None, extra: str = "") -> str:
    """look: the classes of <html>. One pass: nothing in what is put in is looked at again."""
    def read(name):
        return (PAGE / name).read_text(encoding="utf-8")
    data = json.dumps(state).replace("<", "\\u003c")
    parts = {**suitewin.page_parts(), "/*CSS*/": read("tether.css"), "/*DATA*/null": data,
             "/*EXTRA*/": extra, "<!--STEPS-->": phone_steps(),
             "/*ASK*/null": json.dumps({"text": co.TEXT, "yes": co.YES, "no": co.NO}), "/*JS*/": read("tether.js"), "THEME": look}
    return re.sub("|".join(re.escape(k) for k in parts), lambda m: parts[m.group()], read("index.html"))


def no_wifi(s: dict) -> bool:
    """On, but the PC has no network yet, or only its cable."""
    return s["status"] == "on" and not s["phones"] and bool(s["net"]) and s["net"]["why"] in ("none", "no_wifi")


def icon_text(s: dict, late=False) -> str:
    """What the icon beside the clock says about this state. late: the wait for the Wi-Fi is over. Never a code or address."""
    names = [p["name"] for p in s["phones"]]
    if s["status"] == "off":
        return f"{NAME} is off" + (" until you have answered a question. Click to see it." if s["ask"] else
                                   " because of a problem. Click to see it." if s["fail"] else "")
    if s["status"] != "on":
        return f"{NAME} is " + ("starting" if s["status"] == "starting" else "turning off")
    if names:
        return f"{NAME}: " + (f"{len(names)} phones are connected" if len(names) > 1 else
                              "a browser is connected" if names[0] == "Browser" else f"your {names[0]} is connected")
    if no_wifi(s):
        if not late:
            return f"{NAME} is on and waits for this PC's Wi-Fi"
        return f"{NAME} is on, but this PC " + ("has no network" if s["net"]["why"] == "none" else "isn't on Wi-Fi") + ". It keeps looking."
    if s["net"] and not s["net"]["ok"]:
        return f"{NAME} is on, but your phone may not reach this PC. Click to see why."
    return f"{NAME} is on, no phone connected"


def ask_text(names: list[str]) -> str:
    if len(names) > 1:
        return f"{len(names)} phones are connected. Turn off and close?"
    return ("A browser" if names[0] == "Browser" else f"Your {names[0]}") + " is connected. Turn off and close?"


def message_box(text: str) -> None:
    ctypes.WinDLL("user32").MessageBoxW(None, ctypes.c_wchar_p(text), ctypes.c_wchar_p(NAME), 0x10010)


def main() -> int:
    me = None
    try:
        me = Window()
        return me.run()
    except Exception as e:
        if me:
            me.log(traceback.format_exc())
        message_box(f"{NAME} could not open its window.\n\n{type(e).__name__}: {e}\n\n"
                    f"Details: {ROOT / 'data' / 'app.log'}")
        return 1
