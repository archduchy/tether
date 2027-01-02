"""The window parts every app of the suite shares (the shared Electron window, shellwin.py). Part of the suite kit: change
it there, never in one app.

    class App(suitewin.Window)      the frame with a page-drawn title bar, the colours of the frame, the remembered place,
                                    full screen, and size switches that morph (winmotion.py)
    class Api(suitewin.WinApi)      the messages the page's suite.js sends: win_state, win_min, win_zoom, win_close,
                                    win_drag, win_fullscreen, win_frame, win_theme, win_motion
    Window.win_allowed(name, args)  True or False for one of those messages, None for any other name

Window needs from the app: self.data, self.hidden, self.title, self.app_id, self.log(text), self._read(name) (only a missing
file is empty: OSError when it can't be read just now), self._write(name, dict) and self.allowed(name, args). It may define in_order(name, args) -> bool (calls that save),
signing_out(), on_close() -> bool and window_event(m), and hands over guard=fn(url, page) -> bool when it has to check who
answers on its port. parts = {...} switches on what not every app wants (suiteparts.py; kit/shell/README.md, "Parts").
The app calls look_load() when it starts and show_window(api, html=... or url=...), which returns when the window is gone."""
from __future__ import annotations

import collections
import ctypes
import os
import struct
import threading
import time
import traceback
from ctypes import wintypes as W
from pathlib import Path
from urllib.parse import urlsplit

from . import shellwin, winmotion

EDGES = {"move": 0xF012, "n": 0xF003, "nw": 0xF004, "ne": 0xF005}  # SC_MOVE and SC_SIZE, each with the part of the frame that is held
MIN_SIZE = (800, 500)
BACK = {"dark": "#111115", "light": "#f5f5f7"}  # the first colour painted: the page's own background
# caption, border, caption text (0x00BBGGRR)
FRAME = {"dark": (0x000C0A0A, 0x00332A2A, 0x00F5F1F1), "light": (0x00F7F5F5, 0x00D6D1D1, 0x001F1D1D)}
WM_BRING = 0x8053  # a second start asks the first one's window to come forward
REVEAL_TIMEOUT = 1.0  # seconds: the window is shown again anyway if the page never reports a frame
SETTLE_LIMIT = 0.1  # seconds the first maximized size gets to settle, under the morph's first picture
DRAWN_LIMIT = 2.0  # seconds a size switch waits for a new window's first frame; after that it goes without its morph
DRAWN_FRAMES = 4  # frames in a row of one size: the first of them is through the graphics program by then
DRAWN = """new Promise((done) => { let last = '', n = 0; const look = () => { const now = [innerWidth, innerHeight, devicePixelRatio];
n = now.join() === last ? n + 1 : 1; last = now.join(); if (n === %d) done(now); else requestAnimationFrame(look); };
requestAnimationFrame(look); })""" % DRAWN_FRAMES
FIRST_OUT = 0x300  # Windows ends this program before the window program (0x280), so its window is still there to be read
PLAIN = ("win_state", "win_min", "win_zoom", "win_close", "win_fullscreen")  # messages without arguments

_u = ctypes.WinDLL("user32", use_last_error=True)
_dwm = ctypes.WinDLL("dwmapi")
_vp, _int = ctypes.c_void_p, ctypes.c_int
_rc = ctypes.POINTER(W.RECT)
for _n, _a, _r in (
        ("PostMessageW", [W.HWND, W.UINT, W.WPARAM, W.LPARAM], W.BOOL),
        ("IsZoomed", [W.HWND], W.BOOL), ("IsIconic", [W.HWND], W.BOOL), ("IsWindow", [W.HWND], W.BOOL),
        ("GetSystemMetrics", [_int], _int), ("GetSystemMetricsForDpi", [_int, W.UINT], _int), ("ShowWindow", [W.HWND, _int], W.BOOL), ("GetCursorPos", [ctypes.POINTER(W.POINT)], W.BOOL),
        ("GetAsyncKeyState", [_int], ctypes.c_short),
        ("GetClientRect", [W.HWND, _rc], W.BOOL),
        ("GetWindowPlacement", [W.HWND, _vp], W.BOOL), ("MonitorFromRect", [_rc, W.DWORD], W.HMONITOR),
        ("MonitorFromWindow", [W.HWND, W.DWORD], W.HMONITOR), ("GetMonitorInfoW", [W.HMONITOR, _vp], W.BOOL),
        ("EnumThreadWindows", [W.DWORD, _vp, W.LPARAM], W.BOOL), ("MessageBoxW", [W.HWND, W.LPCWSTR, W.LPCWSTR, W.UINT], _int),
        ("DialogBoxIndirectParamW", [W.HINSTANCE, _vp, W.HWND, _vp, W.LPARAM], ctypes.c_ssize_t), ("EndDialog", [W.HWND, ctypes.c_ssize_t], W.BOOL),
        ("GetWindowLongW", [W.HWND, _int], W.LONG), ("SetWindowLongW", [W.HWND, _int, W.LONG], W.LONG),
        ("SetPropW", [W.HWND, W.LPCWSTR, W.HANDLE], W.BOOL), ("RemovePropW", [W.HWND, W.LPCWSTR], W.HANDLE)):
    _f = getattr(_u, _n)
    _f.argtypes, _f.restype = _a, _r
