'The work behind PhoneRemote\'s /pc routes and the "front" message:'
import asyncio
import ctypes
import ctypes.wintypes as wt
import errno
import os
import re
import secrets
import shutil
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote

CLIP_MAX = 100_000        # characters of the PC's clipboard a phone gets
CLIP_SET_MAX = 1_000_000  # characters a phone may put on it
CLIP_WAIT = 1.0           # seconds to wait for a program that has the clipboard open
WINDOWS_MAX, TITLE_MAX = 40, 200
UPLOAD_MAX = 2 * 1024 ** 3    # bytes in one file
UPLOAD_KEEP_FREE = 2 * 1024 ** 3
UPLOADS_AT_ONCE = 2
UPLOAD_STALL = 60         # seconds without a byte before an upload is given up (a locked iPhone just goes quiet)
WRITE_SIZE = 1024 * 1024
NAME_MAX = 120            # UTF-16 units: leaves room for " (2)", ".part" and the folder within Windows' 260
POWER = ("lock", "display_off", "sleep")


class PcError(Exception):
    def __init__(self, code, status=500):
        super().__init__(code)
        self.code, self.status = code, status
        self.left = False  # a piece of the file is still on the PC


# ---------------------------------------------------------------- Win32
# Own WinDLL objects: ctypes.windll hands every module the same one, and the types set here would land in server.py.
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")
powrprof = ctypes.WinDLL("powrprof", use_last_error=True)
shell32 = ctypes.WinDLL("shell32")
ole32 = ctypes.WinDLL("ole32")

HANDLE, SIZE_T, LRESULT = ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ssize_t
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, HANDLE, wt.LPARAM)


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", SIZE_T)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", SIZE_T)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


class _LUID(ctypes.Structure):
    _fields_ = [("low", wt.DWORD), ("high", wt.LONG)]


class _TOKEN_PRIVILEGES(ctypes.Structure):  # with its one LUID_AND_ATTRIBUTES written out
    _fields_ = [("count", wt.DWORD), ("luid", _LUID), ("attributes", wt.DWORD)]


class _GUID(ctypes.Structure):
    _fields_ = [("a", wt.DWORD), ("b", wt.WORD), ("c", wt.WORD), ("d", ctypes.c_ubyte * 8)]


def _types(dll, table):
    # Without these a handle is taken for a 32-bit int, and a 64-bit pointer comes back cut in half.
    for name, (result, *args) in table.items():
        fn = getattr(dll, name)
        fn.restype, fn.argtypes = result, args


