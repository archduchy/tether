'PhoneRemote:'
import argparse
import asyncio
import atexit
import base64
import contextlib
import ctypes
import datetime
import ctypes.wintypes as wt
import hashlib
import hmac
import io
import ipaddress
import json
import logging
import math
import mimetypes
import os
import platform
import re
import secrets
import socket
import ssl
import struct
import sys
import tempfile
import threading
import time
import traceback
import warnings
import zlib
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import aclosing
from fractions import Fraction
from pathlib import Path
from urllib.parse import urlparse

import pc_tools
import taste
from pc_tools import PcError
from tether import consent, message

# Physical pixels everywhere, so capture and mouse coordinates agree on scaled (125%, 150%) displays.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception as e:
    print(f"[!] per-screen scaling isn't available ({type(e).__name__})", file=sys.stderr)
    ctypes.windll.user32.SetProcessDPIAware()

NEEDS_SETUP = 3  # exit code: a library is missing. "Start PhoneRemote.bat" installs them and starts again.
MISSING = []     # optional libraries that aren't installed (PhoneRemote still runs, with less)
SAID = set()     # what say_once has printed in this run


def say_once(text):
    """Prints a line the first time only: for what can go wrong many times a second."""
    if text not in SAID:
        SAID.add(text)
        print(text)


def not_loaded(name, e):
    """An optional library that can't be used: it isn't there, or it is and doesn't load."""
    if isinstance(e, ModuleNotFoundError):
        MISSING.append(name)
    else:
        print(f"[!] {name} couldn't be loaded ({type(e).__name__}: {e})")


def _own_process(function, *args):
    """A kernel32 call about this process itself. True if Windows did it."""
    k = ctypes.WinDLL("kernel32")
    k.GetCurrentProcess.restype = wt.HANDLE
    return bool(getattr(k, function)(wt.HANDLE(k.GetCurrentProcess()), *args))


# ---------------------------------------------------------------- the PC window's pipe (--window)
class Outlet:
    """Writes to a pipe from a thread of its own: a reader that is slow, stuck or gone never holds anything up here."""
    MOST = 2000  # pieces waiting; what comes after that is dropped until there is room

    def __init__(self, fd):
        self.fd, self.waiting, self.count = fd, {}, 0
        self.busy = self.broken = False
        self.changed = threading.Condition()
        threading.Thread(target=self._write, daemon=True).start()

    def put(self, data, key=None):
        """`key`: replaces what is still waiting under the same one, so the reader only gets the latest."""
        with self.changed:
            if self.broken:
                return
            self.count += 1
            key = key or self.count
            self.waiting.pop(key, None)
            if len(self.waiting) < self.MOST:
                self.waiting[key] = data
            self.changed.notify_all()

    def _write(self):
        while True:
            with self.changed:
                self.busy = False
                self.changed.notify_all()
                self.changed.wait_for(lambda: self.waiting)
                self.busy = True
                data = self.waiting.pop(next(iter(self.waiting)))
            try:
                while data:
                    data = data[os.write(self.fd, data):]
            except OSError:  # nobody reads it any more
                with self.changed:
                    self.broken = True
                    self.waiting.clear()
                    self.changed.notify_all()
                return

    def flush(self, seconds):
        with self.changed:
            self.changed.wait_for(lambda: self.broken or not (self.waiting or self.busy), seconds)


class LogLines(io.TextIOBase):
    """Takes the place of stdout and stderr: whole lines, through an Outlet."""

    def __init__(self, outlet):
        # An RLock, and nothing handed on while it is held: Python may clear away an object in the middle of write(), and
        # if that prints something, write() is called again by the same thread.
        self.outlet, self.part, self.lock = outlet, "", threading.RLock()

    def writable(self):
        return True

    def write(self, text):
        with self.lock:
            lines, end, self.part = (self.part + text).rpartition("\n")
        if end:
            self.outlet.put((lines + end).encode("utf-8", "replace"))
        return len(text)


class Pipe:
    """The PC window's end of this process (docs/window-design.md): JSON lines out on what was stdout, JSON lines in on
    stdin. Everything printed goes to stderr, which the window writes to a file, so the PIN and the key are never
    printed in this mode. The window gone (end of file) or "stop" ends this process, whatever state it is in."""
    LAST_CALL = 3  # seconds after "stop" or the end of stdin: then it ends the hard way

    def __init__(self):
        # Descriptors of its own. What stays at 0 and 1 is for libraries and for programs started from here: a program
        # that inherits a pipe on which a read is waiting hangs at its start.
        self.source, out = os.dup(0), os.dup(1)
        nothing = os.open(os.devnull, os.O_RDONLY)
        os.dup2(nothing, 0)
        os.close(nothing)
        os.dup2(2, 1)
        self.out, self.log = Outlet(out), Outlet(2)
        sys.stdout = sys.stderr = LogLines(self.log)
        sys.excepthook = self._crashed
        self.release = lambda: None  # lets go of every held mouse button, once there can be one
        self.loop = self.asked = self.stopped = None  # set by serve()
        self.ending = False
        threading.Thread(target=self._read, daemon=True).start()

    def send(self, t, **fields):
        self.out.put(json.dumps({"t": t, **fields}).encode() + b"\n", key=t)

    def serve(self, loop, asked, stopped):
        """From now on the event loop deals with what the window asks for."""
        self.asked, self.stopped, self.loop = asked, stopped, loop

    def _read(self):
        rest, skip = b"", False
        while True:
            try:
                got = os.read(self.source, 65536)
            except OSError as e:
                print(f"[!] the window can't be heard any more ({type(e).__name__})", file=sys.stderr)
                got = b""
            if not got:
                break
            *lines, rest = (rest + got).split(b"\n")
            for line in lines:
                if not skip:  # else the rest of a line that was too long
                    self._line(line)
                skip = False
            if len(rest) > 4096:
                rest, skip = b"", True
        self.stop()

    def _line(self, line):
        try:
            m = json.loads(line)
            do = m["do"]
        except (ValueError, KeyError, TypeError, RecursionError):
            print("[window] a message couldn't be used")
            return
        if do == "stop":
            self.stop()
        elif do in ("disconnect", "disconnect_all") and self.loop is not None:
            try:
                self.loop.call_soon_threadsafe(self.asked, do, m.get("id"))
            except RuntimeError:  # the loop has just ended
                pass

    def stop(self):
        if self.ending:
            return
        self.ending = True
        threading.Thread(target=self._last_call, daemon=True).start()
        try:
            if self.loop is None:  # still starting: there is nobody to say goodbye to
                self.end(0)
            self.loop.call_soon_threadsafe(self.stopped)
        except RuntimeError:
            pass

    def _last_call(self):
        time.sleep(self.LAST_CALL)
        self.end(0)

    def _crashed(self, kind, e, trace):
        traceback.print_exception(kind, e, trace)
        self.fail("other", f"Tether stopped because of an error ({kind.__name__}).")

    def fail(self, why, text, code=1):
        print(f"[!] {text}")
        self.send("fail", why=why, text=text)
        self.end(code)

    def end(self, code):
        """Ends this process now. Not the ordinary way out, which waits for every thread, stuck ones too."""
        try:
            self.release()
        finally:
            self.out.flush(0.2)
            self.log.flush(0.2)
            _own_process("TerminateProcess", wt.UINT(code))


# In full only (argparse would take "--win" too): this has to come before anything can be printed.
PIPE = Pipe() if __name__ == "__main__" and "--window" in sys.argv[1:] else None


def cant_start(why, text, code=1):
    """The start ends here, with one plain line, or with a message for the PC window."""
    if PIPE:
        PIPE.fail(why, text, code)
    if code == 1:
        sys.exit(text)
    print(text)
    sys.exit(code)


os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # else numpy reserves memory for one thread per processor
# aiohttp and soundcard ask for the Windows version as they load. Python 3.10 starts a program for that ("ver", 0.3 to 2 s
# each time); without its answer it takes the number Windows gives this process.
if hasattr(platform, "_syscmd_ver"):
    platform._syscmd_ver = lambda system="", release="", version="", supported_platforms=(): (system, release, version)
# aiohttp also reads every file type in the registry (0.2 to 0.4 s). Python's own list has all that the page's files need.
mimetypes.MimeTypes.read_windows_registry = lambda self, strict=True: None
try:
    import cv2
    import mss
    import numpy as np
    import simplejpeg
    from aiohttp import WSMsgType, web
except ImportError as e:
    cant_start("libraries", f"PhoneRemote is missing a library ({e.name or e}). Start it with 'Start PhoneRemote.bat', "
                            "which installs them.", NEEDS_SETUP)

try:
    import dxcam
except Exception as e:
    dxcam = None
    not_loaded("dxcam", e)
try:
    import av
except Exception as e:
    av = None
    not_loaded("av", e)
try:
    import soundcard
    # After the import, or soundcard's own "always show" rule would sit in front of this one.
    warnings.filterwarnings("ignore", module="soundcard")
except Exception as e:
    soundcard = None
    not_loaded("soundcard", e)
from importlib.util import find_spec
if find_spec("qrcode") is None:  # only needed for the QR code in the window; without it the address is still printed
    MISSING.append("qrcode")

ctypes.windll.winmm.timeBeginPeriod(1)  # 1 ms sleeps, so 60 fps pacing isn't stuck on the 15.6 ms Windows tick


def no_throttling():
    """Windows 11 ignores timeBeginPeriod for a program whose window is covered or minimized, which this one's always is.
    This opts out of that and of the power-saving clock speed."""
    # PROCESS_POWER_THROTTLING_STATE: version 1, control IGNORE_TIMER_RESOLUTION | EXECUTION_SPEED, both off
    state = (wt.ULONG * 3)(1, 4 | 1, 0)
    return _own_process("SetProcessInformation", 4, ctypes.byref(state), ctypes.sizeof(state))


no_throttling()
cv2.setNumThreads(4)  # more threads only spin

HERE = Path(__file__).resolve().parent
SESSION_HOURS = 12
# name: (max frame width, JPEG quality, H.264 megabits per second)
QUALITY = {"low": (960, 50, 4), "med": (1280, 65, 8), "high": (1920, 80, 16), "max": (3840, 88, 30)}
# Binary video messages start with one byte saying what follows, then four 16-bit numbers (big-endian): the left,
# top, right and bottom of the part of the screen the picture shows, where 0 is one edge and 65535 the other.
JPEG_FRAME, H264_KEY, H264_DELTA = 0, 1, 2
FULL_VIEW = (0.0, 0.0, 1.0, 1.0)  # x, y, width, height as fractions of the screen
# Time for everything about the video. time.monotonic() only moves in steps of 15.6 ms on Windows (Python 3.10), which
# made 60 pictures a second go out 5 to 28 ms apart. Sessions, lockouts and last_msg stay on time.monotonic().
clock = time.perf_counter
MIN_CROP = (320, 180)             # a zoomed-in phone never gets a smaller JPEG of the screen than this (pixels)
UNSEEN = 0.3                      # seconds after the pointer was brought to a phone's screen in which nobody can have seen it there
HELD_TIMEOUT = 6                  # seconds without a word from the phone before a held mouse button is let go
AUDIO_RATE, AUDIO_CHUNK = 48000, 960  # 20 ms chunks of 16-bit stereo

# ---------------------------------------------------------------- input (Win32 SendInput)
user32 = ctypes.windll.user32
ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


MOVE, ABSOLUTE, VIRTUALDESK, WHEEL, HWHEEL = 0x0001, 0x8000, 0x4000, 0x0800, 0x1000
BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
KEY_EXTENDED, KEY_UP, KEY_UNICODE = 0x0001, 0x0002, 0x0004

VK = {"enter": 0x0D, "backspace": 0x08, "tab": 0x09, "esc": 0x1B, "space": 0x20, "shift": 0x10,
      "ctrl": 0x11, "alt": 0x12, "printscreen": 0x2C, "pgup": 0x21, "pgdn": 0x22, "end": 0x23,
      "home": 0x24, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "insert": 0x2D,
      "delete": 0x2E, "win": 0x5B, "menu": 0x5D, "volup": 0xAF, "voldown": 0xAE, "mute": 0xAD,
      "playpause": 0xB3, "nexttrack": 0xB0, "prevtrack": 0xB1}
VK.update({f"f{i}": 0x6F + i for i in range(1, 13)})
VK.update({c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"})
EXTENDED = {"pgup", "pgdn", "end", "home", "left", "up", "right", "down", "insert", "delete",
            "win", "menu", "printscreen", "nexttrack", "prevtrack"}
user32.VkKeyScanW.argtypes, user32.VkKeyScanW.restype = [ctypes.c_wchar], ctypes.c_short


_blocked_warned = False


def _send(*inputs):
    """How many of the events Windows took: 0 while the lock screen or a UAC prompt is up."""
    global _blocked_warned
    arr = (INPUT * len(inputs))(*inputs)
    taken = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if taken == 0 and not _blocked_warned:
        _blocked_warned = True
        print("[!] Windows blocked input. An admin window (or a UAC prompt) is focused;"
              " run PhoneRemote as administrator to control those.")
    return taken


def _mouse(flags, dx=0, dy=0, data=0):
    i = INPUT(type=0)
    i.u.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)
    return i


def _key(vk=0, scan=0, flags=0):
    i = INPUT(type=1)
    i.u.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    return i


def _virtual_screen():
    return [user32.GetSystemMetrics(n) for n in (76, 77, 78, 79)]  # x, y, w, h


def cursor_pos():
    pt = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


class CURSORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("flags", wt.DWORD), ("hCursor", ctypes.c_void_p), ("ptScreenPos", wt.POINT)]


user32.GetCursorInfo.argtypes = [ctypes.POINTER(CURSORINFO)]
user32.GetCursorInfo.restype = wt.BOOL
user32.LoadCursorW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
user32.LoadCursorW.restype = ctypes.c_void_p
# Windows' standard pointers by handle, so the phone can draw the same shape (anything else shows as an arrow).
CURSOR_KINDS = {}
for _name, _id in (("arrow", 32512), ("text", 32513), ("wait", 32514), ("cross", 32515), ("nwse", 32642),
                   ("nesw", 32643), ("ew", 32644), ("ns", 32645), ("move", 32646), ("no", 32648), ("hand", 32649),
                   ("arrow", 32650)):  # 32650: arrow with a small busy ring
    _handle = user32.LoadCursorW(None, _id)
    if _handle:
        CURSOR_KINDS.setdefault(_handle, _name)


def cursor_state():
    """(x, y, shape) of the mouse pointer; shape is "none" while Windows isn't showing one (a game or video hid it)."""
    info = CURSORINFO(cbSize=ctypes.sizeof(CURSORINFO))
    if not user32.GetCursorInfo(ctypes.byref(info)):  # the lock screen or a UAC prompt is up
        return (*cursor_pos(), "none")
    kind = CURSOR_KINDS.get(info.hCursor, "arrow") if info.flags & 1 else "none"  # 1: CURSOR_SHOWING
    return info.ptScreenPos.x, info.ptScreenPos.y, kind


def move_to(x, y):
    vx, vy, vw, vh = _virtual_screen()
    x = round(min(max(x, vx), vx + vw - 1))
    y = round(min(max(y, vy), vy + vh - 1))
    # The middle of the pixel: aimed at its edge, a number that is rounded down on the way lands one pixel short, and a
    # slow trackpad move of one pixel would then go nowhere.
    nx = (2 * (x - vx) + 1) * 65536 // (2 * max(vw, 1))
    ny = (2 * (y - vy) + 1) * 65536 // (2 * max(vh, 1))
    _send(_mouse(MOVE | ABSOLUTE | VIRTUALDESK, nx, ny))


def move_rel(dx, dy):
    x, y = cursor_pos()
    move_to(x + dx, y + dy)


def button(name, down):
    """False if Windows didn't take it."""
    return _send(_mouse(BUTTONS[name][0 if down else 1])) > 0


HOLD_KEYS = ("ctrl", "shift", "alt")  # what a tap, a drag or a scroll may be made with. Win isn't: let go of alone, it opens Start
KEYS_DOWN = {}  # such a key -> how many holds of it there are: two phones may drag with Shift, and the first to end lets the other keep it
KEYS_LOCK = threading.RLock()  # pasting (send_text) runs in a thread of its own
JUST_UP = {}  # such a key -> when it was let go of last (see retry_releases)
UNRELEASED = {}  # button or key -> when to give up: Windows refused its "up", so it is sent again until it is taken
RELEASE_FOR = 60  # seconds of trying. Later than that, it would end a drag made with the PC's own mouse
LOOK_FOR = 3      # seconds after a key's "up" in which it is looked at whether it really is up
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short


def press(name):
    """Presses a button; False if Windows refused."""
    if button(name, True) is False:
        return False
    UNRELEASED.pop(name, None)  # a late "up" from before would end this new hold
    return True


def release(name):
    """Sends the "up" of a button or of one of HOLD_KEYS; False if Windows didn't take it."""
    return _send(_vk_events(name, True)) != 0 if name in HOLD_KEYS else button(name, False)


def let_go(name):
    if release(name) is False:
        UNRELEASED[name] = time.monotonic() + RELEASE_FOR


def hold_key(name):
    """Presses one of HOLD_KEYS until free_key; False if Windows refused."""
    with KEYS_LOCK:
        if name not in KEYS_DOWN:
            if _send(_vk_events(name, False)) == 0:
                return False
            UNRELEASED.pop(name, None)
        KEYS_DOWN[name] = KEYS_DOWN.get(name, 0) + 1
        return True


def free_key(name):
    with KEYS_LOCK:
        left = KEYS_DOWN.pop(name, 0) - 1
        if left > 0:
            KEYS_DOWN[name] = left
        elif left == 0:
            let_go(name)
            JUST_UP[name] = time.monotonic()


def hold_keys_of(m):
    """The keys a pointer message is to be made with. Anything but the fixed names, each at most once, and the whole
    message is refused."""
    mods = m.get("mods", [])
    if type(mods) is not list or len(mods) > len(HOLD_KEYS) or any(type(k) is not str or k not in HOLD_KEYS for k in mods):
        raise ValueError("not a key to hold")
    return tuple(k for k in HOLD_KEYS if k in mods)


async def retry_releases():
    """A button or key let go while the lock screen or a UAC prompt was up is still down for Windows afterwards."""
    while True:
        await asyncio.sleep(0.5)
        for name, at in list(JUST_UP.items()):
            with KEYS_LOCK:  # Windows may drop an "up" without a word while a program run as administrator is in front
                if name not in KEYS_DOWN and name not in UNRELEASED and user32.GetAsyncKeyState(VK[name]) < 0:
                    UNRELEASED[name] = time.monotonic() + RELEASE_FOR
            if time.monotonic() - at > LOOK_FOR:
                JUST_UP.pop(name, None)
        if not UNRELEASED:
            continue
        locked, now = desktop_locked(), time.monotonic()
        for name, give_up in list(UNRELEASED.items()):
            if locked:  # no use yet; the minute starts when the desktop is back
                UNRELEASED[name] = now + RELEASE_FOR
            elif release(name) is not False or now > give_up:
                UNRELEASED.pop(name, None)
                if name in HOLD_KEYS and now <= give_up:
                    JUST_UP.setdefault(name, now)


def let_go_of_all():
    """The last thing this program does: no button and no key stays down behind it."""
    for name in {b for c in list(CLIENTS) for b in list(c.held)} | (set(UNRELEASED) - set(HOLD_KEYS)):
        button(name, False)
    for name in set(KEYS_DOWN) | (set(UNRELEASED) & set(HOLD_KEYS)):  # after the buttons: a copy with Ctrl stays a copy
        release(name)


def end_scrolls():
    """Before anything else is typed or clicked, whichever way it comes: the keys of a scroll that has just stopped go
    up, or the next word would be typed with Ctrl."""
    for c in list(CLIENTS):
        c.free("scroll")


@ctypes.WINFUNCTYPE(wt.BOOL, wt.DWORD)
def _console_event(event):
    if event == 2:  # CTRL_CLOSE_EVENT: the window's X, the usual way to stop. Nothing else here gets to run then.
        let_go_of_all()
    return False  # go on as usual


def release_on_exit():
    atexit.register(let_go_of_all)
    ctypes.WinDLL("kernel32").SetConsoleCtrlHandler(_console_event, True)


def wheel(dy=0, dx=0):
    if dy:
        _send(_mouse(WHEEL, data=dy))
    if dx:
        _send(_mouse(HWHEEL, data=dx))


def _vk_events(name, up):
    flags = (KEY_EXTENDED if name in EXTENDED else 0) | (KEY_UP if up else 0)
    return _key(VK[name] if isinstance(name, str) else name, 0, flags)


def combo(names):
    """Presses the keys together. A sign such as - or + is looked up in the PC's own keyboard layout. A key that
    can't be found sends nothing at all: Win+<nothing> would open the Start menu. A key that a drag is being made with
    stays as it is: the combination's own "up" would end it."""
    keys = []
    for n in names:
        if n in VK:
            keys.append(n)
        elif len(n) == 1 and ord(n) < 0x10000:
            found = user32.VkKeyScanW(n)
            if found == -1 or found >> 8 & ~1:  # not on this keyboard, or only with Ctrl or Alt
                say_once("[!] a phone asked for a sign that this PC's keyboard has no key for: nothing was pressed")
                return
            if found >> 8 & 1 and "shift" not in keys:
                keys.append("shift")
            keys.append(found & 0xFF)
        else:
            say_once("[!] a phone asked for a key this PC doesn't know: nothing was pressed")
            return
    with KEYS_LOCK:  # pasting does this in a thread: no scroll with Ctrl may begin in between
        end_scrolls()
        keys = [k for k in keys if k not in KEYS_DOWN]
        if keys:
            _send(*[_vk_events(k, False) for k in keys], *[_vk_events(k, True) for k in reversed(keys)])


def type_text(text):
    """Types text as Unicode key events, about 64 characters to a SendInput call."""
    end_scrolls()
    events = []
    for ch in text:
        if ch == "\n":
            events += [_vk_events("enter", False), _vk_events("enter", True)]
        else:
            units = ch.encode("utf-16-le", "surrogatepass")
            for k in range(0, len(units), 2):
                code = int.from_bytes(units[k:k + 2], "little")
                events += [_key(0, code, KEY_UNICODE), _key(0, code, KEY_UNICODE | KEY_UP)]
        if len(events) >= 128:
            _send(*events)
            events = []
    if events:
        _send(*events)


# ---------------------------------------------------------------- screen capture
MSS = getattr(mss, "MSS", None) or mss.mss  # mss 10 renamed the class


_tls = threading.local()


def _mss_grab(rect):
    if not hasattr(_tls, "sct"):  # mss instances can't be shared between threads
        _tls.sct = MSS()
    shot = _tls.sct.grab(rect)
    return np.frombuffer(shot.bgra, np.uint8).reshape(shot.height, shot.width, 4)