_dwm.DwmSetWindowAttribute.argtypes = [W.HWND, W.DWORD, _vp, W.DWORD]
_k = ctypes.WinDLL("kernel32", use_last_error=True)
for _n, _a, _r in (("CreateEventW", [_vp, W.BOOL, W.BOOL, W.LPCWSTR], W.HANDLE), ("OpenEventW", [W.DWORD, W.BOOL, W.LPCWSTR], W.HANDLE),
                   ("CloseHandle", [W.HANDLE], W.BOOL)):
    _f = getattr(_k, _n)
    _f.argtypes, _f.restype = _a, _r


class PLACEMENT(ctypes.Structure):
    _fields_ = [("length", W.UINT), ("flags", W.UINT), ("show", W.UINT), ("min", W.POINT), ("max", W.POINT),
                ("normal", W.RECT)]


class MONITOR(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT), ("dwFlags", W.DWORD)]


def passing_size(h: int) -> bool:
    """Does the page of this maximized window end 2 px short of an edge of the monitor's work area?"""
    mi, c = MONITOR(cbSize=ctypes.sizeof(MONITOR)), winmotion.client_rect(h)
    if not c or not _u.GetMonitorInfoW(_u.MonitorFromWindow(h, 2), ctypes.byref(mi)):
        return False
    w = mi.rcWork
    return 2 in (c[0] - w.left, c[1] - w.top, w.right - c[2], w.bottom - c[3])


def _soundless(title: str, text: str) -> None:
    """The same box for a check: Windows plays a sound with every message box, and with a dialog of one's own never."""
    def wide(s: str) -> bytes:
        return s.encode("utf-16-le") + b"\0\0"

    def proc(h, msg, _w, _l) -> int:
        if msg in (0x0010, 0x0111):  # WM_CLOSE, WM_COMMAND
            _u.EndDialog(h, 0)
        return int(msg == 0x0110)  # WM_INITDIALOG
    head = struct.pack("<IIHhhhh", 0x90C80800, 0, 1, 0, 0, 220, 70) + b"\0" * 4 + wide(title)  # a caption and its X, in the middle
    head += b"\0" * (-len(head) % 4)
    words = struct.pack("<IIhhhhH", 0x50000000, 0, 8, 8, 204, 54, 1) + b"\xff\xff\x82\0" + wide(text) + b"\0\0"
    back = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)(proc)
    if _u.DialogBoxIndirectParamW(None, ctypes.create_string_buffer(head + words), None, ctypes.cast(back, _vp), 0) == -1:
        raise ctypes.WinError(ctypes.get_last_error())


def _closing_name(app_id: str) -> str:
    return f"Local\\{app_id}.closing"


class StillClosing:
    """For a second start that waits because the last run is still ending: Windows can need half a minute to clear its window
    program away. After AFTER seconds a small box says so; it goes by itself when the waiting is over.

        with suitewin.StillClosing(self.title, self.app_id, quiet=self.hidden) as note:
            while ...:
                note.look()    # each time round; never waits"""
    AFTER = 2.0

    def __init__(self, title: str, app_id: str, quiet: bool = False):
        self.title, self.app_id, self.quiet, self.begun = title, app_id, quiet, time.monotonic()
        self.box: threading.Thread | None = None

    def __enter__(self) -> StillClosing:
        return self

    def __exit__(self, *_a) -> None:
        self.close()

    def text(self) -> str:
        return (f"{self.title} is still closing from last time: Windows has not cleared its window away yet.\n\n"
                f"{self.title} opens by itself as soon as that is done, usually in less than half a minute.")

    def closing(self) -> bool:
        """Has the other run closed its window (and not just started)?"""
        h = _k.OpenEventW(0x00100000, False, _closing_name(self.app_id))  # SYNCHRONIZE
        if h:
            _k.CloseHandle(h)
        return bool(h)

    def look(self) -> None:
        if self.box is None and time.monotonic() - self.begun >= self.AFTER and self.closing() and not self.quiet:
            self.box = threading.Thread(target=self._show, name="still-closing", daemon=True)
            self.box.start()

    def _show(self) -> None:
        if os.environ.get("TESTS_SILENT") == "1":
            return _soundless(self.title, self.text())
        _u.MessageBoxW(None, self.text(), self.title, 0x10040)  # information, in front

    def close(self) -> None:
        """The box goes. One that is only just being made is asked again until it has gone."""
        found = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)(lambda h, _l: bool(_u.PostMessageW(h, 0x0010, 0, 0)) or True)  # WM_CLOSE
        while self.box and self.box.is_alive():
            _u.EnumThreadWindows(self.box.native_id, ctypes.cast(found, _vp), 0)
            self.box.join(0.05)


def page_parts() -> dict[str, str]:
    """What the kit puts into the page's text: the placeholders of index.html and the files for them."""
    page = Path(__file__).resolve().parent / "page"
    return {mark: (page / name).read_text(encoding="utf-8") for mark, name in
            (("/*SUITE_CSS*/", "suite.css"), ("/*SUITE_ICONS*/", "icons.js"), ("/*SUITE_JS*/", "suite.js"))}