_types(user32, {
    "OpenClipboard": (wt.BOOL, HANDLE),
    "CloseClipboard": (wt.BOOL,),
    "EmptyClipboard": (wt.BOOL,),
    "IsClipboardFormatAvailable": (wt.BOOL, wt.UINT),
    "GetClipboardData": (HANDLE, wt.UINT),
    "SetClipboardData": (HANDLE, wt.UINT, HANDLE),
    "CreateWindowExW": (HANDLE, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_int, HANDLE, HANDLE, HANDLE, HANDLE),
    "DestroyWindow": (wt.BOOL, HANDLE),
    "DefWindowProcW": (LRESULT, HANDLE, wt.UINT, SIZE_T, LRESULT),
    "EnumWindows": (wt.BOOL, WNDENUMPROC, wt.LPARAM),
    "FindWindowExW": (HANDLE, HANDLE, HANDLE, wt.LPCWSTR, wt.LPCWSTR),
    "IsWindow": (wt.BOOL, HANDLE),
    "IsWindowVisible": (wt.BOOL, HANDLE),
    "IsWindowEnabled": (wt.BOOL, HANDLE),
    "IsIconic": (wt.BOOL, HANDLE),
    "IsHungAppWindow": (wt.BOOL, HANDLE),
    "GetWindowLongW": (wt.LONG, HANDLE, ctypes.c_int),
    "GetWindowTextW": (ctypes.c_int, HANDLE, wt.LPWSTR, ctypes.c_int),
    "GetClassNameW": (ctypes.c_int, HANDLE, wt.LPWSTR, ctypes.c_int),
    "GetAncestor": (HANDLE, HANDLE, wt.UINT),
    "GetWindow": (HANDLE, HANDLE, wt.UINT),
    "GetLastActivePopup": (HANDLE, HANDLE),
    "GetForegroundWindow": (HANDLE,),
    "SetForegroundWindow": (wt.BOOL, HANDLE),
    "BringWindowToTop": (wt.BOOL, HANDLE),
    "ShowWindowAsync": (wt.BOOL, HANDLE, ctypes.c_int),
    "GetWindowThreadProcessId": (wt.DWORD, HANDLE, ctypes.POINTER(wt.DWORD)),
    "AttachThreadInput": (wt.BOOL, wt.DWORD, wt.DWORD, wt.BOOL),
    "GetAsyncKeyState": (ctypes.c_short, ctypes.c_int),
    "SendInput": (wt.UINT, wt.UINT, ctypes.POINTER(_INPUT), ctypes.c_int),
    "GetWindowRect": (wt.BOOL, HANDLE, ctypes.POINTER(wt.RECT)),
    "SetThreadDpiAwarenessContext": (HANDLE, HANDLE),
    "LockWorkStation": (wt.BOOL,),
})
_types(kernel32, {
    "GlobalAlloc": (HANDLE, wt.UINT, SIZE_T),
    "GlobalFree": (HANDLE, HANDLE),
    "GlobalLock": (HANDLE, HANDLE),
    "GlobalUnlock": (wt.BOOL, HANDLE),
    "GlobalSize": (SIZE_T, HANDLE),
    "GetCurrentThreadId": (wt.DWORD,),
    "GetCurrentProcess": (HANDLE,),
    "OpenProcess": (HANDLE, wt.DWORD, wt.BOOL, wt.DWORD),
    "QueryFullProcessImageNameW": (wt.BOOL, HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)),
    "CloseHandle": (wt.BOOL, HANDLE),
    "GetVolumePathNameW": (wt.BOOL, wt.LPCWSTR, wt.LPWSTR, wt.DWORD),
    "GetVolumeInformationW": (wt.BOOL, wt.LPCWSTR, wt.LPWSTR, wt.DWORD, ctypes.POINTER(wt.DWORD),
                              ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD), wt.LPWSTR, wt.DWORD),
})
_types(advapi32, {
    "OpenProcessToken": (wt.BOOL, HANDLE, wt.DWORD, ctypes.POINTER(HANDLE)),
    "LookupPrivilegeValueW": (wt.BOOL, wt.LPCWSTR, wt.LPCWSTR, ctypes.POINTER(_LUID)),
    "AdjustTokenPrivileges": (wt.BOOL, HANDLE, wt.BOOL, ctypes.POINTER(_TOKEN_PRIVILEGES), wt.DWORD, HANDLE, HANDLE),
})
_types(dwmapi, {"DwmGetWindowAttribute": (ctypes.c_long, HANDLE, wt.DWORD, ctypes.c_void_p, wt.DWORD)})
_types(powrprof, {
    "SetSuspendState": (ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_ubyte),  # BOOLEAN is one byte
    "IsPwrSuspendAllowed": (ctypes.c_ubyte,),
})
_types(shell32, {"SHGetKnownFolderPath": (ctypes.c_long, ctypes.POINTER(_GUID), wt.DWORD, HANDLE,
                                          ctypes.POINTER(ctypes.c_void_p))})
_types(ole32, {"CoTaskMemFree": (None, ctypes.c_void_p)})


@contextmanager
def _hidden_window(message_only=True):
    """A window of our own that is never shown. It lives and dies on this thread, within milliseconds."""
    parent = HANDLE(-3) if message_only else None  # HWND_MESSAGE
    style, tool = (0, 0) if message_only else (0x80000000, 0x80)  # WS_POPUP, WS_EX_TOOLWINDOW
    hwnd = user32.CreateWindowExW(tool, "STATIC", None, style, 0, 0, 0, 0, parent, None, None, None)
    if not hwnd:
        raise PcError("windows_error")
    try:
        yield hwnd
    finally:
        user32.DestroyWindow(hwnd)


# ---------------------------------------------------------------- clipboard
CF_UNICODETEXT, GMEM_MOVEABLE = 13, 0x0002
_clip_lock = threading.Lock()  # two phones at once: one after the other


@contextmanager
def _clipboard(owner=None):
    with _clip_lock:
        give_up = time.monotonic() + CLIP_WAIT
        while not user32.OpenClipboard(owner):  # one program at a time may have it open
            if time.monotonic() >= give_up:
                raise PcError("clipboard_busy", 503)
            time.sleep(0.03)
        try:
            yield
        finally:
            user32.CloseClipboard()