def close_mss():
    """Frees this thread's mss instance (its screen-sized bitmap and DCs); run on a phone's worker as it leaves."""
    sct = _tls.__dict__.pop("sct", None)
    if sct is not None:
        sct.close()


# Every dxcam camera on a graphics card shares one D3D11 context, which must not be used by two threads at once.
DX_LOCK = threading.Lock()
POINTER_SKIPPED = False  # True once dxcam drops pointer-only updates by itself (below)

if dxcam is not None:
    try:
        from dxcam.core.display_recovery import DisplayRecoveryHandler

        def _recover_once(self, *, region, region_set_by_user, is_capturing):
            """dxcam retries a lost display forever (monitor off, lock screen, UAC), freezing the stream. Try once and
            raise instead: Screen then falls back to GDI and rebuilds the camera a few seconds later."""
            self._release_resources()
            state = self._output_recovery.handle(requested_region=region, region_set_by_user=region_set_by_user)
            if is_capturing:
                self._rebuild_frame_buffer(state.region)
            self._rebuild_stage_surface()
            duplicator = self._create_duplicator()
            self._wait.reset()
            return duplicator, state

        DisplayRecoveryHandler.handle = _recover_once
    except Exception as e:  # a dxcam version without this class: keep its own recovery
        print(f"[!] couldn't adjust dxcam's display recovery ({e})")

    try:
        from dxcam.core.dxgi_duplicator import DXGIDuplicator

        _update_frame = DXGIDuplicator.update_frame

        def _update_frame_no_pointer(self, *args, **kwargs):
            """Windows also reports a new frame when only the mouse pointer moved. The pointer isn't in the picture, so
            that is the previous picture again: let it go here, before dxcam copies the whole screen out of the
            graphics card for nothing. The first frame of a new duplication always counts, whatever it says."""
            if not _update_frame(self, *args, **kwargs):
                return False
            if self.updated:
                if self.accumulated_frames == 0 and getattr(self, "_delivered", False):
                    self.updated = False
                    return self.release_frame()  # False when access was lost: dxcam then recovers as usual
                self._delivered = True
            return True

        DXGIDuplicator.update_frame = _update_frame_no_pointer
        POINTER_SKIPPED = True
    except Exception as e:
        print(f"[!] couldn't adjust dxcam's pointer updates ({e})")


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD),
                ("szDevice", wt.WCHAR * 32)]


# A handle of our own to user32, so these argument types don't change what other libraries see.
_u32 = ctypes.WinDLL("user32")
_MONITORENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wt.LPARAM)
_u32.EnumDisplayMonitors.argtypes = (ctypes.c_void_p, ctypes.c_void_p, _MONITORENUMPROC, wt.LPARAM)
_u32.GetMonitorInfoW.argtypes = (ctypes.c_void_p, ctypes.POINTER(MONITORINFOEXW))
_u32.MonitorFromPoint.argtypes = (wt.POINT, wt.DWORD)
_u32.MonitorFromPoint.restype = ctypes.c_void_p
_u32.OpenInputDesktop.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
_u32.OpenInputDesktop.restype = ctypes.c_void_p
_u32.CloseDesktop.argtypes = (ctypes.c_void_p,)
_u32.GetUserObjectInformationW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, wt.DWORD,
                                           ctypes.POINTER(wt.DWORD))


def _rect(c):
    return {"left": c.left, "top": c.top, "width": c.right - c.left, "height": c.bottom - c.top}


def monitors():
    """The monitors Windows is using right now: {device name: rect}. The name is the same one DXGI gives its outputs."""
    found = {}

    def one(handle, _dc, _rc, _data):
        info = MONITORINFOEXW(cbSize=ctypes.sizeof(MONITORINFOEXW))
        if _u32.GetMonitorInfoW(handle, ctypes.byref(info)):
            found[info.szDevice] = _rect(info.rcMonitor)
        return True

    _u32.EnumDisplayMonitors(None, None, _MONITORENUMPROC(one), 0)
    return found


def on_a_monitor(x, y):
    return bool(_u32.MonitorFromPoint(wt.POINT(int(x), int(y)), 0))  # 0: don't settle for the nearest one


def desktop_locked():
    """True while the lock screen, a UAC prompt or a secure screen saver is in front. They live on a desktop of their
    own, which this program can neither see nor click."""
    desk = _u32.OpenInputDesktop(0, False, 0x0001)  # DESKTOP_READOBJECTS
    if not desk:
        return True
    try:
        name = ctypes.create_unicode_buffer(64)
        if not _u32.GetUserObjectInformationW(desk, 2, name, ctypes.sizeof(name), None):  # 2: UOI_NAME
            return False
        return name.value.lower() != "default"
    finally:
        _u32.CloseDesktop(desk)


class ScreenLocked(Exception):
    pass


DX_FAILS = 0           # tries in a row, on any screen, to start fast capture that didn't work
DX_GOOD = 0.0          # when fast capture last worked, on any screen
DX_BUILT = 0.0         # when dxcam last looked at the graphics cards (0: at its import)
DX_GEN = 0             # goes up when every camera made so far has become useless


def _dx_factory():
    return getattr(dxcam, "__factory")  # by string: inside a class Python would rename a plain dxcam.__factory


def _dx_find(device):
    """Where dxcam keeps this monitor: (graphics card index, output index), or None if it doesn't know it."""
    for d, outputs in enumerate(_dx_factory().outputs):
        for o, output in enumerate(outputs):
            if output.devicename == device:
                return d, o
    return None


def _dx_rebuild():
    """Makes dxcam look at the graphics cards again. It does that once, at import: a monitor plugged in later doesn't
    exist for it, and after a driver restart it would keep using the dead device. Call it with DX_LOCK held."""
    global DX_BUILT, DX_GEN
    DX_BUILT, DX_GEN = clock(), DX_GEN + 1
    try:
        _dx_factory().clean_up()
    except Exception as e:
        say_once(f"[!] fast capture couldn't be reset ({type(e).__name__})")
    dxcam.Singleton._instances.pop(dxcam.DXFactory, None)
    dxcam.DXFactory._camera_instances.clear()
    setattr(dxcam, "__factory", dxcam.DXFactory())


class Screen:
    """One monitor, shared by every phone watching it. Uses DXGI desktop duplication (dxcam), which only hands
    over a frame when something changed and costs a few ms; falls back to mss (GDI) when that isn't available."""
    GDI_IDLE = 0.12  # seconds between two looks at a still screen without fast capture: one look takes 50 ms or more

    def __init__(self, device, rect, added=0.0):
        self.device, self.rect, self.cam = device, rect, None
        self.added = added  # when it was plugged in, for one that came while PhoneRemote was running
        self.lock = threading.Lock()
        self.frame, self.version, self.crc, self.retry_at, self.rect_at = None, 0, None, 0.0, 0.0
        self.next_gdi = 0.0
        self.dx_gen = 0
        self.dup = None  # the duplication the last frame came from: the first frame of a new one is always taken

    def open_camera(self):
        """Starts fast capture. Raises when Windows or the graphics driver won't have it now."""
        global DX_FAILS, DX_GOOD
        with DX_LOCK:
            try:
                # Look again for a monitor dxcam can't know yet, and when nothing has worked for a while: then the
                # graphics device itself may be gone (driver update or restart). Not while another screen is fine,
                # because this takes its camera away.
                if DX_BUILT < self.added or (DX_FAILS % 5 == 4 and clock() - DX_GOOD > 10):
                    _dx_rebuild()
                where = _dx_find(self.device)
                if where is None:
                    raise RuntimeError(f"{self.device} isn't on a graphics card dxcam can use")
                self.cam = dxcam.create(device_idx=where[0], output_idx=where[1], output_color="BGRA")
                self.dx_gen, self.dup = DX_GEN, None
                DX_FAILS, DX_GOOD = 0, clock()
            except Exception:
                DX_FAILS += 1
                raise

    def close(self):
        """Its monitor is gone: free the camera."""
        with self.lock, DX_LOCK:
            cam, self.cam = self.cam, None
            try:
                if cam is not None:
                    cam.release()
            except Exception as e:
                say_once(f"[!] fast capture couldn't be closed ({type(e).__name__})")

    def _camera_grab(self):
        global DX_GOOD
        if self.cam is not None and self.dx_gen != DX_GEN:
            self.cam = None
        if self.cam is None:
            if dxcam is None or clock() < self.retry_at:
                return None
            try:
                self.open_camera()
            except Exception as e:
                say_once(f"[!] fast capture isn't available ({type(e).__name__}); using the slower one meanwhile")
                self.retry_at = clock() + (3 if DX_FAILS < 20 else 30)  # a PC where it never works: ask less often
                return None
        try:
            with DX_LOCK:
                frame = self.cam.grab()
                dup = getattr(self.cam, "_duplicator", None)
                still = not POINTER_SKIPPED and getattr(dup, "accumulated_frames", 1) == 0
            DX_GOOD = clock()
            if frame is None or (still and dup is self.dup and self.frame is not None):
                return None  # nothing new, or only the pointer moved (see _update_frame_no_pointer)
            self.dup = dup
            return frame
        except Exception as e:  # lock screen, UAC prompt, monitor off: rebuild the camera in a few seconds
            say_once(f"[!] fast capture isn't available ({type(e).__name__}); using the slower one meanwhile")
            try:
                with DX_LOCK:
                    self.cam.release()
            except Exception as e:
                say_once(f"[!] fast capture couldn't be closed ({type(e).__name__})")
            self.cam, self.retry_at = None, clock() + 3
            return None

    def _refresh_rect(self, frame):
        """Keeps the monitor's position and size current (resolution change, monitors rearranged, rotated)."""
        stale = frame is not None and frame.shape[:2] != (self.rect["height"], self.rect["width"])
        if not stale and clock() < self.rect_at:
            return
        self.rect_at = clock() + 2
        rect = monitors().get(self.device)
        if rect and rect != self.rect:
            self.rect = rect  # a new dict: phones holding the old one keep a consistent copy
            self.next_gdi = 0.0

    def _check_desktop(self):
        # GDI may hand back a black or an old picture of a locked PC instead of an error, so ask Windows
        if self.cam is None and desktop_locked():
            self.retry_at = self.next_gdi = 0.0  # back to fast capture as soon as the desktop is
            raise ScreenLocked("the PC is locked or asking for permission")

    def latest(self):
        """Newest full-size BGRA frame, a version number that changes when the picture does, and the monitor's rect
        that frame belongs to. Raises ScreenLocked, or what the capture raised, when there is no picture to be had."""
        with self.lock:
            self._check_desktop()
            frame = self._camera_grab()
            self._refresh_rect(frame)
            if frame is not None:
                self.frame, self.crc = frame, None  # the checksum belonged to an older GDI picture
                self.version += 1
            elif self.cam is None or self.frame is None:
                self._check_desktop()  # the camera may just have died of it
                if self.frame is None or clock() >= self.next_gdi:
                    frame = _mss_grab(self.rect)
                    crc = zlib.crc32(frame)
                    if crc != self.crc:
                        self.frame, self.crc = frame, crc
                        self.version += 1
                        self.next_gdi = 0.0
                    else:
                        self.next_gdi = clock() + self.GDI_IDLE
            if self.frame.shape[:2] != (self.rect["height"], self.rect["width"]):
                self.frame = _mss_grab(self.rect)  # a frame from before a size change: don't map taps onto it
                self.crc = None
                self.version += 1
            return self.frame, self.version, self.rect


SCREENS = []       # the monitors phones can choose from; filled in main(), kept current by check_screens()
SCREEN_ORDER = []  # device names in the order they were first seen: one that comes back gets its old number


def find_screens():
    """A Screen for every monitor. One whose fast capture won't start now is kept too: it uses GDI and tries again."""
    found = monitors()
    known = []
    if dxcam is not None:
        try:
            known = [o.devicename for outputs in _dx_factory().outputs for o in outputs if o.devicename in found]
        except Exception as e:
            print(f"[!] fast capture unavailable ({e}); using the slower one")
    SCREEN_ORDER[:] = known + [d for d in found if d not in known]
    screens = [Screen(d, found[d]) for d in SCREEN_ORDER]
    for screen in screens if dxcam is not None else []:
        try:
            screen.open_camera()
        except Exception as e:
            print(f"[!] fast capture isn't available for screen {screens.index(screen) + 1} yet ({e}); "
                  "using the slower one meanwhile")
            screen.retry_at = clock() + 3
    return screens


def check_screens():
    """Compares the list with Windows' own: adds a monitor that was plugged in or woke up, drops one that is gone and
    moves its phones to one that is there. Runs on the event loop. True when the list changed."""
    found = monitors()
    names = [s.device for s in SCREENS]
    if not found or set(found) == set(names):  # none at all (all asleep): keep what there is until one is back
        return False
    SCREEN_ORDER.extend(d for d in found if d not in SCREEN_ORDER)
    old = {s.device: s for s in SCREENS}
    new = [old.get(d) or Screen(d, found[d], clock()) for d in SCREEN_ORDER if d in found]
    SCREENS[:] = new  # one step: the workers hold Screen objects, never a number in this list
    print(f"[*] the PC's screens changed: {len(new)} now")
    for c in list(CLIENTS):
        if c.screen not in new:
            c.lost_screen()
    for device, screen in old.items():
        if device not in found:  # in a thread: a phone's worker may be in the middle of using it
            threading.Thread(target=screen.close, daemon=True).start()
    return True


def crop_box(W, H, view):
    """The part of a W x H screen a phone is looking at (fractions) -> pixel box (left, top, right, bottom), for JPEG:
    just that part, so a zoomed-in phone gets small pictures. Its size goes in steps of 16 pixels."""
    x, y, w, h = view
    cw = W if w >= 0.999 else min(W, max(MIN_CROP[0], round(w * W / 16) * 16))
    ch = H if h >= 0.999 else min(H, max(MIN_CROP[1], round(h * H / 16) * 16))
    x0 = min(max(round(x * W), 0), W - cw)
    y0 = min(max(round(y * H), 0), H - ch)
    return x0, y0, x0 + cw, y0 + ch


def enough(level, seen, view):
    """The preset whose picture is as wide as the phone can show: `level`, or a narrower one while the phone shows the
    whole screen only `seen` of its own pixels wide, as an upright one does (a twentieth more is not seen, and the large
    iPhones need that). Zoomed in, and for "max", which is picked by hand, it stays the preset's full width.
    Only the presets' widths are used, so turning the phone takes no more kinds of encoder than choosing a quality."""
    if level != "max" and seen and view[2] >= 0.999 and view[3] >= 0.999:
        for name, (width, _, _) in QUALITY.items():
            if seen <= width * 1.05 and width < QUALITY[level][0]:
                return name
    return level


def _even(v):
    return max(int(v) // 2 * 2, 2)


def video_box(W, H, width, view):
    """The same for H.264, where a new picture size means a new encoder and a new decoder: a stall of a quarter second.
    So a screen and preset have just two sizes, whatever the zoom and the pan. Returns (box, (picture width, height)).

    The wide size has the screen's own shape. It shows the whole screen, or as much of it as the phone asked for and
    whatever else fits at one screen pixel per picture pixel. The square size is for a view the screen's shape fits
    badly (an upright phone, zoomed in until the picture fills its height): it is used where it is clearly sharper."""
    x, y, w, h = view
    scale = min(1.0, width / W)
    wide = _even(W * scale), _even(H * scale)
    if w >= 0.999 and h >= 0.999:
        return (0, 0, W, H), wide
    best = None
    side = _even(min(W, H, width))
    for tw, th in (wide, (side, side)):
        k = max(1.0, w * W / tw, h * H / th)  # screen pixels per picture pixel
        cw, ch = round(tw * k), round(th * k)
        if (tw, th) == wide and (cw >= W * 0.98 or ch >= H * 0.98):
            cw, ch, k = W, H, W / tw
        if cw <= W and ch <= H and (best is None or k * 1.15 < best[0]):
            best = k, cw, ch, (tw, th)
    _, cw, ch, size = best
    x0 = min(max(round((x + w / 2) * W - cw / 2), 0), W - cw)
    y0 = min(max(round((y + h / 2) * H - ch / 2), 0), H - ch)
    return (x0, y0, x0 + cw, y0 + ch), size


def prepare(frame, width, view=FULL_VIEW, video=False):
    """Cut out the part of the screen the phone is looking at and scale it down to at most `width` pixels across
    (even sizes, as H.264 needs). Zoomed in far enough, the phone gets the screen's own pixels, not an enlargement.
    Returns the picture and the 8-byte header saying which part of the screen it is. The frame is shared with other
    phones and is only read here."""
    H, W = frame.shape[:2]
    if video:
        (x0, y0, x1, y1), (tw, th) = video_box(W, H, width, view)
        w, h = x1 - x0, y1 - y0
    else:
        x0, y0, x1, y1 = crop_box(W, H, view)
        w, h = x1 - x0, y1 - y0
        scale = min(1.0, width / w)
        tw, th = _even(w * scale), _even(h * scale)
    src = frame if (w, h) == (W, H) else frame[y0:y1, x0:x1]
    if (tw, th) != (w, h):
        # Averaging every pixel (INTER_AREA) takes twice as long and only looks better when a lot is thrown away
        img = cv2.resize(src, (tw, th), interpolation=cv2.INTER_LINEAR if tw >= 0.6 * w else cv2.INTER_AREA)
    else:
        img = np.ascontiguousarray(src)  # no copy when it's the whole frame
    head = struct.pack(">4H", *(round(v * 65535 / d) for v, d in ((x0, W), (y0, H), (x1, W), (y1, H))))
    return img, head


def encode_jpeg(img, level, head):
    return bytes([JPEG_FRAME]) + head + simplejpeg.encode_jpeg(img, quality=QUALITY[level][1], colorspace="BGRA",
                                                               fastdct=True)


# Tried in order. NVENC/AMF take the BGRA picture as is and convert it on the GPU.
H264_ENCODERS = [
    ("h264_nvenc", "bgra", {"preset": "p4", "tune": "ll", "rc": "vbr", "zerolatency": "1", "delay": "0",
                            "forced-idr": "1", "profile": "high"}),
    ("h264_amf", "bgra", {"usage": "ultralowlatency", "profile": "high", "forced_idr": "1", "async_depth": "1"}),
    ("libx264", "yuv420p", {"preset": "veryfast", "tune": "zerolatency", "profile": "high"}),
]


BURST = 1 / 6  # seconds of the bitrate a single picture may use up


def split_nals(data):
    """Annex B byte stream -> NAL units."""
    return [part.rstrip(b"\x00") for part in data.split(b"\x00\x00\x01")[1:] if part.rstrip(b"\x00")]


def _unescape(nal):
    """A NAL unit without its emulation prevention bytes (the 3 in 0 0 3)."""
    out, zeros = bytearray(), 0
    for b in nal:
        if zeros >= 2 and b == 3:
            zeros = 0
            continue
        out.append(b)
        zeros = zeros + 1 if b == 0 else 0
    return bytes(out)


def _escape(data):
    out, zeros = bytearray(), 0
    for b in data:
        if zeros >= 2 and b <= 3:
            out.append(3)
            zeros = 0
        out.append(b)
        zeros = zeros + 1 if b == 0 else 0
    return bytes(out)


class _Bits:
    """Reads an SPS bit by bit; raises ValueError past its end."""

    def __init__(self, data):
        self.bits, self.at = "".join(f"{b:08b}" for b in data), 0

    def u(self, n):
        part = self.bits[self.at:self.at + n]
        if len(part) != n:
            raise ValueError("the SPS ends early")
        self.at += n
        return int(part, 2) if n else 0

    def ue(self):
        zeros = 0
        while self.u(1) == 0:
            zeros += 1
            if zeros > 32:
                raise ValueError("not an Exp-Golomb number")
        return (1 << zeros) - 1 + self.u(zeros)

    def se(self):
        k = self.ue()
        return (k + 1) // 2 if k & 1 else -(k // 2)


def _ue_bits(v):
    b = f"{v + 1:b}"
    return "0" * (len(b) - 1) + b


def read_sps(sps):
    """The few facts about an H.264 SPS that sps_no_reorder needs. "vui_at" and "limits_at" are bit positions."""
    r = _Bits(_unescape(sps))
    if r.u(8) & 31 != 7:
        raise ValueError("not an SPS")
    profile = r.u(8)
    r.u(16)
    r.ue()
    if profile in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135):
        chroma = r.ue()
        if chroma == 3:
            r.u(1)
        r.ue(), r.ue(), r.u(1)
        if r.u(1):  # scaling lists
            for i in range(8 if chroma != 3 else 12):
                if r.u(1):
                    last = following = 8
                    for _ in range(16 if i < 6 else 64):
                        if following:
                            following = (last + r.se()) % 256
                        last = following or last
    r.ue()
    order = r.ue()
    if order == 0:
        r.ue()
    elif order == 1:
        r.u(1), r.se(), r.se()
        for _ in range(r.ue()):
            r.se()
    out = {"refs": r.ue(), "reorder": None, "buffered": None}
    r.u(1), r.ue(), r.ue()
    if not r.u(1):
        r.u(1)
    r.u(1)
    if r.u(1):  # cropping
        r.ue(), r.ue(), r.ue(), r.ue()
    out["vui_at"] = r.at
    out["vui"] = r.u(1)
    if out["vui"]:
        if r.u(1) and r.u(8) == 255:  # pixel shape
            r.u(32)
        if r.u(1):  # overscan
            r.u(1)
        if r.u(1):  # video signal type
            r.u(4)
            if r.u(1):
                r.u(24)
        if r.u(1):  # chroma position
            r.ue(), r.ue()
        if r.u(1):  # timing
            r.u(65)
        hrd = 0
        for _ in range(2):
            if r.u(1):
                hrd = 1
                count = r.ue() + 1
                r.u(8)
                for _ in range(count):
                    r.ue(), r.ue(), r.u(1)
                r.u(20)
        if hrd:
            r.u(1)
        r.u(1)
        out["limits_at"] = r.at
        if r.u(1):  # bitstream restriction
            r.u(1), r.ue(), r.ue(), r.ue(), r.ue()
            out["reorder"], out["buffered"] = r.ue(), r.ue()
    out["end"] = r.at
    rest = r.bits[r.at:]
    if rest.rstrip("0") != "1" or len(rest) > 8:
        raise ValueError("something unknown at the end of the SPS")
    out["bits"] = r.bits
    return out


