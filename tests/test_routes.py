"""The /pc routes of server.py and the "front" message: who may use them, what goes in and what comes out.
Nothing real is touched: pc_tools' functions are stand-ins (its uploads are the real thing, into a temp folder), its
Windows libraries refuse to be called, and a stand-in user32 takes the keys.

Run from staging/:  ../.venv/Scripts/python.exe -m unittest tests.test_routes
"""
import asyncio
import contextlib
import io
import json
import logging
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

import cv2
import numpy as np
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pc_tools as P  # noqa: E402
import server as S  # noqa: E402

VK_NAMES = {code: name for name, code in S.VK.items()}
SECRET = "C:\\Users\\owner\\Taxes 2026 - Word"  # what must never show up in the window
# Every route with a body that is right for it
BODIES = {"/pc/clipboard/get": {}, "/pc/clipboard/set": {"text": "hi", "paste": True, "enter": True}, "/pc/windows": {},
          "/pc/window": {"id": 7}, "/pc/front-rect": {"mon": 0}, "/pc/power": {"do": "lock"},
          "/pc/screenshot": {"mon": 0}, "/pc/upload": None, "/pc/open-folder": {},
          # with no Overarch 2.0.0 here (asyncSetUp); with one: test_taste.py
          **{"/pc/taste/" + name: {"id": "t261230-abc123", **more} for name, more in (
              ("board", {}), ("undo", {"n": 1}), ("done", {}), ("remove", {"n": 1}), ("judge", {"item": "1", "verdict": "yes"}),
              ("say", {"about": "", "words": "hi"}), ("picture", {"item": "1", "small": True}))},
          "/pc/taste/state": {}, "/pc/taste/boards": {}}
WATCHING = {"/pc/screenshot", *("/pc/taste/" + r for r in ("state", "boards", "board", "picture"))}  # --view-only may see it


class Refuses:
    def __init__(self, name):
        self.name = name

    def __getattr__(self, what):
        raise AssertionError(f"a test tried to call {self.name}.{what}")


class Keys:
    """user32 for server.py: writes the keys and buttons down instead of pressing them."""
    def __init__(self):
        self.did = []

    def SendInput(self, count, events, size):
        for e in events:
            if e.type == 1:
                self.did.append((VK_NAMES[e.u.ki.wVk], "up" if e.u.ki.dwFlags & S.KEY_UP else "down"))
            else:
                self.did += [(b, "down" if e.u.mi.dwFlags & down else "up") for b, (down, up) in S.BUTTONS.items()
                             if e.u.mi.dwFlags & (down | up)]
        return count


PASTED = [("ctrl", "down"), ("v", "down"), ("v", "up"), ("ctrl", "up")]
ENTERED = [("enter", "down"), ("enter", "up")]


