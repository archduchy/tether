'Details left out.'
import asyncio
import ctypes
import io
import os
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cv2
import numpy as np
from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pc_tools as pc  # noqa: E402

GB = 1024 ** 3


class Dll:
    """A stand-in DLL. A call nobody planned for fails the test instead of reaching Windows."""

    def __init__(self, **calls):
        self.__dict__.update(calls)
        self.log = []

    def __getattr__(self, name):
        raise AssertionError(f"unplanned Windows call: {name}")


REAL = {name: getattr(pc, name) for name in ("user32", "kernel32", "advapi32", "dwmapi", "powrprof", "shell32", "ole32")}


def checked(real, fake):
    """The stand-in, but it takes only what the real call's argument types would let through."""
    def call(*args):
        if len(args) != len(real.argtypes):
            raise AssertionError(f"{real.__name__} takes {len(real.argtypes)} arguments, got {len(args)}")
        for kind, arg in zip(real.argtypes, args):
            kind.from_param(arg)
        return fake(*args)
    return call


class Stubbed(unittest.TestCase):
    def setUp(self):
        for name in REAL:
            self.put(name, Dll())
        patcher = mock.patch.object(pc.os, "startfile", side_effect=AssertionError("startfile"))
        self.startfile = patcher.start()
        self.addCleanup(patcher.stop)

    def put(self, name, value):
        if isinstance(value, Dll):
            for call, fake in list(vars(value).items()):
                if call != "log":
                    setattr(value, call, checked(getattr(REAL[name], call), fake))
        patcher = mock.patch.object(pc, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def fails(self, code, status, fn, *args):
        with self.assertRaises(pc.PcError) as caught:
            fn(*args)
        self.assertEqual((caught.exception.code, caught.exception.status), (code, status))


# ---------------------------------------------------------------- clipboard
class FakeClipboard:
    """OpenClipboard and friends with their real rules, and memory handles that must be freed exactly once."""

    def __init__(self, busy=0):
        self.busy, self.is_open, self.data, self.owner = busy, False, None, None
        self.blocks, self.locked, self.windows, self.tries, self.next = {}, set(), set(), 0, 0x1_0000_0000
        self.set_works = True
        self.user32 = Dll(
            OpenClipboard=self.open, CloseClipboard=self.close, EmptyClipboard=self.empty,
            IsClipboardFormatAvailable=lambda f: f == 13 and self.data is not None,
            GetClipboardData=lambda f: self.need_open() or self.data, SetClipboardData=self.set,
            CreateWindowExW=self.create, DestroyWindow=self.destroy)
        self.kernel32 = Dll(GlobalAlloc=self.alloc, GlobalFree=self.free, GlobalLock=self.lock,
                            GlobalUnlock=self.locked.discard, GlobalSize=lambda h: len(self.blocks[h]))

    def need_open(self):
        assert self.is_open, "clipboard used while closed"

    def open(self, owner):
        self.tries += 1
        if self.busy:
            self.busy -= 1
            return 0
        assert not self.is_open
        self.is_open, self.owner = True, owner
        return 1

    def close(self):
        self.need_open()
        self.is_open = False
        return 1

    def empty(self):
        self.need_open()
        if self.data:
            del self.blocks[self.data]
        self.data = None
        return 1

    def set(self, fmt, handle):
        self.need_open()
        assert fmt == 13 and handle not in self.locked
        if not self.owner or not self.set_works:
            return None
        self.data = handle
        return handle

    def create(self, *args):
        assert args[8].value == ctypes.c_void_p(-3).value  # message-only
        self.windows.add(77)
        return 77

    def destroy(self, hwnd):
        assert not self.is_open
        self.windows.remove(hwnd)
        return 1

    def alloc(self, flags, size):
        assert flags == 2
        self.next += 0x10
        self.blocks[self.next] = ctypes.create_string_buffer(size)
        return self.next

    def free(self, handle):
        assert handle != self.data, "freed what belongs to Windows"
        del self.blocks[handle]

    def lock(self, handle):
        self.locked.add(handle)
        return ctypes.addressof(self.blocks[handle])

    def holds(self, raw):
        self.data = self.alloc(2, len(raw))
        self.blocks[self.data].raw = raw


class Clipboard(Stubbed):
    def board(self, **options):
        board = FakeClipboard(**options)
        self.put("user32", board.user32)
        self.put("kernel32", board.kernel32)
        return board

    def clean(self, board):
        self.assertFalse(board.is_open or board.locked or board.windows)
        self.assertEqual(set(board.blocks), {board.data} - {None})  # nothing leaked, nothing freed twice

    def test_set_and_get(self):
        board = self.board()
        text = "one\ntwo\r\nthree\rfour \U0001f600 \u00e9\n"
        pc.clipboard_set(text)
        self.assertEqual(board.blocks[board.data].raw,
                         "one\r\ntwo\r\nthree\r\nfour \U0001f600 \u00e9\r\n\0".encode("utf-16-le"))
        self.assertEqual(pc.clipboard_get(), {"text": "one\ntwo\nthree\nfour \U0001f600 \u00e9\n", "cut": False})
        self.clean(board)
        pc.clipboard_set("")
        self.assertEqual(pc.clipboard_get(), {"text": "", "cut": False})
        self.clean(board)

    def test_no_text(self):
        board = self.board()
        self.assertEqual(pc.clipboard_get(), {"text": "", "cut": False})
        self.clean(board)

    def test_waits_while_another_program_has_it(self):
        board = self.board(busy=3)
        pc.clipboard_set("x")
        self.assertEqual(board.tries, 4)
        self.clean(board)

    def test_gives_up(self):
        board = self.board(busy=10 ** 9)
        self.put("CLIP_WAIT", 0.1)
        self.fails("clipboard_busy", 503, pc.clipboard_get)
        self.fails("clipboard_busy", 503, pc.clipboard_set, "x")
        self.clean(board)

    def test_set_refused_frees_the_memory(self):
        board = self.board()
        board.set_works = False
        self.fails("clipboard_failed", 500, pc.clipboard_set, "x")
        self.clean(board)

    def test_long_text_is_cut(self):
        board = self.board()
        for char in ("a", "\n", "\U0001f600"):
            with self.subTest(char=ascii(char)):
                pc.clipboard_set(char * pc.CLIP_MAX)
                self.assertEqual(pc.clipboard_get(), {"text": char * pc.CLIP_MAX, "cut": False})
                pc.clipboard_set(char * (pc.CLIP_MAX + 1))
                self.assertEqual(pc.clipboard_get(), {"text": char * pc.CLIP_MAX, "cut": True})
        self.clean(board)

    def test_text_without_its_closing_zero(self):
        board = self.board()
        board.holds("abc".encode("utf-16-le"))
        self.assertEqual(pc.clipboard_get()["text"], "abc")
        board.holds("abc\0junk".encode("utf-16-le"))
        self.assertEqual(pc.clipboard_get()["text"], "abc")
        board.holds(b"\x3d\xd8a\0\0\0")  # half an emoji: must still be sendable
        pc.clipboard_get()["text"].encode("utf-8")

    def test_refuses(self):
        self.board()
        self.fails("bad_request", 400, pc.clipboard_set, 5)
        self.fails("too_long", 413, pc.clipboard_set, "a" * (pc.CLIP_SET_MAX + 1))

    def test_zero_inside_does_not_end_it(self):
        self.board()
        pc.clipboard_set("a\0b")
        self.assertEqual(pc.clipboard_get()["text"], "ab")


# ---------------------------------------------------------------- windows
class Win(SimpleNamespace):
    def __init__(self, id, title="Title", exe="C:\\x\\thing.exe", **more):
        super().__init__(**{**dict(id=id, title=title, exe=exe, visible=True, style=0, cloaked=0, owner=None, cls="C",
                                   iconic=False, enabled=True, popup=None, hung=False, inner=None, thread=id * 10,
                                   rect=(0, 0, 10, 10), bounds=None), **more})


class FakeWindows:
    def __init__(self, *wins, front=None):
        self.wins, self.front = {w.id: w for w in wins}, front
        self.allow, self.log, self.held, self.dpi = (lambda how: True), [], set(), []
        self.nudged = self.attached = self.tapped = False
        self.short_send = 0
        g = self.wins.get

        def buffer(field):
            def fill(hwnd, buf, size):
                buf.value = getattr(g(hwnd), field)[:size - 1] if g(hwnd) else ""
                return len(buf.value)
            return fill

        self.user32 = Dll(
            EnumWindows=lambda fn, p: [fn(w.id, 0) for w in wins] and 1,
            GetForegroundWindow=lambda: self.front,
            IsWindow=lambda h: h in self.wins, IsWindowVisible=lambda h: h in self.wins and g(h).visible,
            IsWindowEnabled=lambda h: g(h).enabled, IsIconic=lambda h: h in self.wins and g(h).iconic,
            IsHungAppWindow=lambda h: h in self.wins and g(h).hung,
            GetWindowLongW=lambda h, i: g(h).style, GetWindowTextW=buffer("title"), GetClassNameW=buffer("cls"),
            GetAncestor=lambda h, how: self.root(h), GetWindow=lambda h, how: g(h).owner if h in self.wins else None,
            GetLastActivePopup=lambda h: g(h).popup or h,
            FindWindowExW=lambda h, *a: g(h).inner, GetWindowThreadProcessId=self.thread_pid,
            ShowWindowAsync=self.show, SetForegroundWindow=self.set_front, BringWindowToTop=lambda h: 1,
            AttachThreadInput=self.attach, SendInput=self.send, GetWindowRect=self.get_rect,
            GetAsyncKeyState=lambda vk: -32768 if vk in self.held else 0,
            SetThreadDpiAwarenessContext=self.set_dpi)
        self.dwmapi = Dll(DwmGetWindowAttribute=self.dwm)
        self.kernel32 = Dll(GetCurrentThreadId=lambda: 5, OpenProcess=lambda a, b, pid: 1_000_000 + pid,
                            QueryFullProcessImageNameW=self.image, CloseHandle=lambda h: self.log.append(("close", h)))

    def root(self, h):
        while self.wins[h].owner:
            h = self.wins[h].owner
        return h

    def thread_pid(self, hwnd, out):
        if out is not None:
            out._obj.value = hwnd
        return self.wins[hwnd].thread

    def image(self, process, flags, buf, size):
        buf.value = self.wins[process - 1_000_000].exe
        return bool(buf.value)

    def dwm(self, hwnd, what, out, size):
        w = self.wins[hwnd]
        if what == 14:
            out._obj.value = w.cloaked
            return 0
        assert what == 9 and len(self.dpi) % 2 == 1  # inside the real-pixels block
        if w.bounds is None:
            return -2147024809
        out._obj.left, out._obj.top, out._obj.right, out._obj.bottom = w.bounds
        return 0

    def get_rect(self, hwnd, out):
        out._obj.left, out._obj.top, out._obj.right, out._obj.bottom = self.wins[hwnd].rect
        return 1

    def set_dpi(self, context):
        self.dpi.append(context.value if isinstance(context, ctypes.c_void_p) else context)
        return 18

    def show(self, hwnd, how):
        assert how == 9
        self.log.append(("restore", hwnd))
        if not self.wins[hwnd].hung:
            self.wins[hwnd].iconic = False
        return 1

    def how(self):
        return "attached" if self.attached else "tapped" if self.tapped else "nudged" if self.nudged else "plain"

    def set_front(self, hwnd):
        self.log.append(("front", self.how()))
        if self.allow(self.how()):
            self.front = hwnd
            return 1
        return 0

    def attach(self, ours, theirs, on):
        self.log.append(("attach", bool(on)))
        self.attached = bool(on)
        return 1

    def send(self, count, inputs, size):
        assert size == (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)
        if inputs[0].type == 0:
            assert count == 1 and not any(getattr(inputs[0].u.mi, f) for f, _ in pc._MOUSEINPUT._fields_)
            self.nudged = True
            return 1
        self.tapped = True
        count = min(count, self.short_send or count)
        self.short_send = 0
        self.log.append(("keys", [(i.u.ki.wVk, i.u.ki.dwFlags) for i in inputs[:count]]))
        return count


class Windows(Stubbed):
    def world(self, *wins, front=None):
        world = FakeWindows(*wins, front=front)
        for name in ("user32", "kernel32", "dwmapi"):
            self.put(name, getattr(world, name))
        return world

    def ids(self):
        return [w["id"] for w in pc.list_windows()]

    def test_list(self):
        world = self.world(
            Win(1, "A\r\nB\u202e", "C:\\p\\RobloxStudioBeta.exe"), Win(2, visible=False), Win(3, title=""),
            Win(4, style=pc.EX_TOOLWINDOW), Win(5, style=pc.EX_NOACTIVATE), Win(6, cloaked=2),
            Win(7, cls="Progman"), Win(8, "Other", "D:\\claude.exe", iconic=True),
            Win(9, style=pc.EX_NOACTIVATE | pc.EX_APPWINDOW), front=8)
        self.assertEqual(pc.list_windows(), [
            {"id": 1, "title": "A B", "app": "studio", "name": "Roblox Studio", "active": False, "min": False},
            {"id": 8, "title": "Other", "app": "claude", "name": "Claude", "active": True, "min": True},
            {"id": 9, "title": "Title", "app": "other", "name": "Thing", "active": False, "min": False}])
        self.assertEqual([e for e in world.log if e[0] == "close"],
                         [("close", 1_000_001), ("close", 1_000_008), ("close", 1_000_009)])

    def test_at_most_40(self):
        self.world(*[Win(i) for i in range(1, 60)])
        self.assertEqual(self.ids(), list(range(1, 41)))

    def test_owned_windows_are_one_entry(self):
        self.world(Win(2, "Save as", owner=1), Win(1, popup=2, enabled=False), front=2)
        self.assertEqual(self.ids(), [2])

    def test_a_palette_does_not_hide_its_program(self):
        self.world(Win(2, "Tools", owner=1, style=pc.EX_TOOLWINDOW), Win(1, popup=2), front=2)
        self.assertEqual([(w["id"], w["active"]) for w in pc.list_windows()], [(1, True)])

    def test_main_window_owned_by_a_hidden_one(self):
        self.world(Win(2, "Main", owner=1), Win(3, "Tools", owner=1, style=pc.EX_TOOLWINDOW),
                   Win(1, visible=False, popup=3))
        self.assertEqual(self.ids(), [2])

    def test_store_app_is_named_after_the_app_inside(self):
        self.world(Win(1, cls="ApplicationFrameWindow", exe="ApplicationFrameHost.exe", inner=2),
                   Win(2, visible=False, exe="C:\\CalculatorApp.exe"), front=1)
        self.assertEqual(pc.front_app(), {"app": "other", "name": "Calculator"})

    def test_front_app(self):
        world = self.world(Win(1, exe="C:\\python.exe", cls="ConsoleWindowClass"), Win(2, cls="WorkerW"),
                           Win(3, "Private title", exe=""), front=1)
        self.assertEqual(pc.front_app(), {"app": "terminal", "name": "Python"})
        world.front = 2
        self.assertEqual(pc.front_app(), {"app": "other", "name": "Desktop"})
        world.front = 3  # Windows won't say which program: no title in its place
        self.assertEqual(pc.front_app(), {"app": "other", "name": ""})
        world.front = None
        self.assertIsNone(pc.front_app())

    def test_app_of(self):
        for exe, app in {
            "RobloxStudioBeta.exe": ("studio", "Roblox Studio"), "RobloxPlayerBeta.exe": ("other", "Roblox"),
            "C:\\a b\\chrome.exe": ("browser", "Chrome"), "MSEDGE.EXE": ("browser", "Edge"),
            "Code.exe": ("editor", "VS Code"), "Cursor.exe": ("editor", "Cursor"),
            "Adobe Premiere Pro.exe": ("video", "Premiere Pro"),
            "Adobe Premiere Pro (Beta).exe": ("video", "Premiere Pro"), "Resolve.exe": ("video", "DaVinci Resolve"),
            "AfterFX.exe": ("video", "After Effects"), "AfterFX (Beta).exe": ("video", "After Effects"),
            "CapCut.exe": ("video", "CapCut"), "FL64.exe": ("audio", "FL Studio"),
            "FL64 (scaled).exe": ("audio", "FL Studio"), "Ableton Live 12 Suite.exe": ("audio", "Ableton Live"),
            "Audacity.exe": ("audio", "Audacity"), "blender.exe": ("blender", "Blender"),
            "WindowsTerminal.exe": ("terminal", "Terminal"), "cmd.exe": ("terminal", "Command Prompt"),
            "pwsh.exe": ("terminal", "PowerShell"), "claude.exe": ("claude", "Claude"),
            "FlipClock.exe": ("other", "Flip Clock"), "EpicGamesLauncher.exe": ("other", "Epic Games Launcher"),
            "my_tool-x64.exe": ("other", "My tool"), "64.exe": ("other", "64"), "": ("other", ""),
        }.items():
            with self.subTest(exe=exe):
                self.assertEqual(pc.app_of(exe), app)
        self.assertEqual({kind for kind, _ in pc.APPS.values()},
                         {"studio", "browser", "editor", "video", "audio", "blender", "terminal", "claude", "other"})

    # ---- bringing one forward
    def forward(self, world, hwnd):
        with mock.patch.object(pc, "_wait", lambda ready, seconds: ready()):
            return pc.bring_forward(hwnd)

    def keys(self, world):
        return [k for name, keys in world.log if name == "keys" for k in keys]

    def test_forward(self):
        world = self.world(Win(1), Win(2), front=1)
        self.assertIs(self.forward(world, 2), True)
        self.assertEqual((world.front, world.log), (2, [("front", "nudged")]))
        world.log.clear()
        self.assertIs(self.forward(world, 2), True)  # already there: nothing to do
        self.assertEqual(world.log, [])

    def test_forward_out_of_the_taskbar(self):
        world = self.world(Win(1), Win(2, iconic=True), front=1)
        self.assertTrue(self.forward(world, 2))
        self.assertEqual(world.log[0], ("restore", 2))
        self.assertFalse(world.wins[2].iconic)
        world = self.world(Win(1), Win(2, iconic=True, hung=True), front=1)
        self.assertIs(self.forward(world, 2), False)

    def test_forward_goes_to_the_dialog_that_blocks_it(self):
        world = self.world(Win(1), Win(2, enabled=False, popup=3), Win(3, "", owner=2), front=1)
        self.assertTrue(self.forward(world, 2))
        self.assertEqual(world.front, 3)

    def test_forward_other_ways(self):
        for needed in ("attached", "tapped"):
            with self.subTest(needed=needed):
                world = self.world(Win(1), Win(2), front=1)
                world.allow = needed.__eq__
                self.assertIs(self.forward(world, 2), True)
                self.assertEqual([on for name, on in world.log if name == "attach"], [True, False])

    def test_forward_refused(self):
        world = self.world(Win(1), Win(2), front=1)
        world.allow = lambda how: False
        self.assertIs(self.forward(world, 2), False)
        self.assertEqual(self.keys(world), [(0x12, 0), (0xE8, 0), (0xE8, 2), (0x12, 2)])
        self.assertFalse(world.attached)

    def test_alt_never_stays_down(self):
        world = self.world(Win(1), Win(2), front=1)
        world.allow, world.short_send = (lambda how: False), 2
        self.forward(world, 2)
        self.assertEqual(self.keys(world)[-1], (0x12, 2))
        world = self.world(Win(1), Win(2), front=1)
        world.allow, world.held = (lambda how: False), {0x12}
        self.forward(world, 2)
        self.assertEqual(self.keys(world), [])

    def test_no_shared_input_with_a_program_that_hangs(self):
        world = self.world(Win(1, hung=True), Win(2), front=1)
        world.allow = lambda how: False
        self.forward(world, 2)
        self.assertNotIn(("attach", True), world.log)

    def test_forward_only_windows_from_the_list(self):
        world = self.world(Win(1), Win(2, visible=False), Win(3, cls="Shell_TrayWnd"), front=1)
        for hwnd in (2, 3, 99, 0xFFFF):
            self.assertIs(self.forward(world, hwnd), False)
        self.assertEqual(world.log, [])
        for bad in (True, "1", None, 1.0, 0, -1, 2 ** 64):
            self.fails("bad_request", 400, pc.bring_forward, bad)

    # ---- where the front window is
    LEFT, RIGHT = ({"left": -1920, "top": 0, "width": 1920, "height": 1080},
                   {"left": 0, "top": 0, "width": 2560, "height": 1440})

    def test_front_rect(self):
        world = self.world(Win(1, bounds=(640, 360, 1920, 1080), rect=(633, 360, 1927, 1087)), front=1)
        self.assertEqual(pc.front_rect(self.RIGHT), {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5})
        self.assertEqual(world.dpi, [ctypes.c_void_p(-4).value, 18])  # and put back
        self.fails("elsewhere", 409, pc.front_rect, self.LEFT)

    def test_front_rect_left_screen_and_edges(self):
        world = self.world(Win(1, bounds=(-1928, -8, 8, 1048)), front=1)  # maximised, sticking out all round
        self.assertEqual(pc.front_rect(self.LEFT), {"x": 0.0, "y": 0.0, "w": 1.0, "h": round(1048 / 1080, 5)})
        self.fails("elsewhere", 409, pc.front_rect, self.RIGHT)
        world.wins[1].bounds = (-960, 0, 960, 1080)  # half on each
        self.assertEqual(pc.front_rect(self.LEFT)["x"], 0.5)
        self.assertEqual(pc.front_rect(self.RIGHT)["w"], 0.375)
        world.wins[1].bounds = (-1920, 0, 2560, 1440)  # over both
        self.assertEqual(pc.front_rect(self.LEFT), {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0})

    def test_front_rect_without_dwm_or_window(self):
        world = self.world(Win(1, rect=(0, 0, 1280, 720)), Win(2, iconic=True), Win(3, cls="Shell_TrayWnd"), front=1)
        self.assertEqual(pc.front_rect(self.RIGHT), {"x": 0.0, "y": 0.0, "w": 0.5, "h": 0.5})
        for front in (None, 2, 3):
            world.front = front
            self.fails("elsewhere", 409, pc.front_rect, self.RIGHT)


# ---------------------------------------------------------------- power
class Power(Stubbed):
    def test_unknown(self):
        for do in ("shutdown", "", None, 5, ["lock"]):
            self.fails("bad_request", 400, pc.power, do)

    def test_lock(self):
        self.put("user32", Dll(LockWorkStation=lambda: 1))
        pc.power("lock")
        self.put("user32", Dll(LockWorkStation=lambda: 0))
        self.fails("power_failed", 500, pc.power, "lock")

    def test_display_off(self):
        log = []
        self.put("user32", Dll(CreateWindowExW=lambda *a: 9, DefWindowProcW=lambda *a: log.append(a),
                               DestroyWindow=lambda h: log.append(h)))
        pc.power("display_off")
        self.assertEqual(log, [(9, 0x112, 0xF170, 2), 9])

    def sleeper(self, allowed=1, works=1):
        log = []
        self.put("powrprof", Dll(IsPwrSuspendAllowed=lambda: allowed,
                                 SetSuspendState=lambda *a: log.append(("sleep", *a)) or works))
        self.put("kernel32", Dll(GetCurrentProcess=lambda: 1, CloseHandle=lambda h: log.append("closed")))
        self.put("advapi32", Dll(
            OpenProcessToken=lambda *a: 1, LookupPrivilegeValueW=lambda *a: 1,
            AdjustTokenPrivileges=lambda t, off, new, *a: log.append((new._obj.count, new._obj.attributes))))
        return log

    def test_sleep(self):
        log = self.sleeper()
        pc.power("sleep")
        self.assertEqual(log, [(1, 2), "closed", ("sleep", False, False, False)])
        self.sleeper(works=0)
        self.fails("power_failed", 500, pc.power, "sleep")

    def test_a_pc_that_cannot_sleep_says_so_first(self):
        log = self.sleeper(allowed=0)
        self.fails("cannot_sleep", 409, pc.power_check, "sleep")
        self.fails("cannot_sleep", 409, pc.power, "sleep")
        self.assertEqual(log, [])


# ---------------------------------------------------------------- screenshot
class Screenshot(Stubbed):
    def test_png(self):
        bgr = np.random.default_rng(1).integers(0, 256, (48, 64, 3), np.uint8)
        see_through = np.dstack([bgr, np.zeros((48, 64), np.uint8)])
        for frame in (bgr, see_through):
            data = pc.screenshot_png(frame)
            self.assertIsInstance(data, bytes)
            self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
            back = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
            self.assertTrue(np.array_equal(back, bgr))

    def test_no_picture(self):
        for frame in (None, np.zeros((0, 0, 3), np.uint8), np.zeros((4, 4), np.uint8)):
            self.fails("no_picture", 503, pc.screenshot_png, frame)


# ---------------------------------------------------------------- file names
class Names(unittest.TestCase):
    CASES = {
        "photo.jpg": "photo.jpg", "../../x.txt": "x.txt", "C:\\Windows\\evil.dll": "evil.dll", "a/b\\c.txt": "c.txt",
        "": "file", ".": "file", "..": "file", "/": "file", "   ": "file", "...": "file", "C:": "C_",
        "a.txt:hidden.exe": "a.txt_hidden.exe", "a.txt::$DATA": "a.txt__$DATA", "a.txt. . ": "a.txt",
        "CON": "_CON", "con.txt": "_con.txt", "Aux .tar.gz": "_Aux .tar.gz", "COM1": "_COM1",
        "lpt\u00b9.txt": "_lpt\u00b9.txt", "COM10.txt": "COM10.txt", "console.log": "console.log",
        "desktop.ini": "_desktop.ini", "a\0b\r\n\x1f.txt": "ab.txt", "photo\u202egpj.exe": "photogpj.exe",
        'q"<>|?*.txt': "q______.txt", ".gitignore": ".gitignore", "e\u0301.txt": "\u00e9.txt",
        "\U0001f600 \u65e5\u672c.png": "\U0001f600 \u65e5\u672c.png", "a\ud800b.txt": "ab.txt",
    }

    def test_cases(self):
        for raw, want in self.CASES.items():
            with self.subTest(raw=ascii(raw)):
                self.assertEqual(pc.clean_name(raw), want)
                self.assertEqual(pc.clean_name(want), want)

    def test_long(self):
        for raw, end in (("a" * 5000 + ".jpeg", ".jpeg"), ("\U0001f600" * 300 + ".png", ".png"),
                         ("x." + "y" * 400, "y"), ("a" * 110 + "." * 20 + "b.txt", ".txt")):
            name = pc.clean_name(raw)
            self.assertLessEqual(len(name.encode("utf-16-le")) // 2, pc.NAME_MAX)
            self.assertTrue(name.endswith(end))
            self.assertEqual(pc.clean_name(name), name)

    def test_header(self):
        self.assertEqual(pc.name_from_header("my%20photo%20%C3%A9.jpg"), "my photo \u00e9.jpg")
        self.assertEqual(pc.name_from_header("..%2F..%5Cx.txt"), "x.txt")
        self.assertEqual(pc.name_from_header("%252e%252e%252fx"), "%2e%2e%2fx")  # decoded once, no further
        self.assertEqual(pc.name_from_header("%FF%00.txt"), "\ufffd.txt")
        self.assertEqual(pc.name_from_header(None), "file")


# ---------------------------------------------------------------- uploads
class Upload(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "PhoneRemote"
        self.free = 100 * GB
        pc._LEFT.clear()  # another test's piece, in a folder that is gone
        patcher = mock.patch.object(pc.shutil, "disk_usage", lambda p: SimpleNamespace(free=self.free))
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.assertEqual(pc._uploading, 0)

    @staticmethod
    async def pieces(*pieces, then=None):
        for piece in pieces:
            await asyncio.sleep(0)
            yield piece
        if then is not None:
            raise then

    async def save(self, *pieces, name="a.txt", size=None, then=None):
        return await pc.save_upload(self.pieces(*pieces, then=then), name, size, self.folder)

    def files(self):
        return sorted(p.name for p in self.folder.iterdir()) if self.folder.exists() else []

    async def fails(self, code, status, coming):
        with self.assertRaises(pc.PcError) as caught:
            await coming
        self.assertEqual((caught.exception.code, caught.exception.status), (code, status))

    async def test_saves(self):
        big = os.urandom(3 * 1024 * 1024 + 17)
        parts = [big[i:i + 100_000] for i in range(0, len(big), 100_000)]
        self.assertEqual(await self.save(*parts, name="../clip.mov", size=len(big)),
                         {"name": "clip.mov", "size": len(big)})
        self.assertEqual((self.folder / "clip.mov").read_bytes(), big)
        self.assertEqual(self.files(), ["clip.mov"])

    async def test_marked_as_from_the_internet(self):
        await self.save(b"x")
        with open(f"{self.folder / 'a.txt'}:Zone.Identifier", "rb") as f:
            self.assertEqual(f.read(), b"[ZoneTransfer]\r\nZoneId=3\r\n")

    async def test_a_disk_that_cannot_be_marked(self):
        real, opened = open, []

        def no_marks(path, *args, **more):
            opened.append(str(path))
            return real(path, *args, **more)

        def exfat(root, name, n, serial, longest, flags, kind, k):
            flags._obj.value = 0x00020006
            return 1

        out = io.StringIO()
        with mock.patch.object(pc.kernel32, "GetVolumeInformationW", exfat), mock.patch.object(pc, "open", no_marks, create=True), redirect_stdout(out):
            self.assertEqual(await self.save(b"x"), {"name": "a.txt", "size": 1, "unmarked": True})
        self.assertFalse([p for p in opened if p.endswith(":Zone.Identifier")])
        self.assertIn("without Windows' \"from the internet\" mark", out.getvalue())
        self.assertNotIn("a.txt", out.getvalue())

    async def test_a_mark_that_fails_is_no_saved_file(self):
        real = open

        def no_streams(path, *args, **more):
            if str(path).endswith(":Zone.Identifier"):
                raise OSError(22, "Invalid argument")
            return real(path, *args, **more)

        with mock.patch.object(pc, "open", no_streams, create=True):
            await self.fails("cannot_save", 500, self.save(b"x"))
        with mock.patch.object(pc.kernel32, "GetVolumeInformationW", lambda *a: 0):  # it doesn't say what the drive can do
            await self.fails("cannot_save", 500, self.save(b"x"))
        self.assertEqual(self.files(), [])

    async def test_a_piece_that_cannot_be_deleted_is_said(self):
        out = io.StringIO()
        with mock.patch.object(pc.Path, "unlink", side_effect=PermissionError(13, "in use")), \
                mock.patch.object(pc.time, "sleep"), redirect_stdout(out):
            await self.fails("cut_off", 400, self.save(b"abc", size=4))  # the phone hears the real reason
        self.assertEqual(len(self.files()), 1)
        self.assertIn("a piece of a file that wasn't saved is still there (PermissionError)", out.getvalue())
        self.assertNotIn("a.txt", out.getvalue())

    async def test_a_piece_that_stayed_is_told_and_goes_with_the_next_file(self):
        with mock.patch.object(pc.Path, "unlink", side_effect=PermissionError(13, "in use")), \
                mock.patch.object(pc.time, "sleep"), redirect_stdout(io.StringIO()), self.assertRaises(pc.PcError) as caught:
            await self.save(b"abc", size=4)
        self.assertTrue(caught.exception.left)
        (self.folder / ("other.txt." + "0" * 16 + ".part")).write_bytes(b"")  # someone else's, and new: it stays
        await self.save(b"x", name="b.txt")
        self.assertEqual(self.files(), ["b.txt", "other.txt." + "0" * 16 + ".part"])
        self.assertFalse(pc._LEFT)
        with self.assertRaises(pc.PcError) as caught:
            await self.save(b"abc", size=4)
        self.assertFalse(caught.exception.left)

    async def test_a_piece_that_fills_the_disk_makes_room_for_the_next_file(self):
        piece = self.folder / ("big.bin." + "1" * 16 + ".part")
        self.folder.mkdir(parents=True, exist_ok=True)
        piece.write_bytes(b"x" * 9)
        pc._LEFT.add(piece)
        with mock.patch.object(pc.shutil, "disk_usage", lambda folder: mock.Mock(free=pc.UPLOAD_KEEP_FREE + (0 if piece.exists() else 100))):
            await self.save(b"abc", size=3, name="b.txt")
        self.assertEqual(self.files(), ["b.txt"])

    async def test_never_overwrites(self):
        names = [(await self.save(b"%d" % i, name=n))["name"] for i, n in enumerate(("a.txt", "A.txt", "a.txt"))]
        self.assertEqual(names, ["a.txt", "A (2).txt", "a (3).txt"])
        self.assertEqual((self.folder / "a.txt").read_bytes(), b"0")
        (self.folder / "dir").mkdir()
        self.assertEqual((await self.save(name="dir")), {"name": "dir (2)", "size": 0})

    async def test_scanner_in_the_way(self):
        real, refusals = os.rename, [PermissionError(), PermissionError()]

        def rename(a, b):
            if refusals:
                raise refusals.pop()
            real(a, b)

        with mock.patch.object(pc.os, "rename", rename):
            self.assertEqual((await self.save(b"x"))["name"], "a.txt")

    async def test_too_big(self):
        with mock.patch.object(pc, "UPLOAD_MAX", 10):
            await self.fails("too_big", 413, self.save(size=11))
            self.assertEqual(await self.save(b"12345", b"67890", size=10), {"name": "a.txt", "size": 10})
            await self.fails("too_big", 413, self.save(b"12345", b"678901"))
        self.assertEqual(self.files(), ["a.txt"])

    async def test_disk_full(self):
        self.free = 2 * GB + 9
        await self.fails("disk_full", 507, self.save(b"x" * 10, size=10))  # known beforehand
        await self.fails("disk_full", 507, self.save(b"x" * 10))           # found out on the way
        self.assertEqual((await self.save(b"x" * 9, size=9))["size"], 9)
        self.assertEqual(self.files(), ["a.txt"])

    async def test_errors_from_the_disk(self):
        for error, code, status in ((OSError(28, "No space"), "disk_full", 507), (OSError(5, "I/O"), "cannot_save", 500)):
            with mock.patch.object(pc._Part, "write", side_effect=error):
                await self.fails(code, status, self.save(b"x"))
        self.assertEqual(self.files(), [])

    async def test_cut_off(self):
        await self.fails("cut_off", 400, self.save(b"abc", size=4))
        await self.fails("cut_off", 400, self.save(b"abc", size=2))
        await self.fails("cut_off", 400, self.save(b"x" * 2_000_000, then=ConnectionResetError()))
        await self.fails("cut_off", 400, self.save(b"x" * 2_000_000, then=RuntimeError("anything else")))
        self.assertEqual(self.files(), [])

    async def test_through_a_real_web_server(self):
        answers = asyncio.Queue()

        async def upload(request):
            try:
                answer = await pc.save_upload(request.content.iter_any(), pc.name_from_header(
                    request.headers.get("X-File-Name")), request.content_length, self.folder)
            except pc.PcError as e:
                answer = e.code
            answers.put_nowait(answer)
            return web.json_response({})

        app = web.Application()
        app.router.add_post("/", upload)
        runner = web.AppRunner(app)
        await runner.setup()
        try:
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            head = b"POST / HTTP/1.1\r\nHost: x\r\nX-File-Name: my%%20clip.mov\r\nContent-Length: %d\r\n\r\n"
            for length, want in ((3_000_000, {"name": "my clip.mov", "size": 3_000_000}), (3_000_001, "cut_off")):
                _, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.write(head % length + b"x" * 3_000_000)
                await writer.drain()
                if want == "cut_off":
                    writer.close()  # the phone leaves with one byte to go
                self.assertEqual(await asyncio.wait_for(answers.get(), 20), want)
                writer.close()
        finally:
            await runner.cleanup()
        self.assertEqual(self.files(), ["my clip.mov"])

    async def test_a_phone_that_goes_quiet(self):
        async def quiet():
            yield b"x"
            await asyncio.sleep(60)

        with mock.patch.object(pc, "UPLOAD_STALL", 0.05):
            await self.fails("stalled", 408, pc.save_upload(quiet(), "a.txt", None, self.folder))
        self.assertEqual(self.files(), [])

    async def test_cancelled_in_the_middle_of_a_write(self):
        writing, go_on, real = threading.Event(), threading.Event(), pc._Part.write
        ended = []

        def slow(part, data):
            writing.set()
            go_on.wait(5)
            real(part, data)  # fails if the file was closed under it
            ended.append(True)

        with mock.patch.object(pc._Part, "write", slow):
            task = asyncio.create_task(self.save(b"x" * 2_000_000))
            await asyncio.to_thread(writing.wait, 5)
            for _ in range(2):  # and once more while it waits
                task.cancel()
                await asyncio.sleep(0.02)
            self.assertFalse(task.done())
            go_on.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual((ended, self.files()), ([True], []))

    async def test_two_at_a_time(self):
        gate = asyncio.Event()

        async def slow():
            await gate.wait()
            yield b"x"

        running = [asyncio.create_task(pc.save_upload(slow(), "a.txt", None, self.folder)) for _ in range(2)]
        await asyncio.sleep(0.05)
        await self.fails("busy", 429, self.save(b"x"))
        gate.set()
        self.assertEqual({r["name"] for r in await asyncio.gather(*running)}, {"a.txt", "a (2).txt"})
        self.assertEqual((await self.save(b"x"))["name"], "a (3).txt")

    async def test_old_pieces_are_swept(self):
        self.folder.mkdir()
        old, new, theirs = (self.folder / n for n in (f"a.{'0' * 16}.part", f"a.{'1' * 16}.part", "film.part"))
        for path in (old, new, theirs):
            path.write_bytes(b"x")
        for path in (old, theirs):
            os.utime(path, (time.time() - 90000,) * 2)
        await self.save(b"x")
        self.assertEqual(self.files(), sorted([new.name, theirs.name, "a.txt"]))


class Folder(Stubbed):
    def known(self, path):
        buf, freed = ctypes.create_unicode_buffer(str(path)), []

        def find(guid, flags, token, out):
            out._obj.value = ctypes.addressof(buf)
            return 0

        self.put("shell32", Dll(SHGetKnownFolderPath=find))
        self.put("ole32", Dll(CoTaskMemFree=lambda at: freed.append(at.value)))
        return ctypes.addressof(buf), freed

    def test_folder(self):
        with tempfile.TemporaryDirectory() as temp:
            at, freed = self.known(temp)
            self.assertEqual(pc.upload_folder(), Path(temp) / "PhoneRemote")
            self.assertTrue((Path(temp) / "PhoneRemote").is_dir())
            self.assertEqual(freed, [at])

    def test_open_folder(self):
        with tempfile.TemporaryDirectory() as temp:
            self.known(temp)
            self.put("user32", Dll(SendInput=lambda *a: 1))
            self.startfile.side_effect = None
            pc.open_folder()
            self.startfile.assert_called_once_with(str(Path(temp) / "PhoneRemote") + "\\")
            self.startfile.side_effect = OSError()
            self.fails("cannot_open", 500, pc.open_folder)


class RealReadOnly(unittest.TestCase):
    """Asks this PC, changes nothing. Failure messages leave out what was found."""

    def test_list_and_front(self):
        kinds = {"studio", "browser", "editor", "video", "audio", "blender", "terminal", "claude", "other"}
        windows = pc.list_windows()
        self.assertTrue(len(windows) <= 40)
        for w in windows:
            self.assertTrue(set(w) == {"id", "title", "app", "name", "active", "min"}, "keys")
            self.assertTrue(type(w["id"]) is int and w["title"] and w["app"] in kinds, "values")
        self.assertTrue(sum(w["active"] for w in windows) <= 1, "one active at most")
        front = pc.front_app()
        self.assertTrue(front is None or (set(front) == {"app", "name"} and front["app"] in kinds), "front")

    def test_front_rect(self):
        everywhere = {"left": -20000, "top": -20000, "width": 40000, "height": 40000}
        box = pc.front_rect(everywhere)
        self.assertTrue(all(0 <= v <= 1 for v in box.values()) and box["w"] > 0)


if __name__ == "__main__":
    unittest.main()