def sps_no_reorder(sps):
    """The same SPS, but saying outright that pictures come out in the order they went in. NVENC leaves that out, and a
    decoder may then hold pictures back until more arrive (Safari does): on a screen that has just gone still, the
    last change wouldn't show. Anything unexpected, and the SPS stays as the encoder made it."""
    try:
        was = read_sps(sps)
        if was["reorder"] == 0:
            return sps
        # Vectors may cross the edge, no size limits, longest vectors (what a decoder assumes without this part), no
        # reordered pictures, and room for the reference pictures only
        limits = "11" + _ue_bits(0) * 2 + _ue_bits(15) * 2 + _ue_bits(0) + _ue_bits(was["refs"])
        # Without a VUI: one that says nothing (8 empty flags) but this
        bits = (was["bits"][:was["limits_at"]] if was["vui"] else was["bits"][:was["vui_at"]] + "1" + "0" * 8) + limits
        bits += "1"
        bits += "0" * (-len(bits) % 8)
        new = _escape(int(bits, 2).to_bytes(len(bits) // 8, "big"))
        now = read_sps(new)
        kept = was["limits_at"] if was["vui"] else was["vui_at"]
        if (now["reorder"], now["buffered"], now["refs"]) == (0, was["refs"], was["refs"]) \
                and now["bits"][:kept] == was["bits"][:kept]:
            return new
    except (ValueError, KeyError, OverflowError) as e:
        say_once(f"[!] the video's header couldn't be rewritten ({type(e).__name__}); Safari may hold a picture back")
    return sps


def encoder_rank(name):
    """Its place in H264_ENCODERS: the lower, the better."""
    return next((i for i, e in enumerate(H264_ENCODERS) if e[0] == name), len(H264_ENCODERS))


class H264:
    """An H.264 encoder for one picture size, bitrate and frame rate. Phones decode with WebCodecs, which wants AVCC
    samples (length-prefixed NAL units) plus an avcC record built from the SPS/PPS, so this converts the encoder's
    Annex B output."""

    def __init__(self, w, h, mbps, fps=60, above=None):
        """`above`: only try the encoders that come before the one of this name in the list."""
        errors = []
        rate = mbps * 1_000_000
        # Without a cap one picture may take seconds' worth of the bitrate (600 KB and more for a new page of text),
        # and everything behind it waits, pointer included. The first picture is a bit softer; stream() repeats it.
        cap = {"maxrate": str(rate), "bufsize": str(int(rate * BURST))}
        for name, pix_fmt, options in H264_ENCODERS[:encoder_rank(above) if above else None]:
            try:
                cc = av.CodecContext.create(name, "w")
                cc.width, cc.height, cc.pix_fmt = w, h, pix_fmt
                cc.time_base = Fraction(1, 1000)
                cc.framerate = Fraction(fps, 1)  # the bitrate is shared out over this many pictures a second
                cc.bit_rate = rate
                cc.gop_size = 2 ** 30  # TCP doesn't lose frames; a key frame is only needed on request
                cc.max_b_frames = 0
                cc.options = {**options, **cap}
                cc.open()
                self.cc, self.name = cc, name
                break
            except Exception as e:
                errors.append(f"{name}: {e}")
        else:
            raise RuntimeError("no H.264 encoder: " + "; ".join(errors))
        self.size, self.want = (w, h), (w, h, mbps, fps)
        self.pts, self.config = -1, None
        self.heads = {}  # time stamp -> head, of the pictures still in the encoder
        self.more = []   # what encode() gave out beside the picture it returned

    def encode(self, img, head, key=False):
        """BGRA image -> (binary message or None, decoder config dict or None). `head` goes after the kind byte.
        An encoder that hands pictures out late (h264_amf) may give none this time and two the next: the
        ones after the first are in `more` then, in order. Each is a message of its own: a phone's decoder takes one
        message for one picture."""
        # The picture's own memory, not a copy. Nobody writes to a picture once it's made.
        vf = av.VideoFrame.from_numpy_buffer(img, "bgra")
        if self.cc.pix_fmt != "bgra":
            vf = vf.reformat(format=self.cc.pix_fmt)
        self.pts = max(self.pts + 1, int(clock() * 1000))
        vf.pts = self.pts
        if key:
            vf.pict_type = av.video.frame.PictureType.I
        self.heads[self.pts] = head
        if len(self.heads) > 60:  # an encoder with time stamps of its own
            self.heads = {self.pts: head}
        made = [one for p in self.cc.encode(vf) for one in self._pictures(bytes(p), p.pts, head)]
        self.more = made[1:]
        return made[0] if made else (None, None)

    def _head_of(self, pts, newest):
        """Which part of the screen the picture with this time stamp shows: not always the newest one's."""
        head = self.heads.get(pts, newest)
        if pts is not None:
            self.heads = {t: h for t, h in self.heads.items() if t > pts}  # no picture overtakes another
        return head

    def _pictures(self, packet, pts, newest):
        """The pictures in what the encoder gave out in one go, each as (message, config or None)."""
        made, sps, pps = [], None, None
        known, head = pts in self.heads, self._head_of(pts, newest)
        for n in split_nals(packet):
            kind = n[0] & 31
            if kind == 7:
                sps = n
            elif kind == 8:
                pps = n
            if sps and pps:
                self.config, sps, pps = self._config(sps_no_reorder(sps), pps), None, None
            if not 1 <= kind <= 5:
                continue
            if not made or (len(n) > 1 and n[1] & 0x80):  # its first block is number 0: a new picture begins
                key = kind == 5
                if made and known:  # the packet's time stamp is its first picture's; this is the one after it
                    head = self._head_of(min(self.heads, default=None), newest)
                made.append(([bytes([H264_KEY if key else H264_DELTA]), head], self.config if key else None))
            made[-1][0].extend((len(n).to_bytes(4, "big"), n))
        return [(b"".join(parts), config) for parts, config in made]

    def _config(self, sps, pps):
        avcc = bytes([1, sps[1], sps[2], sps[3], 0xFF, 0xE1]) + len(sps).to_bytes(2, "big") + sps
        avcc += bytes([1]) + len(pps).to_bytes(2, "big") + pps
        if sps[1] in (100, 110, 122, 144):  # High profiles: 4:2:0, 8-bit, no SPS extensions
            avcc += bytes([0xFD, 0xF8, 0xF8, 0])
        return {"t": "vconf", "codec": f"avc1.{sps[1]:02x}{sps[2]:02x}{sps[3]:02x}",
                "desc": base64.b64encode(avcc).decode(), "w": self.size[0], "h": self.size[1]}


class EncoderShelf:
    """Encoders no phone is using at the moment. Opening one takes 150 ms or more and closing one 70 ms, and PyAV lets
    nothing else in this program run meanwhile: not the pointer, not a tap, not another phone's video. So one that is
    put aside (another quality, zoomed in or out, the phone reconnects) is kept for the next time the same is wanted.
    One is enough (the wide and the square picture of zooming): each takes 400 MB of memory, which is also why it goes
    after a while (housekeeping), and at once when nobody is watching."""
    KEEP = 1
    KEEP_FOR = 45.0  # seconds

    def __init__(self):
        self.lock = threading.Lock()
        self.spares = []  # the longest unused first
        self.best = None  # the name of the best encoder that has opened on this PC

    def take(self, want):
        """A kept encoder for (width, height, megabits, fps), or None. Its next picture must be a key frame."""
        with self.lock:
            for enc in reversed(self.spares):
                if enc.want == want:
                    self.spares.remove(enc)
                    return enc
        return None

    def open(self, want):
        try:
            enc = H264(*want)
        except RuntimeError:
            enc = None
        if (enc is None or self.second_best(enc)) and self.clear():
            enc = None  # the graphics card's limit was reached: free ours first, then take the new one
            enc = H264(*want)
        if enc is None:
            raise RuntimeError("no H.264 encoder would open")
        if not self.second_best(enc):
            self.best = enc.name
        return enc

    def second_best(self, enc):
        """This PC has done better: the graphics card was away (its driver restarted) or full when this one opened."""
        return self.best is not None and encoder_rank(enc.name) > encoder_rank(self.best)

    def better(self, enc):
        """A better encoder for the same pictures, or None if there still is none."""
        try:
            return H264(*enc.want, above=enc.name)
        except RuntimeError:
            return None

    def give(self, enc):
        if self.second_best(enc):  # kept, it would be handed out again long after the graphics card is back
            return
        enc.shelved = clock()
        with self.lock:
            self.spares.append(enc)
            old = self.spares[:-self.KEEP]
            del self.spares[:-self.KEEP]
        old.clear()  # freed here, on the worker of the phone that brought one

    def stale(self):
        with self.lock:
            return any(clock() - enc.shelved > self.KEEP_FOR for enc in self.spares)

    def clear(self, unused_for=-math.inf):
        """Frees them all, or those nobody wanted for so many seconds; True if there were any."""
        now = clock()
        with self.lock:
            old = [enc for enc in self.spares if now - enc.shelved > unused_for]
            self.spares = [enc for enc in self.spares if enc not in old]
        return bool(old)


SHELF = EncoderShelf()


# ---------------------------------------------------------------- auth
PIN = ""
PIN_DIGITS = 0     # 8 while the PIN is this run's random one, so the page can sign in at the 8th digit; else 0
KEY = ""           # this run's one-scan sign-in key (128 random bits). It's in the QR code, after the # of the address,
                   # so the phone's browser never sends it anywhere but to /login.
VIEW_ONLY = False  # --view-only: phones can watch, their mouse and keyboard messages are ignored
SESSIONS = {}      # sid -> expiry (monotonic)
FAILS = {}         # ip -> wrong PIN count
LOCKED = {}        # ip or "all" -> locked until (monotonic)
RECENT_FAILS = []  # monotonic times of wrong PINs from anyone
ALL_LOCKS = 0      # how many times everyone has been locked out since the start
KNOWN_IPS = set()  # devices that have signed in this run: a stranger's guessing never locks them out
MAX_PIN = 256      # so much of what a phone sends as its PIN or key is looked at
LOGINS_IN_FLIGHT = set()  # ips whose sign-in request is still being read
# The session cookie's name; main() adds the port and the scheme. Browsers keep one set of cookies for all ports of an
# address, and a plain HTTP page can't replace an HTTPS cookie.
COOKIE = "sid"


def cookie_name(port, https):
    return f"sid_{port}_s" if https else f"sid_{port}"


def session_id(req):
    return req.cookies.get(COOKIE, "")


def session_expiry(req):
    exp = SESSIONS.get(session_id(req))
    return exp if exp is not None and exp > time.monotonic() else None


def authed(req):
    return session_expiry(req) is not None


def same_origin(req):
    """The scheme counts too: anyone on the Wi-Fi can make a page appear at http://<this PC>, but not at https://."""
    origin = req.headers.get("Origin")
    return origin is None or origin.lower() == f"{req.scheme}://{req.host}".lower()


def allowed_host(req):
    """Only answer to IP addresses and localhost, so a DNS-rebinding web page can't reach us by a domain name."""
    try:
        host = urlparse("//" + (req.host or "")).hostname
    except ValueError:
        return False
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return host == "localhost"


# Who may talk to this PC at all: this PC itself, addresses that only exist inside a home, and every network one of this
# PC's own adapters is on, whatever its addresses look like (some homes have public ones). Everything else comes from
# outside, for example through a port that is open in the router, and gets nothing, not even the sign-in page.
AT_HOME = [ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "::1/128", "fe80::/10", "fc00::/7")]
TAILSCALE = ipaddress.ip_network("100.64.0.0/10")


def own_networks(adapters):
    """The networks that adapters() says this PC is on."""
    found = set()
    for a in adapters:
        for ip, length in a["ips"]:
            at = ipaddress.ip_address(ip)
            if at.is_unspecified or length < (8 if at.version == 4 else 16):  # no home is that large: Windows has no prefix for it
                continue
            if at in TAILSCALE and length == 32 and "tailscale" in a["about"].lower():
                found.add(TAILSCALE)
            found.add(ipaddress.ip_network((ip, length), strict=False))
    return found


class Home:
    """The networks of this PC, and who is let in from them. Read again by watch_network, and before anyone is turned away."""
    AGAIN = 1  # seconds at least between two readings, and between two words to the window, for someone who is turned away

    def __init__(self):
        self.own, self.unread, self.read_at, self.outside, self.told_at = set(), False, -math.inf, None, -math.inf
        self.lock = threading.Lock()

    def read(self):
        """On any thread, and it never raises. Windows doesn't say: the networks known until now still count, and the window
        is told."""
        with self.lock:
            self.read_at = time.monotonic()
            try:
                self.own, self.unread = own_networks(adapters()), False
            except Exception as e:  # of any kind: it must end neither the start nor watch_network
                self.unread = True
                say_once(f"[!] Windows didn't say which networks this PC is on ({type(e).__name__}): for now only phones with a usual "
                         "home address get in")

    def has(self, address):
        try:
            ip = ipaddress.ip_address(str(address).split("%")[0])
        except ValueError:
            return False
        ip = getattr(ip, "ipv4_mapped", None) or ip
        return any(ip in n for n in AT_HOME if n.version == ip.version) or any(ip in n for n in self.own if n.version == ip.version)

    async def lets_in(self, address):
        if self.has(address):
            return True
        if address is None:  # it has left already
            return False
        if time.monotonic() - self.read_at >= self.AGAIN:  # the PC may have joined that network just now
            await asyncio.to_thread(self.read)
            if self.has(address):
                return True
        if self.outside is None:
            print(f"[!] {address} is outside this PC's home network and was turned away. If that wasn't you: does the router pass "
                  "this port on from the internet?")
        if self.outside != address and time.monotonic() - self.told_at >= self.AGAIN:
            self.outside, self.told_at = address, time.monotonic()
            self.tell()
        return False

    def tell(self):
        if WINDOW:
            WINDOW.tell_guard()


HOME = Home()


@web.middleware
async def host_guard(req, handler):
    if not await HOME.lets_in(req.remote):
        raise web.HTTPForbidden(text="Tether only answers on this PC's home network.")
    if not allowed_host(req):
        raise web.HTTPForbidden(text="Open Tether by the address shown in its window.")
    return await handler(req)


async def security_headers(req, resp):
    """On every response. The page runs nothing but its own files, can't be framed by another site, talks to nothing
    but this PC, and a page opened from here never tells another site where it came from."""
    socket = f" {'wss' if req.secure else 'ws'}://{req.host}" if allowed_host(req) else ""
    resp.headers["Content-Security-Policy"] = (
        f"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; media-src 'self' blob:; "
        f"connect-src 'self'{socket}; manifest-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers.setdefault("Cache-Control", "no-store")


def page_file(req, name):
    """One of the page's text files, compressed. The phone may keep it but asks each time whether it is still the same
    (a short 304), so a new version shows at once."""
    resp = web.FileResponse(HERE / "static" / name, headers={"Cache-Control": "no-cache"})
    if "gzip" in req.headers.get("Accept-Encoding", ""):
        resp.enable_compression(web.ContentCoding.gzip)
    return resp


async def index(req):
    return page_file(req, "index.html")


PUBLIC_FILES = {"app.css", "look.js", "icons.js", "icons-phone.js", "motion.js", "app.js", "extras.js",
                "taste.js", "taste.css", "manifest.json",
                "icon-180-2.png", "icon-192-2.png", "icon-512-2.png", "icon-1024-2.png",  # for Add to Home Screen
                "awake.mp4"}  # the page loops it, muted, to keep the phone's screen on
# The phone keeps these for a day, and a home screen for good: a new picture needs a new name
LASTING_FILES = {"icon-180-2.png", "icon-192-2.png", "icon-512-2.png", "icon-1024-2.png", "awake.mp4"}


async def static_file(req):
    name = req.match_info["name"]
    if name not in PUBLIC_FILES:
        raise web.HTTPNotFound()
    if name not in LASTING_FILES:
        return page_file(req, name)
    return web.FileResponse(HERE / "static" / name, headers={"Cache-Control": "max-age=86400"})


async def check(req):
    return web.json_response({"ok": authed(req), "digits": PIN_DIGITS, "ro": VIEW_ONLY,
                              # so the page can show what to compare before the certificate is installed; no secret
                              "finger": hashlib.sha256(CA_DER).hexdigest().upper() if CA_DER else ""})


def _short_int(digits):
    if len(digits) > 20:
        raise ValueError("no number a phone would send")
    return int(digits)


async def read_json(req, limit):
    """The request's JSON. ValueError when it is none, OverflowError when it is over `limit` bytes.
    Python takes seconds to read a number of a million digits, and nothing else here runs meanwhile: a stranger could
    freeze the stream with one sign-in request."""
    data = bytearray()
    async for chunk in req.content.iter_any():
        data += chunk
        if len(data) > limit:
            raise OverflowError("too long")
    try:
        return json.loads(bytes(data) or b"{}", parse_int=_short_int)
    except RecursionError:
        raise ValueError("nested too deep") from None


# What a phone's request raises when it is no JSON, broken off, or put together wrongly
BROKEN_BODY = (ValueError, ConnectionError, web.RequestPayloadError)
KEY_FAIL_SAID = [0.0]  # when a wrong sign-in key was last reported in the window


async def login(req):
    if not same_origin(req):
        return web.json_response({"error": "origin"}, status=403)
    ip = req.remote
    # One sign-in at a time per device stops parallel guesses slipping past its lockout; an overall cap and a short body
    # timeout stop a device (or a few) holding sign-in open by never sending a PIN. Phones that have signed in before
    # get past the cap.
    if ip in LOGINS_IN_FLIGHT or (len(LOGINS_IN_FLIGHT) >= 64 and ip not in KNOWN_IPS):
        return web.json_response({"error": "busy", "wait": 1}, status=429)
    LOGINS_IN_FLIGHT.add(ip)
    try:
        body = await asyncio.wait_for(read_json(req, 4096), 3)
        if type(body) is not dict or not ("key" in body or "pin" in body):
            raise ValueError("neither a PIN nor a key")
        by_key = "key" in body  # one guess a request: the QR code's key if the phone sent one, otherwise the PIN
        given, secret = (str(body["key"]), KEY) if by_key else (str(body["pin"]), PIN)
    except Exception as e:  # nothing was guessed, so it is no wrong PIN either
        if not isinstance(e, (*BROKEN_BODY, asyncio.TimeoutError, OverflowError)):  # not the phone's doing
            logging.getLogger("aiohttp.server").error("sign-in", exc_info=True)
        return web.json_response({"error": "unreadable"}, status=400)
    finally:
        LOGINS_IN_FLIGHT.discard(ip)
    # No awaits from here on: the lock check, the compare and the fail count happen as one step.
    now = time.monotonic()
    right = bool(secret) and hmac.compare_digest(given[:MAX_PIN].encode("utf-8", "replace"),
                                                 secret.encode("utf-8", "replace"))
    until = max(LOCKED.get(ip, 0), 0 if ip in KNOWN_IPS else LOCKED.get("all", 0))
    if now < until and not (by_key and right):
        return web.json_response({"error": "locked", "wait": int(until - now) + 1}, status=429)
    if right:
        FAILS.pop(ip, None)
        LOCKED.pop(ip, None)
        KNOWN_IPS.add(ip)
        sid = secrets.token_urlsafe(32)
        SESSIONS[sid] = now + SESSION_HOURS * 3600
        note_device(req, sid)
        arrived(sid)
        print(f"[+] {ip} signed in" + (" (QR code)" if by_key else ""))
        resp = web.json_response({"ok": True})
        resp.set_cookie(COOKIE, sid, max_age=SESSION_HOURS * 3600, httponly=True, samesite="Strict",
                        secure=req.secure)
        return resp
    if by_key:
        if now - KEY_FAIL_SAID[0] > 5:  # said at most every 5 s: the console can't be flooded with it
            KEY_FAIL_SAID[0] = now
            print(f"[!] wrong sign-in key from {ip} (an old QR code?)")
        return web.json_response({"error": "wrong"}, status=401)
    FAILS[ip] = n = FAILS.get(ip, 0) + 1
    if n % 5 == 0:
        LOCKED[ip] = now + 60 * (n // 5)  # 1 min, then 2, 3...
    RECENT_FAILS[:] = [t for t in RECENT_FAILS if now - t < 600] + [now]
    if len(RECENT_FAILS) >= 30:  # someone working through PINs from many addresses: 10 minutes, doubling up to 6 hours
        global ALL_LOCKS
        wait = min(600 * 2 ** ALL_LOCKS, 6 * 3600)
        ALL_LOCKS += 1
        LOCKED["all"] = now + wait
        RECENT_FAILS.clear()
        print(f"[!] 30 wrong PINs in 10 minutes: new sign-ins locked for {wait // 60} minutes. "
              "Devices already signed in aren't affected; restarting PhoneRemote clears it and makes a new PIN.")
    print(f"[!] wrong PIN from {ip}")
    return web.json_response({"error": "wrong"}, status=401)


async def logout(req):
    """Ends this phone's session at once, its open streams and sound included (it would otherwise last 12 hours)."""
    if not same_origin(req):
        return web.json_response({"error": "origin"}, status=403)
    sid = session_id(req)
    if SESSIONS.pop(sid, None) is not None:
        print(f"[-] {req.remote} signed out")
    stop_uploads({sid})
    for c in [c for c in CLIENTS if c.ws in OPEN_SOCKETS and OPEN_SOCKETS[c.ws] == sid]:
        c.retire()  # now, not when its socket has finished closing
    await asyncio.gather(*(asyncio.wait_for(ws.close(code=4001, message=b"signed out"), 1)
                           for ws, owner in list(OPEN_SOCKETS.items()) if owner == sid), return_exceptions=True)
    resp = web.json_response({"ok": True})
    resp.del_cookie(COOKIE)
    return resp


# ---------------------------------------------------------------- one phone connection
class Link:
    """What the connection to one phone can carry, measured on the frames it has acknowledged: how long the trip takes
    when nothing is queued, and how much arrives a second. From that, how many frames may be under way at once."""
    FEWEST, MOST = 3, 10
    MEMORY = 15.0  # seconds a best value counts, at least (at most twice that)
    PROBES = 3     # frames sent alone, at most, to measure the trip again

    def __init__(self):
        self.frames = deque()  # one per frame under way: (sent at, bytes, bytes delivered when it was sent, was it alone)
        self.bytes = 0         # what those add up to
        self.delivered = 0
        self.trips, self.rates = [math.inf, math.inf], [0.0, 0.0]  # best of the current and of the previous stretch
        self.alone = math.inf  # the trip of a frame that had the line to itself: no queue can be part of that one
        self.probes, self.probed = 0, math.inf  # frames that still have to go out alone; the best trip of those so far
        self.no_probe_before = 0.0
        self.turned = clock()
        self.void_before = 0.0

    @property
    def trip(self):
        """Seconds from sending a frame to its acknowledgement when nothing else is queued."""
        best = min(self.trips)
        return best if best < math.inf else 0.05

    def sent(self, size):
        self.frames.append((clock(), size, self.delivered, not self.frames))
        self.bytes += size

    def acked(self):
        """One frame has arrived. Returns (its size, how much longer than an empty line it took), or None if it says
        nothing about the line (the page was hidden meanwhile, or nothing was under way)."""
        if not self.frames:
            return None
        at, size, before, alone = self.frames.popleft()
        now = clock()
        self.bytes -= size
        self.delivered += size
        if at < self.void_before:
            return None
        if now - self.turned > self.MEMORY:
            self.turned = now
            self.rates = [0.0, self.rates[0]]
            if now < self.no_probe_before or self.alone < math.inf and self.trips[0] <= self._still_the_same():
                self.trips = [math.inf, self.trips[0]]
            else:
                # The way got longer, or the line was never empty and every trip had the queue in it. Taken for the
                # way itself, that would allow a longer queue, and so on: let it run empty and measure.
                self.probes, self.probed = self.PROBES, math.inf
        took = max(now - at, 0.001)
        self.rates[0] = max(self.rates[0], (self.delivered - before) / took)
        # A big frame's own time on the line is no part of the trip. When that was most of it, it says nothing about it.
        own = 0.0 if size <= 16_000 else size / max(self.rates)
        if own < took / 3:
            trip = took - own
            self.trips[0] = min(self.trips[0], trip)
            if alone or trip < self.alone < math.inf:
                self.alone = min(self.alone, trip)
            if alone:
                self.probed = min(self.probed, trip)
        if self.probes and alone:
            self.probes -= 1
            same = self.probed < math.inf and self.probed <= self._still_the_same()
            if same or not self.probes:
                self.probes = 0
                if self.probed < math.inf:
                    if not same:
                        self.alone = self.probed  # it did get longer
                    self.trips = [math.inf, self.probed]
                else:  # every one was too big to tell: what was known still counts
                    self.trips = [math.inf, min(self.trips)]
        return size, took - self.trip

    def stop_probing(self):
        """The line didn't run empty: a decoder that holds on to a frame until the next one comes, or no Wi-Fi. The
        pictures mustn't wait for it, nor soon again."""
        self.probes = 0
        self.no_probe_before = clock() + 300
        self.trips = [math.inf, min(self.trips)]

    def _still_the_same(self):
        """A trip up to this long is no reason to think that the way to the phone has changed."""
        return self.alone * 1.25 + 0.01

    def void(self):
        """What is under way now will be acknowledged late for a reason that isn't the line's."""
        self.void_before = clock()

    def room(self, fps, mbps, coming=0):
        """May another frame go out? `coming`: frames being encoded right now. mbps: what the encoder may produce, or
        None for JPEG. A fixed number of frames limited the frame rate to that many a round trip; the bytes are limited
        too, so that a slow line shows as fewer pictures and not as old ones."""
        count = len(self.frames) + coming
        if count == 0:
            return True
        if self.probes:
            return False
        if count >= min(max(math.ceil(self.trip * fps) + 2, self.FEWEST), self.MOST):
            return False
        carries = max(self.rates) * 1.25 or math.inf
        if mbps:
            carries = min(carries, mbps * 125_000)
        return self.bytes < max(32_000, carries * (0.1 + min(self.trip, 0.15)))


PROBE_WAIT = 0.6  # seconds without a word from the phone while a line should run empty (Link.probes)


class AutoQuality:
    """Picks the preset for a phone whose quality is "auto". When the line (or the phone) can't carry the pictures it
    steps down; after a calm stretch it steps back up. A step up that has to be undone right away isn't tried again
    for a while, twice as long each time, so it can't flip back and forth.

    Waiting for the phone's acknowledgements alone is no reason to step down: a long way to the phone does that too,
    and smaller pictures don't make it shorter. It counts when the frames also arrive late for their size, and a step
    down that didn't help is taken back."""
    LEVELS = ("low", "med", "high")  # "max" stays a choice of yours: it's only worth its data when zoomed far in
    WINDOW, LONGEST = 2.0, 5.0       # seconds per verdict; longer, up to this, while there are few frames to judge by
    CALM = 12.0                      # calm seconds before a step up
    BUSY = 0.25                      # the part of the time spent held up that asks for a step down
    HELD = 4.0                       # one wait this long is a phone that went away, not a slow one
    STICK = 60.0                     # seconds without stepping down after it turned out not to help

    def __init__(self):
        self.raised, self.raised_at = None, 0.0  # the level the last step up went to, while it is on probation
        self.barred, self.penalty = {}, {}  # level -> not before this time; level -> seconds it was barred for
        self.dropped = None                 # (level before the last step down, held-up part, frames a second then)
        self.stick_until = 0.0
        self.void()

    def void(self):
        """Forget the running window (the page was hidden, or the phone went away for a moment)."""
        self.calm_since = clock()
        self._restart()

    def _restart(self):
        self.t0 = clock()
        self.blocked = 0.0  # seconds held up handing frames to a connection that was backed up
        self.waited = 0.0   # seconds a frame that was due waited for acknowledgements
        self.sent = 0
        self.late, self.bytes = [], 0  # of the acknowledged frames: seconds later than on an empty line; their sizes

    def ack(self, size, late):
        self.late.append(late)
        self.bytes += size

    def wait(self, seconds):
        if seconds > self.HELD:
            self.void()
        else:
            self.waited += seconds

    def _line_is_full(self):
        # Late, and with frames big enough for their size to be the reason
        n = len(self.late)
        return n > 0 and sorted(self.late)[n // 2] > 0.05 and self.bytes / n > 8000

    def step(self, level):
        """Called once per stream turn; returns the level to use from now on."""
        now = clock()
        span = now - self.t0
        if span < self.WINDOW or (self.sent < 10 and span < self.LONGEST):
            return level
        # The two overlap: the next frame is held back while this one is still being handed over
        held = max(self.blocked, self.waited if self._line_is_full() else 0.0) / span
        sent = self.sent
        self._restart()
        i = self.LEVELS.index(level) if level in self.LEVELS else len(self.LEVELS) - 1
        dropped, self.dropped = self.dropped, None
        if held > self.BUSY and sent >= 2:
            self.calm_since = now
            if dropped and dropped[0] != level and held > dropped[1] * 0.75 and sent / span < dropped[2] * 1.15:
                self.stick_until = now + self.STICK
                return dropped[0]  # smaller pictures changed nothing: back to the better ones
            if i == 0 or now < self.stick_until:
                return level
            if self.raised == level and now - self.raised_at < 15:
                self.penalty[level] = min(self.penalty.get(level, 30) * 2, 600)
                self.barred[level] = now + self.penalty[level]
            self.raised = None
            self.dropped = level, held, sent / span
            return self.LEVELS[i - 1]
        if held > 0.08:
            self.calm_since = now
            return level
        if sent < 10:
            # Hardly anything was sent, which says nothing about the line: a step up stays on probation. It is still made,
            # or the text you stopped to read would stay blurry for good. It costs one key frame.
            self.raised_at += span
        if (now - self.calm_since >= self.CALM and i + 1 < len(self.LEVELS)
              and now >= self.barred.get(self.LEVELS[i + 1], 0)):
            self.calm_since = self.raised_at = now
            self.raised = self.LEVELS[i + 1]
            return self.raised
        return level


SCROLL_KEYS_FOR = 0.3  # seconds the keys of a scroll stay down after its last message
POINTER_MSGS = {"move", "rel", "down", "up", "click", "scroll"}
INPUT_MSGS = POINTER_MSGS | {"key", "combo", "text"}


def _number(v):
    """A finite number from a message, or ValueError (JSON lets NaN and Infinity through)."""
    v = float(v)
    if not math.isfinite(v):
        raise ValueError("not a finite number")
    return v


class Picture:
    """One prepared picture on its way to the encoder."""
    __slots__ = ("img", "head", "screen", "level", "gen", "video", "mbit", "again")

    def __init__(self, img, head, screen, level, gen, video, mbit):
        self.img, self.head, self.screen, self.level, self.gen, self.video = img, head, screen, level, gen, video
        self.mbit = mbit    # what H.264 may take for it, in megabits a second
        self.again = False  # sent before; this time only to make it sharper

    def repeat(self):
        copy = Picture(self.img, self.head, self.screen, self.level, self.gen, self.video, self.mbit)
        copy.again = True
        return copy


CLIENTS = set()  # the phones connected right now

PRESSES = {"down", "click", "scroll", "key", "combo", "text"}  # not "up": letting go counts however late it comes
LATE, LATE_PC = 2.0, 5.0  # seconds; /pc: a request may need a connection of its own first, which takes some trips more


class PageClock:
    """How late something from a page is. What was pressed while the Wi-Fi stalls waits in the phone and comes out when the
    Wi-Fi is back, on a screen nobody was looking at. Every ping and press carries the time on the page's own clock, which
    says nothing by itself. But the quickest ping of the last minute shows what that clock reads for something that comes
    straight here, and a press is late by what it took longer than that.

    What belongs together goes together: with the first one that is late everything pressed before that moment is refused,
    also what is young enough by itself. Else the end of a word and its Enter would land where the refused click didn't go.

    `era`: the page counts up when its clock has jumped (it stands still while some phones sleep). Without a ping since then
    nothing is known, and nothing is late. What comes from an era before the known one is."""
    MEMORY = 60  # seconds. Longer than a dead connection lasts; a link that has become slow for good is normal again after it

    def __init__(self):
        self.era, self.pings = None, deque()  # [(when it came, how far this PC's clock is ahead of the page's), ...], rising
        self.refused = -math.inf  # what the page's clock read, in seconds, when something was last too old

    def ping(self, at, era):
        if not _finite(at):
            return
        now = clock()
        ahead = now - at / 1000
        if era != self.era:
            self.era, self.refused = era, -math.inf
            self.pings.clear()
        while self.pings and self.pings[-1][1] >= ahead:
            self.pings.pop()
        self.pings.append((now, ahead))
        while self.pings[0][0] < now - self.MEMORY:
            self.pings.popleft()

    def late(self, at, era, most, together=True):
        """`together`: False for what may take long on its way for its size: it is judged by its own age alone."""
        if not self.pings or not _finite(at):
            return False
        if era != self.era:
            return type(era) is type(self.era) is int and era < self.era
        pressed, there = at / 1000, clock() - self.pings[0][1]  # there: what the page's clock reads now
        if there - pressed > most:
            self.refused = max(self.refused, there)  # only here: a refusal for going together mustn't bring on the next one
            return True
        return together and pressed < self.refused


def _finite(n):
    """A number to reckon with. JSON also has NaN, Infinity and whole numbers that no float can hold."""
    try:
        return type(n) in (int, float) and math.isfinite(n)
    except OverflowError:
        return False


PAGE_CLOCKS = {}  # (session, page) -> its PageClock; kept when the connection ends, as requests may still be under way


def page_clock(sid, page):
    for gone in [k for k in PAGE_CLOCKS if k[0] not in SESSIONS]:
        del PAGE_CLOCKS[gone]
    found = PAGE_CLOCKS[sid, page] = PAGE_CLOCKS.pop((sid, page), None) or PageClock()
    while len(PAGE_CLOCKS) > 200:
        del PAGE_CLOCKS[next(iter(PAGE_CLOCKS))]  # the one that has been away longest
    return found


class Client:
    BETTER_IN, BETTER_MOST = 10.0, 300.0  # seconds before the first try for a better encoder; at most between two

    def __init__(self, expires):
        self.expires = expires
        self.ws = None  # its socket, for messages that don't come from the stream
        self.transport = None  # and the connection under it
        self.page = None     # the page's own id, if it sent one
        self.page_clock, self.told_late = PageClock(), -math.inf
        self.tasks = []      # what runs for it: video, pointer, held_watch
        self.dead = False    # retired: whatever still arrives from it is ignored
        self.closed = False
        # Two workers, so the next picture is captured and shrunk while this one is encoded
        self.looker, self.encoder = ThreadPoolExecutor(max_workers=1), ThreadPoolExecutor(max_workers=1)
        self.quality = "auto"  # what the phone chose: a QUALITY name or "auto"
        self.level = "high"    # the QUALITY preset in use (on "auto", AutoQuality moves it)
        self.fps = 60
        self.wants_h264 = False  # the phone asks for "h264" when it can decode it
        self.gen = 0  # bumped by every codec change: a picture from before it is dropped
        self.force = True
        self.view = FULL_VIEW  # the part of the screen the phone is zoomed in on
        self.seen = 0  # how many of its own pixels wide the phone shows the whole screen (0: it has not said)
        self.screen = SCREENS[0]
        self.rect = self.screen.rect
        self.ready = asyncio.Event()    # the phone has said what it wants (or it is taking too long)
        self.running = asyncio.Event()  # cleared while the page is hidden
        self.running.set()
        self.link, self.auto = Link(), AutoQuality()
        self.moved = asyncio.Event()  # a frame arrived or was given up: there may be room for another
        # The encoder worker's own: nobody else touches these
        self.enc = None    # the encoder in use
        self.live = None   # the encoder whose pictures the phone's decoder is following without a gap
        self.keys_made = 0
        self.fails = self.misses = 0  # in a row: encoder failures; pictures it made nothing usable of
        self.h264_at = 0.0  # not before this time (after a failure)
        self.better_at, self.better_in = 0.0, self.BETTER_IN  # on a second-best encoder: when to try for a better one
        # Key frame requests come from the event loop while encode() runs on the worker: a counter can't lose one the
        # way a flag set between the check and the clear could.
        self.key_requests = 0
        self.pictured = False  # it has been sent a picture
        self.front = None      # the program in front, as last told to it
        self.held = set()
        self.keys = {}  # what for ("click", "scroll" or the held button) -> the keys of HOLD_KEYS it is made with
        self.scroll_end = None  # the timer that lets go of a scroll's keys
        self.astray = True  # the mouse pointer may be on a screen this phone isn't showing
        self.brought = -math.inf  # when it was last brought to this phone's screen
        self.seq = 0  # the phone numbers its pointer messages; "cur" tells it the last one that has taken effect
        self.last_msg = time.monotonic()

    @property
    def monitor(self):
        """The number of its screen in the list (0 when that one has just gone)."""
        return SCREENS.index(self.screen) if self.screen in SCREENS else 0

    @property
    def codec(self):
        return "h264" if self.wants_h264 and self.fails < 3 else "jpeg"

    def watch(self, index):
        """Switches to screen number `index`; False if there is none."""
        if not 0 <= index < len(SCREENS):
            return False
        self.screen = SCREENS[index]
        self.rect = self.screen.rect  # taps right after the switch land on the new screen
        self.view = FULL_VIEW
        self.force = True
        return True

    def lost_screen(self):
        """Its screen was unplugged or went to sleep: go to the main one, holding nothing."""
        main = next((i for i, s in enumerate(SCREENS) if s.rect["left"] == s.rect["top"] == 0), 0)
        self.watch(main)
        self.astray = True
        if self.release_buttons():
            self.tell({"t": "released"})

    def tell(self, m):
        """Sends the phone something outside the stream, without waiting for it."""
        if self.ws is not None:
            background(self.ws.send_json(m))

    def retire(self):
        """It loses control at this moment, whatever its connection still has under way. The socket itself is for the
        caller to close."""
        self.dead = True
        CLIENTS.discard(self)
        for task in self.tasks:
            task.cancel()
        self.close()
        keep_awake()

    def bring_pointer(self):
        """After the phone switched screens: brings the mouse pointer along. Left on the other screen it is out of the
        phone's sight, and trackpad taps would click whatever is under it there. When the phone didn't ask for the switch
        (it connected, or its screen was unplugged) this waits for its first touch: connecting moves nobody's mouse."""
        if VIEW_ONLY:
            return
        self.astray = any(c.held for c in CLIENTS)  # not in the middle of a drag: after it, then
        if self.astray:
            return
        r, (x, y) = self.rect, cursor_pos()
        if not (0 <= x - r["left"] < r["width"] and 0 <= y - r["top"] < r["height"]):
            move_to(r["left"] + r["width"] // 2, r["top"] + r["height"] // 2)
            self.brought = clock()

    def pause(self, on):
        """The page is hidden (on) or back. Hidden, it gets no pictures and no pointer; back, it starts with a key frame,
        because the browser may have thrown its decoder away."""
        if on == (not self.running.is_set()):
            return
        self.link.void()  # what it acknowledges after this says nothing about the line
        self.auto.void()
        if on:
            self.running.clear()
            self.encoder.submit(self._put_back)
        else:
            self.key_requests += 1
            self.force = True
            self.running.set()
        keep_awake()

    def look(self, last_key, force, until=0.0):
        """Runs on the phone's first worker: the newest picture of its monitor, cut out and shrunk. Returns (screen, its
        rect, change key, Picture or None if nothing changed, when it was found if that took waiting, else None). While things are moving it keeps
        looking until `until`: the PC's own pictures don't come in step with ours, and one that is a moment late would
        otherwise be shown a whole turn later.
        The mouse pointer isn't part of the picture (cursor_feed reports it), so moving the mouse costs no frame."""
        waited = False
        while True:
            screen, level, view, gen = self.screen, self.level, self.view, self.gen
            size = enough(level, self.seen, view)
            video = self.wants_h264 and clock() >= self.h264_at  # part of the key: H.264 is tried again by itself
            frame, version, rect = screen.latest()
            found = clock()
            key = (screen, version, level, size, rect["width"], rect["height"], view, video)
            if force or key != last_key:
                break
            if found + 0.003 > until or screen.cam is None:
                return screen, rect, key, None, None
            time.sleep(0.002)
            waited = True
        img, head = prepare(frame, QUALITY[size][0], view, video)
        return screen, rect, key, Picture(img, head, screen, level, gen, video, QUALITY[size][2]), found if waited else None

    def encode(self, pic):
        """Runs on the phone's second worker: Picture -> ([(message, H.264 decoder config or None), ...], whether the
        picture has to follow once more as H.264), or None if nothing can be sent. Mostly one message; two when the
        encoder was late with one. Every one this returns must be sent, in order, or be made up for with a key request:
        the ones after it build on it."""
        if pic.video and clock() >= self.h264_at:
            want = (pic.img.shape[1], pic.img.shape[0], pic.mbit, self.fps)
            try:
                if self.enc is None or self.enc.want != want:
                    kept = SHELF.take(want)  # first: the shelf has no room for both
                    self._put_back()
                    self.enc = kept
                if self.enc is None:
                    if not self.pictured:  # something to look at while the encoder opens
                        return [(self._quick_jpeg(pic), None)], True
                    self.enc = SHELF.open(want)
                    self.better_at, self.better_in = clock() + self.BETTER_IN, self.BETTER_IN
                elif SHELF.second_best(self.enc) and clock() >= self.better_at:
                    self.enc = SHELF.better(self.enc) or self.enc  # a new one starts with a key frame by itself
                    self.better_in = min(self.better_in * 2, self.BETTER_MOST)
                    self.better_at = clock() + self.better_in
                wanted = self.key_requests
                key = self.live is not self.enc or wanted != self.keys_made
                made = [self.enc.encode(pic.img, pic.head, key), *self.enc.more]
                while made and (made[0][0] is None or (key and made[0][0][0] != H264_KEY)):
                    made.pop(0)
                if not made:
                    # Nothing yet, or something the phone's decoder can't follow without a key frame: not sent, and the
                    # next picture asks for one again. (An encoder that hands pictures out one late does this once.)
                    self.misses += 1
                    if self.misses > 10:
                        raise RuntimeError("the encoder makes no key frame")
                    return None
                if key:
                    self.live, self.keys_made = self.enc, wanted
                self.fails = self.misses = 0
                return made, False
            except Exception as e:
                # A graphics driver restart, sleep: usually a new encoder works. Not at once every time, though, as each
                # try holds everything up; pictures go out as JPEG meanwhile.
                self.enc = self.live = None
                self.misses = 0
                self.fails += 1
                self.h264_at = clock() + min(0.2 * 4 ** (self.fails - 1), 60)
                if self.fails in (1, 3):
                    print(f"[!] H.264 encoding failed ({e}); sending JPEG "
                          + ("instead" if self.fails > 1 else "for a moment"))
        return [(encode_jpeg(pic.img, pic.level, pic.head), None)], False

    def _quick_jpeg(self, pic):
        """The first picture of a connection, small: a full-size JPEG would hold up the key frame behind it."""
        h, w = pic.img.shape[:2]
        width = min(w, QUALITY["low"][0])
        small = cv2.resize(pic.img, (width, max(round(h * width / w), 1)), interpolation=cv2.INTER_AREA)
        return encode_jpeg(small, "low", pic.head)

    def _put_back(self):
        """Runs on the encoder worker: hands the encoder over for the next one who wants the same."""
        enc, self.enc, self.live = self.enc, None, None
        if enc is not None:
            SHELF.give(enc)

    def outdated(self, pic):
        """The phone has chosen another screen, preset or codec since this picture was taken. (Not another part of the
        screen: the picture says itself which part it shows, and during a pan an older part is better than none.)"""
        return pic.screen is not self.screen or pic.level != self.level or pic.gen != self.gen

    def point(self, m):
        r = self.rect
        x = min(max(_number(m["x"]), 0.0), 1.0)
        y = min(max(_number(m["y"]), 0.0), 1.0)
        x, y = r["left"] + x * (r["width"] - 1), r["top"] + y * (r["height"] - 1)
        if not on_a_monitor(x, y):  # the screen was just unplugged: Windows would click at the edge of another one
            raise ValueError("that screen is gone")
        return x, y

    def handle(self, m):
        """One message from the phone. Returns a reply to send back, or None."""
        t = m.get("t")
        if t == "ack":
            arrived = self.link.acked()
            if arrived:
                self.auto.ack(*arrived)
            self.moved.set()
        elif t == "pause":
            self.pause(m["on"] is True)
        elif t == "ping":  # the phone's heartbeat: the answer tells it the PC is alive and how long the trip takes
            n = m.get("n", 0)
            self.page_clock.ping(n, m.get("e"))
            return {"t": "pong", "n": n if _finite(n) else 0}
        elif t in INPUT_MSGS:
            try:
                if VIEW_ONLY:
                    pass
                elif t in PRESSES and self.page_clock.late(m.get("pt"), m.get("e"), LATE):
                    self.refuse_late(t, m)
                else:
                    self.act(t, m)
            finally:  # even a message that was refused has been dealt with: the phone stops waiting for it
                s = m.get("s")
                if type(s) is int and t in POINTER_MSGS:
                    self.seq = s & 0x7FFFFFFF
        elif t == "monitor":
            self.watch(int(m["i"]))
        elif t == "quality" and (m.get("v") in QUALITY or m.get("v") == "auto"):
            self.quality = m["v"]
            if self.quality != "auto":
                self.level = self.quality
            elif self.level not in AutoQuality.LEVELS:
                self.level = AutoQuality.LEVELS[-1]
            self.force = True
        elif t == "fps":
            self.fps = min(max(int(m["v"]), 5), 60)
            self.ready.set()  # the last of the three things the page says first
        elif t == "view":  # the part of the screen the phone is zoomed in on; it gets that part, sharp
            x, y, w, h = (_number(m[k]) for k in "xywh")
            w, h = min(max(w, 0.02), 1.0), min(max(h, 0.02), 1.0)
            x, y = min(max(x, 0.0), 1.0 - w), min(max(y, 0.0), 1.0 - h)
            self.view = (round(x, 4), round(y, 4), round(w, 4), round(h, 4))
        elif t == "seen":
            self.seen = min(max(int(_number(m["w"])), 1), 65535)
        elif t == "codec":
            self.wants_h264 = m.get("v") == "h264" and av is not None
            self.gen += 1
            self.key_requests += 1
            self.force = True
        elif t == "keyframe":  # the phone's decoder reset; it needs a key frame to start again
            self.key_requests += 1
            self.force = True
        return None

    def refuse_late(self, t, m):
        """Not done, and the phone hears it: once for everything that comes out together."""
        b = m.get("b", "left")
        if t == "down" and b in BUTTONS and b not in self.held:  # the phone mustn't think it holds something
            self.tell({"t": "released", "b": b})
        if clock() - self.told_late >= 0.5:
            self.told_late = clock()
            self.tell({"t": "late"})

    def act(self, t, m):
        """Mouse and keyboard messages: the only place a phone's message turns into input on this PC."""
        mods = hold_keys_of(m) if t in ("down", "click", "scroll") else ()  # first: a refused message does nothing
        if t in ("down", "up", "click"):
            end_scrolls()
        self.screen.next_gdi = 0.0  # without fast capture: look at once what it did
        if self.astray and t in ("rel", "down", "click", "scroll") and "x" not in m:
            self.bring_pointer()
        if t in ("down", "click") and "x" not in m and clock() - self.brought < UNSEEN:
            # A tap on the trackpad (the second one of a double click too) at a place the phone never saw: it only
            # brought the pointer.
            if t == "down" and m.get("b", "left") in BUTTONS:  # the phone mustn't think it holds something
                self.tell({"t": "released", "b": m.get("b", "left")})
            return
        if t == "move":
            move_to(*self.point(m))
        elif t == "rel":
            move_rel(max(min(int(m["dx"]), 2000), -2000), max(min(int(m["dy"]), 2000), -2000))
        elif t in ("down", "up"):
            b = m.get("b", "left")
            if b in BUTTONS:
                at = None
                if "x" in m:
                    try:
                        at = self.point(m)
                    except ValueError:  # letting go counts wherever it happens
                        if t == "down":
                            raise
                if t == "up" and self.holder(b) not in (None, self):
                    return  # another phone took the button over meanwhile: this "up" would end that one's hold
                if t == "down":
                    self.take(b)
                if at:
                    move_to(*at)
                if t == "down":
                    try:
                        down = self.hold(b, mods) and press(b)
                    except Exception:
                        self.free(b)
                        raise
                    if down:
                        self.held.add(b)
                    else:  # the lock screen or a UAC prompt is up: the phone mustn't think it holds something
                        self.free(b)
                        self.tell({"t": "released", "b": b})
                elif b in self.held:  # else the PC let go of it already; a second right "up" could open a menu
                    self.drop(b)
        elif t == "click":
            b = m.get("b", "left")
            if b in BUTTONS:
                at = self.point(m) if "x" in m else None
                self.take(b)
                if at:
                    move_to(*at)
                if b not in self.held:  # while it holds this button, a click would let go of it
                    try:
                        if self.hold("click", mods) and press(b):
                            let_go(b)
                    finally:
                        self.free("click")
        elif t == "scroll":
            if mods != self.keys.get("scroll", ()):
                end_scrolls()
            if not self.hold("scroll", mods):
                return
            if mods:  # they stay down until the scroll is over: pressing Shift 60 times a second would bring up Sticky Keys
                if self.scroll_end is not None:
                    self.scroll_end.cancel()
                self.scroll_end = asyncio.get_running_loop().call_later(SCROLL_KEYS_FOR, self.free, "scroll")
            wheel(max(min(int(m.get("dy", 0)), 2400), -2400), max(min(int(m.get("dx", 0)), 2400), -2400))
        elif t == "key":
            combo([str(m["key"])])
        elif t == "combo":
            combo([str(k) for k in list(m["keys"])[:5]])
        elif t == "text":
            type_text(str(m["s"])[:500])

    def holder(self, b):
        """The phone holding button b (the PC has one of each, however many phones there are), or None."""
        return self if b in self.held else next((c for c in CLIENTS if b in c.held), None)

    def take(self, b):
        """Before this phone uses button b: ends another phone's hold of it, and tells that phone."""
        other = self.holder(b)
        if other not in (None, self):
            other.drop(b)
            other.tell({"t": "released", "b": b})

    def hold(self, what, mods):
        """Presses the keys that go with `what` until free(what). False, and none of them is down, if Windows refuses."""
        was, now = self.keys.pop(what, ()), []
        for k in mods:
            if not hold_key(k):
                break
            now.append(k)
        for k in was:  # after pressing: a key it goes on with isn't let go of in between
            free_key(k)
        if now:
            self.keys[what] = tuple(now)
        if len(now) < len(mods):
            self.free(what)
            return False
        return True

    def free(self, what):
        if what == "scroll":
            timer, self.scroll_end = self.scroll_end, None
            if timer is not None:
                timer.cancel()
        for k in reversed(self.keys.pop(what, ())):
            free_key(k)

    def drop(self, b):
        """Lets go of button b, and then of the keys it was held with: a drag with Ctrl copies only if Ctrl is still down
        at the drop."""
        self.held.discard(b)
        let_go(b)
        self.free(b)

    def release_buttons(self):
        """Lets go of every mouse button this phone is holding, and of every key; True if there was a button."""
        held = list(self.held)
        for b in held:
            self.drop(b)
        for what in list(self.keys):
            self.free(what)
        return bool(held)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.release_buttons()
        # Both after whatever is still running on that thread
        self.encoder.submit(self._put_back)
        self.looker.submit(close_mss)
        self.encoder.shutdown(wait=False)
        self.looker.shutdown(wait=False)


class Settling:
    """How often a picture that has stopped changing is sent again (H.264 only). The last picture of a scroll is the
    poorest: the encoder spends little on one, and only sharpens what stands still with the pictures after it."""
    FULL, SHORT = 35, 4        # repeats after real movement; after a small change, such as a blinking caret
    EVERY = 1 / 30             # seconds between two
    BIG = 4000                 # bytes: a picture that says a lot changed

    def __init__(self):
        self.left, self.changes = 0, deque(maxlen=3)

    def changed(self, size):
        """A picture with something new in it went out, this big."""
        now = clock()
        self.changes.append(now)
        moving = len(self.changes) == 3 and now - self.changes[0] < 0.3
        self.left = max(self.left, self.FULL if size >= self.BIG or moving else self.SHORT)


async def stream(ws, c):
    """The video: at most c.fps times a second the newest picture goes to the encoder and out, if there is a new one.
    The next picture is taken while the last one is being encoded and sent."""
    loop = asyncio.get_running_loop()
    last_key, meta, can_see = None, None, True
    settle, last_pic, last_out = Settling(), None, 0.0  # last_out: when a picture was last handed to the encoder
    changed_at = 0.0  # when the picture last changed
    sending = None    # the task encoding and sending the picture before this one

    async def send(pic):
        if c.outdated(pic) or not c.running.is_set():
            c.force = True
            return
        made = await loop.run_in_executor(c.encoder, c.encode, pic)
        if made is None:
            c.force = True
            return
        messages, again = made
        if c.outdated(pic) or not c.running.is_set():  # it changed its mind while this was encoded
            c.key_requests += 1  # what follows it can't be decoded without it, so that starts afresh
            c.force = True
            return
        for data, config in messages:
            if config:
                await ws.send_json(config)
            c.link.sent(len(data))
            c.pictured = True
            now = clock()
            await ws.send_bytes(data)
            c.auto.blocked += clock() - now  # only takes time when the connection is backed up
        if again:
            c.force = True
        if not pic.again:
            c.auto.sent += len(messages)
            if data[0] != JPEG_FRAME:
                settle.changed(max(len(d) for d, _ in messages))

    def sent(task):
        c.moved.set()  # it may have been given up: then no acknowledgement will come to say there is room

    try:  # the page says which codec, quality and frame rate it wants first; don't start with a guess
        await asyncio.wait_for(c.ready.wait(), 0.3)
    except asyncio.TimeoutError:
        pass
    next_tick = clock()
    c.auto.void()
    try:
        while not ws.closed:
            if not c.running.is_set():
                await c.running.wait()
                next_tick, last_pic, settle.left = clock(), None, 0
            asked = clock()
            while True:
                if sending and sending.done():
                    sending.result()  # its failure ends the stream
                    sending = None
                c.moved.clear()
                if c.link.room(c.fps, QUALITY[enough(c.level, c.seen, c.view)][2] if c.codec == "h264" else None, 1 if sending else 0):
                    break
                try:
                    await asyncio.wait_for(c.moved.wait(), PROBE_WAIT if c.link.probes else None)
                except asyncio.TimeoutError:
                    c.link.stop_probing()
            if time.monotonic() > c.expires:
                c.release_buttons()  # closing can take a while when the phone is gone
                await ws.close(code=4001, message=b"session expired")
                return
            if not c.running.is_set():
                continue
            now = clock()
            if next_tick > now:
                await asyncio.sleep(next_tick - now)
            else:  # the picture was due already: the part of that delay spent waiting for the phone's acks counts
                c.auto.wait(min(now - asked, now - next_tick))
            # At most c.fps pictures a second; after a stall, carry on from now instead of bursting to catch up.
            turn = 1 / c.fps
            next_tick = max(next_tick + turn, clock() - turn)
            if c.quality == "auto":
                # From the preset whose size goes out: a step down that changes nothing would be taken back as no help.
                # A step up counts only above the level, which an upright phone's narrower picture doesn't lower
                size = enough(c.level, c.seen, c.view)
                level, order = c.auto.step(size), tuple(QUALITY)
                if order.index(level) < order.index(size) or order.index(level) > order.index(c.level):
                    c.level, c.force = level, True
            force, c.force = c.force, False
            looking_at = c.screen
            now = clock()
            repeat_due = settle.left > 0 and last_pic is not None
            until = now + 0.8 * turn if now - changed_at < 0.25 else 0.0
            if repeat_due:
                until = min(until, last_out + settle.EVERY)
            try:
                screen, rect, last_key, pic, found = await loop.run_in_executor(c.looker, c.look, last_key, force, until)
            except Exception as e:
                c.force = c.force or force
                if looking_at is not c.screen:  # that screen was unplugged meanwhile, or the phone switched away
                    continue
                if can_see:
                    can_see = False
                    print(f"[!] screen capture failed ({e}); retrying every second")
                    why = "locked" if isinstance(e, ScreenLocked) or desktop_locked() else "error"
                    await ws.send_json({"t": "capture", "ok": False, "why": why})
                await asyncio.sleep(1)
                continue
            if not can_see:
                can_see = c.force = True
                print("[+] screen capture is back")
                await ws.send_json({"t": "capture", "ok": True})
            if screen is not c.screen:  # the phone switched monitors meanwhile (and set c.force)
                continue
            c.rect = rect
            # The settings go out even while the picture stands still (the phone's ping every
            # 2 s and its answer are the heartbeat).
            new_meta = {"t": "meta", "mon": c.monitor, "count": len(SCREENS), "w": rect["width"], "h": rect["height"],
                        "mons": [{"w": s.rect["width"], "h": s.rect["height"]} for s in SCREENS],
                        "q": c.quality, "lv": c.level, "fps": c.fps, "audio": soundcard is not None, "codec": c.codec,
                        "ro": VIEW_ONLY, "pc": not VIEW_ONLY}
            if new_meta != meta:
                meta = new_meta
                await ws.send_json(meta)
            if pic is not None:
                changed_at = now
                if found:  # it came between two turns: keep in step with it (a little early, as looking can wait)
                    next_tick = max(next_tick, found + turn - 0.002)
                last_pic = pic if pic.video else None
            elif repeat_due and not (sending and not sending.done()) and clock() >= last_out + settle.EVERY - 0.002:
                pic = last_pic.repeat()
                settle.left -= 1
            else:
                continue
            if sending:
                await sending
            last_out = clock()
            sending = background(send(pic))
            sending.add_done_callback(sent)
    finally:
        if sending:
            sending.cancel()


async def cursor_feed(ws, c):
    """Tells the phone where the mouse pointer is and what shape it has, whoever moved it: 60 times a second while
    something changes, 10 times a second while nothing does. The phone draws the pointer itself, on top of the video."""
    last, quiet = None, 0
    while not ws.closed:
        if not c.running.is_set():  # the page is hidden
            await c.running.wait()
            last = None
        x, y, kind = cursor_state()
        r = c.rect
        state = (round((x - r["left"]) / max(r["width"] - 1, 1), 5),
                 round((y - r["top"]) / max(r["height"] - 1, 1), 5), kind, c.seq)
        if state != last:
            last, quiet = state, 0
            await ws.send_json({"t": "cur", "x": state[0], "y": state[1], "k": kind, "s": c.seq})
        else:
            quiet += 1
        await asyncio.sleep(1 / 60 if quiet < 60 else 0.1)


async def held_watch(ws, c):
    """Lets go of a held mouse button when the phone has gone quiet (walked out of range mid-drag, switched apps with
    Hold on) without waiting for the connection to time out. A task of its own that never waits on a send, so a
    connection that is backed up can't delay it."""
    while not ws.closed:
        await asyncio.sleep(0.5)
        if c.held and time.monotonic() - c.last_msg > HELD_TIMEOUT and c.release_buttons():
            print("[!] a phone went quiet with a mouse button held: let go of it")
            background(ws.send_json({"t": "released"}))


async def hang_up(ws, transport, code, message, linger=0):
    """Closes a socket whose phone may be long gone: a goodbye if it goes through at once, and then the connection.
    `linger`: seconds for the goodbye to get out. Cutting the connection takes back what is still on its way."""
    try:
        await asyncio.wait_for(ws.close(code=code, message=message, drain=False), 2)
    except (asyncio.TimeoutError, ConnectionError):
        pass
    finally:  # whatever went wrong with the goodbye: a phone that was signed out keeps no connection
        if transport is not None:
            await asyncio.sleep(linger)
            transport.abort()


PAGE_ID = re.compile(r"[A-Za-z0-9_-]{16,40}")


async def ws_handler(req):
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=64 * 1024, compress=False)  # frames are compressed already
    await ws.prepare(req)
    expires = session_expiry(req)
    if not same_origin(req) or expires is None:
        await ws.close(code=4001, message=b"sign in")
        return ws
    print(f"[+] {req.remote} connected ({'watching only' if VIEW_ONLY else 'now controlling this PC'})")
    # No awaits from here to the first message: by then the page's older connection has nothing left to say.
    c, sid = Client(expires), session_id(req)
    arrived(sid)
    c.ws = ws
    if re.fullmatch("[0-9]{1,3}", req.query.get("mon", "")):
        c.watch(int(req.query["mon"]))  # so a reconnect doesn't show screen 1 first
    if PAGE_ID.fullmatch(req.query.get("page", "")):
        c.page = req.query["page"]
        c.page_clock = page_clock(sid, c.page)
    CLIENTS.add(c)
    if c.page:
        # The same page is back while its last connection still looks alive (the Wi-Fi stalled). Taps still under way on
        # that one would be carried out late, and its held_watch would let go of what the page holds by then.
        for old in [o for o in CLIENTS if o is not c and o.page == c.page and OPEN_SOCKETS.get(o.ws) == sid]:
            old.retire()
            background(hang_up(old.ws, old.transport, 4000, b"replaced"))
    keep_awake()
    c.transport = req.transport
    tasks = c.tasks = [asyncio.create_task(work(ws, c)) for work in (stream, cursor_feed, held_watch)]

    def ended(task):
        # The video or the pointer task stopped by itself. The phone's pings would still be answered, so it would
        # sit on a frozen picture: drop the connection, and the phone reconnects.
        if task.cancelled():
            return
        e = task.exception()
        if e is not None and not isinstance(e, ConnectionError):
            print(f"[!] the stream to {req.remote} stopped ({e!r}); the phone will reconnect")
        if ws.closed:
            return
        background(ws.close(code=1011, message=b"stream stopped"))

    for task in tasks:
        task.add_done_callback(ended)
    OPEN_SOCKETS[ws] = sid
    note_device(req, sid)
    try:
        async for msg in ws:
            if c.dead:
                continue
            c.last_msg = time.monotonic()
            if c.last_msg > c.expires:
                c.release_buttons()
                await ws.close(code=4001, message=b"session expired")
                break
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                shown = c.screen
                reply = c.handle(msg.json())
                if c.screen is not shown:
                    c.bring_pointer()
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
                logging.getLogger("aiohttp.server").error("phone message", exc_info=True)
                continue
            if reply:  # not awaited: a backed-up connection mustn't hold up the next message (it may be a button's "up")
                background(ws.send_json(reply))
    except ConnectionError:  # the phone dropped while a reply was on its way
        pass
    finally:
        gone_from(ws, c.last_msg)
        for task in tasks:
            task.cancel()
        CLIENTS.discard(c)
        c.close()
        keep_awake()
        print(f"[-] {req.remote} disconnected")
    return ws


OPEN_SOCKETS = {}  # socket -> session; closed at shutdown or sign-out, so a phone loses control at that moment
LAST_HERE = {}     # session -> when it last had a connection or asked for something
LAST_CONNECTED = {}  # session -> when it last had a connection, or whoever sits at this PC was last told that it came
SILENT = 10        # seconds: a page that is there says something every 2. One that is gone keeps its connection for up to 30
MESSAGES = None    # Windows' messages for the start without the PC window; the window shows them itself


def last_word(sid):
    """When a page of this phone that is still connected last said something."""
    return max((c.last_msg for c in CLIENTS if not c.dead and OPEN_SOCKETS.get(c.ws) == sid), default=-math.inf)


def arrived(sid, asking=False):
    """A signed-in phone is here. Whoever sits at this PC is told, each time one comes, and nothing switches that off. The same
    phone again within message.GAP seconds was never really away. `asking`: it asks for something (/pc). That doesn't count as
    a connection: a phone that only asks now and then is still told of when it connects."""
    now = time.monotonic()
    for times in (LAST_HERE, LAST_CONNECTED):
        for gone in [s for s in times if s not in SESSIONS]:
            del times[gone]
    before = (LAST_HERE if asking else LAST_CONNECTED).get(sid, -math.inf)
    new = now - last_word(sid) >= SILENT and now - before >= message.GAP
    LAST_HERE[sid] = now
    if new or not asking:
        LAST_CONNECTED[sid] = now
    if new and PIPE:
        PIPE.send("arrived")
    elif new and MESSAGES:
        MESSAGES.show(message.CONNECTED)


def gone_from(ws, heard=None):
    """This connection is over. `heard`: when the page last said something. Silent for long, it was gone by then."""
    sid = OPEN_SOCKETS.pop(ws, None)
    if sid in SESSIONS and heard is not None:
        now = time.monotonic()
        at = now if now - heard < SILENT else heard
        for times in (LAST_HERE, LAST_CONNECTED):
            times[sid] = max(times.get(sid, -math.inf), at)


def background(coro):
    """A task that nobody waits for. A phone dropping in the middle of a send is expected; other failures are reported."""
    task = asyncio.create_task(coro)
    task.add_done_callback(report_failure)
    return task


def report_failure(task):
    e = None if task.cancelled() else task.exception()
    if e is not None and not isinstance(e, ConnectionError):
        logging.getLogger("aiohttp.server").error("in the background", exc_info=e)


def keep_awake():
    """For as long as a phone is watching. Keeps the PC and its screens from going to sleep: watching is no input to Windows, which
    turned the screens (and with them the picture) off after its usual minutes. Windows ties this to the calling
    thread, so only ever call it on the event loop's."""
    on = any(c.running.is_set() for c in CLIENTS)
    if on != AWAKE[0]:
        AWAKE[0] = on
        # And ahead of whatever else keeps the processor busy (a render, a game).
        # ABOVE_NORMAL_PRIORITY_CLASS, or NORMAL while nobody watches.
        _own_process("SetPriorityClass", 0x8000 if on else 0x20)
        # ES_CONTINUOUS, with ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
        ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(0x80000003 if on else 0x80000000))


AWAKE = [False]


async def housekeeping():
    """Every 2 seconds: has a monitor come or gone, and is anybody still using the graphics card's encoders?"""
    idle = 0
    while True:
        await asyncio.sleep(2)
        watching = any(c.running.is_set() for c in CLIENTS)
        idle = 0 if watching else idle + 1
        if idle >= 5:  # not at once: a phone that lost the Wi-Fi for a moment comes back for the same encoder
            SHELF.clear()
        elif SHELF.stale():
            await asyncio.to_thread(SHELF.clear, SHELF.KEEP_FOR)
        try:
            check_screens()
        except Exception as e:
            print(f"[!] couldn't check the PC's screens ({e})")


async def start_housekeeping(app):
    tasks = [background(housekeeping()), background(retry_releases()), background(watch_front())]
    yield
    for task in tasks:
        task.cancel()
    SHELF.clear()


async def close_sockets(app):
    # All at once, a second at most each: a phone that dropped off Wi-Fi mustn't hold up stopping
    await asyncio.gather(*(asyncio.wait_for(ws.close(code=1001, message=b"PhoneRemote stopped"), 0.5 if PIPE else 1)
                           for ws in list(OPEN_SOCKETS)), return_exceptions=True)


# ---------------------------------------------------------------- PC audio (what the speakers play)
def audio_packets(rec):
    """All the sound Windows has recorded since the last call: a list of float32 arrays (left, right, left, ...).

    soundcard's own record() is not used. After 40 ms without data it decides the PC is silent and makes up that much
    quiet audio, even when the wait was only this thread being held up and the real audio is sitting in the buffer.
    That stretched the sound and left gaps in it. Its default buffer is also just 22 ms, so a short hold-up lost audio."""
    mf = soundcard.mediafoundation
    parts = []
    while rec._capture_available_frames():
        ptr, frames, flags = rec._capture_buffer()
        if ptr == mf._ffi.NULL:
            raise RuntimeError("Windows gave no capture buffer")
        if not frames:
            break
        part = np.frombuffer(mf._ffi.buffer(ptr, frames * 8), dtype="float32").copy()  # 2 channels x 4 bytes
        if flags & mf._ole32.AUDCLNT_BUFFERFLAGS_SILENT:
            part[:] = 0
        parts.append(part)
        rec._capture_release(frames)
    return parts


QUIET = {"t": "quiet"}  # goes between the chunks where a sound has ended: what follows a pause isn't late
AUDIO_RETRY = 20.0  # seconds without a working speaker before a phone is told there is no sound


def record_audio(loop, push, stop):
    """Worker thread: loopback-records the default speaker and pushes 20 ms chunks of 16-bit stereo PCM.
    While the PC plays nothing, nothing is pushed. A speaker that goes away (headphones unplugged, a monitor asleep, its
    format changed) ends the recording with an error; Windows has another one a moment later, so it starts again on
    that. Only when nothing has worked for AUDIO_RETRY seconds is the exception pushed, and that's the end."""
    def hand_over(item):
        try:
            loop.call_soon_threadsafe(push, item)
            return True
        except RuntimeError:  # the event loop has closed (server stopping)
            return False

    ole32 = ctypes.windll.ole32
    ole32.CoInitializeEx(None, 0)  # COM for this thread (dxcam leaves the main thread single-threaded)
    good, said = time.monotonic(), False  # until when recording worked; whether its failure was reported
    try:
        while not stop.is_set():
            opened = []
            try:
                if not _record_speaker(hand_over, stop, opened):
                    return
                good, said = time.monotonic(), False
            except Exception as e:
                now = time.monotonic()
                if not said:
                    said = True
                    print(f"[!] the PC's sound can't be recorded ({type(e).__name__}); trying again")
                if opened and now - opened[0] > 2:  # one that opens and fails at once doesn't count as working
                    good = now
                if now - good > AUDIO_RETRY:
                    hand_over(e)
                    return
                stop.wait(0.5)
    finally:
        ole32.CoUninitialize()


def _watch_speaker(speaker_id, moved, done):
    """Notices a new default output (e.g. headphones plugged in). Asking Windows takes 10-40 ms, so it has its own
    thread and never holds up the audio."""
    ole32 = ctypes.windll.ole32
    ole32.CoInitializeEx(None, 0)
    try:
        while not done.wait(2):
            try:
                if soundcard.default_speaker().id != speaker_id:
                    moved.set()
                    return
            except Exception as e:  # no speaker: look again
                say_once(f"[!] couldn't look which speaker the PC uses ({type(e).__name__})")
    finally:
        ole32.CoUninitialize()


def _record_speaker(hand_over, stop, opened):
    """Records the speaker Windows uses now, until it uses another one or `stop`. False if nobody is there to take the
    sound any more. Puts the time it began recording in `opened`."""
    samples = AUDIO_CHUNK * 2
    speaker = soundcard.default_speaker()
    mic = soundcard.get_microphone(id=speaker.id, include_loopback=True)  # by id: names can match a mic
    moved, done = threading.Event(), threading.Event()
    threading.Thread(target=_watch_speaker, args=(speaker.id, moved, done), daemon=True).start()
    sounding = False  # chunks went out since the last QUIET
    try:
        # Room for half a second, so nothing is lost when this thread has to wait for the video threads.
        with mic.recorder(samplerate=AUDIO_RATE, channels=2, blocksize=AUDIO_RATE // 2) as rec:
            direct = all(hasattr(rec, a) for a in
                         ("_capture_available_frames", "_capture_buffer", "_capture_release"))
            held, have, last = [], 0, time.monotonic()
            opened.append(last)
            while not (stop.is_set() or moved.is_set()):
                if direct:
                    parts = audio_packets(rec)
                else:  # another soundcard version: its own (blocking) record
                    parts = [np.ascontiguousarray(rec.record(numframes=AUDIO_CHUNK), dtype="float32").ravel()]
                now = time.monotonic()
                if parts:
                    held += parts
                    have += sum(len(p) for p in parts)
                    last, sounding = now, True
                over = sounding and not parts and now - last > 0.06  # the sound stopped
                tail = have and over  # send what is left of it
                if have >= samples or tail:
                    data = np.concatenate(held)
                    cut = len(data) if tail else len(data) - len(data) % samples
                    pcm = (np.clip(data[:cut], -1.0, 1.0) * 32767).astype("<i2")
                    for i in range(0, cut, samples):
                        if not hand_over(pcm[i:i + samples].tobytes()):
                            return False
                    held, have = ([data[cut:]] if cut < len(data) else []), len(data) - cut
                if over:
                    sounding = False
                    if not hand_over(QUIET):
                        return False
                if direct:
                    time.sleep(0.004)
        return True
    finally:
        done.set()
        if sounding:  # cut off: whatever the next speaker plays is another sound
            hand_over(QUIET)


async def audio_handler(req):
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=4096, compress=False)
    await ws.prepare(req)
    expires = session_expiry(req)
    if not same_origin(req) or expires is None:
        await ws.close(code=4001, message=b"sign in")
        return ws
    arrived(session_id(req))
    if soundcard is None:
        await ws.close(code=4002, message=b"audio library missing")
        return ws
    queue = asyncio.Queue(maxsize=25)  # 0.5 s; a phone that falls behind loses the oldest audio, not sync

    def push(item):
        if queue.full():
            queue.get_nowait()
        queue.put_nowait(item)

    async def pump():
        while not ws.closed:
            item = await queue.get()
            if isinstance(item, Exception):
                print(f"[!] audio capture failed: {item}")
                await ws.close(code=4002, message=b"audio capture failed")
                return
            if time.monotonic() > expires:
                await ws.close(code=4001, message=b"session expired")
                return
            await (ws.send_json(item) if item is QUIET else ws.send_bytes(item))

    stop, task = threading.Event(), None
    OPEN_SOCKETS[ws] = session_id(req)
    note_device(req, session_id(req))
    try:  # everything from starting the recorder on is inside the try, so it always gets stopped
        threading.Thread(target=record_audio, args=(asyncio.get_running_loop(), push, stop), daemon=True).start()
        await ws.send_json({"t": "audio", "rate": AUDIO_RATE, "ch": 2})
        print(f"[+] {req.remote} is listening to the PC's sound")
        task = background(pump())
        async for _ in ws:
            pass
    except ConnectionError:
        pass
    finally:
        gone_from(ws)
        if task:
            task.cancel()
        stop.set()
    return ws


# ---------------------------------------------------------------- /pc: clipboard, windows, files, power (pc_tools.py)
PC_POOL = ThreadPoolExecutor(4, "pc")        # threads of their own: none of this may hold up the event loop or the video
POWER_POOL = ThreadPoolExecutor(1, "power")  # going to sleep only returns once the PC is awake again
PC_BODY = 4096                  # bytes of JSON a request may have
TEXT_BODY = 4 * 1024 * 1024     # the same with a text for the clipboard in it (a million characters of any kind)
PC_BODY_TIME = 15               # seconds for that to arrive
PC_BURST, PC_RATE = 30, 10      # requests a phone may make at once, and a second after that
PC_USED = {}                    # session -> (requests left, when that was)
PASTE_PAUSE = 0.2               # seconds between Ctrl+V and Enter: a slow program must have the text first
POWER_DELAY = 0.3               # seconds for the answer to get out before the PC locks or sleeps
FRONT_EVERY = 0.3               # seconds between two looks at which program is in front
PC_ROUTES = []
PASTING = threading.Lock()      # one phone's copy, paste and Enter at a time
ON_IT = {"screenshot": False, "power": False}


def in_pc_thread(fn, *args):
    return asyncio.get_running_loop().run_in_executor(PC_POOL, fn, *args)


PAGE_TIME = re.compile(r"([A-Za-z0-9_-]{16,40})\.([0-9]{1,9})\.([0-9]{1,15})")


def too_late(req, size=0):
    'X-Page-Time:'
    m = PAGE_TIME.fullmatch(req.headers.get("X-Page-Time", ""))
    known = PAGE_CLOCKS.get((session_id(req), m[1])) if m else None
    return known is not None and known.late(int(m[3]), int(m[2]), LATE_PC + size / 20000, together=size < 20000)


def pc_admit(req, watching, counted, acts=False):
    """Raises PcError unless this request may be made. Stricter than same_origin: these change the PC, and a browser
    always says where a POST comes from."""
    if req.headers.get("Origin") is None or not same_origin(req):
        raise PcError("origin", 403)
    if not authed(req):
        raise PcError("sign_in", 401)
    if VIEW_ONLY and not watching:
        raise PcError("view_only", 403)
    arrived(session_id(req), asking=True)
    if acts and too_late(req):
        raise PcError("late", 409)
    if counted:
        now, sid = time.monotonic(), session_id(req)
        for gone in [s for s in PC_USED if s not in SESSIONS]:
            del PC_USED[gone]
        left, at = PC_USED.get(sid, (PC_BURST, now))
        left = min(left + (now - at) * PC_RATE, PC_BURST)
        if left < 1:
            raise PcError("busy", 429)
        PC_USED[sid] = left - 1, now


def pc_route(path, watching=False, counted=True, acts=False):
    """Makes a function that takes the request and returns the answer into a /pc route. `watching`: --view-only allows
    it too. `acts`: it changes something at once, so a request that comes late isn't carried out; asked when it comes and again
    when its body is there (pc_body). The window only ever gets the kind of a failure: its text can hold a path or a window's title."""
    def add(work):
        async def handler(req):
            try:
                pc_admit(req, watching, counted, acts)
                req["acts"] = acts
                answer = await work(req)
            except PcError as e:
                text = getattr(e, "text", "")  # a sentence of the taste store's, for the phone only
                return web.json_response({"error": e.code, **({"text": text} if text else {}), **({"left": True} if e.left else {})}, status=e.status)
            except ConnectionError:  # the phone left before it had its answer
                raise
            except Exception as e:
                print(f"[!] {path} failed ({type(e).__name__})")
                return web.json_response({"error": "failed"}, status=500)
            return answer if isinstance(answer, web.StreamResponse) else web.json_response(answer)

        PC_ROUTES.append(web.post(path, handler))
        return work
    return add


async def pc_body(req, limit=PC_BODY):
    try:
        body = await asyncio.wait_for(read_json(req, limit), PC_BODY_TIME)
    except OverflowError:
        raise PcError("too_long", 413) from None
    except asyncio.TimeoutError:
        raise PcError("stalled", 408) from None
    except BROKEN_BODY:
        raise PcError("bad_request", 400) from None
    if type(body) is not dict:
        raise PcError("bad_request", 400)
    if not authed(req):  # signed out while it was coming in
        raise PcError("sign_in", 401)
    if req["acts"] and too_late(req, req.content_length or 0):  # it stalled on its way
        raise PcError("late", 409)
    return body


def pc_screen(body):
    number = body.get("mon")
    if type(number) is not int or not 0 <= number < len(SCREENS):
        raise PcError("bad_request", 400)
    return SCREENS[number]


@pc_route("/pc/clipboard/get")
async def pc_clipboard_get(req):
    await pc_body(req)
    return await in_pc_thread(pc_tools.clipboard_get)


def send_text(text, paste, enter, signed_in):
    """Runs in a thread. The keys only go out while the phone is still signed in."""
    with PASTING:
        if paste and desktop_locked():  # Windows would drop the keys, and the phone would hear that all went well
            raise PcError("locked", 409)
        pc_tools.clipboard_set(text)
        if paste:
            if not signed_in():
                raise PcError("sign_in", 401)
            combo(["ctrl", "v"])
            if enter:
                time.sleep(PASTE_PAUSE)
                if signed_in():
                    combo(["enter"])


@pc_route("/pc/clipboard/set", acts=True)
async def pc_clipboard_set(req):
    body = await pc_body(req, TEXT_BODY)
    await in_pc_thread(send_text, body.get("text"), body.get("paste") is True, body.get("enter") is True,
                       lambda: authed(req))
    return {"ok": True}


@pc_route("/pc/windows")
async def pc_windows(req):
    await pc_body(req)
    return {"windows": await in_pc_thread(pc_tools.list_windows)}


@pc_route("/pc/window", acts=True)
async def pc_window(req):
    body = await pc_body(req)
    return {"ok": await in_pc_thread(pc_tools.bring_forward, body.get("id"))}


@pc_route("/pc/front-rect")
async def pc_front_rect(req):
    screen = pc_screen(await pc_body(req))
    return await in_pc_thread(pc_tools.front_rect, screen.rect)


@pc_route("/pc/power", acts=True)
async def pc_power(req):
    do = (await pc_body(req)).get("do")
    await in_pc_thread(pc_tools.power_check, do)  # afterwards the phone can't be told any more
    if ON_IT["power"]:
        raise PcError("busy", 429)
    ON_IT["power"] = True
    print(f"[*] {req.remote} asked for: {do.replace('_', ' ')}")
    background(power_soon(do))
    return {"ok": True}


async def power_soon(do):
    try:
        await asyncio.sleep(POWER_DELAY)
        for c in list(CLIENTS):  # the lock screen would swallow their "up"
            if c.release_buttons():
                c.tell({"t": "released"})
        await asyncio.get_running_loop().run_in_executor(POWER_POOL, pc_tools.power, do)
    except Exception as e:
        print(f"[!] that didn't work ({e.code if isinstance(e, PcError) else type(e).__name__})")
    finally:
        ON_IT["power"] = False


def take_screenshot(screen):
    try:
        frame = screen.latest()[0]
    except Exception as e:
        if isinstance(e, ScreenLocked) or desktop_locked():
            raise PcError("locked", 409) from None
        raise PcError("no_picture", 503) from None
    return pc_tools.screenshot_png(frame)


@pc_route("/pc/screenshot", watching=True)
async def pc_screenshot(req):
    screen = pc_screen(await pc_body(req))
    if ON_IT["screenshot"]:  # a big screen takes a good part of a second and 30 MB
        raise PcError("busy", 429)
    ON_IT["screenshot"] = True
    try:
        png = await in_pc_thread(take_screenshot, screen)
    finally:
        ON_IT["screenshot"] = False
    resp = web.StreamResponse(headers={"Content-Type": "image/png"})
    resp.content_length = len(png)
    await resp.prepare(req)
    for at in range(0, len(png), 65536):  # in pieces, so the video's pictures get their turn in between
        await resp.write(png[at:at + 65536])
    await resp.write_eof()
    return resp


UPLOADING = {}  # task of an upload under way -> session
TASTE_SENDING = {}  # task of a taste picture on its way -> session


def stop_uploads(ended):
    """The uploads of these sessions end now, also one that has gone quiet and would otherwise wait for its next piece. So do
    the taste pictures on their way to them."""
    for task, sid in [*UPLOADING.items(), *TASTE_SENDING.items()]:
        if sid in ended:
            task.cancel()  # save_upload then removes what there is of the file


async def pieces_of(req):
    """A file as it comes in. Signing out ends it, as it ends everything else of that phone."""
    async for piece in req.content.iter_any():
        if not authed(req):
            raise PcError("sign_in", 401)
        yield piece


@pc_route("/pc/upload", counted=False)  # save_upload takes two at a time; a folder of small photos comes in fast
async def pc_upload(req):
    task = asyncio.current_task()
    UPLOADING[task] = session_id(req)
    try:
        async with aclosing(pieces_of(req)) as pieces:
            saved = await pc_tools.save_upload(pieces, pc_tools.name_from_header(req.headers.get("X-File-Name")),
                                               req.content_length)
    except asyncio.CancelledError:
        if authed(req):
            raise
        raise PcError("sign_in", 401) from None  # stop_uploads
    finally:
        UPLOADING.pop(task, None)
    print(f"[+] {req.remote} sent a file ({saved['size'] / 1e6:.1f} MB)")
    return saved


@pc_route("/pc/open-folder", acts=True)
async def pc_open_folder(req):
    await pc_body(req)
    await in_pc_thread(pc_tools.open_folder)
    return {"ok": True}


TASTE_POOL = ThreadPoolExecutor(2, "taste")  # the store may be busy for seconds: the clipboard and the rest don't wait for it
TASTE_BODY = 32 * 1024      # bytes of JSON with 2000 characters of any kind in it
TASTE_ANSWERS = ThreadPoolExecutor(2, "taste-answers")  # while an answer waits for the store, looking goes on
TASTE_PICTURES = 4          # sent to one phone at the same time
TASTE_PICTURES_ALL = 12     # and to all of them together
TASTE_STALL = 15            # seconds a phone may take nothing of a picture; then its place is free again


def in_taste_thread(fn, *args, pool=TASTE_POOL):
    return asyncio.get_running_loop().run_in_executor(pool, fn, *args)


def taste_route(name, work, watching=False, limit=PC_BODY):
    @pc_route("/pc/taste/" + name, watching=watching, acts=not watching)  # an answer that comes late could undo a newer one
    async def answer(req):
        return await in_taste_thread(work, await pc_body(req, limit), pool=TASTE_POOL if watching else TASTE_ANSWERS)


taste_route("state", taste.state, watching=True)  # --view-only may look, and answers nothing
taste_route("boards", taste.boards, watching=True)
taste_route("board", taste.board, watching=True)
taste_route("judge", taste.judge)
taste_route("say", taste.say, limit=TASTE_BODY)
taste_route("remove", taste.remove)
taste_route("undo", taste.undo)
taste_route("done", taste.done)


@pc_route("/pc/taste/picture", watching=True, counted=False)  # a board has up to 24 small ones; this many at once is the limit
async def pc_taste_picture(req):
    body = await pc_body(req)
    task, sid = asyncio.current_task(), session_id(req)
    if len(TASTE_SENDING) >= TASTE_PICTURES_ALL or list(TASTE_SENDING.values()).count(sid) >= TASTE_PICTURES:
        raise PcError("busy", 429)
    TASTE_SENDING[task] = sid
    file = resp = None
    try:
        path, kind = await in_taste_thread(taste.picture, body)
        file = await in_taste_thread(open, path, "rb")
        resp = web.StreamResponse(headers={"Content-Type": kind})
        resp.content_length = left = os.fstat(file.fileno()).st_size
        await resp.prepare(req)
        try:
            while piece := await in_taste_thread(file.read, 65536):  # in pieces, so the video's pictures get their turn
                if not authed(req):  # signed out: it ends here, like everything else of that phone
                    raise ConnectionResetError
                left -= len(piece)
                await asyncio.wait_for(resp.write(piece), TASTE_STALL)
            if left:
                raise EOFError  # the file changed under way: the phone would wait for the rest for ever
            await asyncio.wait_for(resp.write_eof(), TASTE_STALL)
        except Exception as e:  # it has begun, so an error can only be told by breaking off
            if not isinstance(e, ConnectionError):
                print(f"[!] /pc/taste/picture broke off ({type(e).__name__})")
            if req.transport:
                req.transport.abort()  # close() would first wait until the phone has taken what is already on its way
        return resp
    except asyncio.CancelledError:
        if authed(req):
            raise
        if resp is None or not resp.prepared:
            raise PcError("sign_in", 401) from None  # stop_uploads
        if req.transport:
            req.transport.abort()
        return resp
    finally:
        TASTE_SENDING.pop(task, None)
        if file:
            file.close()


async def watch_front():
    """Tells the phones which program is in front: once when they connect, and whenever it changes. The page puts that
    program's keys on top."""
    while True:
        await asyncio.sleep(FRONT_EVERY)
        if not any(c.running.is_set() for c in CLIENTS):
            continue
        try:
            front = await in_pc_thread(pc_tools.front_app)
        except Exception as e:
            say_once(f"[!] couldn't tell which program is in front ({type(e).__name__})")
            continue
        for c in list(CLIENTS) if front else []:  # None: between two windows, or locked
            if c.running.is_set() and c.front != front:
                c.front = front
                c.tell({"t": "front", "app": front["app"], "name": front["name"]})


# ---------------------------------------------------------------- HTTPS
# Phones only allow the H.264 decoder (WebCodecs) on HTTPS pages, so PhoneRemote makes its own little certificate
# authority and a certificate for this PC's addresses. Installing the authority on the phone (once) removes the
# browser warning. It may only vouch for websites (not email) at private-network addresses and localhost.
# They live in the user's profile, in a folder only this Windows user may open (keep_private: what it inherits there
# isn't always that strict), and the authority's key is also encrypted for this user with DPAPI, so copying the
# PhoneRemote folder never copies the key. server.pem isn't encrypted: every copy of PhoneRemote here reads the same file.
#
# Never in %LOCALAPPDATA%: Windows gives a program started from an app package a private copy of it. The first normal
# start copies an authority found there (it stays there too: rebuild/ reads it); a start from an app package never does
# (the_ca).
#
# PHONEREMOTE_TEST_CERTS=<folder>: tests get an authority of their own, by another name, and never see the real one.
_test_certs = os.environ.get("PHONEREMOTE_TEST_CERTS")
REAL_CERT_DIRS = consent.CERT_DIRS
if _test_certs and any(os.path.normcase(os.path.realpath(_test_certs)) == os.path.normcase(os.path.realpath(p))
                       for p in REAL_CERT_DIRS):
    sys.exit("PHONEREMOTE_TEST_CERTS is the real certificate folder. Tests need one of their own.")
CERT_DIR, OLD_CERT_DIR = (Path(_test_certs), None) if _test_certs else REAL_CERT_DIRS
CA_NAME = "PhoneRemote TEST CA" if _test_certs else "PhoneRemote local CA"
NEW_CA_DAYS = 7  # so long the PC window says that the authority had to be replaced
PRIVATE_NETS = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "127.0.0.0/8"]


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.c_void_p)]


