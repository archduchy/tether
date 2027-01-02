"""Window size changes that morph instead of blinking. Part of the suite kit: change it there, never in one app.

During a size switch (full screen in or out, maximize, restore) the window (suitewin.py) is cloaked, so a stretched or
old-size frame never reaches the screen. This module covers the hole that leaves. A topmost, never-activated *stage*
window (no surface of its own: WS_EX_NOREDIRECTIONBITMAP) shows the app's picture through two DWM thumbnails:
  - T_old: a picture of the app taken (PrintWindow, PW_RENDERFULLCONTENT) just before the switch, held by an
    off-screen picture window. It warps from the old client rect to the new one on the page's own curve and duration
    (EASE and T.warp in page/suite.js, --oa-t-warp in page/suite.css: read from those files, one source).
  - T_new: a picture of the app at its new size, taken once the page has drawn there (win_frame) plus two DWM
    compositions. It comes in over T_old during the last 40 % of the clock, while the shape still moves.
At the end T_new sits on exactly the new client rect at scale 1, the window is uncloaked under it (and the taskbar put
right while the stage still covers everything), and two compositions later the stage goes.

Rules: the UI thread never waits on the morph (begin() waits only for the idle stage thread to show the first picture,
with a timeout); a second click during a morph re-aims it from where the picture is now; a last-resort path always
reveals the real window and removes the stage; a blank snapshot means no stage at all (the cloak alone); with Windows'
client-area animations off the switch is one frame (still no hole); in a hidden test the stage and pictures are
DWM-cloaked for their whole life and never activated. Minimize is not morphed: a minimize during a morph ends the stage
at once and shows the real window. SUITE_STAGE=0 turns the stage off (the cloak alone).

The pure parts (curve, path, cross-over, READY and the end) are plain functions, tested in the kit's test_winmotion.py.
"""
from __future__ import annotations

import collections
import os
import re
import sys
import threading
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
PAGE = _HERE if (_HERE / "suite.js").is_file() else _HERE / "page"  # in the kit the page's files lie beside this one
CROSS_FROM = 0.6        # the cross-over to the new layout starts at 60 % of the clock (the last 40 %)
CROSS_MIN = 0.25        # and lasts at least a quarter of the clock, even when the page is late
READY_FLUSHES = 2       # compositions between the page's matching frame and the new picture (Chromium's swap is in DWM)
HAND_FLUSHES = 2        # compositions between the uncloak and the stage going away
LATE_LIMIT_MS = 1200    # past the clock: no matching frame by then, the real window is shown anyway
HAND_LIMIT_MS = 500     # the UI thread did not take the hand-over in time: the stage goes anyway


_problems: list[str] = []  # what went wrong outside a Stage, each text once; the Stage hands them to the app's log


def _problem(text: str) -> None:
    if text in _problems:
        return
    _problems.append(text)
    if sys.stderr:
        print(f"winmotion: {text}", file=sys.stderr)


def _kind(exc: BaseException) -> str:
    """The error's name and number, without its text."""
    n = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
    return type(exc).__name__ + (f" {n}" if n else "")


# ---------------------------------------------------------------------------------------------- the curve (pure)
def motion_tokens(page: Path = PAGE) -> dict:
    """The page's curve and duration of a warp, read from the page's own files so the two cannot drift:
    `const EASE = 'cubic-bezier(...)'` and `warp: 440` in suite.js, `--oa-t-warp:440ms` in suite.css. An app without this page folder gets the kit's values."""
    pts, ms = (0.35, 0.0, 0.15, 1.0), 440.0
    if not page.is_dir():
        return {"ease": list(pts), "ms": ms}
    try:
        js = (page / "suite.js").read_text(encoding="utf-8")
        m = re.search(r"const\s+EASE\s*=\s*['\"]cubic-bezier\(([^)]*)\)['\"]", js)
        if m:
            got = tuple(float(x) for x in m.group(1).split(","))
            if len(got) == 4:
                pts = got
            else:
                m = None
        d = re.search(r"\bwarp\s*:\s*(\d+(?:\.\d+)?)", js)
        if d:
            ms = float(d.group(1))
        css = (page / "suite.css").read_text(encoding="utf-8")
        c = re.search(r"--oa-t-warp\s*:\s*(\d+(?:\.\d+)?)ms", css)
        if c:
            ms = float(c.group(1))  # the CSS variable is what the page's transitions use, so it wins here too
        gone = [what for what, found in (("the curve", m), ("the time in suite.js", d), ("the time in suite.css", c)) if not found]
        if gone:
            _problem(f"{', '.join(gone)} of the size switch not found in the page's files")
    except (OSError, ValueError) as exc:
        _problem(f"the curve and time of the size switch can't be read from the page's files: {_kind(exc)}")
    return {"ease": list(pts), "ms": ms}


def bezier(x1: float, y1: float, x2: float, y2: float):
    """CSS cubic-bezier(x1, y1, x2, y2) as a function of progress 0..1 (Newton steps, bisection when they stall)."""
    def coord(t, a, b):
        return 3 * a * t * (1 - t) ** 2 + 3 * b * t * t * (1 - t) + t ** 3

    def slope(t, a, b):
        return 3 * a * (1 - t) ** 2 + 6 * (b - a) * t * (1 - t) + 3 * (1 - b) * t * t

    def f(x: float) -> float:
        if x <= 0:
            return 0.0
        if x >= 1:
            return 1.0
        t = x
        for _ in range(8):
            err = coord(t, x1, x2) - x
            if abs(err) < 1e-7:
                return coord(t, y1, y2)
            d = slope(t, x1, x2)
            if abs(d) < 1e-6:
                break
            t -= err / d
        lo, hi, t = 0.0, 1.0, x
        for _ in range(60):
            v = coord(t, x1, x2)
            if abs(v - x) < 1e-7:
                break
            lo, hi = (t, hi) if v < x else (lo, t)
            t = (lo + hi) / 2
        return coord(t, y1, y2)
    return f


_TOK = motion_tokens()
EASE = bezier(*_TOK["ease"])
DUR_MS = _TOK["ms"]


def lerp_rect(r0, r1, e: float) -> tuple:
    """The rect at progress e (0..1) between r0 and r1, [left, top, right, bottom] in whole pixels; ends exactly on r1."""
    if e >= 1:
        return tuple(int(v) for v in r1)
    return tuple(int(round(a + (b - a) * e)) for a, b in zip(r0, r1))


def frame_plan(t_ms: float, dur: float, ready_at: float | None, have_new: bool, anim: bool = True) -> dict:
    """What the stage shows t_ms after the switch moved the window.
    e: progress of the shape (0..1); a: opacity of the new picture (0..1); done: the hand-over may start.
    ready_at: when the new picture was taken (ms on the same clock), None while the page has not drawn at the new size.
    have_new: False when that picture could not be taken (blank): the old one is held to the end, no cross-over.
    anim False (Windows' client-area animations off): the old picture stays put until ready, then one frame."""
    if not anim:
        ready = ready_at is not None
        return {"e": 1.0 if ready else 0.0, "a": 1.0 if (ready and have_new) else 0.0, "done": ready}
    e = EASE(min(1.0, max(0.0, t_ms / dur))) if dur > 0 else 1.0
    if ready_at is None:
        return {"e": e, "a": 0.0, "done": False}
    if not have_new:
        return {"e": e, "a": 0.0, "done": t_ms >= dur}
    ts = max(CROSS_FROM * dur, ready_at)
    te = max(dur, ts + CROSS_MIN * dur)
    a = min(1.0, max(0.0, (t_ms - ts) / (te - ts)))
    return {"e": e, "a": a, "done": t_ms >= dur and a >= 1.0}