def clipboard_get():
    """{"text": str, "cut": bool}: the text on the clipboard, "" when there is none (a picture, files, nothing)."""
    with _clipboard():
        if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return {"text": "", "cut": False}
        handle = user32.GetClipboardData(CF_UNICODETEXT)  # stays the clipboard's: never freed here
        at = kernel32.GlobalLock(handle) if handle else None
        if not at:
            raise PcError("clipboard_failed")
        try:
            # Not up to the closing zero: a program may have left it out. Two units a character is the most it takes
            # (an emoji, or CR LF), so this always reads past the limit when there is more.
            raw = ctypes.string_at(at, min(kernel32.GlobalSize(handle) // 2, 2 * CLIP_MAX + 2) * 2)
        finally:
            kernel32.GlobalUnlock(handle)
    text = raw.decode("utf-16-le", "replace").split("\0", 1)[0].replace("\r\n", "\n").replace("\r", "\n")
    return {"text": text[:CLIP_MAX], "cut": len(text) > CLIP_MAX}


def clipboard_set(text):
    """Puts text on the clipboard, with the line ends Windows programs expect."""
    if not isinstance(text, str):
        raise PcError("bad_request", 400)
    if len(text) > CLIP_SET_MAX:
        raise PcError("too_long", 413)
    # A zero would end the text early for whoever pastes it.
    text = text.replace("\0", "").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    data = text.encode("utf-16-le", "surrogatepass") + b"\0\0"
    handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))  # before the clipboard is emptied, in case it fails
    if not handle:
        raise PcError("clipboard_failed")
    try:
        at = kernel32.GlobalLock(handle)
        if not at:
            raise PcError("clipboard_failed")
        ctypes.memmove(at, data, len(data))
        kernel32.GlobalUnlock(handle)
        with _hidden_window() as owner, _clipboard(owner):
            if not user32.EmptyClipboard() or not user32.SetClipboardData(CF_UNICODETEXT, handle):
                raise PcError("clipboard_failed")
            handle = None  # Windows' own from here on
    finally:
        if handle:
            kernel32.GlobalFree(handle)


# ---------------------------------------------------------------- which program a window belongs to
APPS = {}  # exe name in small letters, without .exe -> (kind, name to show)
for _kind, _names in {
    "studio": {"robloxstudiobeta": "Roblox Studio", "robloxstudio": "Roblox Studio"},
    "browser": {"chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "brave": "Brave", "opera": "Opera",
                "vivaldi": "Vivaldi", "arc": "Arc", "zen": "Zen", "chromium": "Chromium", "librewolf": "LibreWolf",
                "waterfox": "Waterfox", "duckduckgo": "DuckDuckGo", "comet": "Comet", "iexplore": "Internet Explorer"},
    "editor": {"code": "VS Code", "code - insiders": "VS Code Insiders", "vscodium": "VSCodium", "cursor": "Cursor",
               "windsurf": "Windsurf", "antigravity": "Antigravity", "zed": "Zed", "sublime_text": "Sublime Text",
               "notepad++": "Notepad++", "devenv": "Visual Studio", "idea64": "IntelliJ IDEA", "pycharm64": "PyCharm",
               "webstorm64": "WebStorm", "rider64": "Rider", "clion64": "CLion", "goland64": "GoLand",
               "phpstorm64": "PhpStorm", "studio64": "Android Studio", "gvim": "Vim", "nvim-qt": "Neovim",
               "emacs": "Emacs"},
    "video": {"resolve": "DaVinci Resolve", "capcut": "CapCut", "afterfx": "After Effects", "kdenlive": "Kdenlive",
              "shotcut": "Shotcut"},
    "audio": {"fl64": "FL Studio", "fl": "FL Studio", "audacity": "Audacity", "reaper": "REAPER",
              "studio one": "Studio One", "bitwig studio": "Bitwig Studio", "protools": "Pro Tools"},
    "blender": {"blender": "Blender"},
    "terminal": {"windowsterminal": "Terminal", "wt": "Terminal", "openconsole": "Terminal", "conhost": "Terminal",
                 "cmd": "Command Prompt", "powershell": "PowerShell", "powershell_ise": "PowerShell",
                 "pwsh": "PowerShell", "bash": "Bash", "mintty": "Git Bash", "git-bash": "Git Bash", "wsl": "WSL",
                 "wslhost": "WSL", "ubuntu": "Ubuntu", "wezterm-gui": "WezTerm", "alacritty": "Alacritty",
                 "tabby": "Tabby", "warp": "Warp", "hyper": "Hyper"},
    "claude": {"claude": "Claude"},
    "other": {"explorer": "File Explorer", "robloxplayerbeta": "Roblox", "winword": "Word", "excel": "Excel",
              "powerpnt": "PowerPoint", "olk": "Outlook", "steamwebhelper": "Steam", "taskmgr": "Task Manager",
              "systemsettings": "Settings", "obs64": "OBS Studio", "obs32": "OBS Studio", "vlc": "VLC",
              "lockapp": "Lock screen", "logonui": "Lock screen", "applicationframehost": "App",
              "calculatorapp": "Calculator", "startmenuexperiencehost": "Start", "searchhost": "Search",
              "shellexperiencehost": "Windows"},
}.items():
    APPS.update({_exe: (_kind, _name) for _exe, _name in _names.items()})
