"""Windows' own messages: "a phone is connected", and "Tether is on" when Windows has started it. They come whether the
window is open, put away or not there at all, and nothing in Tether switches them off.

Each one is an icon beside the clock with a text, there for as long as the text is, on a thread of its own."""
from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes as W
from pathlib import Path

from .about import ICON_PHONE, NAME, ROOT

CONNECTED = "A phone is connected to this PC."
STARTED = f"{NAME} is on. Phones with your code can see and control this PC."
GAP = 5        # seconds: a phone that is back sooner was never really away
SECONDS = 20   # so long an icon stays at most; Windows takes the text away sooner
MOST = 5       # open at once: a phone that comes and goes all the time doesn't fill the taskbar
PATIENCE = 60  # right after signing in there is no taskbar yet: so long it keeps trying

WM_ICON, WM_TIMER, WM_DESTROY, WM_CLOSE = 0x8001, 0x0113, 0x0002, 0x0010
SHOWN_OVER = (0x0403, 0x0404)  # NIN_BALLOONHIDE, NIN_BALLOONTIMEOUT
CLICKED = (0x0405, 0x0202)     # NIN_BALLOONUSERCLICK, WM_LBUTTONUP on the icon

_lp = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(_lp, W.HWND, W.UINT, ctypes.c_size_t, _lp)


class WNDCLASS(ctypes.Structure):
    _fields_ = [("style", W.UINT), ("proc", WNDPROC), ("extra", ctypes.c_int), ("more", ctypes.c_int), ("instance", W.HINSTANCE),
                ("icon", W.HICON), ("cursor", W.HANDLE), ("brush", W.HBRUSH), ("menu", W.LPCWSTR), ("name", W.LPCWSTR)]


class NOTIFYICONDATA(ctypes.Structure):
    _fields_ = [("size", W.DWORD), ("hwnd", W.HWND), ("id", W.UINT), ("flags", W.UINT), ("message", W.UINT), ("icon", W.HICON),
                ("tip", W.WCHAR * 128), ("state", W.DWORD), ("mask", W.DWORD), ("info", W.WCHAR * 256), ("version", W.UINT),
                ("title", W.WCHAR * 64), ("info_flags", W.DWORD), ("guid", ctypes.c_byte * 16), ("big_icon", W.HICON)]


def _library():
    u, s, k = (ctypes.WinDLL(n, use_last_error=True) for n in ("user32", "shell32", "kernel32"))
    for f, args, back in (
            (u.DefWindowProcW, [W.HWND, W.UINT, ctypes.c_size_t, _lp], _lp), (u.RegisterClassW, [ctypes.POINTER(WNDCLASS)], W.ATOM),
            (u.CreateWindowExW, [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD] + [ctypes.c_int] * 4 + [W.HWND, W.HANDLE, W.HINSTANCE, ctypes.c_void_p], W.HWND),
            (u.DestroyWindow, [W.HWND], W.BOOL), (u.PostMessageW, [W.HWND, W.UINT, ctypes.c_size_t, _lp], W.BOOL), (u.SetTimer, [W.HWND, ctypes.c_size_t, W.UINT, ctypes.c_void_p], ctypes.c_size_t),
            (u.GetMessageW, [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT], ctypes.c_int), (u.DispatchMessageW, [ctypes.POINTER(W.MSG)], _lp),
            (u.PostQuitMessage, [ctypes.c_int], None), (u.LoadImageW, [W.HINSTANCE, W.LPCWSTR, W.UINT, ctypes.c_int, ctypes.c_int, W.UINT], W.HANDLE),
            (u.DestroyIcon, [W.HICON], W.BOOL), (u.UnregisterClassW, [W.LPCWSTR, W.HINSTANCE], W.BOOL),
            (s.Shell_NotifyIconW, [W.DWORD, ctypes.POINTER(NOTIFYICONDATA)], W.BOOL), (k.GetModuleHandleW, [W.LPCWSTR], W.HMODULE)):
        f.argtypes, f.restype = args, back
    return u, s, k