class Run:
    """The state of one switch (pure bookkeeping; the stage thread drives it). seq ties it to the window's own count."""

    def __init__(self, seq: int, r0, anim: bool = True, now: float | None = None):
        self.seq, self.r0, self.r1, self.anim = seq, tuple(r0), None, anim
        self.t_begin = time.perf_counter() if now is None else now
        self.t0 = None             # perf_counter at the move (the clock starts when the window has its new size)
        self.ready_seen = None     # perf_counter when the page's frame matched
        self.ready_flushes = 0     # compositions since then
        self.ready_at = None       # ms on the run's clock when the new picture was taken
        self.have_new = False
        self.phase = "hold"        # hold (stage up, window not moved yet) -> morph
        self.cur = tuple(r0)       # where the old picture is now
        self.a = 0.0
        self.snapping, self.snapped = False, None  # the new picture: being taken / (ok, info) once taken

    def moved(self, r1, now: float) -> None:
        self.r1, self.t0 = tuple(r1), now
        self.phase = "morph"

    def retarget(self, seq: int, r0_now, now: float) -> None:
        """A second click during the run: the picture goes on from where it is now, toward the next target."""
        self.seq, self.r0, self.cur, self.r1, self.t0, self.t_begin = seq, tuple(r0_now), tuple(r0_now), None, None, now
        self.ready_seen, self.ready_flushes, self.ready_at, self.have_new, self.a = None, 0, None, False, 0.0
        self.snapping, self.snapped = False, None
        self.phase = "hold"

    def ready(self, now: float) -> None:
        if self.ready_seen is None:
            self.ready_seen, self.ready_flushes = now, 0

    def wants_picture(self) -> bool:
        """The new picture is taken READY_FLUSHES compositions after the page's matching frame."""
        return self.ready_seen is not None and self.ready_at is None and self.ready_flushes >= READY_FLUSHES

    def step(self, now: float) -> dict:
        """One composition: the rect of the old picture, the opacity of the new one, and whether to hand over."""
        if self.phase != "morph" or self.t0 is None:
            stuck = (now - self.t_begin) * 1000 > DUR_MS + LATE_LIMIT_MS
            return {"rect": self.cur, "a": self.a, "done": False, "late": stuck}
        t = (now - self.t0) * 1000
        p = frame_plan(t, DUR_MS, self.ready_at, self.have_new, self.anim)
        self.cur, self.a = lerp_rect(self.r0, self.r1, p["e"]), p["a"]
        late = not p["done"] and t > DUR_MS + LATE_LIMIT_MS
        return {"rect": self.cur, "a": self.a, "done": p["done"], "late": late, "t": t, "e": p["e"]}


# ---------------------------------------------------------------------------------------------- Win32 (the stage)
def _api():
    """Private user32/gdi32/dwmapi handles with full signatures (never the shared windll ones: other code sets its own there)."""
    a = getattr(_api, "ns", None)
    if a is not None:
        return a
    import ctypes
    from ctypes import wintypes as W

    class NS:
        pass
    a = NS()
    vp = ctypes.c_void_p
    a.ctypes, a.W = ctypes, W
    a.WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", W.UINT), ("lpfnWndProc", a.WNDPROC), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                    ("hInstance", vp), ("hIcon", vp), ("hCursor", vp), ("hbrBackground", vp),
                    ("lpszMenuName", W.LPCWSTR), ("lpszClassName", W.LPCWSTR)]

    class TNP(ctypes.Structure):  # DWM_THUMBNAIL_PROPERTIES: #include <pshpack1.h> in dwmapi.h, 45 bytes
        _pack_ = 1
        _fields_ = [("dwFlags", W.DWORD), ("rcDestination", W.RECT), ("rcSource", W.RECT), ("opacity", ctypes.c_ubyte),
                    ("fVisible", W.BOOL), ("fSourceClientAreaOnly", W.BOOL)]

    class BMIH(ctypes.Structure):
        _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD), ("biBitCount", W.WORD),
                    ("biCompression", W.DWORD), ("biSizeImage", W.DWORD), ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG),
                    ("biClrUsed", W.DWORD), ("biClrImportant", W.DWORD)]

    class PAINTSTRUCT(ctypes.Structure):
        _fields_ = [("hdc", vp), ("fErase", W.BOOL), ("rcPaint", W.RECT), ("fRestore", W.BOOL), ("fIncUpdate", W.BOOL),
                    ("rgbReserved", ctypes.c_byte * 32)]

    class ANIMATIONINFO(ctypes.Structure):
        _fields_ = [("cbSize", W.UINT), ("iMinAnimate", ctypes.c_int)]

    a.WNDCLASSW, a.TNP, a.BMIH, a.PAINTSTRUCT, a.ANIMATIONINFO = WNDCLASSW, TNP, BMIH, PAINTSTRUCT, ANIMATIONINFO
    u = ctypes.WinDLL("user32", use_last_error=True)
    g = ctypes.WinDLL("gdi32")
    d = ctypes.WinDLL("dwmapi")
    k = ctypes.WinDLL("kernel32")
    sigs = [
        (u, "DefWindowProcW", [W.HWND, W.UINT, W.WPARAM, W.LPARAM], ctypes.c_ssize_t),
        (u, "CreateWindowExW", [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.HWND, vp, vp, vp], W.HWND),
        (u, "RegisterClassW", [ctypes.POINTER(WNDCLASSW)], W.ATOM),
        (u, "SetWindowPos", [W.HWND, W.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.UINT], W.BOOL),
        (u, "PrintWindow", [W.HWND, vp, W.UINT], W.BOOL),
        (u, "GetDC", [W.HWND], vp),
        (u, "ReleaseDC", [W.HWND, vp], ctypes.c_int),
        (u, "BeginPaint", [W.HWND, ctypes.POINTER(PAINTSTRUCT)], vp),
        (u, "EndPaint", [W.HWND, ctypes.POINTER(PAINTSTRUCT)], W.BOOL),
        (u, "RedrawWindow", [W.HWND, vp, vp, W.UINT], W.BOOL),
        (u, "SetLayeredWindowAttributes", [W.HWND, W.DWORD, ctypes.c_ubyte, W.DWORD], W.BOOL),
        (u, "GetClientRect", [W.HWND, ctypes.POINTER(W.RECT)], W.BOOL),
        (u, "ClientToScreen", [W.HWND, ctypes.POINTER(W.POINT)], W.BOOL),
        (u, "GetSystemMetrics", [ctypes.c_int], ctypes.c_int),
        (u, "SystemParametersInfoW", [W.UINT, W.UINT, vp, W.UINT], W.BOOL),
        (u, "PeekMessageW", [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT], W.BOOL),
        (u, "GetMessageW", [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT], W.BOOL),
        (u, "TranslateMessage", [ctypes.POINTER(W.MSG)], W.BOOL),
        (u, "DispatchMessageW", [ctypes.POINTER(W.MSG)], ctypes.c_ssize_t),
        (u, "PostThreadMessageW", [W.DWORD, W.UINT, W.WPARAM, W.LPARAM], W.BOOL),
        (u, "SendMessageW", [W.HWND, W.UINT, W.WPARAM, W.LPARAM], ctypes.c_ssize_t),
        (u, "SetWindowRgn", [W.HWND, vp, W.BOOL], ctypes.c_int),
        (u, "GetWindowLongPtrW", [W.HWND, ctypes.c_int], ctypes.c_ssize_t),
        (u, "MonitorFromWindow", [W.HWND, W.DWORD], vp),
        (u, "MonitorFromRect", [ctypes.POINTER(W.RECT), W.DWORD], vp),
        (g, "CreateRectRgn", [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int], vp),
        (g, "CreateCompatibleDC", [vp], vp),
        (g, "CreateDIBSection", [vp, vp, W.UINT, ctypes.POINTER(vp), vp, W.DWORD], vp),
        (g, "SelectObject", [vp, vp], vp),
        (g, "DeleteObject", [vp], W.BOOL),
        (g, "DeleteDC", [vp], W.BOOL),
        (g, "BitBlt", [vp, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, vp, ctypes.c_int, ctypes.c_int, W.DWORD], W.BOOL),
        (g, "GetStockObject", [ctypes.c_int], vp),
        (d, "DwmSetWindowAttribute", [W.HWND, W.DWORD, vp, W.DWORD], ctypes.c_long),
        (d, "DwmRegisterThumbnail", [W.HWND, W.HWND, ctypes.POINTER(vp)], ctypes.c_long),
        (d, "DwmUpdateThumbnailProperties", [vp, ctypes.POINTER(TNP)], ctypes.c_long),
        (d, "DwmFlush", [], ctypes.c_long),
        (k, "GetCurrentThreadId", [], W.DWORD),
        (k, "OpenThread", [W.DWORD, W.BOOL, W.DWORD], W.HANDLE),
        (k, "WaitForSingleObject", [W.HANDLE, W.DWORD], W.DWORD),
        (k, "CloseHandle", [W.HANDLE], W.BOOL),
        (k, "GetModuleHandleW", [W.LPCWSTR], vp),
    ]
    for lib, name, args, res in sigs:
        f = getattr(lib, name)
        f.argtypes, f.restype = args, res
    a.dpi = None
    try:  # Windows 10 1607+: the monitors' own DPI (the process itself is only system-DPI-aware)
        sh = ctypes.WinDLL("shcore")
        sh.GetDpiForMonitor.argtypes, sh.GetDpiForMonitor.restype = [vp, ctypes.c_int, ctypes.POINTER(W.UINT), ctypes.POINTER(W.UINT)], ctypes.c_long
        u.GetDpiForSystem.argtypes, u.GetDpiForSystem.restype = [], W.UINT
        u.SetThreadDpiAwarenessContext.argtypes, u.SetThreadDpiAwarenessContext.restype = [vp], vp
        a.dpi = sh
    except (OSError, AttributeError) as exc:
        _problem(f"the monitors' scaling can't be read: {_kind(exc)}")
    a.u, a.g, a.d, a.k = u, g, d, k
    _api.ns = a
    return a