class Routes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        loop = asyncio.get_running_loop()
        loop.set_debug(False)
        self.unhandled = []
        loop.set_exception_handler(lambda loop, what: self.unhandled.append(what))
        self.addCleanup(lambda: self.assertEqual(self.unhandled, []))
        self.out, self.keys, self.calls, self.locked = io.StringIO(), Keys(), [], False
        self.log = logging.StreamHandler(self.out)  # aiohttp prints a traceback for a handler that fails: in the window
        logging.getLogger().addHandler(self.log)
        self.addCleanup(logging.getLogger().removeHandler, self.log)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "PhoneRemote"

        def upload_folder():
            self.folder.mkdir(exist_ok=True)
            return self.folder

        self.enter(contextlib.redirect_stdout(self.out))
        for name in ("user32", "kernel32", "advapi32", "dwmapi", "powrprof", "shell32", "ole32"):
            self.enter(mock.patch.object(P, name, Refuses(name)))
        self.enter(mock.patch.object(P.os, "startfile", Refuses("os.startfile")))
        self.enter(mock.patch.object(P, "upload_folder", upload_folder))
        for name, answer in (("clipboard_get", {"text": "zwölf\n🙂", "cut": False}), ("clipboard_set", None),
                             ("list_windows", [{"id": 2 ** 40, "title": SECRET, "app": "other", "name": "Word",
                                                "active": True, "min": False}]),
                             ("bring_forward", True), ("front_rect", {"x": 0.1, "y": 0.0, "w": 0.5, "h": 1.0}),
                             ("power_check", None), ("power", None), ("open_folder", None),
                             ("can_be_marked", True),  # the real one: test_pc_tools
                             ("front_app", {"app": "studio", "name": "Roblox Studio"})):
            self.stub(name, answer)
        self.enter(mock.patch.object(S.taste, "OVERARCH", Path(temp.name) / "overarch"))
        self.enter(mock.patch.object(S, "user32", self.keys))
        self.enter(mock.patch.object(S, "desktop_locked", lambda: self.locked))
        self.enter(mock.patch.object(S, "keep_awake", lambda: None))
        for name, value in (("VIEW_ONLY", False), ("PASTE_PAUSE", 0.05), ("POWER_DELAY", 0.05), ("FRONT_EVERY", 0.02)):
            self.enter(mock.patch.object(S, name, value))
        for state in (S.SESSIONS, S.PC_USED, S.CLIENTS, S.OPEN_SOCKETS, S.UNRELEASED, S.LOGINS_IN_FLIGHT, S.LOCKED,
                      S.FAILS, S.RECENT_FAILS, S.PAGE_CLOCKS):
            state.clear()
        self.frame = np.random.default_rng(1).integers(0, 255, (90, 160, 4), np.uint8)
        S.SCREENS[:] = [mock.Mock(rect={"left": i * 160, "top": 0, "width": 160, "height": 90}, next_gdi=0.0,
                                  latest=mock.Mock(return_value=(self.frame, 1, {}))) for i in range(2)]
        self.addCleanup(S.SCREENS.clear)

        app = web.Application(middlewares=[S.host_guard])
        app.on_response_prepare.append(S.security_headers)
        app.add_routes([web.post("/login", S.login), web.post("/logout", S.logout), web.get("/ws", S.ws_handler),
                        *S.PC_ROUTES])
        self.client = TestClient(TestServer(app, host="127.0.0.1"))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.origin = f"http://127.0.0.1:{self.client.port}"
        self.sign_in()

    def enter(self, context):
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)

    def stub(self, name, answer=None, wait=0):
        """pc_tools.<name> gives this answer, or raises it, and is written down with the thread it ran in."""
        def stand_in(*args):
            self.calls.append((name, *args))
            self.assertIsNot(threading.current_thread(), threading.main_thread(), name + " on the event loop's thread")
            time.sleep(wait)
            if isinstance(answer, Exception):
                raise answer
            return answer
        self.enter(mock.patch.object(P, name, stand_in))

    def sign_in(self, sid="s" * 43, seconds=60):
        S.SESSIONS[sid] = time.monotonic() + seconds
        self.sid = sid

    async def ask(self, path, body=None, headers=None, data=None, sid=None):
        """(status, answer). Signed in and from the page itself unless `headers` says otherwise (None leaves one out)."""
        headers = {"Origin": self.origin, "Cookie": f"{S.COOKIE}={sid or self.sid}", **(headers or {})}
        if isinstance(data, bytes):
            data = io.BytesIO(data)  # aiohttp warns about big ones
        async with self.client.post(path, data=json.dumps(body) if data is None else data,
                                    headers={k: v for k, v in headers.items() if v is not None}) as r:
            raw = await r.read()
            self.assertEqual(r.headers["Cache-Control"], "no-store")
            self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
            self.headers = r.headers
            return r.status, json.loads(raw) if r.content_type == "application/json" else raw

    async def ask_all(self, headers=None):
        got = {}
        for path, body in BODIES.items():
            got[path] = await self.ask(path, body, headers, data=b"file" if body is None else None)
        return got

    def files(self):
        return sorted(p.name for p in self.folder.glob("*")) if self.folder.exists() else []

    def nothing_happened(self):
        self.assertEqual((self.calls, self.keys.did, self.files()), ([], [], []))
        self.assertFalse(any(s.latest.called for s in S.SCREENS))

    async def until(self, test, seconds=5):
        end = time.monotonic() + seconds
        while not test():
            self.assertLess(time.monotonic(), end, "it never happened")
            await asyncio.sleep(0.005)