# Programs with a version, an edition or "(Beta)" in the file name.
APP_STARTS = (("adobe premiere", ("video", "Premiere Pro")), ("afterfx ", APPS["afterfx"]),
              ("vegas", ("video", "VEGAS Pro")), ("fl64 ", APPS["fl64"]), ("fl ", APPS["fl"]),
              ("ableton live", ("audio", "Ableton Live")), ("adobe audition", ("audio", "Audition")),
              ("cubase", ("audio", "Cubase")), ("robloxstudio", APPS["robloxstudio"]),
              ("blender", APPS["blender"]))
_BIDI = {ord(c): None for c in "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff"}


def _tidy(text, limit):
    """One line of real characters: nothing that breaks the line, flips its direction or can't be sent."""
    text = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace").translate(_BIDI)
    text = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in text)
    return " ".join(text.split())[:limit]


def app_of(exe):
    """(kind, name) for a program's file name or path; kind is one of the contract's `app` words."""
    stem = re.sub(r"\.exe$", "", re.split(r"[\\/]", exe)[-1], flags=re.I).strip()
    key = stem.lower()
    if key in APPS:
        return APPS[key]
    for start, app in APP_STARTS:
        if key.startswith(start):
            return app
    name = re.sub(r"[ _-]?(x64|x86|win64|win32|64|32)$", "", stem, flags=re.I) or stem
    name = re.sub(r"(?<=[a-z]{2})(?=[A-Z][a-z])", " ", re.sub(r"[_-]+", " ", name))  # EpicGamesLauncher
    name = _tidy(name, 40)
    return "other", name[:1].upper() + name[1:]