def anim_settings() -> dict:
    """Windows' own switches: client-area animations (SPI_GETCLIENTAREAANIMATION) and minimize/restore animation."""
    try:
        a = _api()
        ca = a.W.BOOL(1)
        ok = a.u.SystemParametersInfoW(0x1042, 0, a.ctypes.byref(ca), 0)
        ai = a.ANIMATIONINFO()
        ai.cbSize = a.ctypes.sizeof(ai)
        ok = a.u.SystemParametersInfoW(0x0048, ai.cbSize, a.ctypes.byref(ai), 0) and ok
        out = {"clientArea": bool(ca.value), "minimize": bool(ai.iMinAnimate)}
        if not ok:
            _problem("Windows didn't say whether animations are switched off")
    except Exception as exc:  # noqa: BLE001  the size switch itself must still go on
        _problem(f"Windows' animation settings can't be read: {_kind(exc)}")
        out = {"clientArea": True, "minimize": True}
    if os.environ.get("SUITE_STAGE_ANIM") == "0":  # the self-test's "animations off" round
        out["clientArea"] = False
    return out


def union_rect(a, b) -> tuple | None:
    """The smallest rect (left, top, right, bottom) holding both (either may be None)."""
    if not a:
        return tuple(b) if b else None
    if not b:
        return tuple(a)
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def dpi_path(system: int, monitors) -> str:
    """Which path a switch takes: the app is only system-DPI-aware, so on a monitor
    whose scaling differs from the system's the pictures would be mis-sized; then the cloak alone, as with
    SUITE_STAGE=0. 'stage', or 'cloak: ...' with the reason."""
    ms = [int(m) for m in (monitors or []) if m]
    if not system or not ms:
        return "stage"
    other = sorted({m for m in ms if m != int(system)})
    return "stage" if not other else f"cloak: mixed dpi (system {int(system)}, monitor {', '.join(map(str, other))})"


def monitor_dpis(h: int, rects=()) -> dict:
    """The system DPI and the effective DPI of the window's monitor and of the monitors of rects (screen pixels). The
    monitor DPI is read on a per-monitor-aware thread context, put back right after (a system-aware call gets the
    system DPI back for every monitor)."""
    a = _api()
    c = a.ctypes
    if a.dpi is None:
        return {"system": 0, "monitors": []}
    mons = [a.u.MonitorFromWindow(h, 2)]
    for r in rects:
        if r:
            rc = a.W.RECT(*[int(x) for x in r])
            mons.append(a.u.MonitorFromRect(c.byref(rc), 2))
    system = int(a.u.GetDpiForSystem())
    out = []
    old = a.u.SetThreadDpiAwarenessContext(c.c_void_p(-4 & ((1 << (8 * c.sizeof(c.c_void_p))) - 1)))  # PER_MONITOR_AWARE_V2
    try:
        for m in dict.fromkeys(x for x in mons if x):
            x, y = a.W.UINT(0), a.W.UINT(0)
            if a.dpi.GetDpiForMonitor(m, 0, c.byref(x), c.byref(y)) == 0:  # MDT_EFFECTIVE_DPI
                out.append(int(x.value))
    finally:
        if old:
            a.u.SetThreadDpiAwarenessContext(old)
    return {"system": system, "monitors": out}


def client_rect(h: int) -> tuple | None:
    """The window's client area in screen pixels (left, top, right, bottom): the area the pictures cover."""
    a = _api()
    rc, pt = a.W.RECT(), a.W.POINT(0, 0)
    if not (a.u.GetClientRect(h, a.ctypes.byref(rc)) and a.u.ClientToScreen(h, a.ctypes.byref(pt))):
        return None
    return (pt.x, pt.y, pt.x + rc.right - rc.left, pt.y + rc.bottom - rc.top)