def sharp() -> str:
    """Real pixels in this program, before it measures anything: the window program counts in them too. '' when that is so,
    else what is wrong."""
    try:
        if _u.SetProcessDpiAwarenessContext(_vp(-4)):
            return ""
        code = ctypes.get_last_error()  # 5: it was set before, by whom and to what is asked now
        _u.GetThreadDpiAwarenessContext.restype = _vp
        _u.GetAwarenessFromDpiAwarenessContext.argtypes = [_vp]
        level = _u.GetAwarenessFromDpiAwarenessContext(_u.GetThreadDpiAwarenessContext())  # 2: real pixels
        return "" if level == 2 else f"Windows refused it (error {code}, level {level})"
    except (AttributeError, OSError) as e:
        return shellwin._kind(e)


_saving = threading.Lock()


_out_fn: dict[int, object] = {}  # sign-out window -> what it runs
_out_proc_t = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
_u.DefWindowProcW.argtypes, _u.DefWindowProcW.restype = [W.HWND, W.UINT, W.WPARAM, W.LPARAM], ctypes.c_ssize_t


@_out_proc_t  # one for the whole program and never let go: a window whose procedure is gone takes the program down
def _out_proc(h, msg, wp, lp):
    if msg == 0x0011:  # WM_QUERYENDSESSION: yes; somebody else may still say no
        return 1
    if msg == 0x0016:  # WM_ENDSESSION
        if wp and h in _out_fn:
            _out_fn[h]()
        return 0
    if msg == 0x0002:  # WM_DESTROY
        _u.PostQuitMessage(0)
    return _u.DefWindowProcW(h, msg, wp, lp)


_stages: list = []  # kept for good: Windows goes on calling the first one's window code for every later one in this program


class _SignOut:
    'Details left out.'
    CLASS = "Overarch.SignOut"

    def __init__(self, fn, log):
        self.fn, self.log, self.hwnd, self.thread, self.up = fn, log, 0, None, threading.Event()
        threading.Thread(target=self._run, name="sign-out", daemon=True).start()
        if not self.up.wait(5):
            log("the sign-out window was not there after 5 s")

    def _run(self) -> None:
        class Class(ctypes.Structure):
            _fields_ = [("style", W.UINT), ("proc", _out_proc_t), ("extra", _int * 2), ("inst", W.HINSTANCE), ("icon", W.HICON),
                        ("cursor", W.HANDLE), ("back", W.HBRUSH), ("menu", W.LPCWSTR), ("name", W.LPCWSTR)]
        u, k = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32")
        k.GetModuleHandleW.argtypes, k.GetModuleHandleW.restype = [W.LPCWSTR], W.HMODULE
        u.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, _int, _int, _int, _int, W.HWND, W.HMENU, W.HINSTANCE, _vp]
        u.CreateWindowExW.restype = W.HWND
        k.OpenThread.argtypes, k.OpenThread.restype = [W.DWORD, W.BOOL, W.DWORD], W.HANDLE
        self.thread = k.OpenThread(0x00100000, False, k.GetCurrentThreadId())  # SYNCHRONIZE, for gone()
        me = k.GetModuleHandleW(None)
        u.RegisterClassW(ctypes.byref(Class(proc=_out_proc, inst=me, name=self.CLASS)))  # there already for a second window
        self.hwnd = u.CreateWindowExW(0x08000080, self.CLASS, "", 0x80000000, 0, 0, 0, 0, None, None, me, None) or 0
        if self.hwnd:
            _out_fn[self.hwnd] = self.fn
        else:
            self.log(f"no sign-out window: {ctypes.get_last_error()}")
        self.up.set()
        msg = W.MSG()
        while self.hwnd and u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u.DispatchMessageW(ctypes.byref(msg))
        _out_fn.pop(self.hwnd, None)

    def close(self) -> None:
        if self.hwnd:
            _u.PostMessageW(self.hwnd, 0x0010, 0, 0)  # WM_CLOSE

    def gone(self) -> None:
        """After close(): returns when Windows has ended the thread (why: winmotion.Stage.close)."""
        k = ctypes.WinDLL("kernel32")
        k.WaitForSingleObject.argtypes, k.CloseHandle.argtypes = [W.HANDLE, W.DWORD], [W.HANDLE]
        thread, self.thread = self.thread, None
        if thread:
            if k.WaitForSingleObject(thread, int(winmotion.THREAD_LIMIT * 1000)):
                self.log(f"the sign-out window had not gone after {winmotion.THREAD_LIMIT} s")
            k.CloseHandle(thread)


def _attr(h: int, attr: int, value: int) -> int:
    return _dwm.DwmSetWindowAttribute(h, attr, ctypes.byref(_int(value)), 4)


def _placement(h: int) -> PLACEMENT | None:
    wp = PLACEMENT(length=ctypes.sizeof(PLACEMENT))
    return wp if _u.GetWindowPlacement(h, ctypes.byref(wp)) else None


def _visible(rect) -> list[int]:
    """The part of a window's rectangle one sees: without the strips Windows adds left, right and below for resizing."""
    r = W.RECT(*rect)
    x, y = W.UINT(96), W.UINT(96)
    ctypes.WinDLL("shcore").GetDpiForMonitor(W.HMONITOR(_u.MonitorFromRect(ctypes.byref(r), 2)), 0, ctypes.byref(x), ctypes.byref(y))
    pad = _u.GetSystemMetricsForDpi(92, x.value)  # SM_CXPADDEDBORDER
    side, below = (_u.GetSystemMetricsForDpi(n, x.value) + pad for n in (32, 33))  # SM_CXSIZEFRAME, SM_CYSIZEFRAME
    return [r.left + side, r.top, r.right - side, r.bottom - below]