def dpapi(data, protect):
    """Encrypt (protect=True) or decrypt bytes so only this Windows user on this PC can read them."""
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    buf = ctypes.create_string_buffer(data, len(data))
    src, out = _Blob(len(data), ctypes.cast(buf, ctypes.c_void_p)), _Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    desc = ctypes.c_wchar_p("PhoneRemote CA key") if protect else None
    if not fn(ctypes.byref(src), desc, None, None, None, 1, ctypes.byref(out)):  # 1: CRYPTPROTECT_UI_FORBIDDEN
        raise ctypes.WinError()
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


_adv = ctypes.WinDLL("advapi32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_PTR = ctypes.POINTER(ctypes.c_void_p)
_k32.GetCurrentProcess.restype = wt.HANDLE
_k32.CloseHandle.argtypes = (wt.HANDLE,)
_k32.LocalFree.argtypes = (ctypes.c_void_p,)
_adv.OpenProcessToken.argtypes = (wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE))
_adv.GetTokenInformation.argtypes = (wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD))
_adv.GetNamedSecurityInfoW.argtypes = (wt.LPCWSTR, ctypes.c_int, wt.DWORD, _PTR, _PTR, _PTR, _PTR, _PTR)
_adv.SetNamedSecurityInfoW.argtypes = (wt.LPCWSTR, ctypes.c_int, wt.DWORD) + (ctypes.c_void_p,) * 4
_adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = (wt.LPCWSTR, wt.DWORD, _PTR, ctypes.c_void_p)
_adv.GetSecurityDescriptorDacl.argtypes = (ctypes.c_void_p, ctypes.POINTER(wt.BOOL), _PTR, ctypes.POINTER(wt.BOOL))
SYSTEM_SID, ADMINS_SID = "S-1-5-18", "S-1-5-32-544"