def _class_of(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _pid_of(hwnd):
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _exe_of(pid):
    """Full path of a process's program, or "" when Windows won't say."""
    process = kernel32.OpenProcess(0x1000, False, pid) if pid else None  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return ""
    try:
        size = wt.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        return buf.value if kernel32.QueryFullProcessImageNameW(process, 0, buf, ctypes.byref(size)) else ""
    finally:
        kernel32.CloseHandle(process)


DESKTOP_CLASSES = ("Progman", "WorkerW")
TASKBAR_CLASSES = ("Shell_TrayWnd", "Shell_SecondaryTrayWnd")


def _app_of_window(hwnd):
    cls = _class_of(hwnd)
    if cls in DESKTOP_CLASSES + TASKBAR_CLASSES + ("XamlExplorerHostIslandWindow",):  # the last: Alt+Tab itself
        return "other", "Desktop"
    if cls == "ApplicationFrameWindow":  # Store apps sit in a frame that belongs to another program
        inner = user32.FindWindowExW(hwnd, None, "Windows.UI.Core.CoreWindow", None)
        if inner:
            hwnd = inner
    kind, name = app_of(_exe_of(_pid_of(hwnd)))
    if cls == "ConsoleWindowClass" and kind == "other":  # a black window running any program: python, node
        kind = "terminal"
    return kind, name


def front_app():
    """{"app": kind, "name": str} of the window in front, or None while there is none (between two windows, or the PC
    is locked): keep what was last sent. Cheap enough to ask a few times a second."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    kind, name = _app_of_window(hwnd)
    return {"app": kind, "name": name}


# ---------------------------------------------------------------- windows
GWL_EXSTYLE = -20
EX_TOOLWINDOW, EX_APPWINDOW, EX_NOACTIVATE = 0x00000080, 0x00040000, 0x08000000
DWMWA_EXTENDED_FRAME_BOUNDS, DWMWA_CLOAKED = 9, 14
GA_ROOTOWNER, GW_OWNER, SW_RESTORE = 3, 4, 9


def _title(hwnd):
    # Windows answers this itself for another program's window, so one that hangs can't hold us up.
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return _tidy(buf.value, TITLE_MAX)


def _cloaked(hwnd):
    """Visible as far as Windows says, but not on screen: a sleeping Store app, or on another virtual desktop."""
    value = wt.DWORD()
    done = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(value), ctypes.sizeof(value))
    return done == 0 and value.value != 0


def _candidate(hwnd):
    if not user32.IsWindowVisible(hwnd):
        return False
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    if style & EX_TOOLWINDOW or (style & EX_NOACTIVATE and not style & EX_APPWINDOW):
        return False
    return not _cloaked(hwnd) and bool(_title(hwnd)) and _class_of(hwnd) not in DESKTOP_CLASSES + TASKBAR_CLASSES


def _stands_for_group(hwnd):
    """A window and the dialogs it owns are one entry in Alt+Tab: the one of them used last."""
    root = walk = user32.GetAncestor(hwnd, GA_ROOTOWNER) or hwnd
    for _ in range(16):
        popup = user32.GetLastActivePopup(walk)
        if not popup or popup == walk:
            break
        walk = popup
        if _candidate(walk):
            return walk
    return root


def _in_alt_tab(hwnd):
    if not _candidate(hwnd):
        return False
    if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & EX_APPWINDOW:
        return True
    entry = _stands_for_group(hwnd)
    return entry == hwnd or not _candidate(entry)  # some programs own their main window with a hidden one


def _owned_by(hwnd, owner):
    """Is hwnd that window, or a dialog that belongs to it?"""
    for _ in range(16):
        if not hwnd or hwnd == owner:
            break
        hwnd = user32.GetWindow(hwnd, GW_OWNER)
    return bool(hwnd) and hwnd == owner


def list_windows():
    """What Alt+Tab would show, front to back: [{"id", "title", "app", "name", "active", "min"}]. `app` is the same kind
    of word as in front_app, `name` the program's name."""
    handles = []

    @WNDENUMPROC
    def collect(hwnd, _):
        handles.append(hwnd)
        return True

    user32.EnumWindows(collect, 0)
    front, found = user32.GetForegroundWindow(), []
    for hwnd in handles:
        if not hwnd or not _in_alt_tab(hwnd):
            continue
        title = _title(hwnd)
        if not title:  # closed just now
            continue
        kind, name = _app_of_window(hwnd)
        found.append({"id": hwnd, "title": title, "app": kind, "name": name, "active": hwnd == front,
                      "min": bool(user32.IsIconic(hwnd))})
        if len(found) == WINDOWS_MAX:
            break
    if front and not any(w["active"] for w in found):  # a palette or menu is in front: its program is the active one
        root = user32.GetAncestor(front, GA_ROOTOWNER)
        for w in found:
            if root and user32.GetAncestor(w["id"], GA_ROOTOWNER) == root:
                w["active"] = True
                break
    return found


def _wait(ready, seconds):
    give_up = time.monotonic() + seconds
    while not ready():
        if time.monotonic() >= give_up:
            return False
        time.sleep(0.015)
    return True


def _send(*inputs):
    return user32.SendInput(len(inputs), (_INPUT * len(inputs))(*inputs), ctypes.sizeof(_INPUT))


def _key(vk, up=False):
    i = _INPUT(type=1)
    i.u.ki = _KEYBDINPUT(vk, 0, 2 if up else 0, 0, 0)
    return i


def _nudge():
    """Windows lets the program the last input came from change the window in front. An empty mouse event (no movement,
    no button) is input enough, and no program notices it."""
    _send(_INPUT(type=0))


VK_ALT, VK_UNUSED = 0x12, 0xE8


def _alt_tap():
    """The older way to earn the same right. The unassigned key in between keeps Alt from opening the menu bar. All
    four go in one call, so nothing can come between Alt going down and up."""
    if any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (0x10, 0x11, VK_ALT, 0x5B, 0x5C)):
        return  # someone is holding Shift, Ctrl, Alt or Win: a tap would let go of it, or make a shortcut
    sent = _send(_key(VK_ALT), _key(VK_UNUSED), _key(VK_UNUSED, True), _key(VK_ALT, True))
    if 0 < sent < 4:
        _send(_key(VK_ALT, True))


def _set_front(hwnd):
    user32.SetForegroundWindow(hwnd)


def _set_front_attached(hwnd):
    """Shares the front program's input queue for a moment, which makes us the front program for Windows' check."""
    front = user32.GetForegroundWindow()
    if not front or user32.IsHungAppWindow(front) or user32.IsHungAppWindow(hwnd):  # we'd hang along with it
        return
    theirs, ours = user32.GetWindowThreadProcessId(front, None), kernel32.GetCurrentThreadId()
    if not theirs or theirs == ours or not user32.AttachThreadInput(ours, theirs, True):
        return
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        user32.AttachThreadInput(ours, theirs, False)