class Picture:
    """A top-down 32-bit DIB section holding a picture."""

    def __init__(self, bmp, bits, w: int, h: int):
        self.bmp, self.bits, self.w, self.h = bmp, bits, w, h

    def stats(self, rect=None) -> dict:
        """64 pixels on a grid (inside rect, picture pixels): blank when they are all one colour (black, or nothing)."""
        a = _api()
        x0, y0, x1, y1 = rect or (0, 0, self.w, self.h)
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(self.w, x1), min(self.h, y1)
        if x1 <= x0 or y1 <= y0:
            return {"distinct": 0, "black": 0, "blank": True}
        px = (a.ctypes.c_uint32 * (self.w * self.h)).from_address(self.bits)
        vals = [px[(y0 + min(y1 - y0 - 1, int((j + .5) * (y1 - y0) / 8))) * self.w + x0 + min(x1 - x0 - 1, int((i + .5) * (x1 - x0) / 8))] & 0xFFFFFF
                for j in range(8) for i in range(8)]
        return {"distinct": len(set(vals)), "black": sum(1 for v in vals if v == 0), "blank": len(set(vals)) <= 1}

    def free(self) -> None:
        if self.bmp:
            _api().g.DeleteObject(self.bmp)
            self.bmp = None


def snapshot(h: int, client: bool = True, size=None) -> tuple[Picture | None, float]:
    """A picture of window h (its client area, or the whole window) and how long it took (ms). Called on the UI
    thread before a switch (PrintWindow may send the window a message, so it never runs while that thread waits)."""
    a = _api()
    c = a.ctypes
    if size is None:
        rc = a.W.RECT()
        if not a.u.GetClientRect(h, c.byref(rc)) or rc.right <= 0 or rc.bottom <= 0:
            return None, 0.0
        size = (rc.right, rc.bottom)
    w, hh = size
    sdc = a.u.GetDC(None)
    mdc = a.g.CreateCompatibleDC(sdc)
    bi = a.BMIH()
    bi.biSize, bi.biWidth, bi.biHeight, bi.biPlanes, bi.biBitCount = c.sizeof(a.BMIH), w, -hh, 1, 32
    bits = c.c_void_p()
    bmp = a.g.CreateDIBSection(sdc, c.byref(bi), 0, c.byref(bits), None, 0)
    t = time.perf_counter()
    ok = False
    if bmp:
        old = a.g.SelectObject(mdc, bmp)
        ok = bool(a.u.PrintWindow(h, mdc, 3 if client else 2))  # PW_CLIENTONLY | PW_RENDERFULLCONTENT
        a.g.SelectObject(mdc, old)
    ms = (time.perf_counter() - t) * 1000
    a.g.DeleteDC(mdc)
    a.u.ReleaseDC(None, sdc)
    if not ok:
        if bmp:
            a.g.DeleteObject(bmp)
        return None, ms
    return Picture(bmp, bits.value, w, hh), ms


class _Gone(RuntimeError):
    """The stage was taken down while the new picture was being made."""


THREAD_LIMIT = 2.0  # seconds a helper window's thread gets to end when the app closes; an ordinary one takes a few milliseconds