class WhoMay(Routes):
    def test_every_route_of_the_contract_is_there(self):
        self.assertEqual({r.path for r in S.PC_ROUTES}, set(BODIES))
        self.assertEqual({r.method for r in S.PC_ROUTES}, {"POST"})

    async def test_no_session(self):
        for headers in ({"Cookie": None}, {"Cookie": f"{S.COOKIE}="}, {"Cookie": f"{S.COOKIE}=wrong"},
                        {"Cookie": f"other={self.sid}"}):
            for path, got in (await self.ask_all(headers)).items():
                self.assertEqual(got, (401, {"error": "sign_in"}), (path, headers))
        self.nothing_happened()

    async def test_expired_session(self):
        S.SESSIONS[self.sid] = time.monotonic() - 1
        for path, got in (await self.ask_all()).items():
            self.assertEqual(got, (401, {"error": "sign_in"}), path)
        self.nothing_happened()

    async def test_wrong_or_missing_origin(self):
        port = self.client.port
        for origin in (None, "", "null", "http://evil.example", f"https://127.0.0.1:{port}", f"http://127.0.0.1:{port + 1}",
                       f"http://127.0.0.1:{port}.evil.example", f"http://127.0.0.1:{port}/"):
            for path, got in (await self.ask_all({"Origin": origin})).items():
                self.assertEqual(got, (403, {"error": "origin"}), (path, origin))
        self.nothing_happened()

    async def test_by_a_domain_name(self):  # DNS rebinding: Host and Origin agree with each other
        async with self.client.post("/pc/windows", data="{}", headers={
                "Host": "evil.example", "Origin": "http://evil.example", "Cookie": f"{S.COOKIE}={self.sid}"}) as r:
            self.assertEqual(r.status, 403)
        self.nothing_happened()

    async def test_view_only_allows_nothing_but_the_screenshot_and_looking_at_the_taste_boards(self):
        with mock.patch.object(S, "VIEW_ONLY", True):
            for path, (status, answer) in (await self.ask_all()).items():
                if path == "/pc/screenshot":
                    self.assertEqual((status, answer[:4]), (200, b"\x89PNG"))
                elif path in WATCHING:  # let in, and there is no Overarch here
                    self.assertEqual((status, answer), (200, {"on": False}) if path.endswith("/state") else (404, {"error": "no_taste"}), path)
                else:
                    self.assertEqual((status, answer), (403, {"error": "view_only"}), path)
            self.assertEqual((await self.ask("/pc/screenshot", {"mon": 0}, {"Cookie": None}))[0], 401)
        await asyncio.sleep(0.1)
        self.assertEqual((self.calls, self.keys.did, self.files()), ([], [], []))

    async def test_get_is_not_answered(self):
        for path in BODIES:
            async with self.client.get(path, headers={"Cookie": f"{S.COOKIE}={self.sid}"}) as r:
                self.assertEqual(r.status, 405, path)
        self.nothing_happened()

    async def test_too_many_at_once(self):
        with mock.patch.object(S, "PC_RATE", 0.001):
            got = [(await self.ask("/pc/windows", {}))[0] for _ in range(S.PC_BURST + 3)]
            self.assertEqual(got, [200] * S.PC_BURST + [429] * 3)
            self.assertEqual(await self.ask("/pc/power", {"do": "lock"}), (429, {"error": "busy"}))
            self.assertEqual((await self.ask("/pc/upload", data=b"x"))[0], 200)  # has its own limit
            first = self.sid
            self.sign_in("t" * 43)
            self.assertEqual((await self.ask("/pc/windows", {}))[0], 200)  # another phone isn't held up by it
            del S.SESSIONS[first]
            await self.ask("/pc/windows", {})
            self.assertEqual(set(S.PC_USED), {self.sid})
        self.sign_in("u" * 43)
        S.PC_USED[self.sid] = 0.0, time.monotonic() - 1  # a second later
        self.assertEqual((await self.ask("/pc/windows", {}))[0], 200)

    async def test_a_strangers_requests_leave_nothing_behind(self):
        for i in range(5):
            await self.ask("/pc/windows", {}, sid=f"guess{i}")
        self.assertEqual(S.PC_USED, {})