def _sid_text(at):
    """The security id at this address, as S-1-..."""
    revision, count = ctypes.string_at(at, 2)
    parts = struct.unpack(f"<{count}I", ctypes.string_at(at + 8, 4 * count))
    return "-".join(map(str, ("S", revision, int.from_bytes(ctypes.string_at(at + 2, 6), "big"), *parts)))


def user_sid():
    """The Windows user this program runs as."""
    token = wt.HANDLE()
    if not _adv.OpenProcessToken(_k32.GetCurrentProcess(), 8, ctypes.byref(token)):  # TOKEN_QUERY
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        buf, size = ctypes.create_string_buffer(256), wt.DWORD()
        if not _adv.GetTokenInformation(token, 1, buf, len(buf), ctypes.byref(size)):  # TokenUser
            raise ctypes.WinError(ctypes.get_last_error())
        return _sid_text(ctypes.c_void_p.from_buffer(buf).value)
    finally:
        _k32.CloseHandle(token)


def who_may_open(path):
    """The security ids in a file's or folder's access list; "everyone" when it has none."""
    acl, sd = ctypes.c_void_p(), ctypes.c_void_p()
    error = _adv.GetNamedSecurityInfoW(str(path), 1, 4, None, None, ctypes.byref(acl), None, ctypes.byref(sd))
    if error:
        raise ctypes.WinError(error)
    try:
        if not acl:
            return {"everyone"}
        found, at = set(), acl.value + 8
        for _ in range(struct.unpack("<H", ctypes.string_at(acl.value + 4, 2))[0]):
            kind, _flags, size = struct.unpack("<BBH", ctypes.string_at(at, 4))
            if kind != 1:  # 1: denies something
                found.add(_sid_text(at + 8) if kind == 0 else f"entry of kind {kind}")
            at += size
        return found
    finally:
        _k32.LocalFree(sd)