def _logged(log, fn, *a) -> None:
    """For a thread of its own: an error in it goes to the app's log."""
    try:
        fn(*a)
    except Exception:
        log(traceback.format_exc())


def _browse(log, url: str) -> None:
    try:
        os.startfile(url)
    except OSError as e:
        log(f"a link could not be opened: {shellwin._kind(e)}")


class STARTUP(ctypes.Structure):
    _fields_ = [("cb", W.DWORD), ("names", ctypes.c_void_p * 3), ("sizes", W.DWORD * 7), ("flags", W.DWORD), ("show", W.WORD), ("more", W.WORD), ("rest", ctypes.c_void_p * 4)]


def _low() -> bool:
    """Was this app started with "Run: Minimized" (a shortcut's setting)? Then its window waits on the taskbar and takes no focus."""
    s = STARTUP(cb=ctypes.sizeof(STARTUP))
    ctypes.WinDLL("kernel32").GetStartupInfoW(ctypes.byref(s))
    return bool(s.flags & 1) and s.show in (2, 6, 7)  # STARTF_USESHOWWINDOW; the three ways to say minimized


def _px(v) -> bool:
    return type(v) is int and 0 <= v <= 100_000


class _Full:
    """What the full screen and the size switches keep."""

    def __init__(self):
        self.on = self.hidden = False  # hidden: not to be seen until the page has drawn the new size
        self.seq = self.moved = 0
        self.place: PLACEMENT | None = None
        self.lock = threading.Lock()
        self.turn = threading.Lock()  # one size switch is ordered at a time
        self.stage: winmotion.Stage | None = None
        self.drawn = False  # the page's first frame is through the graphics program
        self.path = None
        self.log: collections.deque = collections.deque(maxlen=64)


