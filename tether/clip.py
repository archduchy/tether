"""Text onto the clipboard. A secret one is marked so that Windows keeps it out of the clipboard history (Win+V) and out
of the cloud clipboard."""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes as W

_u = ctypes.WinDLL("user32", use_last_error=True)
_k = ctypes.WinDLL("kernel32", use_last_error=True)
_vp = ctypes.c_void_p
for _d, _n, _a, _r in (
        (_u, "OpenClipboard", [W.HWND], W.BOOL), (_u, "CloseClipboard", [], W.BOOL), (_u, "EmptyClipboard", [], W.BOOL),
        (_u, "SetClipboardData", [W.UINT, _vp], _vp), (_u, "RegisterClipboardFormatW", [W.LPCWSTR], W.UINT),
        (_u, "CreateWindowExW", [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, *[ctypes.c_int] * 4, W.HWND, _vp, _vp, _vp], W.HWND),
        (_u, "DestroyWindow", [W.HWND], W.BOOL), (_k, "GlobalAlloc", [W.UINT, ctypes.c_size_t], _vp), (_k, "GlobalLock", [_vp], _vp),
        (_k, "GlobalUnlock", [_vp], W.BOOL), (_k, "GlobalFree", [_vp], _vp)):
    getattr(_d, _n).argtypes, getattr(_d, _n).restype = _a, _r
PRIVATE = ("ExcludeClipboardContentFromMonitorProcessing", "CanIncludeInClipboardHistory", "CanUploadToCloudClipboard")


def put(text: str, secret: bool) -> bool:
    """The clipboard belongs to the window that opened it. The one on the screen is another program's (Electron), so an unseen
    one of our own, in this thread, stands in for it."""
    hwnd = _u.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, W.HWND(-3), None, None, None)  # -3: HWND_MESSAGE, never on the screen
    if not hwnd:
        return False
    try:
        return _put(text, secret, hwnd)
    finally:
        _u.DestroyWindow(hwnd)


def _put(text: str, secret: bool, hwnd: int) -> bool:
    for _ in range(10):  # another program may have it open for a moment
        if _u.OpenClipboard(hwnd):
            break
        time.sleep(0.05)
    else:
        return False
    try:
        if not _u.EmptyClipboard():
            return False
        # the marks first: without them a secret isn't put there at all
        if secret and not all(_give(_u.RegisterClipboardFormatW(name), bytes(4)) for name in PRIVATE):  # DWORD 0 = no
            _u.EmptyClipboard()
            return False
        return _give(13, text.encode("utf-16-le") + b"\0\0")  # CF_UNICODETEXT
    finally:
        _u.CloseClipboard()


def _give(kind: int, data: bytes) -> bool:
    h = _k.GlobalAlloc(0x0002, len(data)) if kind else None  # GMEM_MOVEABLE
    if not h:
        return False
    p = _k.GlobalLock(h)
    if p:
        ctypes.memmove(p, data, len(data))
        _k.GlobalUnlock(h)
        if _u.SetClipboardData(kind, h):
            return True  # the clipboard owns it now
    _k.GlobalFree(h)
    return False