def _lock(path, folder):
    """Only this user and Windows itself, whatever the folder above allows. What is made in the folder later gets the
    same."""
    flags, sd = "OICI" if folder else "", ctypes.c_void_p()
    text = f"D:P(A;{flags};FA;;;SY)(A;{flags};FA;;;{user_sid()})"
    if not _adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(text, 1, ctypes.byref(sd), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        there, by_default, acl = wt.BOOL(), wt.BOOL(), ctypes.c_void_p()
        _adv.GetSecurityDescriptorDacl(sd, ctypes.byref(there), ctypes.byref(acl), ctypes.byref(by_default))
        if not acl:  # setting "no list" would let everyone in
            raise OSError("Windows made no access list")
        # A file object; DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION
        error = _adv.SetNamedSecurityInfoW(str(path), 1, 0x80000004, None, None, acl, None)
        if error:
            raise ctypes.WinError(error)
    finally:
        _k32.LocalFree(sd)


def keep_private(folder, pem_path, new=False):
    """`new`: the folder was made just now, and is closed whatever it inherited. Otherwise: if anyone but this user (and administrators, who can read everything) may open the certificate folder, closes it
    and throws the PC's key away, as it may have been read: with it, someone on the Wi-Fi could pass for this PC. That
    happens once, as the folder is private from then on. The authority stays (its key is encrypted), so a phone that
    has it installed notices nothing, and other copies of PhoneRemote simply find a new key in the same file."""
    try:
        fine = {user_sid(), SYSTEM_SID, ADMINS_SID}
        open_ones = [p for p in [folder, *folder.iterdir()] if who_may_open(p) - fine]
        if not open_ones and not new:
            return
        had_key = pem_path.exists()
        pem_path.unlink(missing_ok=True)  # first: if this stops halfway, the next start does it again
        _lock(folder, True)
        for p in folder.iterdir():
            if who_may_open(p) - fine:  # it had entries of its own
                _lock(p, p.is_dir())
        if had_key:
            print("[*] Other accounts on this PC could read PhoneRemote's certificate key, so it has a new one now."
                  "\n    A phone without PhoneRemote's certificate installed shows the \"not private\" warning once more.")
    except OSError as e:
        print(f"[!] couldn't make the certificate folder private ({e}). Other accounts on this PC may be able to read"
              f" the key in {folder}")


class CertProblem(Exception):
    "The start (or the change of network) can't go on:"
    def __init__(self, why, text):
        super().__init__(text)
        self.why = why


class Damaged(Exception):
    """Certificate files that can be read but not used, and won't get better by themselves."""


def cant_read(e):
    return CertProblem("cert_read", f"Windows wouldn't let PhoneRemote open its certificate files ({type(e).__name__}). Nothing "
                                    "was replaced. Restart the PC, then start it again.")


@contextlib.contextmanager
def one_at_a_time():
    """Two copies that start together must not each make or copy an authority. Windows lets go of it if one crashes."""
    _k32.CreateMutexW.restype = wt.HANDLE
    _k32.CreateMutexW.argtypes = (ctypes.c_void_p, wt.BOOL, wt.LPCWSTR)
    _k32.WaitForSingleObject.argtypes, _k32.ReleaseMutex.argtypes = (wt.HANDLE, wt.DWORD), (wt.HANDLE,)
    mutex = _k32.CreateMutexW(None, False, "Local\\PhoneRemote certificates")
    if not mutex:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if _k32.WaitForSingleObject(mutex, 20000) not in (0, 0x80):  # 0x80: the one before crashed
            raise TimeoutError("another copy is still busy with the certificates")
        try:
            yield
        finally:
            _k32.ReleaseMutex(mutex)
    finally:
        _k32.CloseHandle(mutex)


def redirected(folder):
    """Does Windows put what this program writes in here somewhere else? It does in %LOCALAPPDATA% for everything that is
    started from an app package, and such a program has no other way to notice: the paths look the same. So a new file is
    made and Windows asked where it really is."""
    handle, name = tempfile.mkstemp(prefix="phoneremote-", suffix=".tmp", dir=folder)
    try:
        real = os.path.realpath(name, strict=True)
    finally:
        os.close(handle)
        with contextlib.suppress(PermissionError, FileNotFoundError):
            os.unlink(name)
    at, expected = (os.path.normcase(p) for p in (os.path.dirname(real), os.path.realpath(folder, strict=True)))
    return at != expected or "\\appdata\\local\\packages\\" in at + "\\"


def write_whole(path, data):  # all or nothing, even if PhoneRemote is closed mid-write
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def cert_der(pem):
    """The certificate in this file, or None when it isn't one."""
    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import Encoding
    try:
        return x509.load_pem_x509_certificate(pem).public_bytes(Encoding.DER)
    except ValueError:
        return None


def was_this(folder, ca):
    """Was the authority of this folder, now damaged, certainly this one? Its own certificate says so, or else the one
    it made for the PC. A phone that knows another one has to be told, so without proof the answer is no."""
    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import Encoding

    def read(name):
        try:
            return (folder / name).read_bytes()
        except FileNotFoundError:
            return b""
    own = cert_der(read(CA_FILES[1]))
    if own:
        return own == ca.public_bytes(Encoding.DER)
    try:
        x509.load_pem_x509_certificate(read("server.pem")).verify_directly_issued_by(ca)
        return True
    except Exception:
        return False


def load_ca(folder):
    """(authority, its key, the bytes of both files), or None when there is none. Damaged when it can't be used; an
    OSError when Windows doesn't let us look, which says nothing about the files."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    data = []
    for name in CA_FILES:
        try:
            data.append((folder / name).read_bytes())
        except FileNotFoundError:
            data.append(None)
    if data == [None, None]:
        if (folder / "server.pem").exists():  # there was one, and phones may know it
            raise Damaged("its files are gone")
        return None
    if None in data:
        raise Damaged("one of its two files is gone")
    try:
        plain = dpapi(data[0], False)
    except OSError as e:
        if (e.winerror or 0) & 0xffffffff in (13, 87, 0x8009000B):  # not encrypted data, or encrypted by someone else
            raise Damaged("its key can't be decrypted") from None
        raise  # Windows' own trouble: next time it may work
    try:
        key, ca = serialization.load_pem_private_key(plain, None), x509.load_pem_x509_certificate(data[1])
        if ca.public_key().public_numbers() != key.public_key().public_numbers():
            raise Damaged("certificate and key don't match")
        if ca.not_valid_after_utc < datetime.datetime.now(datetime.timezone.utc):
            raise Damaged("it expired")
        if not ca.extensions.get_extension_for_class(x509.NameConstraints).critical:
            raise Damaged("its home-network limits were optional in earlier versions")
    except (Damaged, MemoryError):
        raise
    except Exception as e:
        raise Damaged(f"its files are damaged ({type(e).__name__})") from None  # without the text, which may quote them
    return ca, key, data


CA_FILES = ("ca.key.dpapi", "ca.crt")
REPLACED = "ca.replaced"  # its date: when the authority had to be replaced


def the_ca():
    """The one authority of this PC and its key: the one in CERT_DIR; else the one of earlier versions, copied; else a
    new one. Only a normal start may do the last two: started from an app package, PhoneRemote sees another folder in
    the old place, and what it finds or makes there no phone knows."""
    bad = bad_here = None
    try:
        if CERT_DIR.is_dir():
            keep_private(CERT_DIR, CERT_DIR / "server.pem")
        try:
            got = load_ca(CERT_DIR)
        except Damaged as e:
            got, bad, bad_here = None, e, e
        if CA_DER and not (got and cert_der(got[2][1]) == CA_DER):  # while it runs, the page serves the one from the start
            raise CertProblem("cert_read", "PhoneRemote's certificate files are gone or have changed. Start it again.")
        if got:
            return got[:2]
        if OLD_CERT_DIR:
            base = OLD_CERT_DIR.parents[1]
            if redirected(base):
                raise CertProblem("cert_place", "This copy was started from inside another app (the Claude app, for "
                                  "example), and there it can't reach this PC's certificate. Close it, then "
                                  "double-click the Tether shortcut in the PhoneRemote folder. Once is enough.")
            try:
                got = load_ca(OLD_CERT_DIR)
            except Damaged as e:
                bad = bad or e
        new = not CERT_DIR.is_dir()
        CERT_DIR.mkdir(parents=True, exist_ok=True)
        keep_private(CERT_DIR, CERT_DIR / "server.pem", new)
        other = bool(got and bad_here and not was_this(CERT_DIR, got[0]))
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for name in CA_FILES:  # damaged: out of the way, but never deleted
            if (CERT_DIR / name).exists():
                os.replace(CERT_DIR / name, CERT_DIR / f"{name}.damaged-{stamp}")
        replaced = other or (bad and not got)
        if replaced:  # noted first: phones need the new one even if this start goes no further
            (CERT_DIR / REPLACED).write_bytes(b"")
        if got:
            for name, data in zip(CA_FILES, got[2]):
                write_whole(CERT_DIR / name, data)
            if not replaced:
                print("[*] PhoneRemote's certificate has a new folder. It is the same one: phones notice nothing.")
    except OSError as e:
        raise cant_read(e) from None
    ca, key = got[:2] if got else make_ca()
    if replaced:
        print(f"[!] PhoneRemote's certificate had to be replaced: {bad}. Phones show the \"not private\" warning until the")
        print("    new one is installed. Remove the old PhoneRemote profile from the phone first (Settings > General >")
        print("    VPN & Device Management), then follow the steps on the sign-in page.")
    return ca, key


def ca_is_new():
    """Did the authority have to be replaced in the last days? Then every phone needs the new one."""
    try:
        return time.time() - (CERT_DIR / REPLACED).stat().st_mtime < NEW_CA_DAYS * 86400
    except FileNotFoundError:
        return False


def key_pem(key):
    from cryptography.hazmat.primitives import serialization
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


def make_ca():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    now = datetime.datetime.now(datetime.timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, CA_NAME),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "PhoneRemote")])
    permitted = [x509.IPAddress(ipaddress.ip_network(n)) for n in PRIVATE_NETS] + [x509.DNSName("localhost")]
    ca = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number())
          .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=3650))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                       content_commitment=False, key_encipherment=False, data_encipherment=False,
                                       key_agreement=False, encipher_only=False, decipher_only=False), critical=True)
          # critical: software that can't apply these limits must refuse the certificate, not ignore them
          .add_extension(x509.NameConstraints(permitted_subtrees=permitted, excluded_subtrees=None), critical=True)
          # websites only: phones that chain-check key usage won't take its signature on email certificates
          .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    write_whole(CERT_DIR / CA_FILES[0], dpapi(key_pem(ca_key), True))
    write_whole(CERT_DIR / CA_FILES[1], ca.public_bytes(serialization.Encoding.PEM))
    return ca, ca_key


def ensure_certs(ips):
    """This PC's authority, and the file with a certificate for these addresses. CertProblem when that can't be."""
    try:
        with one_at_a_time():
            ca, ca_key = the_ca()
            return ca, server_pem(ca, ca_key, ips)
    except TimeoutError:
        raise CertProblem("certificate", "Another copy of PhoneRemote is busy with the certificate. Start it again.") from None
    except OSError as e:
        raise cant_read(e) from None


def server_pem(ca, ca_key, ips):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    now = datetime.datetime.now(datetime.timezone.utc)
    pem_path = CERT_DIR / "server.pem"  # the PC's certificate and its key in one file, so they can't get out of step

    def same_key(cert, key):
        return cert.public_key().public_numbers() == key.public_key().public_numbers()

    wanted = {ipaddress.ip_address(ip) for ip in ips} | {ipaddress.ip_address("127.0.0.1")}
    if pem_path.exists():
        try:
            data = pem_path.read_bytes()
            crt = x509.load_pem_x509_certificate(data)
            have = set(crt.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
                       .get_values_for_type(x509.IPAddress))
            fresh = crt.not_valid_after_utc - now > datetime.timedelta(days=30) and crt.issuer == ca.subject
            crt.verify_directly_issued_by(ca)
            if fresh and wanted <= have and same_key(crt, serialization.load_pem_private_key(data, None)):
                return pem_path
        except Exception as e:
            print(f"[*] the PC's certificate is made anew ({type(e).__name__})")
    key = ec.generate_private_key(ec.SECP256R1())
    sans = [x509.IPAddress(ip) for ip in sorted(wanted, key=str)] + [x509.DNSName("localhost")]
    crt = (x509.CertificateBuilder()
           .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "PhoneRemote")]))
           .issuer_name(ca.subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
           .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=397))
           .add_extension(x509.SubjectAlternativeName(sans), critical=False)
           .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
           .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=False, crl_sign=False,
                                        content_commitment=False, key_encipherment=False, data_encipherment=False,
                                        key_agreement=False, encipher_only=False, decipher_only=False), critical=True)
           .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
           .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
           .sign(ca_key, hashes.SHA256()))
    write_whole(pem_path, crt.public_bytes(serialization.Encoding.PEM) + key_pem(key))
    return pem_path


CA_DER = b""  # served at /phoneremote-ca.cer so the phone can install it


async def ca_file(req):
    if not CA_DER:
        raise web.HTTPNotFound()
    return web.Response(body=CA_DER, content_type="application/x-x509-ca-cert",
                        headers={"Content-Disposition": 'attachment; filename="PhoneRemote.cer"'})


# ---------------------------------------------------------------- the PC window (--window)
DEVICES = {}  # session -> {"id", "name", "ip"}: what the window is told about a signed-in device
WINDOW = None  # the Window, while there is one


def note_device(req, sid):
    if PIPE is None:
        return
    for gone in [s for s in DEVICES if s not in SESSIONS]:
        del DEVICES[gone]
    agent = req.headers.get("User-Agent", "")
    DEVICES[sid] = {"id": DEVICES[sid]["id"] if sid in DEVICES else secrets.token_urlsafe(9),  # never the cookie itself
                    "name": next((n for n in ("iPhone", "iPad", "Android") if n in agent), "Browser"),
                    "ip": req.remote or ""}


def qr_rows(text):
    """The QR code as rows of "0" and "1", without the white border; none if the library for it is missing."""
    try:
        import qrcode
        qr = qrcode.QRCode(border=0)
        qr.add_data(text)
        qr.make()
        return ["".join("1" if dark else "0" for dark in row) for row in qr.modules]
    except Exception as e:
        print(f"[!] no QR code ({type(e).__name__})")
        return []


def network_name(ip):
    """What Windows calls the network this address belongs to (on Wi-Fi: the Wi-Fi's name), or None."""
    import winreg
    adapters = set()
    where = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, where) as all_of_them:
        for i in range(winreg.QueryInfoKey(all_of_them)[0]):
            guid = winreg.EnumKey(all_of_them, i)
            with winreg.OpenKey(all_of_them, guid) as adapter:
                for value in ("DhcpIPAddress", "IPAddress"):  # text, and a list of texts
                    try:
                        has = winreg.QueryValueEx(adapter, value)[0]
                    except FileNotFoundError:
                        continue
                    if ip == has or (isinstance(has, list) and ip in has):
                        adapters.add(guid.lower())
    if not adapters:
        return None

    import comtypes
    from comtypes import GUID, STDMETHOD
    from ctypes import HRESULT, POINTER, byref

    # Windows' Network List Manager. Only the calls used here are spelled out; the others just hold their places.
    def interface(number, *methods):
        before = [STDMETHOD(HRESULT, f"unused{i}") for i in range(4)]  # IDispatch
        return type(f"Network{number}", (comtypes.IUnknown,), {
            "_iid_": GUID("{DCB0000%d-570F-4A9B-8D69-199FDBA5723B}" % number), "_methods_": before + list(methods)})

    def unused(count):
        return [STDMETHOD(HRESULT, f"other{i}") for i in range(count)]

    def look():
        network = interface(2, STDMETHOD(HRESULT, "GetName", [POINTER(comtypes.BSTR)]))
        connection = interface(5, STDMETHOD(HRESULT, "GetNetwork", [POINTER(POINTER(network))]), *unused(4),
                               STDMETHOD(HRESULT, "GetAdapterId", [POINTER(GUID)]))
        listing = interface(6, *unused(1), STDMETHOD(HRESULT, "Next", [
            wt.ULONG, POINTER(POINTER(connection)), POINTER(wt.ULONG)]))
        manager = interface(0, *unused(2), STDMETHOD(HRESULT, "GetNetworkConnections", [POINTER(POINTER(listing))]))
        m = comtypes.CoCreateInstance(GUID("{DCB00C01-570F-4A9B-8D69-199FDBA5723B}"), manager)
        found = POINTER(listing)()
        m.GetNetworkConnections(byref(found))
        while True:
            one, count = POINTER(connection)(), wt.ULONG()
            found.Next(1, byref(one), byref(count))
            if not count.value:
                return None
            adapter = GUID()
            one.GetAdapterId(byref(adapter))
            if str(adapter).lower() in adapters:
                net, name = POINTER(network)(), comtypes.BSTR()
                one.GetNetwork(byref(net))
                net.GetName(byref(name))
                return str(name.value)[:80] or None

    comtypes.CoInitialize()
    try:
        return look()
    finally:
        comtypes.CoUninitialize()


class Window:
    """What the PC window is told, and what it may ask for. Everything here runs on the event loop."""
    EVERY = 0.25  # seconds between two looks at who is connected
    AWAY = 5      # a phone without a connection for this many seconds counts as signed in but not connected

    def __init__(self, ip, wrong, fixed, scheme, port, moved_from, finger):
        self.ip, self.wrong, self.fixed = ip, wrong, fixed
        self.scheme, self.port, self.moved_from, self.finger = scheme, port, moved_from, finger
        self.net = None
        self.guard = {"unread": False, "outside": None}  # what the window takes for granted
        self.phones, self.absent, self.since, self.quiet, self.left = [], [], {}, {}, {}

    def codes(self, t="codes"):
        url = f"{self.scheme}://{self.ip}:{self.port}"
        PIPE.send(t, pin=PIN, digits=PIN_DIGITS, url=url, qr=qr_rows(f"{url}/#k={KEY}"), finger=self.finger,
                  port=self.port, movedFrom=self.moved_from, ip=self.ip, viewOnly=VIEW_ONLY,
                  newCa=bool(self.finger) and ca_is_new())

    def ready(self, *_):
        """The server is listening."""
        self.codes("on")
        background(self.tell_net())
        self.tell_guard()

    def tell_guard(self):
        'Details left out.'
        guard = {"unread": HOME.unread, "outside": HOME.outside}
        if guard != self.guard:
            self.guard = guard
            PIPE.send("guard", **guard)

    def network(self, ip, wrong):
        """The PC's networks have changed."""
        lost = ipaddress.ip_address(ip).is_loopback
        self.wrong = wrong
        if ip != self.ip and not lost:  # without a network the last address stays: it is often the next one too
            self.ip = ip
            self.codes()
        background(self.tell_net(lost))

    async def tell_net(self, lost=False):
        ip = ipaddress.ip_address(self.ip)
        if self.fixed is None and (lost or ip.is_loopback):
            why = "none"
        elif ip.is_loopback:
            why = "loopback"
        elif self.wrong:  # find_ip: the Wi-Fi isn't connected, so this is the address of the cable or another adapter
            why = "no_wifi"  # without a name: the cable's network is often called the same as the Wi-Fi
        else:
            why = "" if on_home_net(self.ip) else "not_home"
        name = None
        if why in ("", "not_home"):
            try:
                name = await asyncio.wait_for(asyncio.to_thread(network_name, self.ip), 5)
            except Exception as e:
                print(f"[!] couldn't look up the network's name ({type(e).__name__})")
        net = {"ok": not why, "why": why, "name": name}
        if net != self.net:
            self.net = net
            PIPE.send("net", **net)

    def look(self):
        """Who is connected? Tells the window when that has changed."""
        connected = dict.fromkeys(sid for sid in OPEN_SOCKETS.values() if sid in SESSIONS and sid in DEVICES)
        watched = {OPEN_SOCKETS.get(c.ws) for c in CLIENTS if c.running.is_set()}
        self.since = {sid: self.since.get(sid) or int(time.time()) for sid in connected}
        phones = [{**DEVICES[sid], "since": self.since[sid], "watching": sid in watched} for sid in connected]
        # Signed in but not connected (a locked phone): they get back in without the PIN. Not the moment between signing
        # in and connecting. One phone that signed in several times counts once.
        now, here = time.monotonic(), {DEVICES[sid]["ip"] for sid in connected}
        self.quiet = {sid: self.quiet.get(sid, now) for sid in DEVICES if SESSIONS.get(sid, 0) > now and sid not in connected}
        self.left = {sid: self.left.get(sid) or int(time.time()) for sid in self.quiet}
        absent = {}  # address -> its newest sign-in
        for sid, since in self.quiet.items():
            if now - since >= self.AWAY and DEVICES[sid]["ip"] not in here:
                absent[DEVICES[sid]["ip"]] = {**DEVICES[sid], "since": self.left[sid]}
        absent = list(absent.values())
        if (phones, absent) != (self.phones, self.absent):
            self.phones, self.absent = phones, absent
            PIPE.send("phones", list=phones, away=len(absent), absent=absent)

    async def watch(self):
        while True:
            self.look()
            await asyncio.sleep(self.EVERY)

    def asked(self, do, which):
        """disconnect or disconnect_all, from the window's buttons."""
        if do == "disconnect_all":
            ended = set(SESSIONS)
        else:
            device = next((d for sid, d in DEVICES.items() if d["id"] == which and sid in SESSIONS), None)
            if device is None:
                return
            # And sign-ins the same phone made earlier (Safari next to the home-screen app) that aren't connected now:
            # the window doesn't show them, and one of them would let it straight back in.
            ended = {sid for sid, d in DEVICES.items()
                     if d is device or (d["ip"] == device["ip"] and sid not in OPEN_SOCKETS.values())}
        self.end_sessions(ended)

    def end_sessions(self, ended):
        global PIN, PIN_DIGITS, KEY
        # First new codes, all in one step: nothing can sign in with the old ones from here on.
        PIN, PIN_DIGITS, KEY = new_pin(), 8, new_key()
        for sid in ended:
            SESSIONS.pop(sid, None)
        KNOWN_IPS.intersection_update({d["ip"] for sid, d in DEVICES.items() if sid in SESSIONS})
        stop_uploads(ended)
        for ws, sid in list(OPEN_SOCKETS.items()):
            if sid in ended:
                c = next((c for c in CLIENTS if c.ws is ws), None)
                if c:
                    c.retire()  # lets go of what it holds, now
                background(hang_up(ws, c and c.transport, 4001, b"signed out", 1))
        print("[-] disconnected from the PC window; the PIN and the QR code are new")
        self.codes()
        self.look()

    def stopped(self):
        """The window says "stop", or it is gone."""
        for c in list(CLIENTS):
            c.release_buttons()
        raise web.GracefulExit  # out of the event loop: run_app then closes everything

    async def run(self, app):
        PIPE.serve(asyncio.get_running_loop(), self.asked, self.stopped)
        task = background(self.watch())
        yield
        task.cancel()


# ---------------------------------------------------------------- startup
def new_pin():
    return f"{secrets.randbelow(10**8):08d}"


def new_key():
    return secrets.token_urlsafe(16)  # 128 bits


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))  # picks the default-route interface; sends nothing
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class _Unicast(ctypes.Structure):  # IP_ADAPTER_UNICAST_ADDRESS, as far as it is read
    pass