class Window:
    LOOK = "settings.json"  # where the theme and "Reduce motion" are kept, beside whatever else the app keeps there
    hwnd = 0
    shell: shellwin.Shell | None = None
    lost = ""  # why the window program ended by itself
    parts: dict = {}  # what the app asks for beyond the window itself; nothing: suiteparts.py is not even loaded
    bar_hides = False  # this PC's taskbar hides itself: 2 px of a maximized window stay free for it
    ending = None  # kept from the moment the window may close until this run is over: a second start asks for it (StillClosing)
    more = None  # suiteparts.Parts while a window with parts is open

    # ---- the look: theme and reduced motion ----------------------------------------------------------------------------
    def look_load(self) -> None:
        if why := sharp():
            self.log(f"sharp drawing isn't available: {why}")
        kept = self.kept(self.LOOK)
        self.theme = "light" if kept.get("theme") == "light" else "dark"
        self.reduce_motion = kept.get("reduce_motion") is True
        self.brought = 0
        self.full = _Full()

    def kept(self, name: str) -> dict:
        """What is stored, to show it. What is saved again goes through _read: a file that can't be read is not empty."""
        try:
            return self._read(name)
        except OSError as e:
            self.log(f"{name} can't be read just now: {e!r}")
            return {}

    def look_save(self, **new) -> bool:
        for k, v in new.items():
            setattr(self, k, v)
        try:
            with _saving:
                if self._write(self.LOOK, {**self._read(self.LOOK), **new}) is not False:
                    return True
            self.log(f"{', '.join(new)} not saved in {self.LOOK}")
        except OSError as e:  # it counts until the window is closed; the file stays as it is
            self.log(f"{', '.join(new)} not saved in {self.LOOK}: {shellwin._kind(e)}")
        return False

    def look_class(self) -> str:
        """The classes of <html>, so the first paint is already right."""
        return self.theme + (" oa-reduced" if self.reduce_motion else "")

    def tint(self) -> None:
        cap, line, ink = FRAME[self.theme]
        fs = self.full.on
        for attr, val in ((20, int(self.theme == "dark")), (35, cap), (34, -2 if fs else line), (36, ink), (33, 1 if fs else 2)):
            _attr(self.hwnd, attr, val)  # -2: no border; 33: square corners in full screen, round ones else

    # ---- what the page may call ----------------------------------------------------------------------------------------
    def win_allowed(self, name, args) -> bool | None:
        if name in PLAIN:
            return not args
        if name == "win_theme":
            return len(args) == 1 and args[0] in ("dark", "light")
        if name == "win_motion":
            return len(args) == 1 and type(args[0]) is bool
        if name == "win_drag":
            return len(args) == 1 and type(args[0]) is str and args[0] in EDGES
        if name == "win_frame":
            return len(args) == 3 and _px(args[0]) and _px(args[1]) and type(args[2]) is bool
        return None

    # ---- the window's life ---------------------------------------------------------------------------------------------
    def show_window(self, api, *, html: str | None = None, url: str | None = None, origin: str = "", size=(1180, 800),
                    min_size=MIN_SIZE, profile: Path | None = None, icon: Path | None = None, relaunch: str = "", then=None,
                    guard=None, local_api=(), **more) -> None:
        """Opens the window and returns when it is closed, the page's calls are through and the window program has ended.
        Only names of api that the page may call are handed over. html is the page of an app:// origin; with an http origin it
        is the app's own local page (starting, not reachable), which gets only the calls local_api names."""
        names = [n for n in dir(api) if not n.startswith("_") and callable(getattr(api, n))]
        if set(local_api) - set(names):
            raise ValueError(f"local_api: {sorted(set(local_api) - set(names))} not in the api")
        extra = None
        if self.parts:
            from . import suiteparts
            extra = self.more = suiteparts.Parts(self, icon, relaunch)
            names += extra.names
            more["parts"] = extra.config()

        def call(name, args):
            if extra and name in extra.names:
                if not extra.allowed(name, args):
                    self.refused = getattr(self, "refused", 0) + 1
                    raise PermissionError(name)
                return getattr(extra, name)(*args)
            if name not in names or not self.allowed(name, args):
                self.refused = getattr(self, "refused", 0) + 1
                raise PermissionError(name)
            return getattr(api, name)(*args)
        saved, self.lost = self.place(), ""
        self.max_after = bool(self.hidden and saved and saved["max"])
        low = _low() and not self.hidden
        self.max_later = bool(low and saved and saved["max"])  # waits on the taskbar, and will be large when it is opened from there
        sh = self.shell = shellwin.Shell(log=self.log, on_call=call, on_closing=self._closing, on_event=self._event, guard=guard,
                                         in_order=lambda name, args: name in ("win_theme", "win_motion") or (name in extra.saves if extra and name in extra.names else self.in_order(name, args)))
        self._end_lock, self._end_done = threading.Lock(), False
        sh.open({"title": self.title, "app_id": self.app_id, "origin": origin, "html": html, "url": url, "width": size[0],
                 "height": size[1], "min": list(min_size), "back": BACK[self.theme], "api": names, "local": list(local_api), "hidden": self.hidden, **({"low": True} if low else {}),
                 "icon": str(icon) if icon else "", "relaunch": relaunch, "messages": [WM_BRING],
                 "place": {"rect": _visible(saved["rect"]), "max": "app" if self.max_after else saved["max"]} if saved else None, **more},
                profile or self.data / "window", self.app_id)
        ctypes.WinDLL("kernel32").SetProcessShutdownParameters(FIRST_OUT, 0)
        out = _SignOut(self._session_end, self.log)
        if then:
            threading.Thread(target=_logged, args=(self.log, then, self), name="then", daemon=True).start()
        try:
            sh.wait()
        finally:
            self._stage_over()
            try:
                if not (sh.closed or self._end_done or _u.GetSystemMetrics(0x2000)):  # SM_SHUTTINGDOWN
                    self.lost = f"its program ended (exit code {sh.proc.poll()})"
                    self.window_lost(self.lost)
            finally:
                sh.finish()
                with self._end_lock:  # a sign-out's clean-up that has begun ends first
                    out.close()
                out.gone()  # outside the lock: its thread may be waiting for that
                if self.ending:
                    _k.CloseHandle(self.ending)
                    self.ending = None

    def in_order(self, name: str, args: list) -> bool:
        """True for a message that saves: those run one after another, as sent. Everything else runs side by side."""
        return False

    def window_lost(self, why: str) -> None:
        'The window program ended without closing its window first.'
        self.log(f"window lost: {why}")

    def _event(self, m: dict) -> None:
        """Reader thread: short work only, nothing that waits for the window."""
        ev = m.get("ev")
        if ev == "window":
            self.hwnd = self.shell.hwnd
            if self.hidden:  # a check: no taskbar button, never active
                _u.SetWindowLongW(self.hwnd, -20, _u.GetWindowLongW(self.hwnd, -20) | 0x08000080)
            _u.SetPropW(self.hwnd, self.app_id, 1)  # a second start finds this window by it
            _u.SetPropW(self.hwnd, "Overarch.App", os.getpid())  # Overarch counts it as this program's window
            self.tint()
            self.making = threading.Thread(target=self._make_stage, name="make-stage", daemon=True)
            self.making.start()
        elif ev == "shown" and self.max_after:
            self.max_after = False  # a check's window that starts maximized: only now, switched off as it is, so it never gets the focus
            threading.Thread(target=_u.ShowWindow, args=(self.hwnd, 3), name="max-after", daemon=True).start()
        elif ev == "message" and m.get("msg") == WM_BRING:
            self.forward()
        elif ev == "minimize":
            self._stage_cancel("minimize")
        elif ev in ("restore", "maximize"):
            self.max_later = False
        elif ev in ("full", "unfull"):
            self.full.on = ev == "full"
            self.tint()
        elif ev == "session-end":  # the window was told first
            threading.Thread(target=self._session_end, name="session-end", daemon=True).start()
        elif ev in ("page-gone", "load-failed", "stuck", "bad-line", "end-class"):
            self.log(f"window: {m}")
        elif ev == "note":
            self.log(f"window: {m.get('text')}")
        if self.more:
            self.more.event(m)
        self.window_event(m)

    def window_event(self, m: dict) -> None:
        """For an app that wants the window's other news (link, download, page-gone, loaded ...)."""

    def on_close(self) -> bool:
        """False keeps the window open. May wait and may ask the page."""
        return True

    def quit(self) -> None:
        """Ends the app for good, also when its X only puts the window away. on_close is asked as always."""
        self.shell.post("close")

    def _closing(self) -> bool:
        if self.more and self.more.stays():
            return False
        try:
            if self.on_close() is False:
                if self.more:
                    self.more.show_why()
                return False
        except Exception:
            self.log(traceback.format_exc())
            if not self.close_anyway():
                return False
        try:
            self._stage_cancel("close")
            self.save_place()
        except Exception:
            self.log(traceback.format_exc())
        self.ending = self.ending or _k.CreateEventW(None, True, False, _closing_name(self.app_id))
        _u.RemovePropW(self.hwnd, self.app_id)  # from here on a new start opens its own window
        return True

    def close_anyway(self) -> bool:
        'on_close went wrong, so something may be unsaved:'
        if self.more:
            self.more.show_why()
        return self.shell.do("ask", 86400, options={
            "type": "warning", "title": self.title, "message": f"{self.title} could not finish saving.",
            "detail": "If you close it now, your last changes may be lost.", "buttons": ["Keep open", "Close anyway"],
            "defaultId": 0, "cancelId": 0, "noLink": True}) == 1

    def signing_out(self) -> None:
        """Windows signs out or shuts down; the window's place is saved. For an app that has something to end first. The
        window is usually still there. Windows waits about 5 seconds in all, then this program is gone."""

    def _session_end(self) -> None:
        with self._end_lock:  # Windows' message and the window's may both come: the second waits for the first
            if self._end_done:
                return
            self._end_done = True
            for last in (self.save_place, lambda: self.shell.calls_done(1.5), self.signing_out):
                try:
                    last()
                except Exception:
                    self.log(traceback.format_exc())

    def open_link(self, m: dict) -> bool:
        'A "link" from window_event:'
        url = str(m.get("url") or "")
        try:
            at = urlsplit(url)
            ok = at.scheme in ("http", "https") and bool(at.hostname) and at.username is None and at.port != 0
        except ValueError:
            ok = False
        if not ok or m.get("gesture") is not True or not url.isprintable() or any(c in url for c in ' "<>\\^`{|}'):
            return False
        if not self.hidden:  # a check never opens anything
            threading.Thread(target=_browse, args=(self.log, url), name="link", daemon=True).start()
        return True

    def forward(self) -> None:
        self.brought += 1
        if not self.hidden or self.more:
            self.shell.post("forward")

    making = None  # the thread that makes the stage

    def _stage_over(self) -> None:
        """The window is gone: the stage goes too, also one that is only just being made."""
        if self.making:
            self.making.join(winmotion.THREAD_LIMIT)
            if self.making.is_alive():
                self.log(f"the morph's stage was still being made {winmotion.THREAD_LIMIT} s after the window closed")
        stage, self.full.stage = self.full.stage, None
        if stage:
            stage.close()

    def _make_stage(self) -> None:
        if not winmotion.enabled():
            return
        try:
            _stages.append(stage := winmotion.Stage(hidden=self.hidden, on_end=self._stage_end, reveal=self.fs_reveal, log=self.log))
            if self.shell.gone.is_set():
                stage.close()
            elif stage.ok:
                self.full.stage = stage
            else:
                self.log(f"no morph, the plain switch instead: {stage.error}")
                stage.close()  # its thread and the windows it made so far
        except Exception:
            self.log(traceback.format_exc())

    # ---- the remembered place ------------------------------------------------------------------------------------------
    def place(self) -> dict | None:
        """The saved window place, or None when it is damaged or no longer on a screen."""
        try:
            s = self.kept("window.json")
            if not s:
                return None  # no file yet
            l, t, r, b = (int(v) for v in s["rect"])
            strip = W.RECT(l + 40, t, max(l + 41, r - 40), t + 32)
            if not (300 <= r - l <= 20000 and 200 <= b - t <= 20000):
                raise ValueError("size")
            if _u.MonitorFromRect(ctypes.byref(strip), 0):
                return {"rect": (l, t, r, b), "max": bool(s.get("max"))}
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError, ctypes.ArgumentError) as e:
            self.log(f"window.json is damaged, the window opens in its usual place: {type(e).__name__}")
        return None

    def save_place(self) -> None:
        if self.more and not self.shell.shown.is_set():
            return  # started beside the clock and never shown: the place from last time stays
        wp = self.full.place if self.full.on else (_placement(self.hwnd) if _u.IsWindow(self.hwnd) else None)
        if wp:  # closed in full screen: the place from before it
            r = wp.normal
            if self._write("window.json", {"rect": [r.left, r.top, r.right, r.bottom],
                                           "max": wp.show == 3 or (wp.show == 2 and (self.max_later or bool(wp.flags & 2)))}) is False:
                self.log("the window's place was not saved")
        else:
            self.log("the window's place can't be read and was not saved")

    # ---- size switches that morph --------------------------------------------------------------------------------------
    def _switch(self, why: str) -> dict:
        """full or zoom, asked for by the page (or fs-in, fs-out, max, restore). Any thread but the reader. off: minimized or
        closing, so there was nothing to switch."""
        fs, sh = self.full, self.shell
        with fs.turn:
            if _u.IsIconic(self.hwnd):
                return {"ok": False, "off": True}
            drawn = self._drawn()
            if self._off_screen():  # minimized or closed while it waited
                return {"ok": False, "off": True}
            if why == "zoom" and not fs.on:  # there or back is settled here: an earlier click's switch has ended by now
                why = "restore" if _u.IsZoomed(self.hwnd) else "max"
            elif why in ("full", "zoom"):
                why = "fs-out" if fs.on else "fs-in"
            before = _placement(self.hwnd)
            with fs.lock:
                fs.seq += 1
                seq, fs.hidden = fs.seq, True
            staged = ok = off = False
            try:
                staged = self._stage_begin(seq, why, drawn)
                if off := not staged and self._off_screen():  # minimized or closed while its picture was taken
                    with fs.lock:
                        fs.hidden = False
                    return {"ok": False, "off": True}
                sh.do("see", on=False)
                if why == "fs-in":
                    fs.place = before
                if why in ("fs-in", "fs-out"):
                    sh.do("full", on=why == "fs-in")
                    fs.on = why == "fs-in"
                    self.tint()
                else:
                    if self.hidden:  # a check's window is switched off (never active): Windows ignores its maximize command
                        _u.ShowWindow(self.hwnd, 3 if why == "max" else 9)
                    else:
                        sh.do("max" if why == "max" else "restore")
                ok = True
            except Exception:
                self.log(traceback.format_exc())
            finally:
                if not off:
                    fs.log.append({"ev": "cloak", "why": why, "seq": seq, "t": time.time() * 1000, "stage": staged, "path": fs.path})
                    self._size_moved(seq)
            if ok and not self._took(why):
                ok = False
                if not self._off_screen():
                    self.log(f"window: Windows did not do the switch {why}")
        return {"ok": ok, **({"off": True} if not ok and self._off_screen() else {})}

    def _took(self, why: str) -> bool:
        """Has the window the state the switch was for?"""
        if why in ("fs-in", "fs-out"):
            try:
                return self.shell.do("state")["full"] is (why == "fs-in")
            except shellwin.ShellError as e:
                if not self._off_screen():
                    self.log(f"window: after the switch {why}: {e}")
                return False
        return bool(_u.IsZoomed(self.hwnd)) is (why == "max")

    def _size_moved(self, seq: int) -> None:
        """The window has its new size: a page frame of that size (win_frame) shows it, or the timer does.
        The first time a window is maximized, Chromium leaves 2 px free until Windows has told it whether the taskbar hides
        itself, then takes them back: the morph must not aim at that passing size."""
        end = time.perf_counter() + SETTLE_LIMIT
        while not self.bar_hides and not self.full.on and _u.IsZoomed(self.hwnd) and passing_size(self.hwnd):
            if time.perf_counter() > end:
                self.bar_hides = True  # the taskbar does hide itself: the 2 px stay
                self.log("the maximized window keeps 2 px free for a taskbar that hides itself")
                break
            time.sleep(0.002)
        fs, wait = self.full, REVEAL_TIMEOUT
        if fs.stage and fs.stage.engaged(seq):
            fs.stage.moved(seq, winmotion.client_rect(self.hwnd))  # before fs.moved: a frame in between must find it
            wait += (winmotion.DUR_MS + winmotion.LATE_LIMIT_MS + winmotion.HAND_LIMIT_MS) / 1000  # its own nets first
        fs.moved = seq
        t = threading.Timer(wait, self.fs_reveal, (seq, "timeout"))
        t.daemon = True
        t.start()

    def fs_reveal(self, seq: int, why: str) -> bool:
        """Shows the window again after a size switch (any thread), unless a newer switch has started."""
        fs = self.full
        with fs.lock:
            if not fs.hidden or seq != fs.seq:
                return False
            fs.hidden = False
        try:
            self.shell.do("see", 2, on=True)
        except shellwin.ShellError:
            if self.shell.post("see", on=True) and not self.shell.leaving:  # False: the window has gone
                self.shell._once("window: showing it again after a size switch was not confirmed within 2 s")
        if why == "timeout" and not self.shell.gone.is_set():
            self.shell._once("window: shown again after a size switch by the timer, not by its page")
        fs.log.append({"ev": "reveal", "why": why, "seq": seq, "t": time.time() * 1000})
        if fs.stage:
            fs.stage.revealed(seq, why)
        return True

    def _off_screen(self) -> bool:
        """Minimized, closing or gone."""
        return bool(_u.IsIconic(self.hwnd)) or self.shell.leaving or self.shell.gone.is_set()

    def _drawn(self) -> bool:
        """Waits until a new window's page has drawn the size the window has, so that there is a picture of it to take: the
        first frame takes the graphics program some 0.4 s. Asked until it has once been so."""
        fs = self.full
        if fs.drawn or not (fs.stage and fs.stage.ok):
            return True
        end, rc, why, off = time.monotonic() + DRAWN_LIMIT, W.RECT(), "", self.more.slack() if self.more else 2
        try:
            while (left := end - time.monotonic()) > 0:
                w, h, scale = self.shell.js(DRAWN, left)
                _u.GetClientRect(self.hwnd, ctypes.byref(rc))
                if abs(w * scale - rc.right) <= off and abs(h * scale - rc.bottom) <= off:
                    for _ in range(winmotion.READY_FLUSHES):
                        _dwm.DwmFlush()
                    fs.drawn = True
                    return True
                why = f"its page is {w} x {h} at {scale}, the window {rc.right} x {rc.bottom}"
        except shellwin.ShellError as e:
            why = why or str(e)
        if not self._off_screen():
            self.shell._once(f"window: a size switch without its morph, the page had not drawn in time: {why}")
        return False

    def _stage_begin(self, seq: int, why: str, drawn: bool = True) -> bool:
        fs = self.full
        if not (fs.stage and fs.stage.ok):
            fs.path = "cloak: no stage"
            return False
        if not drawn:
            fs.path = "cloak: page not drawn"
            return False
        rects = [(p.normal.left, p.normal.top, p.normal.right, p.normal.bottom)
                 for p in (_placement(self.hwnd), fs.place if fs.on else None) if p]
        dpi = winmotion.monitor_dpis(self.hwnd, rects)
        fs.path = winmotion.dpi_path(dpi["system"], dpi["monitors"])
        if fs.path != "stage":
            fs.stage.cancel("mixed-dpi")
            return False
        if (began := fs.stage.begin(self.hwnd, seq, why)) is not None:
            return began
        fs.path, fs.drawn = "cloak: no picture", False  # the page's frame of this size is not through the graphics program yet
        if self._off_screen() or not self._drawn() or self._off_screen():
            return False
        if (began := fs.stage.begin(self.hwnd, seq, why)) is not None:
            fs.path = "stage"
            return began
        if not self._off_screen():
            fs.stage.no_picture()
        return False

    def _stage_end(self, seq: int) -> None:
        """Stage thread: its last picture covers the new place; the window is shown under it."""
        def show():
            self.fs_reveal(seq, "stage")
            if self.full.stage:
                self.full.stage.handed(seq)
        threading.Thread(target=show, name="hand-over", daemon=True).start()

    def _stage_cancel(self, why: str) -> None:
        s = self.full.stage
        if s and (s.run is not None or s.hand is not None or s.shown):
            threading.Thread(target=lambda: (self.fs_reveal(self.full.seq, why), s.cancel(why)), daemon=True).start()

    # ---- the page's messages -------------------------------------------------------------------------------------------
    def win_state(self) -> dict:
        fs = self.full
        return {"max": bool(_u.IsZoomed(self.hwnd)) and not fs.on, "fullscreen": fs.on, "hidden": fs.hidden}

    def win_frame(self, w: int, h: int, full: bool) -> dict:
        """The page has drawn a frame of this size (device pixels). staged: the morph takes it from here."""
        fs, seq, staged = self.full, self.full.seq, False
        if fs.hidden and fs.moved == seq:
            rc = W.RECT()
            _u.GetClientRect(self.hwnd, ctypes.byref(rc))
            off = self.more.slack() if self.more else 2
            if abs(w - rc.right) <= off and abs(h - rc.bottom) <= off and full == fs.on:
                staged = bool(fs.stage and fs.stage.ready(seq))
                if not staged:
                    self.fs_reveal(seq, "frame")
        return {"fullscreen": fs.on, "hidden": fs.hidden, "staged": staged}