class WhatComesIn(Routes):
    async def test_bodies_that_are_no_use(self):
        for path in [p for p in BODIES if p != "/pc/upload"]:
            for data in (b"{", b"[]", b'"x"', b"null", b"7", b"\xff\xfe", b"[" * 4000, b'{"id":' + b"9" * 3000 + b"}"):
                self.assertEqual(await self.ask(path, data=data), (400, {"error": "bad_request"}), (path, data[:9]))
                S.PC_USED.clear()
        self.nothing_happened()

    async def test_too_big(self):
        for path in [p for p in BODIES if p != "/pc/upload"]:
            limit = {"/pc/clipboard/set": S.TEXT_BODY, "/pc/taste/say": S.TASTE_BODY}.get(path, S.PC_BODY)
            S.PC_USED.clear()
            for data in (b" " * (limit + 1), self.slowly(b" " * 1024, limit // 1024 + 1)):  # said beforehand, and not
                self.assertEqual(await self.ask(path, data=data), (413, {"error": "too_long"}), path)
        self.nothing_happened()

    async def slowly(self, piece, times):
        for _ in range(times):
            yield piece

    async def test_a_body_that_never_comes(self):
        async def stuck():
            yield b"{"
            await asyncio.sleep(3)

        with mock.patch.object(S, "PC_BODY_TIME", 0.05):
            self.assertEqual(await self.ask("/pc/windows", data=stuck()), (408, {"error": "stalled"}))
        self.nothing_happened()

    async def test_signed_out_while_it_came_in(self):
        async def body():
            yield b'{"do": '
            await asyncio.sleep(0.05)
            del S.SESSIONS[self.sid]
            yield b'"lock"}'

        self.assertEqual(await self.ask("/pc/power", data=body()), (401, {"error": "sign_in"}))
        await asyncio.sleep(0.1)
        self.nothing_happened()

    async def test_screens_that_are_not_there(self):
        for path in ("/pc/front-rect", "/pc/screenshot"):
            for mon in (2, -1, 10 ** 15, True, False, "0", 0.0, None, [0]):
                self.assertEqual(await self.ask(path, {"mon": mon}), (400, {"error": "bad_request"}), (path, mon))
            self.assertEqual((await self.ask(path, {}))[0], 400)
        self.nothing_happened()

    async def test_a_sign_in_cannot_freeze_everything(self):  # a number of a million digits took int() 7 seconds
        start = time.perf_counter()
        for size in (4000, 1_000_000):
            self.assertEqual(await self.ask("/login", data=b'{"pin":' + b"9" * size + b"}", headers={"Cookie": None}),
                             (400, {"error": "unreadable"}))
        self.assertLess(time.perf_counter() - start, 2)
        self.assertEqual((S.FAILS, S.RECENT_FAILS), ({}, []))


class Clipboard(Routes):
    async def test_get(self):
        self.assertEqual(await self.ask("/pc/clipboard/get", {}), (200, {"text": "zwölf\n🙂", "cut": False}))

    async def test_set(self):
        text = "line one\nline two 🙂\u2028\t\"x\""
        for body, keys in (({"paste": False, "enter": False}, []), ({}, []), ({"paste": True, "enter": False}, PASTED),
                           ({"paste": True, "enter": True}, PASTED + ENTERED),
                           ({"paste": False, "enter": True}, []),  # Enter comes after a paste or not at all
                           ({"paste": 1, "enter": "yes"}, [])):
            self.calls.clear(), self.keys.did.clear()
            self.assertEqual(await self.ask("/pc/clipboard/set", {"text": text, **body}), (200, {"ok": True}))
            self.assertEqual((self.calls, self.keys.did), ([("clipboard_set", text)], keys), body)

    async def test_a_million_characters(self):
        text = "漢" * 1_000_000
        data = json.dumps({"text": text}, ensure_ascii=False).encode()
        self.assertEqual(await self.ask("/pc/clipboard/set", data=data), (200, {"ok": True}))
        self.assertTrue(self.calls == [("clipboard_set", text)])

    async def test_no_keys_when_it_failed(self):
        self.stub("clipboard_set", P.PcError("clipboard_busy", 503))
        self.assertEqual(await self.ask("/pc/clipboard/set", BODIES["/pc/clipboard/set"]),
                         (503, {"error": "clipboard_busy"}))
        self.assertEqual(self.keys.did, [])

    async def test_locked(self):
        self.locked = True
        self.assertEqual(await self.ask("/pc/clipboard/set", {"text": "a", "paste": True}), (409, {"error": "locked"}))
        self.assertEqual(self.calls, [])
        self.assertEqual((await self.ask("/pc/clipboard/set", {"text": "a"}))[0], 200)

    async def test_signed_out_before_the_keys(self):
        self.stub("clipboard_set", wait=0.1)
        task = asyncio.create_task(self.ask("/pc/clipboard/set", {"text": "a", "paste": True, "enter": True}))
        await self.until(lambda: self.calls)
        S.SESSIONS.clear()
        self.assertEqual(await task, (401, {"error": "sign_in"}))
        self.assertEqual(self.keys.did, [])
        self.sign_in()
        with mock.patch.object(S, "PASTE_PAUSE", 0.2):
            task = asyncio.create_task(self.ask("/pc/clipboard/set", {"text": "a", "paste": True, "enter": True}))
            await self.until(lambda: self.keys.did)
            S.SESSIONS.clear()
            await task
        self.assertEqual(self.keys.did, PASTED)

    async def test_two_phones_do_not_paste_each_others_text(self):
        order = []
        self.enter(mock.patch.object(P, "clipboard_set", lambda text: order.append(text)))
        self.enter(mock.patch.object(S, "combo", lambda names: order.append(names[-1])))
        await asyncio.gather(*(self.ask("/pc/clipboard/set", {"text": t, "paste": True, "enter": True}) for t in "ab"))
        self.assertIn(order, (["a", "v", "enter", "b", "v", "enter"], ["b", "v", "enter", "a", "v", "enter"]))


class Windows(Routes):
    async def test_list(self):
        status, answer = await self.ask("/pc/windows", {})
        self.assertEqual((status, answer["windows"][0]["title"], answer["windows"][0]["id"]), (200, SECRET, 2 ** 40))
        self.assertNotIn("Taxes", self.out.getvalue())

    async def test_bring_forward(self):
        self.assertEqual(await self.ask("/pc/window", {"id": 2 ** 40}), (200, {"ok": True}))
        self.stub("bring_forward", False)
        self.assertEqual(await self.ask("/pc/window", {"id": 5}), (200, {"ok": False}))
        self.assertEqual(self.calls, [("bring_forward", 2 ** 40), ("bring_forward", 5)])

    async def test_ids_that_are_none(self):  # pc_tools' own check: the real function
        self.enter(mock.patch.object(P, "bring_forward", REAL_BRING_FORWARD))
        for window in (None, "7", 7.0, True, 0, -1, 2 ** 63, {}):
            self.assertEqual(await self.ask("/pc/window", {"id": window}), (400, {"error": "bad_request"}), window)

    async def test_front_rect(self):
        self.assertEqual(await self.ask("/pc/front-rect", {"mon": 1}), (200, {"x": 0.1, "y": 0.0, "w": 0.5, "h": 1.0}))
        self.assertEqual(self.calls, [("front_rect", S.SCREENS[1].rect)])
        self.stub("front_rect", P.PcError("elsewhere", 409))
        self.assertEqual(await self.ask("/pc/front-rect", {"mon": 1}), (409, {"error": "elsewhere"}))

    async def test_failures_keep_their_text_to_themselves(self):
        for name, path in (("list_windows", "/pc/windows"), ("open_folder", "/pc/open-folder"),
                           ("clipboard_get", "/pc/clipboard/get")):
            self.stub(name, FileNotFoundError(2, "No such file", SECRET))
            self.assertEqual(await self.ask(path, {}), (500, {"error": "failed"}))
            self.assertIn(f"[!] {path} failed (FileNotFoundError)", self.out.getvalue())
        self.assertNotIn("Taxes", self.out.getvalue())
        self.assertNotIn("Traceback", self.out.getvalue())

    async def test_a_slow_one_holds_nothing_up(self):
        self.stub("list_windows", [], wait=0.4)
        task = asyncio.create_task(self.ask("/pc/windows", {}))
        await self.until(lambda: self.calls)
        ticks = 0
        while not task.done():
            await asyncio.sleep(0.01)
            ticks += 1
        self.assertGreater(ticks, 10)


REAL_BRING_FORWARD = P.bring_forward


class Power(Routes):
    async def test_answered_before_it_happens(self):
        for do in ("lock", "display_off", "sleep"):
            self.calls.clear()
            self.assertEqual(await self.ask("/pc/power", {"do": do}), (200, {"ok": True}))
            self.assertEqual(self.calls, [("power_check", do)])
            await self.until(lambda: not S.ON_IT["power"])
            self.assertEqual(self.calls, [("power_check", do), ("power", do)])

    async def test_no_such_thing_and_cannot(self):
        self.enter(mock.patch.object(P, "power_check", REAL_POWER_CHECK))
        for do in ("shutdown", "", None, 1, ["lock"], {"lock": 1}):
            self.assertEqual(await self.ask("/pc/power", {"do": do}), (400, {"error": "bad_request"}), do)
        self.enter(mock.patch.object(P, "powrprof", mock.Mock(IsPwrSuspendAllowed=lambda: 0)))
        self.assertEqual(await self.ask("/pc/power", {"do": "sleep"}), (409, {"error": "cannot_sleep"}))
        await asyncio.sleep(0.1)
        self.assertEqual(self.calls, [])

    async def test_one_at_a_time(self):
        self.stub("power", wait=0.2)  # as when it sleeps
        self.assertEqual((await self.ask("/pc/power", {"do": "sleep"}))[0], 200)
        self.assertEqual(await self.ask("/pc/power", {"do": "sleep"}), (429, {"error": "busy"}))
        await self.until(lambda: not S.ON_IT["power"])
        self.assertEqual(self.calls.count(("power", "sleep")), 1)
        self.assertEqual((await self.ask("/pc/power", {"do": "lock"}))[0], 200)
        await self.until(lambda: not S.ON_IT["power"])

    async def test_a_failure_is_said_in_the_window(self):
        self.stub("power", P.PcError("power_failed"))
        self.assertEqual((await self.ask("/pc/power", {"do": "lock"}))[0], 200)
        await self.until(lambda: not S.ON_IT["power"])
        self.assertIn("[!] that didn't work (power_failed)", self.out.getvalue())

    async def test_buttons_are_let_go_first(self):
        c = S.Client(time.monotonic() + 60)
        self.addCleanup(c.close)
        S.CLIENTS.add(c)
        c.tell = lambda m: self.calls.append(m["t"])
        c.held.add("left")
        await self.ask("/pc/power", {"do": "lock"})
        await self.until(lambda: not S.ON_IT["power"])
        self.assertEqual(self.keys.did, [("left", "up")])
        self.assertEqual(self.calls, [("power_check", "lock"), "released", ("power", "lock")])


REAL_POWER_CHECK = P.power_check


class Screenshot(Routes):
    async def test_the_whole_screen_exactly(self):
        status, png = await self.ask("/pc/screenshot", {"mon": 1})
        self.assertEqual((status, self.headers["Content-Type"], int(self.headers["Content-Length"])),
                         (200, "image/png", len(png)))
        shown = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_UNCHANGED)
        self.assertTrue(np.array_equal(shown, self.frame[:, :, :3]))
        self.assertFalse(S.SCREENS[0].latest.called)

    async def test_a_big_one(self):
        self.frame = np.random.default_rng(1).integers(0, 255, (720, 1280, 4), np.uint8)
        S.SCREENS[0].latest.return_value = (self.frame, 1, {})
        status, png = await self.ask("/pc/screenshot", {"mon": 0})
        self.assertGreater(len(png), 2_000_000)
        self.assertTrue(np.array_equal(cv2.imdecode(np.frombuffer(png, np.uint8), 1), self.frame[:, :, :3]))

    async def test_when_there_is_no_picture(self):
        S.SCREENS[0].latest.side_effect = S.ScreenLocked("locked")
        self.assertEqual(await self.ask("/pc/screenshot", {"mon": 0}), (409, {"error": "locked"}))
        S.SCREENS[0].latest.side_effect = OSError(SECRET)
        self.assertEqual(await self.ask("/pc/screenshot", {"mon": 0}), (503, {"error": "no_picture"}))
        self.locked = True
        self.assertEqual(await self.ask("/pc/screenshot", {"mon": 0}), (409, {"error": "locked"}))
        self.assertNotIn("Taxes", self.out.getvalue())

    async def test_one_at_a_time(self):
        S.SCREENS[0].latest.side_effect = lambda: time.sleep(0.2) or (self.frame, 1, {})
        first = asyncio.create_task(self.ask("/pc/screenshot", {"mon": 0}))
        await self.until(lambda: S.SCREENS[0].latest.called)
        self.assertEqual(await self.ask("/pc/screenshot", {"mon": 1}), (429, {"error": "busy"}))
        self.assertEqual((await first)[0], 200)
        self.assertEqual((await self.ask("/pc/screenshot", {"mon": 1}))[0], 200)


class Upload(Routes):
    async def upload(self, data=b"x", name=None, encode=True):
        headers = {} if name is None else {"X-File-Name": quote(name, safe="") if encode else name}
        return await self.ask("/pc/upload", data=data, headers=headers)

    async def test_a_file(self):
        data = bytes(range(256)) * 12_000  # 3 MB: more than aiohttp would take as a normal body
        self.assertEqual(await self.upload(data, "Fotó 1 🙂.jpg"), (200, {"name": "Fotó 1 🙂.jpg", "size": len(data)}))
        self.assertTrue((self.folder / "Fotó 1 🙂.jpg").read_bytes() == data)
        self.assertIn(b"ZoneId=3", Path(f"{self.folder / 'Fotó 1 🙂.jpg'}:Zone.Identifier").read_bytes())
        self.assertIn("sent a file (3.1 MB)", self.out.getvalue())
        self.assertNotIn("Fot", self.out.getvalue())
        self.assertEqual(await self.upload(b"", "Fotó 1 🙂.jpg"), (200, {"name": "Fotó 1 🙂 (2).jpg", "size": 0}))

    async def test_hostile_names(self):
        above = self.folder.parent
        for name in ("../../evil.exe", "..\\..\\evil.exe", "C:\\Windows\\evil.exe", "\\\\server\\share\\evil.exe", "C:evil.exe",
                     "a.txt:hidden.exe", "a.txt::$DATA", "CON", "nul.txt", "COM1 .jpg", "..", ".", "", " ", "...", "a\0b.txt",
                     "a\r\nX-Evil: 1.txt", "evil.exe. . .", "\u202egnp.exe", "%2e%2e%2fevil", "x" * 900 + ".jpg", "\ufeff",
                     "desktop.ini", "a|b?c*d<e>f\"g.txt", "~", "a.part"):
            before = set(self.files())
            status, answer = await self.upload(b"x", name)
            self.assertEqual((status, answer.get("size")), (200, 1), repr(name[:30]))
            new = set(self.files()) - before
            self.assertEqual(new, {answer["name"]}, repr(name[:30]))  # one new file, in the folder, called what we said
            self.assertNotRegex(answer["name"], r'[\\/:*?"<>|\x00-\x1f\u202e]|[. ]$|^(?i:con|nul|com1 ?)(\.|$)')
            self.assertLessEqual(len(answer["name"]), 130)
        self.assertEqual([p.name for p in above.iterdir()], ["PhoneRemote"])

    async def test_names_that_are_not_encoded(self):
        self.assertEqual((await self.upload(name=None))[1]["name"], "file")
        for name in ("100%.txt", "%zz.txt", "%ff%fe.txt", "%"):
            self.assertEqual((await self.upload(name=name, encode=False))[0], 200, name)
        self.assertEqual(len(self.files()), 5)

    async def test_too_big(self):
        with mock.patch.object(P, "UPLOAD_MAX", 100_000):
            self.assertEqual(await self.upload(b"x" * 100_001), (413, {"error": "too_big"}))

            async def pieces():  # doesn't say how much it will be
                for _ in range(11):
                    yield b"x" * 10_000
            self.assertEqual(await self.upload(pieces()), (413, {"error": "too_big"}))
            self.assertEqual(self.files(), [])
            self.assertEqual((await self.upload(b"x" * 100_000))[0], 200)

    async def raw(self, length):
        """An upload written by hand, so it can stop in the middle. Returns (reader, writer)."""
        reader, writer = await asyncio.open_connection("127.0.0.1", self.client.port)
        writer.write((f"POST /pc/upload HTTP/1.1\r\nHost: 127.0.0.1:{self.client.port}\r\nOrigin: {self.origin}\r\n"
                      f"Cookie: {S.COOKIE}={self.sid}\r\nX-File-Name: clip.mov\r\nContent-Length: {length}\r\n\r\n").encode())
        writer.write(b"x" * 100_000)
        await writer.drain()
        await self.until(lambda: any(f.endswith(".part") for f in self.files()))
        return reader, writer

    async def test_cancelled_by_the_phone(self):
        for abort in (True, False):
            _, writer = await self.raw(3_000_000)
            writer.transport.abort() if abort else writer.close()
            await self.until(lambda: not self.files() and P._uploading == 0)
        self.assertNotIn("Traceback", self.out.getvalue())
        self.assertEqual((await self.upload())[0], 200)

    async def test_signing_out_ends_it(self):
        reader, writer = await self.raw(3_000_000)
        self.assertEqual((await self.ask("/logout", {}))[0], 200)
        writer.write(b"x" * 1000)
        self.assertIn(b" 401 ", await asyncio.wait_for(reader.readline(), 5))
        writer.close()
        await self.until(lambda: not self.files() and P._uploading == 0)

    async def test_signing_out_ends_one_that_has_gone_quiet(self):
        """It sends nothing more; without help it would hold its file and its place for UPLOAD_STALL seconds."""
        reader, writer = await self.raw(3_000_000)
        self.assertEqual((await self.ask("/logout", {}))[0], 200)
        await self.until(lambda: not self.files() and P._uploading == 0)
        self.assertIn(b" 401 ", await asyncio.wait_for(reader.readline(), 5))
        self.assertEqual(S.UPLOADING, {})
        writer.close()

    async def test_a_third_at_once(self):
        two = [await self.raw(100_001) for _ in range(2)]
        self.assertEqual(await self.upload(), (429, {"error": "busy"}))
        for reader, writer in two:
            writer.write(b"x")
            self.assertIn(b" 200 ", await asyncio.wait_for(reader.readline(), 5))
            writer.close()
        self.assertEqual(self.files(), ["clip (2).mov", "clip.mov"])

    async def test_open_folder(self):
        self.assertEqual(await self.ask("/pc/open-folder", {}), (200, {"ok": True}))
        self.assertEqual(self.calls, [("open_folder",)])
        self.stub("open_folder", P.PcError("cannot_open"))
        self.assertEqual(await self.ask("/pc/open-folder", {}), (500, {"error": "cannot_open"}))


class Front(Routes):
    async def asyncSetUp(self):
        await super().asyncSetUp()

        async def idle(ws, c):
            await asyncio.sleep(3600)
        self.enter(mock.patch.object(S, "stream", idle))
        self.enter(mock.patch.object(S, "cursor_feed", idle))
        task = asyncio.create_task(S.watch_front())
        self.addAsyncCleanup(asyncio.wait, [task])
        self.addCleanup(task.cancel)
        self.addAsyncCleanup(self.stop, task)

    async def stop(self, task):
        task.cancel()

    async def connect(self):
        ws = await self.client.ws_connect("/ws", headers={"Origin": self.origin, "Cookie": f"{S.COOKIE}={self.sid}"})
        self.addAsyncCleanup(ws.close)
        return ws

    async def test_at_connect_and_when_it_changes(self):
        await asyncio.sleep(0.1)
        self.assertEqual(self.calls, [])  # nobody is watching
        ws = await self.connect()
        self.assertEqual(await ws.receive_json(timeout=5), {"t": "front", "app": "studio", "name": "Roblox Studio"})
        for nothing in (None, OSError(SECRET), P.PcError("windows_error")):  # locked, or a hiccup: the last one stays
            self.stub("front_app", nothing)
            n = len(self.calls)
            await self.until(lambda: len(self.calls) > n + 2)
        self.stub("front_app", {"app": "browser", "name": "Edge"})
        self.assertEqual(await ws.receive_json(timeout=5), {"t": "front", "app": "browser", "name": "Edge"})
        second = await self.connect()
        self.assertEqual((await second.receive_json(timeout=5))["app"], "browser")
        with self.assertRaises(asyncio.TimeoutError):
            await ws.receive_json(timeout=0.15)  # only changes are sent
        self.assertNotIn("Taxes", self.out.getvalue())

    async def test_a_hidden_page_hears_it_when_it_is_back(self):
        ws = await self.connect()
        await ws.receive_json(timeout=5)
        await ws.send_json({"t": "pause", "on": True})
        await self.until(lambda: not any(c.running.is_set() for c in S.CLIENTS))
        await asyncio.sleep(0.05)
        n = len(self.calls)
        self.stub("front_app", {"app": "claude", "name": "Claude"})
        await asyncio.sleep(0.1)
        self.assertEqual(len(self.calls), n)
        await ws.send_json({"t": "pause", "on": False})
        self.assertEqual((await ws.receive_json(timeout=5))["app"], "claude")


class Meta(Routes):
    async def test_says_whether_the_routes_may_be_used(self):
        for view_only in (False, True):
            told = []
            ws = mock.Mock(closed=False)

            async def send_json(m):
                told.append(m)
            ws.send_json = send_json
            S.SCREENS[0].cam = None
            with mock.patch.object(S, "VIEW_ONLY", view_only):
                c = S.Client(time.monotonic() + 60)
                c.look = lambda *a: (S.SCREENS[0], S.SCREENS[0].rect, 1, None, None)
                c.ready.set()
                task = asyncio.create_task(S.stream(ws, c))
                await self.until(lambda: told)
                task.cancel()
                await asyncio.wait([task])
                c.close()
            self.assertEqual((told[0]["t"], told[0]["pc"], told[0]["ro"]), ("meta", not view_only, view_only))


if __name__ == "__main__":
    unittest.main()