_Unicast._fields_ = [("length", wt.ULONG), ("flags", wt.DWORD), ("next", ctypes.POINTER(_Unicast)),
                     ("address", ctypes.POINTER(ctypes.c_ubyte * 8)),  # sockaddr_in: family, port, the 4 bytes
                     ("address_length", ctypes.c_size_t),  # an int, and the padding behind it
                     ("origins", ctypes.c_int * 3), ("lifetimes", wt.ULONG * 3),
                     ("prefix", ctypes.c_ubyte)]  # how many bits of the address are its network's


class _Adapter(ctypes.Structure):  # IP_ADAPTER_ADDRESSES, as far as it is read
    pass


_Adapter._fields_ = [("length", wt.ULONG), ("index", wt.DWORD), ("next", ctypes.POINTER(_Adapter)), ("id", ctypes.c_char_p),
                     ("unicast", ctypes.POINTER(_Unicast)), ("lists", ctypes.c_void_p * 3), ("suffix", wt.LPWSTR),
                     ("description", wt.LPWSTR), ("name", wt.LPWSTR), ("mac", ctypes.c_ubyte * 8), ("mac_length", wt.ULONG),
                     ("more_flags", wt.ULONG), ("mtu", wt.ULONG), ("type", wt.ULONG), ("status", ctypes.c_int)]