class Stage:
    """The stage thread: owns the stage window S, the two picture windows and their thumbnails, and runs the morph.
    on_end(seq): called on the stage thread when the hand-over picture covers the new rect at scale 1; the window posts to
    its UI thread, which uncloaks the window, puts the taskbar right and calls handed(seq).
    taskbar_over(): is the taskbar above the app (full screen only); checked before the stage goes.
    reveal(seq): show the real window now (suitewin.py's fs_reveal); called when the hand-over is not taken in time, so a
    busy UI thread never leaves the app invisible after the stage has gone.

    One thread owns the run's state: the stage thread changes it inside self.lock (an RLock: the
    reveal callback comes back into revealed() on the same thread), and a click during a run is re-aimed through _call,
    between two compositions, never while one is being drawn or the stage is going away.

    log(text): the app's log. Each kind of failure is written once per Stage; report()["error"] has the last one."""

    WM_CALL = 0x8000 + 0x61

    def __init__(self, hidden: bool, on_end, taskbar_over=None, reveal=None, log=None):
        self.hidden, self.on_end, self.taskbar_over = hidden, on_end, taskbar_over or (lambda: False)
        self.reveal, self.tell, self.told = reveal, log, set()
        self.lock = threading.RLock()
        self._cl = threading.Lock()   # a _call's box: started on the stage thread / given up by its caller
        self.cover = None             # the rect the stage covers and takes clicks on (old and new rects of the run)
        self.calls: collections.deque = collections.deque()
        self.run: Run | None = None
        self.app = 0
        self.tid = 0
        self.thread = None            # a handle to the thread, for close() alone
        self.ok = False
        self.error = ""
        self.S = self.P_old = self.P_new = 0
        self.T_old = self.T_new = None
        self.pics: dict = {}          # picture window -> [mem DC, Picture]
        self.shown = False            # the stage shows a picture of the app (logical, also in hidden mode)
        self.vs = (0, 0, 0, 0)
        self.log: collections.deque = collections.deque(maxlen=48)   # one entry per finished run
        self.cur: dict | None = None  # the log entry of the run in progress
        self.hand = None              # (seq, perf_counter) once on_end was called
        self.handed_at = None         # perf_counter when the UI thread uncloaked
        self.missing = ("", "")       # why begin() had no picture, and the figures
        self.hand_flushes = 0
        self.check_pixels = hidden    # the self-test reads the stage's own picture back at the hand-over
        self.started = threading.Event()
        self._keep: list = []
        threading.Thread(target=self._thread, name="stage", daemon=True).start()
        if not self.started.wait(3):
            self._failed("start", "the stage was not ready after 3 s")
        self._pass_on()

    def _note(self, what: str, why, more: str = "") -> None:
        """One line in the app's log, once per kind (more: the figures of this time). A log that fails must not end a size switch."""
        why = why if isinstance(why, str) else _kind(why)
        if (what, why) in self.told:
            return
        self.told.add((what, why))
        if self.tell:
            try:
                self.tell(f"window animation: {what}: {why}{more}")
            except Exception as exc:  # noqa: BLE001
                _problem(f"the app's log can't be written: {_kind(exc)}")

    def _failed(self, what: str, exc) -> None:
        self.error = f"{what}: {exc}" if isinstance(exc, str) else f"{what}: {type(exc).__name__}: {exc}"
        self._note(what, exc)

    def _pass_on(self) -> None:
        for text in list(_problems):
            if text not in self.told:
                self.told.add(text)
                self._note("settings", text)

    # ---- the stage thread
    def _thread(self):
        try:
            a = _api()
        except Exception as exc:  # noqa: BLE001
            self._failed("start", exc)
            self.started.set()
            return
        c = a.ctypes
        try:
            self.thread = a.k.OpenThread(0x00100000, False, a.k.GetCurrentThreadId())  # SYNCHRONIZE
            self.tid = a.k.GetCurrentThreadId()
            hinst = a.k.GetModuleHandleW(None)

            def stage_proc(h, msg, wp, lp):
                # Clicks on the stage are taken and dropped: the app is cloaked under it, so a click let through would
                # land on whatever window lies below. The stage's window region is the run's old and new rects, so
                # nothing else on screen is covered.
                if msg == 0x0084:  # WM_NCHITTEST
                    return 1       # HTCLIENT
                if msg == 0x0021:  # WM_MOUSEACTIVATE
                    return 4       # MA_NOACTIVATEANDEAT
                if msg == 0x0020:  # WM_SETCURSOR: the arrow, never a busy or resize cursor from below
                    return 1
                return a.u.DefWindowProcW(h, msg, wp, lp)

            def pic_proc(h, msg, wp, lp):
                if msg == 0x000F:  # WM_PAINT: the picture, 1:1
                    ps = a.PAINTSTRUCT()
                    hdc = a.u.BeginPaint(h, c.byref(ps))
                    p = self.pics.get(int(h or 0))
                    if hdc and p and p[1]:
                        a.g.BitBlt(hdc, 0, 0, p[1].w, p[1].h, p[0], 0, 0, 0x00CC0020)  # SRCCOPY
                    a.u.EndPaint(h, c.byref(ps))
                    return 0
                if msg == 0x0014:  # WM_ERASEBKGND: never a background colour under the picture
                    return 1
                if msg == 0x0021:
                    return 3
                return a.u.DefWindowProcW(h, msg, wp, lp)

            sp, pp = a.WNDPROC(stage_proc), a.WNDPROC(pic_proc)
            self._keep += [sp, pp]
            for name, proc in (("SuiteStage", sp), ("SuiteStagePic", pp)):
                wc = a.WNDCLASSW()
                wc.lpfnWndProc, wc.hInstance, wc.lpszClassName = proc, hinst, name
                a.u.RegisterClassW(c.byref(wc))
            self.vs = vx, vy, _, _ = self._vscreen()
            vw, vh = self.vs[2] - vx, self.vs[3] - vy
            # S: no surface (only its thumbnails are seen), topmost, never active, no taskbar button. It takes the
            # clicks on its region (the app's rects) while up; the hidden self-test's stage stays click-through
            # (WS_EX_TRANSPARENT), so a test never catches a click of the user's.
            ex = 0x00200000 | 0x80000 | 0x80 | 0x08000000 | 0x8 | (0x20 if self.hidden else 0)
            self.S = a.u.CreateWindowExW(ex, "SuiteStage", "Stage", 0x80000000, vx, vy, vw, vh, None, None, hinst, None)
            if not self.S:
                raise OSError("stage window not created")
            pics = []
            for _ in range(2):
                # Cloaked for life in every mode, and ON the virtual screen: DWM draws a thumbnail of a cloaked window,
                # but a source parked off the screen (x -32000) gives a black thumbnail. WS_DISABLED and
                # WS_EX_TRANSPARENT: never a click target either.
                h = a.u.CreateWindowExW(0x80 | 0x08000000 | 0x20, "SuiteStagePic", "Stage picture", 0x80000000 | 0x08000000,
                                        vx, vy, 1, 1, None, None, hinst, None)
                if not h:
                    raise OSError("picture window not created")
                self.pics[int(h)] = [a.g.CreateCompatibleDC(None), None]
                pics.append(h)
            self.P_old, self.P_new = pics
            for h in (self.S, *pics):
                if self.hidden or h != self.S:  # pictures always; the stage too in the self-test: before the first show, for life
                    if a.d.DwmSetWindowAttribute(h, 13, c.byref(c.c_int(1)), 4) != 0:
                        raise OSError("cloak refused")
                a.d.DwmSetWindowAttribute(h, 3, c.byref(c.c_int(1)), 4)  # no DWM show/hide animation of our own windows
            a.u.SetLayeredWindowAttributes(self.S, 0, 255, 2)  # LWA_ALPHA: a layered window shows only once this is set
            for h in pics:  # shown (a thumbnail needs a visible source), cloaked
                a.u.SetWindowPos(h, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0040)
            ths = []
            for src in pics:  # registered in this order: the second draws on top
                th = c.c_void_p()
                hr = a.d.DwmRegisterThumbnail(self.S, src, c.byref(th))
                if hr != 0:
                    raise OSError(f"DwmRegisterThumbnail {hr & 0xFFFFFFFF:#x}")
                ths.append(th)
            self.T_old, self.T_new = ths
            self.under = {int(self.P_old): self.T_old, int(self.P_new): self.T_new}
            self._thumb(self.T_old, None, 0)
            self._thumb(self.T_new, None, 0)
            self.ok = True
        except Exception as exc:  # noqa: BLE001
            self._failed("start", exc)
        finally:
            self.started.set()
        msg = a.W.MSG()
        while True:
            try:
                if not self._loop_once(a, c, msg):
                    return
            except Exception as exc:  # noqa: BLE001  the thread lives on; a run in progress ends with the real window shown
                self._failed("loop", exc)
                try:
                    self._abort("error")
                except Exception as exc2:  # noqa: BLE001
                    self._failed("putting the stage away", exc2)

    @staticmethod
    def _vscreen() -> tuple:
        a = _api()
        vx, vy = a.u.GetSystemMetrics(76), a.u.GetSystemMetrics(77)
        return (vx, vy, vx + a.u.GetSystemMetrics(78), vy + a.u.GetSystemMetrics(79))

    def _set_cover(self, rect) -> None:
        """Stage thread: the stage's window region (what it shows and takes clicks on) becomes rect (screen pixels)."""
        if not rect or rect == self.cover:
            return
        a = _api()
        vx, vy = self.vs[0], self.vs[1]
        rg = a.g.CreateRectRgn(int(rect[0] - vx), int(rect[1] - vy), int(rect[2] - vx), int(rect[3] - vy))
        if rg and a.u.SetWindowRgn(self.S, rg, True):  # the system owns rg from here
            self.cover = tuple(rect)
            if self.cur is not None:
                cx, cy = int((rect[0] + rect[2]) / 2 - vx), int((rect[1] + rect[3]) / 2 - vy)
                self.cur["input"] = {"cover": list(rect), "hit": int(a.u.SendMessageW(self.S, 0x0084, 0, ((cy & 0xFFFF) << 16) | (cx & 0xFFFF))),
                                     "eats": int(a.u.SendMessageW(self.S, 0x0021, 0, 0)) == 4,
                                     "clickThrough": bool(a.u.GetWindowLongPtrW(self.S, -20) & 0x20)}
        elif rg:
            a.g.DeleteObject(rg)

    def _loop_once(self, a, c, msg) -> bool:
        if True:
            if self.run is not None or self.hand is not None:
                while a.u.PeekMessageW(c.byref(msg), None, 0, 0, 1):  # PM_REMOVE
                    if msg.message == 0x0012:
                        return False
                    self._dispatch(msg)
                self._drain()
                try:
                    self._frame()
                except Exception as exc:  # noqa: BLE001  never leave a stage on screen
                    self._failed("frame", exc)
                    self._abort("error")
                return True
            r = a.u.GetMessageW(c.byref(msg), None, 0, 0)
            if r <= 0:
                return False
            self._dispatch(msg)
            self._drain()
            return True

    def _dispatch(self, msg):
        a = _api()
        if msg.hWnd or msg.message != self.WM_CALL:
            a.u.TranslateMessage(a.ctypes.byref(msg))
            a.u.DispatchMessageW(a.ctypes.byref(msg))

    def _drain(self):
        while self.calls:
            fn, ev, box = self.calls.popleft()
            with self._cl:
                gone = box.get("gone")
                box["started"] = True
            if gone:  # the caller gave up waiting: never run it late (it would act on a newer state)
                ev.set()
                continue
            try:
                box["v"] = fn()
            except Exception as exc:  # noqa: BLE001
                box["e"] = exc
            ev.set()

    def _call(self, fn, timeout: float = 0.25):
        """Run fn on the stage thread, between two compositions, and wait for it. On a timeout it never runs."""
        ev, box = threading.Event(), {}
        self.calls.append((fn, ev, box))
        _api().u.PostThreadMessageW(self.tid, self.WM_CALL, 0, 0)
        if not ev.wait(timeout):
            with self._cl:
                started = box.get("started")
                if not started:
                    box["gone"] = True
            if not started:
                raise TimeoutError("stage thread busy")
            ev.wait()  # already running on the stage thread: it ends within a composition
        if "e" in box:
            raise box["e"]
        return box.get("v")

    def _wake(self):
        if self.tid:
            _api().u.PostThreadMessageW(self.tid, self.WM_CALL, 0, 0)

    def _thumb(self, th, rect, opacity: float):
        """Show a thumbnail on screen rect (screen pixels) at opacity 0..255, or hide it (rect None or opacity 0)."""
        a = _api()
        p = a.TNP()
        p.dwFlags = 0x1 | 0x4 | 0x8 | 0x10  # RECTDESTINATION | OPACITY | VISIBLE | SOURCECLIENTAREAONLY
        p.fSourceClientAreaOnly = 1
        op = max(0, min(255, int(round(opacity))))
        if rect is None or op <= 0:
            p.fVisible, p.rcDestination = 0, a.W.RECT(0, 0, 1, 1)
        else:
            vx, vy = self.vs[0], self.vs[1]
            p.rcDestination = a.W.RECT(rect[0] - vx, rect[1] - vy, rect[2] - vx, rect[3] - vy)
            p.opacity, p.fVisible = op, 1
        return a.d.DwmUpdateThumbnailProperties(th, a.ctypes.byref(p))

    def _set_pic(self, win, pic: Picture | None):
        """Put a picture into a picture window (stage thread) and paint it now."""
        a = _api()
        slot = self.pics[int(win)]
        if slot[1] is not None and slot[1] is not pic:
            a.g.SelectObject(slot[0], a.g.GetStockObject(21))  # DEFAULT_BITMAP: unselect before freeing
            slot[1].free()
        slot[1] = pic
        if pic is None:
            a.u.SetWindowPos(win, None, 0, 0, 1, 1, 0x0002 | 0x0004 | 0x0010)
            return
        a.g.SelectObject(slot[0], pic.bmp)
        a.u.SetWindowPos(win, None, 0, 0, pic.w, pic.h, 0x0002 | 0x0004 | 0x0010)  # NOMOVE | NOZORDER | NOACTIVATE
        a.u.RedrawWindow(win, None, None, 0x0001 | 0x0100)  # RDW_INVALIDATE | RDW_UPDATENOW

    def _show(self, on: bool):
        a = _api()
        if on:
            x0, y0, x1, y1 = self.vs
            # HWND_TOPMOST, above the taskbar and a full-screen app; SHOWWINDOW | NOACTIVATE | NOOWNERZORDER
            a.u.SetWindowPos(self.S, -1, x0, y0, x1 - x0, y1 - y0, 0x0040 | 0x0010 | 0x0200)
        else:
            a.u.SetWindowPos(self.S, None, 0, 0, 0, 0, 0x0080 | 0x0001 | 0x0002 | 0x0004 | 0x0010)  # HIDEWINDOW
        self.shown = on

    def _ev(self, name: str, **kw):
        if self.cur is not None:
            self.cur["ev"].append([name, round(time.time() * 1000, 1), *([kw] if kw else [])])

    def _readback(self, rect) -> dict:
        """The self-test's proof that the stage shows a picture on rect: PrintWindow (PW_RENDERFULLCONTENT) of the stage
        returns its thumbnails, also while cloaked."""
        x0, y0, x1, y1 = self.vs
        pic, ms = snapshot(self.S, client=False, size=(x1 - x0, y1 - y0))
        if pic is None:
            return {"ok": False}
        try:
            st = pic.stats((rect[0] - x0, rect[1] - y0, rect[2] - x0, rect[3] - y0))
            st["ms"] = round(ms, 1)
            st["ok"] = not st["blank"]
            return st
        finally:
            pic.free()

    def _frame(self):
        """One composition of a run, then DwmFlush (the pace is the display's own: no sleeps). The run's state is
        changed only here, inside the lock; the wait for the composition is outside it."""
        t0 = time.perf_counter()
        with self.lock:
            flush = self._frame_locked(t0)
            cur = self.cur if (self.run is not None and self.run.phase == "morph") else None
        t1 = time.perf_counter()
        if flush:
            _api().d.DwmFlush()
        if cur is not None:  # the pace breakdown: our own code against the wait for the composition
            cur.setdefault("steps", []).append([round((t1 - t0) * 1000, 3), round((time.perf_counter() - t1) * 1000, 3)])

    def _frame_locked(self, now: float) -> bool:
        a = _api()
        if self.hand is not None:  # waiting for the uncloak, then HAND_FLUSHES compositions, then the stage goes
            seq, since = self.hand
            if self.handed_at is not None:
                self.hand_flushes += 1
                if self.hand_flushes > HAND_FLUSHES:
                    over = False
                    try:
                        over = bool(self.taskbar_over())
                    except Exception as exc:  # noqa: BLE001
                        self._failed("taskbar", exc)
                    if over and self.hand_flushes <= HAND_FLUSHES + 8:  # a few more frames for the taskbar, under the stage
                        self._ev("taskbarOver")
                    else:
                        self._finish("handed", taskbar_over=over)
                        return False
            elif (now - since) * 1000 > HAND_LIMIT_MS:
                # the UI thread did not take the hand-over (busy): the real window is shown before the picture goes
                self._note("hand-over", f"the window was not shown within {HAND_LIMIT_MS} ms")
                self._reveal(seq, "hand-timeout")
                self._finish("hand-timeout")
                return False
            return True
        r = self.run
        if r is None:
            return False
        if r.wants_picture() and not r.snapping:
            r.snapping = True  # taken on a helper thread, so the morph keeps every composition (PrintWindow: 5-30 ms)
            threading.Thread(target=self._snap_new, args=(r,), name="stage-snap", daemon=True).start()
        done = r.snapped
        if done is not None and r.ready_at is None and self.run is r:
            ok, info = done
            r.ready_at = ((now - r.t0) * 1000) if r.t0 is not None else 0.0
            r.have_new = ok
            self._ev("newPicture", **info)
        st = r.step(now)
        if r.ready_seen is not None and r.ready_at is None:
            r.ready_flushes += 1
        if r.phase == "morph":
            if r.r1:  # the stage covers (and takes clicks on) the old and the new rect
                self._set_cover(union_rect(self.cover, r.r1))
            self._thumb(self.T_old, st["rect"], 255)
            self._thumb(self.T_new, st["rect"] if r.have_new else None, 255 * st["a"])
            if self.cur is not None:
                self.cur["frames"].append([round(time.time() * 1000, 2), round(st.get("t", 0), 2), *st["rect"], round(st["a"], 3)])
        if st["done"] or st["late"]:
            # the new picture (or, without one, the old) on exactly the new rect at scale 1, then the hand-over
            end = r.r1 or r.cur
            if r.have_new:
                self._thumb(self.T_new, end, 255)
                self._thumb(self.T_old, None, 0)
            else:
                self._thumb(self.T_old, end, 255)
                self._thumb(self.T_new, None, 0)
            a.d.DwmFlush()
            if self.cur is not None:
                self.cur["handRect"] = list(end)
                self.cur["handWith"] = "new" if r.have_new else "old"
                self.cur["handT"] = round(st.get("t", 0), 1)
                if self.check_pixels:
                    self.cur["handPixels"] = self._readback(end)
            self._ev("handOver", late=st["late"])
            self.hand, self.handed_at, self.hand_flushes = (r.seq, time.perf_counter()), None, 0
            self.run = None
            try:
                self.on_end(r.seq)
            except Exception as exc:  # noqa: BLE001
                self._failed("on_end", exc)
            return False
        return True

    def _reveal(self, seq: int, why: str) -> None:
        if self.reveal is not None:
            try:
                self.reveal(seq, why)
            except Exception as exc:  # noqa: BLE001
                self._failed("reveal", exc)

    def _snap_new(self, r: Run):
        """Helper thread: the picture of the app at its new size into P_new (drawn straight into its window), then
        r.snapped tells the stage thread. Never waits on the UI thread; waits at most a frame for the stage thread."""
        a = _api()
        info: dict = {}
        ok = False
        gen = r.seq
        try:
            pic, ms = snapshot(self.app)
            st = pic.stats() if pic else {"blank": True}
            info = {"ms": round(ms, 1), "distinct": st.get("distinct"), "size": [pic.w, pic.h] if pic else None}
            ok = bool(pic) and not st["blank"] and r.r1 is not None and (pic.w, pic.h) == (r.r1[2] - r.r1[0], r.r1[3] - r.r1[1])
            if ok and self.run is r and r.seq == gen:
                win = self.P_new
                slot = self.pics.get(int(win))
                if slot is None:  # the stage was taken down meanwhile
                    pic.free()
                    raise _Gone("no stage")
                lock, state = threading.Lock(), {"put": False, "dead": False}

                def put():
                    with lock:  # a stage thread that comes to this too late finds the picture given up
                        if state["dead"]:
                            return
                        state["put"] = True
                    if slot[1] is not None:
                        a.g.SelectObject(slot[0], a.g.GetStockObject(21))
                        slot[1].free()
                    slot[1] = pic
                    a.g.SelectObject(slot[0], pic.bmp)
                    a.u.SetWindowPos(win, None, 0, 0, pic.w, pic.h, 0x0002 | 0x0004 | 0x0010)
                try:
                    self._call(put, 0.5)
                except Exception:
                    with lock:
                        state["dead"] = not state["put"]
                    if state["dead"]:
                        pic.free()
                    raise
                dc = a.u.GetDC(win)
                try:
                    t = time.perf_counter()
                    a.g.BitBlt(dc, 0, 0, pic.w, pic.h, slot[0], 0, 0, 0x00CC0020)
                    info["blitMs"] = round((time.perf_counter() - t) * 1000, 1)
                finally:
                    a.u.ReleaseDC(win, dc)
            elif pic:
                pic.free()
                ok = False
        except _Gone as exc:
            info["error"] = str(exc)
            ok = False
        except Exception as exc:  # noqa: BLE001
            info["error"] = f"{type(exc).__name__}: {exc}"
            self._note("new picture", exc)
            ok = False
        info["ok"] = ok
        if r.seq == gen:
            r.snapped = (ok, info)
        self._wake()

    def _finish(self, why: str, **kw):
        a = _api()
        self._thumb(self.T_old, None, 0)
        self._thumb(self.T_new, None, 0)
        self._show(False)
        self._set_pic(self.P_old, None)
        self._set_pic(self.P_new, None)
        if self.app:
            a.d.DwmSetWindowAttribute(self.app, 3, a.ctypes.byref(a.ctypes.c_int(0)), 4)  # DWM's own transitions back
        if self.cur is not None:
            self._ev("gone", why=why, **kw)
            self.cur["end"] = why
            self.cur["taskbarOverAtEnd"] = kw.get("taskbar_over")
            self.log.append(self.cur)
            self.cur = None
        self.run, self.hand, self.handed_at = None, None, None

    def _abort(self, why: str):
        """Last resort: the real window is shown (the window's reveal) and the stage goes, whatever state it is in."""
        if self.run is not None and self.hand is None:
            seq = self.run.seq
            self.hand, self.handed_at, self.hand_flushes = (seq, time.perf_counter()), None, 0
            self.run = None
            self._ev("abort", why=why)
            try:
                self.on_end(seq)  # the window reveals; handed() follows
            except Exception as exc:  # noqa: BLE001
                self._failed("on_end", exc)
                self._finish(why)
            return
        self._finish(why)

    def _swap(self):
        """The new picture becomes the old one (what is on screen keeps its place in the thumbnails' order)."""
        self.P_old, self.P_new = self.P_new, self.P_old
        self.T_old, self.T_new = self.T_new, self.T_old

    # ---- called from suitewin.py
    def begin(self, app: int, seq: int, why: str) -> bool | None:
        """UI thread, just before the cloak. Fresh: picture of the app now, stage up on the old rect, one composition.
        During a run: re-aim it (no waiting). False: no stage (the cloak alone). None: there was no picture of the app; the
        caller tries again, or says so with no_picture()."""
        if not self.ok:
            return False
        self.app = app
        anim = anim_settings()["clientArea"]
        self._pass_on()

        def again():
            """Stage thread, between compositions: a click during a run (or its hand-over) re-aims it. Never while a
            composition is drawn or the stage is going away, so the pictures it goes on from are still there."""
            with self.lock:
                r, now = self.run, time.perf_counter()
                if r is None and self.hand is None:
                    return False
                if r is None:  # handing over the previous switch: go on from the hand-over picture
                    prev = tuple(self.cur["handRect"]) if self.cur and self.cur.get("handRect") else client_rect(app)
                    if self.cur is not None and self.cur.get("handWith") == "new":
                        self._swap()
                    self.run = Run(seq, prev, anim, now)
                    self.hand, self.handed_at, self.hand_flushes = None, None, 0
                    if prev:
                        self._set_cover(union_rect(self.cover, prev))
                else:
                    if r.have_new and r.a >= 0.5:  # most of what is seen is the new picture: it carries on
                        self._swap()
                    r.retarget(seq, r.cur, now)
                    r.anim = anim
                if self.cur is not None:
                    self._ev("retarget", seq=seq, why=why)
                    self.cur["seqs"].append(seq)
                return True
        if self.run is not None or self.hand is not None:
            try:
                if self._call(again):
                    return True
            except Exception as exc:  # noqa: BLE001  the stage thread is stuck: the cloak alone
                self._failed("second click", exc)
                return False
        r0 = client_rect(app)
        pic, ms = snapshot(app)
        if pic is None or r0 is None:
            self.missing = ("Windows gave none", "")
            return None
        st = pic.stats()
        want = (r0[2] - r0[0], r0[3] - r0[1])
        if st["blank"] or (pic.w, pic.h) != want:
            pic.free()
            self.missing = ("it was blank" if st["blank"] else "it had another size", f" ({pic.w} x {pic.h}, the window {want[0]} x {want[1]})")
            self.log.append({"seq": seq, "why": why, "end": "blank-snapshot", "snapMs": round(ms, 1), "snap": st})
            return None
        a = _api()

        def up():
            with self.lock:
                return up_locked()

        def up_locked():
            if self.run is not None or self.hand is not None:  # a run started in between (never from the UI thread)
                pic.free()
                return False
            vs = self._vscreen()  # a monitor added or the resolution changed since the last switch
            if vs != self.vs:
                self.vs, self.cover = vs, None
                for h in (self.P_old, self.P_new):
                    a.u.SetWindowPos(h, None, vs[0], vs[1], 0, 0, 0x0001 | 0x0004 | 0x0010)  # NOSIZE | NOZORDER | NOACTIVATE
            self.cur = {"seq": seq, "seqs": [seq], "why": why, "r0": list(r0), "anim": anim, "snapMs": round(ms, 1), "snap": st,
                        "ev": [], "frames": [], "dur": DUR_MS, "vs": list(self.vs)}
            self.cover = None
            self._set_cover(r0)  # before the stage shows: it never covers more than the app's rects
            self._set_pic(self.P_old, pic)
            self._thumb(self.T_new, None, 0)
            self._thumb(self.T_old, r0, 255)
            self._show(True)
            a.d.DwmFlush()  # the stage covers the app before the cloak
            a.d.DwmSetWindowAttribute(app, 3, a.ctypes.byref(a.ctypes.c_int(1)), 4)  # no DWM transition under ours
            self._ev("stage")
            self.run = Run(seq, r0, anim)
            return True
        try:
            if not self._call(up):
                return False
        except Exception as exc:  # noqa: BLE001
            self._failed("begin", exc)
            try:
                self._call(lambda: self._finish("begin-failed"), 0.5)
            except Exception as exc2:  # noqa: BLE001
                self._failed("putting the stage away", exc2)
            return False
        return True

    def no_picture(self) -> None:
        """The window is there and begin() found no picture of it: a line in the app's log."""
        self._note("old picture", *self.missing)

    def moved(self, seq: int, r1) -> None:
        """UI thread: the switch has given the window its new size (r1, client rect in screen pixels)."""
        with self.lock:
            r = self.run
            if r is not None and r.seq == seq and r1:
                r.moved(r1, time.perf_counter())
                if self.cur is not None:
                    self.cur["r1"] = list(r1)
                    self._ev("moved")
        self._wake()

    def ready(self, seq: int) -> bool:
        """Any thread: the page has drawn a frame at the new size. True when a run of this seq takes it."""
        with self.lock:
            r = self.run
            if r is None and self.hand is not None and self.hand[0] == seq:
                return True  # already handing over (the page asks again while still cloaked): the stage reveals it
            if r is None or r.seq != seq or r.t0 is None:
                return False
            if r.ready_seen is None:
                r.ready(time.perf_counter())
                self._ev("ready")
            return True

    def engaged(self, seq: int) -> bool:
        r, h = self.run, self.hand
        return bool((r is not None and r.seq == seq) or (h is not None and h[0] == seq))

    def handed(self, seq: int) -> None:
        """UI thread: the real window is uncloaked (and the taskbar dealt with); the stage goes after HAND_FLUSHES."""
        with self.lock:
            h = self.hand
            if h is not None and h[0] == seq and self.handed_at is None:
                self.handed_at = time.perf_counter()
                self._ev("handed")
        self._wake()

    def revealed(self, seq: int, why: str) -> None:
        """Any thread: the window was shown by itself (its timer): the stage goes two compositions later."""
        if why == "stage":
            return
        with self.lock:
            r = self.run
            if r is not None and r.seq == seq:
                self.run = None
                self.hand, self.handed_at, self.hand_flushes = (seq, time.perf_counter()), time.perf_counter(), 0
                self._ev("revealedBy", why=why)
        self._wake()

    def showing(self) -> bool:
        """The stage shows a picture of the app right now (logical, for the self-test's hole timeline)."""
        return bool(self.shown)

    def report(self) -> dict:
        return {"ok": self.ok, "error": self.error, "hidden": self.hidden, "dur": DUR_MS, "ease": _TOK["ease"],
                "runs": list(self.log), "active": self.run is not None or self.hand is not None}

    def cancel(self, why: str) -> bool:
        """UI thread: the stage goes now, whatever state it is in (minimize or close during a morph).
        The real window is shown first. True when a run or hand-over was ended."""
        if not (self.ok and self.tid) or (self.run is None and self.hand is None and not self.shown):
            return False

        def end():
            with self.lock:
                busy = self.run is not None or self.hand is not None or self.shown
                if busy:
                    self._ev("cancel", why=why)
                    self._finish(why)
                return busy
        try:
            return bool(self._call(end, 0.3))
        except Exception as exc:  # noqa: BLE001
            self._failed("putting the stage away", exc)
            return False

    def close(self) -> None:
        """The app's window is going away: the stage goes first (never a picture left on screen), then its thread.
        Returns when Windows has ended that thread: Python may shut down next, and a window that is still there then calls
        code that was freed (the program ends with 0xC000041D). Python's own join returns a moment too early for that."""
        self.cancel("closed")
        if not self.tid:
            return
        a = _api()
        a.u.PostThreadMessageW(self.tid, 0x0012, 0, 0)
        thread, self.thread = self.thread, None
        if thread:
            if a.k.GetCurrentThreadId() != self.tid and a.k.WaitForSingleObject(thread, int(THREAD_LIMIT * 1000)):
                self._note("closing", f"its thread had not ended after {THREAD_LIMIT} s")
            a.k.CloseHandle(thread)


def enabled() -> bool:
    """SUITE_STAGE=0 turns the stage off (the cloak alone)."""
    return os.environ.get("SUITE_STAGE", "1") != "0"