class Messages:
    'click:'

    def __init__(self, log=print, click=lambda: None, icon: Path = ROOT / ICON_PHONE, title: str = NAME):
        self.log, self.click, self.icon, self.title = log, click, icon, title
        self.count, self.open, self.lock = 0, {}, threading.Lock()  # open: window -> its thread
        self.under_way, self.skipped = 0, False

    def close(self) -> None:
        """The program ends: no icon stays behind."""
        with self.lock:
            there = dict(self.open)
        for hwnd in there:
            _library()[0].PostMessageW(hwnd, WM_CLOSE, 0, 0)
        for thread in there.values():
            thread.join(1)

    def show(self, text: str) -> None:
        """From any thread, waits for nothing. With MOST of them open this one is left out; the log says so the first time."""
        with self.lock:
            full, first = self.under_way >= MOST, not self.skipped
            if full:
                self.skipped = True
            else:
                self.count += 1
                self.under_way += 1
            number = self.count
        if not full:
            threading.Thread(target=self._safely, args=(text, number), name="message", daemon=True).start()
        elif first:
            self.log(f"{MOST} messages are open already, so more of them are left out until some are gone")

    def _safely(self, text: str, number: int) -> None:
        try:
            self._show(text, number)
        except Exception as e:
            self.log(f"Windows didn't show the message \"{text}\" ({type(e).__name__}: {e})")
        finally:
            with self.lock:
                self.under_way -= 1

    def _show(self, text: str, number: int) -> None:
        u, s, k = _library()
        clicked = []

        def proc(hwnd, message, wparam, lparam):
            if message == WM_ICON:
                what = lparam & 0xFFFF
                if what in CLICKED:
                    clicked.append(True)
                if what in CLICKED or what in SHOWN_OVER:
                    u.DestroyWindow(hwnd)
                return 0
            if message in (WM_TIMER, WM_CLOSE):
                u.DestroyWindow(hwnd)
                return 0
            if message == WM_DESTROY:
                u.PostQuitMessage(0)
                return 0
            return u.DefWindowProcW(hwnd, message, wparam, lparam)

        name, here = f"{NAME}Message{os.getpid()}.{id(self)}.{number}", k.GetModuleHandleW(None)
        keep = WNDPROC(proc)  # Windows calls it: it has to outlive the window
        if not u.RegisterClassW(ctypes.byref(WNDCLASS(proc=keep, instance=here, name=name))):
            raise ctypes.WinError(ctypes.get_last_error())
        small = large = hwnd = mine = None
        d = NOTIFYICONDATA(size=ctypes.sizeof(NOTIFYICONDATA), id=1)
        added = False
        try:
            hwnd = u.CreateWindowExW(0, name, self.title, 0, 0, 0, 0, 0, None, None, here, None)
            if not hwnd:
                raise ctypes.WinError(ctypes.get_last_error())
            mine = hwnd
            with self.lock:
                self.open[mine] = threading.current_thread()
            small, large = (u.LoadImageW(None, str(self.icon), 1, n, n, 0x10) for n in (16, 32))  # IMAGE_ICON, LR_LOADFROMFILE
            d.hwnd, d.message, d.icon, d.big_icon = hwnd, WM_ICON, small, large
            d.tip, d.title, d.info = self.title, self.title, text
            d.flags = 0x1 | 0x2 | 0x4 | 0x10       # NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO
            d.info_flags = 0x4 | 0x10 | 0x20 if large else 0x1 | 0x10  # NIIF_USER, NIIF_NOSOUND, NIIF_LARGE_ICON; or NIIF_INFO
            end = time.monotonic() + PATIENCE
            while not (added := bool(s.Shell_NotifyIconW(0, ctypes.byref(d)))):  # NIM_ADD
                if time.monotonic() > end:
                    raise OSError("there is no taskbar to show it")
                time.sleep(1)
            u.SetTimer(hwnd, 1, SECONDS * 1000, None)
            m = W.MSG()
            while u.GetMessageW(ctypes.byref(m), None, 0, 0) > 0:
                u.DispatchMessageW(ctypes.byref(m))
            hwnd = None  # WM_DESTROY has come
        finally:
            if added:
                s.Shell_NotifyIconW(2, ctypes.byref(d))  # NIM_DELETE
            with self.lock:
                self.open.pop(mine, None)
            if hwnd:
                u.DestroyWindow(hwnd)
            u.UnregisterClassW(name, here)
            for i in (small, large):
                if i:
                    u.DestroyIcon(i)
        if clicked:
            self.click()