def adapters():
    """Every adapter that is up: [{"name", "about", "type", "ips": [(address, length of its network's prefix), ...]}, ...],
    in Windows' order. OSError: Windows doesn't say."""
    ask = ctypes.WinDLL("iphlpapi").GetAdaptersAddresses
    ask.argtypes = (wt.ULONG, wt.ULONG, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(wt.ULONG))
    size = wt.ULONG(16384)
    for _ in range(4):  # an adapter that arrives between two calls needs more room again
        room = ctypes.create_string_buffer(size.value)
        error = ask(0, 0x2 | 0x4 | 0x8, None, room, ctypes.byref(size))  # IPv4 and IPv6, without anycast, multicast, DNS
        if error != 111:  # ERROR_BUFFER_OVERFLOW
            break
    if error == 232:  # ERROR_NO_DATA: no adapter has an address
        return []
    if error:
        raise ctypes.WinError(error)
    found, at = [], ctypes.cast(room, ctypes.POINTER(_Adapter))
    while at:
        a = at.contents
        if a.status == 1:  # IfOperStatusUp
            ips, one = [], a.unicast
            while one:
                raw = ctypes.cast(one.contents.address, ctypes.POINTER(ctypes.c_ubyte * (one.contents.address_length & 0xFFFFFFFF))).contents
                family = raw[0] | raw[1] << 8
                if family == socket.AF_INET:
                    ips.append((".".join(map(str, raw[4:8])), one.contents.prefix))
                elif family == socket.AF_INET6:
                    ips.append((str(ipaddress.IPv6Address(bytes(raw[8:24]))), one.contents.prefix))
                one = one.contents.next
            found.append({"name": a.name or "", "about": f"{a.name} {a.description}", "type": a.type, "ips": ips})
        at = a.next
    return found


def wifi_adapters():
    """The Wi-Fi adapters that are connected: [(name, [IPv4 address, ...])], in Windows' order."""
    return [(a["name"], [ip for ip, _ in a["ips"] if ":" not in ip]) for a in adapters() if a["type"] == 71]  # IF_TYPE_IEEE80211


def wifi_ip():
    """The Wi-Fi adapter's address: the phone comes in over Wi-Fi even when the PC also has Ethernet."""
    try:
        adapters = wifi_adapters()
    except OSError as e:
        say_once(f"[!] couldn't ask Windows for the Wi-Fi address ({type(e).__name__})")
        return None
    for name, ips in adapters:
        if "*" in name:  # "Local Area Connection* 2": Windows' own hotspot / Wi-Fi Direct, not the home Wi-Fi
            continue
        for ip in ips:
            if not ipaddress.ip_address(ip).is_link_local and not ip.startswith("192.168.137."):  # 137: the Mobile Hotspot range
                return ip
    return None


def other_ips(primary):
    """The PC's other usable IPv4 addresses, for PCs on more than one network."""
    try:
        ips = {info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError as e:
        say_once(f"[!] couldn't look up the PC's other addresses ({type(e).__name__})")
        return []
    return sorted(ip for ip in ips if ip != primary
                  and not ipaddress.ip_address(ip).is_link_local and not ipaddress.ip_address(ip).is_loopback)


def on_home_net(ip):
    """An address the certificate can cover."""
    return any(ipaddress.ip_address(ip) in ipaddress.ip_network(n) for n in PRIVATE_NETS)


def find_ip(fixed=None):
    """(the address for the QR code, what is wrong with it or None). `fixed`: what --ip says."""
    if fixed:
        return fixed, None
    ip = wifi_ip()
    if ip:
        return ip, None
    ip = lan_ip()
    if ipaddress.ip_address(ip).is_loopback:
        return ip, "This PC isn't on any network, so no phone can reach it yet."
    return ip, ("This PC's Wi-Fi isn't connected, so this is the address of its cable (or another adapter)."
                "\n      It only works if the phone's Wi-Fi belongs to the same network.")


def print_address(ip, wrong, scheme, port):
    url = f"{scheme}://{ip}:{port}"
    if wrong:
        print(f"  [!] {wrong}")
        print("      Connect the PC to the phone's Wi-Fi: the right address and code then appear here by themselves.\n")
    if ipaddress.ip_address(ip).is_loopback:
        return
    scan = False
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(f"{url}/#k={KEY}")  # after the #: the browser keeps that part to itself, the page hands it to /login
        qr.print_ascii(invert=True)
        scan = True
    except Exception as e:
        print(f"[!] no QR code ({type(e).__name__})")
    if scan:
        print("  Scan the code with the phone's camera: it opens PhoneRemote and signs in. Or type it in:")
    print(f"  Open:  {url}")
    for other in other_ips(ip):
        print(f"   or:   {scheme}://{other}:{port}   (if your phone's Wi-Fi address starts like this)")


def print_start(ip, wrong, port, moved_from, finger):
    """What the console window says at the start."""
    print("\n  PhoneRemote is running. Phone must be on the same Wi-Fi.\n")
    print_address(ip, wrong, "https" if finger else "http", port)
    print(f"  PIN:   {PIN}\n")
    if moved_from:
        print(f"  Port {moved_from} was taken, so this start uses port {port}. If the phone can't load the page,")
        print(f"  Windows Firewall has no rule for port {port} yet (README: Phone won't load the page).\n")
    if VIEW_ONLY:
        print("  --view-only: phones can watch and listen, but not use the mouse or keyboard.\n")
    if finger:
        print("  First time on a phone: open the address in Safari. It warns the connection isn't private. Only this")
        print("  once, tap Show Details > visit this website. Then tap 'Remove the \"not private\" warning' on the")
        print("  sign-in page and follow the steps there. The SHA-256 on the phone must be this PC's:")
        for at in range(0, 64, 16):  # in rows of 8, as on the phone's page
            print("    " + " ".join(finger[i:i + 2] for i in range(at, at + 16, 2)))
        print("  A warning after that means something is wrong: don't enter the PIN.\n")
    else:
        print("  [!] --http: NOT encrypted. Anyone on this Wi-Fi can read the PIN, your screen and what you type.\n")
    print("  Close this window to stop. Everyone gets signed out when it stops.\n")


NETWORK_EVERY = 10  # seconds between two looks at the PC's addresses


async def watch_network(known, shown, fixed, ssl_ctx, port):
    """The PC joins the Wi-Fi after the start, or the router gives it another address: the certificate is made to fit and
    the new address and QR code are printed. `known`: the PC's addresses at the start, `shown`: the one in the window.
    PIN and key stay the same."""
    before, trouble = known, ""
    while True:
        await asyncio.sleep(NETWORK_EVERY)
        try:
            await asyncio.to_thread(HOME.read)
            HOME.tell()
            now = await asyncio.to_thread(other_ips, None)
            before, settled = now, now == before  # the same twice: not in the middle of connecting
            if not settled or now == known and not trouble:
                continue
            ip, wrong = await asyncio.to_thread(find_ip, fixed)
            if ssl_ctx:
                private = [a for a in dict.fromkeys([ip, *now]) if on_home_net(a)]
                try:
                    _, pem_path = await asyncio.to_thread(ensure_certs, private)
                except CertProblem as e:  # the window shows the new address all the same, and this is tried again
                    if str(e) != trouble:
                        trouble = str(e)
                        print(f"[!] the certificate doesn't fit the PC's address {ip} yet, so phones warn: {e}")
                    if WINDOW:
                        WINDOW.network(ip, wrong)
                    continue
                ssl_ctx.load_cert_chain(pem_path)  # for every connection from now on
            known, trouble = now, ""
            if WINDOW:
                WINDOW.network(ip, wrong)
            if ipaddress.ip_address(ip).is_loopback:
                print("[!] this PC has lost its network: phones can't reach it until it is back")
            elif ip != shown:
                shown = ip
                print("\n  This PC's address has changed.\n")
                if not WINDOW:
                    print_address(ip, wrong, "https" if ssl_ctx else "http", port)
                    print(f"  PIN:   {PIN}\n")
            else:
                print(f"[*] this PC's networks changed; the address is still {ip}")
        except Exception as e:  # tried again next time
            print(f"[!] couldn't follow the change of network ({type(e).__name__}: {e})")


def keep_console_responsive():
    """In the classic console window a click inside it starts a text selection, and every print then waits for that
    selection to end. Tapping that window from the phone would freeze the whole server, with no way to undo it from
    the phone. Turning off QuickEdit for this window stops that."""
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetStdHandle.restype = wt.HANDLE
    kernel32.GetConsoleMode.argtypes = (wt.HANDLE, ctypes.POINTER(wt.DWORD))
    kernel32.SetConsoleMode.argtypes = (wt.HANDLE, wt.DWORD)
    console = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
    mode = wt.DWORD()
    if kernel32.GetConsoleMode(console, ctypes.byref(mode)):  # false when there's no console window
        kernel32.SetConsoleMode(console, (mode.value | 0x80) & ~0x40)  # ENABLE_EXTENDED_FLAGS, not ENABLE_QUICK_EDIT_MODE


class EvenLoop(asyncio.ProactorEventLoop):
    """asyncio with a clock that moves evenly. Its own is time.monotonic(), which moves in steps of 15.6 ms here: it woke
    a sleeping task up to that much too early whenever anything else (an ack, a ping) stirred the loop."""

    def __init__(self):
        super().__init__()
        self._clock_resolution = 0.0005  # wake a timer at most this early; the default is the old clock's step
        self.set_exception_handler(self._report)

    @staticmethod
    def _report(loop, what):
        """A phone that drops its connection makes asyncio trip while closing it (Python 3.10 on Windows)."""
        if isinstance(what.get("exception"), ConnectionError) and "_call_connection_lost" in str(what.get("message")):
            return
        loop.default_exception_handler(what)

    def time(self):
        return clock()


class RequestErrors(logging.Handler):
    """What aiohttp has to say about requests that went wrong: a traceback each would let anyone on the Wi-Fi push
    the PIN and the QR code out of the window. So: one line, now and then."""
    EVERY = 60  # seconds

    def __init__(self):
        super().__init__(logging.ERROR)
        self.said, self.more = -math.inf, 0

    def emit(self, record):
        try:
            e = record.exc_info[1] if record.exc_info else None
            if isinstance(e, RuntimeError) and str(e) == "Connection closed.":
                return  # someone left in the middle of sending something
            if clock() - self.said < self.EVERY:
                self.more += 1
                return
            where = traceback.extract_tb(e.__traceback__)[-1:] if e else []
            # The kind of error and its place, not its text: that can hold what a stranger sent
            print(f"[!] a request went wrong ({type(e).__name__ if e else 'no details'}"
                  + "".join(f", {Path(f.filename).name} line {f.lineno}" for f in where)
                  + (f"; {self.more} more since the last one" if self.more else "") + ")")
            self.said, self.more = clock(), 0
        except Exception:
            self.handleError(record)


def short_request_errors():
    log = logging.getLogger("aiohttp.server")
    log.handlers[:] = [RequestErrors()]
    log.propagate = False


def make_app():
    # Bodies are never unpacked: the page sends none that are compressed, and a few KB can hold gigabytes. aiohttp unpacks
    # them on the event loop, before any check in here, which freezes the stream for everyone.
    app = web.Application(middlewares=[host_guard], handler_args={"auto_decompress": False})
    app.on_response_prepare.append(security_headers)
    app.add_routes([web.get("/", index), web.get("/api/check", check),
                    web.post("/login", login), web.get("/ws", ws_handler), web.get("/audio", audio_handler),
                    web.post("/logout", logout), web.get("/phoneremote-ca.cer", ca_file), web.get("/{name}", static_file),
                    *PC_ROUTES])
    app.on_shutdown.append(close_sockets)
    app.cleanup_ctx.append(start_housekeeping)
    return app


def main():
    global PIN, PIN_DIGITS, KEY, VIEW_ONLY, CA_DER, COOKIE, WINDOW, MESSAGES
    if not PIPE:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    # Set by "Start PhoneRemote.bat" on its first try: any missing library, optional ones included, sends it to install.
    if MISSING and not PIPE and os.environ.get("PHONEREMOTE_SETUP") == "1":
        print(f"PhoneRemote is missing: {', '.join(MISSING)}.")
        sys.exit(NEEDS_SETUP)
    ap = argparse.ArgumentParser(description="Stream and control this PC from your phone.")
    ap.add_argument("--port", type=int,
                    help="port to listen on (default: 8765, or the next free port after it when 8765 is taken)")
    ap.add_argument("--ip", help="address to show in the QR code (default: the Wi-Fi adapter's)")
    ap.add_argument("--http", action="store_true",
                    help="plain HTTP, not encrypted: anyone on the Wi-Fi can read it (phones then get JPEG, not H.264)")
    ap.add_argument("--view-only", action="store_true",
                    help="phones can watch and listen but not use the mouse or keyboard")
    ap.add_argument("--window", action="store_true",
                    help="for the PC window, which starts this and talks to it over stdin and stdout")
    ap.add_argument("--agreed", metavar="FILE", help="with --window: where the window keeps the answer to its first question")
    args = ap.parse_args()
    if args.window and not PIPE:
        ap.error("write --window in full")
    keep_console_responsive()
    if args.port is not None and not 1 <= args.port <= 65535:
        cant_start("other", f"--port must be between 1 and 65535 (not {args.port})")
    VIEW_ONLY = args.view_only

    if args.ip:
        try:
            ipaddress.IPv4Address(args.ip)
        except ValueError:
            cant_start("other", f"--ip {args.ip} isn't an IPv4 address like 192.168.1.20")
    answer = consent.Consent(Path(args.agreed) if PIPE and args.agreed else
                             Path(_test_certs + ".agreed.json") if _test_certs else HERE / "data" / consent.FILE, consent.cert_dirs())
    if PIPE:  # the window has asked by now; whoever types --window by hand hasn't been
        if not answer.settled():
            cant_start("not_agreed", "Nobody has said yes to the first question on this PC yet. Open Tether's window: it asks.")
    else:
        if not answer.settled() and not consent.ask_in_console(answer):
            print("\n  Tether stays off.\n")
            sys.exit(0)
        MESSAGES = message.Messages(log=lambda text: print(f"[!] {text}"))
    PIN, PIN_DIGITS = new_pin(), 8
    KEY = new_key()  # new every start
    # Checked before anything is printed, so a problem shows as one plain line instead of a crash after the PIN.
    SCREENS[:] = find_screens()
    if not SCREENS:
        cant_start("no_screen", "PhoneRemote found no screen to stream (no monitor connected, or Windows is showing no desktop).")
    # Without --port: 8765, or the next free port after it, so a port another program holds never stops the start.
    first_port, tries = 8765, 20
    listener = None
    for port in ([args.port] if args.port is not None else range(first_port, first_port + tries)):
        candidate = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        candidate.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", socket.SO_REUSEADDR), 1)
        try:
            candidate.bind(("0.0.0.0", port))
        except OSError:
            candidate.close()
            continue
        listener = candidate
        break
    if listener is None and args.port is not None:
        cant_start("ports", f"Port {args.port} is already in use. Is PhoneRemote already running in another window? "
                            "Close it, or start this one without --port to take the next free port.")
    if listener is None:
        cant_start("ports", f"Every port from {first_port} to {first_port + tries - 1} is in use. "
                            "Close what holds them, or choose one with --port.")
    moved_port = args.port is None and port != first_port
    args.port = port
    COOKIE = cookie_name(port, not args.http)

    HOME.read()
    addresses = other_ips(None)  # before find_ip: a Wi-Fi that joins between the two then counts as a change
    ip, wrong = find_ip(args.ip)
    ssl_ctx = None
    if not args.http:
        private = [a for a in [ip, *other_ips(ip)] if on_home_net(a)]
        if ip not in private:
            print(f"[!] {ip} isn't a home-network address, so the certificate can't cover it and the phone will"
                  " refuse the connection. Use --ip with this PC's Wi-Fi address (192.168.x.x or 10.x.x.x).")
        try:
            if _test_certs:
                print("[*] PHONEREMOTE_TEST_CERTS is set: this uses a test certificate, which no phone knows")
            ca, pem_path = ensure_certs(private)
            from cryptography.hazmat.primitives.serialization import Encoding
            CA_DER = ca.public_bytes(Encoding.DER)
            ssl_ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
            ssl_ctx.load_cert_chain(pem_path)
        except ImportError as e:
            cant_start("libraries", f"PhoneRemote is missing a library ({e.name or e}). Start it with 'Start PhoneRemote.bat', "
                                    "which installs them.", NEEDS_SETUP)
        except CertProblem as e:
            cant_start(e.why, str(e))
        except Exception as e:
            if not PIPE:
                raise
            cant_start("certificate", f"PhoneRemote's certificate couldn't be made or read ({type(e).__name__}).")
    finger = hashlib.sha256(CA_DER).hexdigest().upper() if ssl_ctx else ""
    if PIPE:
        WINDOW = Window(ip, wrong, args.ip, "https" if ssl_ctx else "http", port, first_port if moved_port else None, finger)
        print(f"[*] PhoneRemote is running on port {port}")
    else:
        print_start(ip, wrong, port, first_port if moved_port else None, finger)

    try:
        video = f"H.264 ({H264(320, 180, 1).name})" if av else "JPEG only (pip install av)"
    except Exception as e:
        video = f"JPEG only ({e})"
    print(f"  Capture: {'DXGI (fast)' if SCREENS[0].cam else 'GDI (slow)'}, {len(SCREENS)} screen(s)."
          f"  Video: {video}.  Sound: {'on' if soundcard else 'unavailable (pip install soundcard)'}\n")

    app = make_app()

    async def follow_network(app):
        task = background(watch_network(addresses, ip, args.ip, ssl_ctx, args.port))
        yield
        task.cancel()

    app.cleanup_ctx.append(follow_network)
    release_on_exit()
    short_request_errors()
    if PIPE:
        PIPE.release = let_go_of_all
        app.cleanup_ctx.append(WINDOW.run)
    # `print` is what aiohttp calls once it is listening.
    try:
        web.run_app(app, sock=listener, access_log=None, print=WINDOW.ready if PIPE else None, ssl_context=ssl_ctx,
                    shutdown_timeout=0.4 if PIPE else 2, loop=EvenLoop())
    finally:
        if MESSAGES:
            MESSAGES.close()


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        if PIPE and e.code:  # argparse: it has said why in the log
            PIPE.fail("other", "Tether couldn't start.", 1)
        raise
    if PIPE:
        PIPE.end(0)