def bring_forward(window_id):
    """Brings a window from list_windows to the front, out of the taskbar if need be. True only when it really is in
    front; False when it's gone or Windows refuses (the PC is locked, an admin window is in front)."""
    if type(window_id) is not int or not 0 < window_id < 2 ** 63:
        raise PcError("bad_request", 400)
    hwnd = window_id
    if not user32.IsWindow(hwnd) or not _candidate(hwnd):
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindowAsync(hwnd, SW_RESTORE)  # not ShowWindow, which waits for a program that hangs
        if not _wait(lambda: not user32.IsIconic(hwnd), 0.8):
            return False
    target = hwnd
    if not user32.IsWindowEnabled(hwnd):  # it waits for a dialog of its own: that is what can be used
        popup = user32.GetLastActivePopup(hwnd)
        if popup and user32.IsWindowVisible(popup):
            target = popup

    def in_front():
        return _owned_by(user32.GetForegroundWindow(), target)

    if in_front():
        return True
    for prepare, act in ((_nudge, _set_front), (None, _set_front_attached), (_alt_tap, _set_front)):
        if prepare:
            prepare()
        act(target)
        if _wait(in_front, 0.3):
            return True
    return False


@contextmanager
def _physical_pixels():
    """This thread sees real pixels on every screen, whatever the process was set to."""
    before = user32.SetThreadDpiAwarenessContext(HANDLE(-4))  # per monitor, version 2
    try:
        yield
    finally:
        if before:
            user32.SetThreadDpiAwarenessContext(before)


def _bounds(hwnd):
    """(left, top, right, bottom) as seen on screen. GetWindowRect alone counts the invisible resize border too."""
    rect = wt.RECT()
    with _physical_pixels():
        if dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)):
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return None
    return rect.left, rect.top, rect.right, rect.bottom


def front_rect(screen):
    """Where the window in front is on a screen: {"x", "y", "w", "h"}, 0..1 of it, cut off at its edges. `screen` is the
    server's rect: {"left", "top", "width", "height"} in real pixels. PcError "elsewhere" when it isn't on that one."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd or user32.IsIconic(hwnd) or _class_of(hwnd) in TASKBAR_CLASSES:
        raise PcError("elsewhere", 409)
    box = _bounds(hwnd)
    if not box:
        raise PcError("elsewhere", 409)
    sx, sy, sw, sh = (screen[k] for k in ("left", "top", "width", "height"))
    left, top = max(box[0], sx), max(box[1], sy)
    right, bottom = min(box[2], sx + sw), min(box[3], sy + sh)
    shown = max(right - left, 0) * max(bottom - top, 0)
    whole = (box[2] - box[0]) * (box[3] - box[1])
    # A sliver that sticks out over the edge from the next screen isn't worth zooming to.
    if shown <= 0 or shown < min(whole, sw * sh) / 4:
        raise PcError("elsewhere", 409)
    return {"x": round((left - sx) / sw, 5), "y": round((top - sy) / sh, 5),
            "w": round((right - left) / sw, 5), "h": round((bottom - top) / sh, 5)}


# ---------------------------------------------------------------- lock, screens off, sleep
def power_check(do):
    """Raises PcError when power(do) can't work. For before the answer: afterwards the phone can't be told."""
    if do not in POWER:
        raise PcError("bad_request", 400)
    if do == "sleep" and not powrprof.IsPwrSuspendAllowed():
        raise PcError("cannot_sleep", 409)


def _allow_shutdown():
    """Sleep needs a right that this process has but that is switched off to begin with."""
    token, luid = HANDLE(), _LUID()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x28, ctypes.byref(token)):  # ADJUST | QUERY
        return
    try:
        if advapi32.LookupPrivilegeValueW(None, "SeShutdownPrivilege", ctypes.byref(luid)):
            wanted = _TOKEN_PRIVILEGES(1, luid, 2)  # SE_PRIVILEGE_ENABLED
            advapi32.AdjustTokenPrivileges(token, False, ctypes.byref(wanted), 0, None, None)
    finally:
        kernel32.CloseHandle(token)


def power(do):
    """"lock", "display_off" or "sleep", at once. Sleep only returns when the PC is awake again."""
    power_check(do)
    if do == "lock":
        if not user32.LockWorkStation():
            raise PcError("power_failed")
    elif do == "display_off":
        # To a window of our own: sent to all windows, one that hangs would hold it up. Any input wakes the screens.
        with _hidden_window(message_only=False) as hwnd:
            user32.DefWindowProcW(hwnd, 0x0112, 0xF170, 2)  # WM_SYSCOMMAND, SC_MONITORPOWER, off
    else:
        _allow_shutdown()
        if not powrprof.SetSuspendState(False, False, False):  # sleep, not hibernate; wake timers stay on
            raise PcError("power_failed")


# ---------------------------------------------------------------- screenshot
def screenshot_png(frame):
    """A full-size BGR or BGRA picture (as Screen.latest gives it) as PNG bytes."""
    import cv2
    if frame is None or frame.ndim != 3 or frame.shape[2] not in (3, 4) or not frame.size:
        raise PcError("no_picture", 503)
    if frame.shape[2] == 4:  # the fourth byte is not a real alpha: left in, the picture may come out see-through
        frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
    ok, data = cv2.imencode(".png", frame, [cv2.IMWRITE_PNG_COMPRESSION, 3])
    if not ok:
        raise PcError("no_picture", 503)
    return data.tobytes()


# ---------------------------------------------------------------- uploads
RESERVED = re.compile(r"(con|prn|aux|nul|conin\$|conout\$|clock\$|(com|lpt)[0-9\u00b9\u00b2\u00b3])", re.I)
PART_NAME = re.compile(r"\.[0-9a-f]{16}\.part$")


def _units(text):
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def clean_name(name):
    """A file name that is safe on Windows, close to the one asked for: never a path, a device, an alternate stream or
    something Windows would quietly rename."""
    name = unicodedata.normalize("NFC", re.split(r"[\\/]", name)[-1]).translate(_BIDI)
    name = "".join(c for c in name if unicodedata.category(c) not in ("Cc", "Cs", "Zl", "Zp"))
    name = re.sub(r'[<>:"|?*]', "_", name).strip().rstrip(". ")
    stem, ext = os.path.splitext(name)
    if _units(ext) > 16:  # not a real extension
        stem, ext = name, ""
    stem = stem[:NAME_MAX]
    while _units(stem + ext) > NAME_MAX:
        stem = stem[:-1]
    name = (stem.rstrip(". ") + ext) if stem else ext
    if not name.strip("._ "):
        name = "file"
    # Windows takes "con.txt" and "con .txt" for the console too. desktop.ini would restyle the folder in Explorer.
    if RESERVED.fullmatch(name.split(".")[0].rstrip()) or name.lower() == "desktop.ini":
        name = "_" + name
    return name


def name_from_header(value):
    """The X-File-Name header (percent-encoded UTF-8), cleaned; "file" when it's missing."""
    return clean_name(unquote(value or "", errors="replace"))