class WinApi:
    """The window's messages. win_allowed has checked the arguments before one of these runs."""

    def __init__(self, win: Window):
        self._win = win

    def win_state(self):
        return self._win.win_state()

    def win_frame(self, w, h, full):
        return self._win.win_frame(w, h, full)

    def win_theme(self, theme):
        w = self._win
        ok = w.look_save(theme=theme)
        w.tint()
        w.shell.post("back", color=BACK[theme])
        return {"ok": ok}

    def win_motion(self, reduce):
        return {"ok": self._win.look_save(reduce_motion=reduce)}

    def win_min(self):
        return {"ok": self._win.shell.post("min")}

    def win_zoom(self):
        return self._win._switch("zoom")  # in full screen the green button leaves that first

    def win_fullscreen(self):
        return self._win._switch("full")

    def win_close(self):
        return {"ok": self._win.shell.post("close", **({"hand": True} if self._win.more else {}))}

    def win_drag(self, edge):
        w = self._win
        if w.full.on or (edge != "move" and _u.IsZoomed(w.hwnd)) or w.shell.do("held") is not True:
            return {"ok": False}
        pt = W.POINT()
        _u.GetCursorPos(ctypes.byref(pt))
        _u.PostMessageW(w.hwnd, 0x001F, 0, 0)  # WM_CANCELMODE: Chromium lets go of the mouse; Windows moves no window while a program holds it
        ok = _u.PostMessageW(w.hwnd, 0x0112, EDGES[edge], ((pt.y & 0xFFFF) << 16) | (pt.x & 0xFFFF))  # WM_SYSCOMMAND: Chromium keeps a WM_NCLBUTTONDOWN to itself
        if not _u.GetAsyncKeyState(2 if _u.GetSystemMetrics(23) else 1) & 0x8000:  # the button is up by now: without this the window would stick to the mouse
            _u.PostMessageW(w.hwnd, 0x0202, 0, 0)
        return {"ok": bool(ok)}