def upload_folder():
    'Details left out.'
    downloads = _GUID(0x374DE290, 0x123F, 0x4565, (ctypes.c_ubyte * 8)(0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B))
    at = ctypes.c_void_p()
    try:
        ok = shell32.SHGetKnownFolderPath(ctypes.byref(downloads), 0, None, ctypes.byref(at)) == 0 and at.value
        folder = Path(ctypes.wstring_at(at.value)) if ok else Path.home() / "Downloads"
    finally:
        ole32.CoTaskMemFree(at)
    folder = folder / "PhoneRemote"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise PcError("cannot_save") from None
    return folder


def open_folder():
    """Shows the upload folder in Explorer."""
    folder = upload_folder()
    _nudge()  # or Explorer opens behind the window in front
    try:
        os.startfile(str(folder) + os.sep)  # the separator: never a "PhoneRemote.exe" lying next to the folder
    except OSError:
        raise PcError("cannot_open") from None


def can_be_marked(folder):
    """Does the drive of this folder keep named streams? NTFS does, exFAT and FAT32 don't."""
    root, flags = ctypes.create_unicode_buffer(1024), wt.DWORD()
    if not kernel32.GetVolumePathNameW(str(folder), root, len(root)) or \
            not kernel32.GetVolumeInformationW(root, None, 0, None, None, ctypes.byref(flags), None, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    return bool(flags.value & 0x00040000)  # FILE_NAMED_STREAMS


class _Part:
    """One file on its way in. These methods block; only one runs at a time."""

    def __init__(self, folder, name, size):
        self.folder, self.name, self.size = folder, clean_name(name), size
        self.path = self.file = None
        self.marked = True

    def _room_for(self, count):
        if shutil.disk_usage(self.folder).free - count < UPLOAD_KEEP_FREE:
            raise PcError("disk_full", 507)

    def open(self):
        self.folder = Path(self.folder) if self.folder else upload_folder()
        self.folder.mkdir(parents=True, exist_ok=True)
        self._sweep()
        self._room_for(self.size or 0)
        path = self.folder / f"{self.name}.{secrets.token_hex(8)}.part"
        self.file = open(path, "xb", buffering=0)
        self.path = path

    def _sweep(self):
        """Pieces left behind: those this program could not delete itself, and those from when the PC or PhoneRemote
        stopped in the middle; these a day old, so nobody's still at it."""
        for old in self.folder.glob("*.part"):
            try:
                if old in _LEFT or PART_NAME.search(old.name) and time.time() - old.stat().st_mtime > 86400:
                    old.unlink()
                    _LEFT.discard(old)
            except (FileNotFoundError, PermissionError):
                pass

    def write(self, data):
        self._room_for(len(data))
        view = memoryview(data)
        while view:
            view = view[self.file.write(view):]

    def finish(self):
        self.file.close()
        if can_be_marked(self.folder):  # before it gets its real name, so it's never there unmarked
            with open(f"{self.path}:Zone.Identifier", "wb") as mark:
                mark.write(b"[ZoneTransfer]\r\nZoneId=3\r\n")
        else:
            self.marked = False
            print("[!] a file was saved without Windows' \"from the internet\" mark: its drive can't hold it")
        stem, ext = os.path.splitext(self.name)
        number, refused = 1, 0
        while True:
            target = self.folder / (self.name if number == 1 else f"{stem} ({number}){ext}")
            try:
                os.rename(self.path, target)  # on Windows this never replaces a file
                self.path = None
                return target.name
            except FileExistsError:
                number += 1
            except PermissionError:  # a virus scanner is looking at the new file
                refused += 1
                if refused > 20:
                    raise
                time.sleep(0.1)

    def discard(self):
        """Removes what is there, unless it was finished. True when it could not: the next upload tries it again."""
        if self.file:
            self.file.close()
        refused = 0
        while self.path:
            try:
                self.path.unlink(missing_ok=True)
                self.path = None
            except OSError as e:
                refused += 1
                if refused == 20:  # not raised: the phone is to hear why the file wasn't saved
                    print(f"[!] a piece of a file that wasn't saved is still there ({type(e).__name__})")
                    _LEFT.add(self.path)
                    return True
                time.sleep(0.1)
        return False


_LEFT = set()  # pieces that could not be deleted
_upload_pool = ThreadPoolExecutor(UPLOADS_AT_ONCE, "upload")  # so a slow disk can't take the video's threads
_uploading = 0


async def _in_thread(fn, *args):
    """Like asyncio.to_thread, but when we're cancelled it first waits for the thread: closing a file another thread
    still writes to could hit whatever file gets its number next."""
    job = asyncio.get_running_loop().run_in_executor(_upload_pool, fn, *args)
    try:
        return await asyncio.shield(job)
    except asyncio.CancelledError:
        while not job.done():
            try:
                await asyncio.wait([job])
            except asyncio.CancelledError:
                pass
        if not job.cancelled():
            job.exception()  # looked at, so asyncio doesn't complain about it
        raise


async def save_upload(chunks, name, size=None, folder=None):
    """Saves a file coming in as an async iterator of bytes (request.content.iter_any()) and answers {"name", "size"},
    with the name it really got, and "unmarked" when its drive can't hold Windows' "from the internet" mark. `size` is the
    Content-Length, None if there is none. Whatever goes wrong, being cancelled included, nothing stays behind; if a
    piece can't be deleted, the error says so (`left`). Call it on the event loop."""
    global _uploading
    if size is not None and size > UPLOAD_MAX:
        raise PcError("too_big", 413)
    if _uploading >= UPLOADS_AT_ONCE:
        raise PcError("busy", 429)
    _uploading += 1
    try:
        part, total, waiting, left = _Part(folder, name, size), 0, bytearray(), False
        try:
            await _in_thread(part.open)
            chunks = chunks.__aiter__()
            while True:
                try:
                    chunk = await asyncio.wait_for(chunks.__anext__(), UPLOAD_STALL)
                except StopAsyncIteration:
                    break
                except asyncio.TimeoutError:
                    raise PcError("stalled", 408) from None
                except PcError:  # the server's own reason to stop it: signed out
                    raise
                except Exception:  # whatever the web server calls a phone that went away
                    raise PcError("cut_off", 400) from None
                total += len(chunk)
                if total > UPLOAD_MAX:
                    raise PcError("too_big", 413)
                waiting += chunk
                if len(waiting) >= WRITE_SIZE:
                    await _in_thread(part.write, bytes(waiting))
                    waiting.clear()
            if size is not None and total != size:
                raise PcError("cut_off", 400)
            if waiting:
                await _in_thread(part.write, bytes(waiting))
            saved = {"name": await _in_thread(part.finish), "size": total}
            return saved if part.marked else {**saved, "unmarked": True}
        finally:
            left = await _in_thread(part.discard)
    except OSError as e:
        full = e.errno == errno.ENOSPC or getattr(e, "winerror", None) in (39, 112)
        trouble = PcError("disk_full", 507) if full else PcError("cannot_save")
        trouble.left = left
        raise trouble from None
    except PcError as e:
        e.left = left
        raise
    finally:
        _uploading -= 1
