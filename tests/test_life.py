"""The other half of server.py: sign-in, sessions, input, connections coming and going, sound, certificate, startup.
No real mouse or keyboard (a stand-in user32 takes the input), no real sound, and the certificate only in a temp folder.

Run from staging/:  ../.venv/Scripts/python.exe -m unittest tests.test_life
PHONEREMOTE_TEST_DIR=<folder> runs it against another copy's server.py.
"""
import asyncio
import ctypes
import gzip
import io
import json
import logging
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import aiohttp
import numpy as np
from aiohttp import web
from aiohttp.test_utils import TestServer

STAGING = Path(__file__).resolve().parents[1]
CODE = Path(os.environ.get("PHONEREMOTE_TEST_DIR") or STAGING).resolve()
sys.path.insert(0, str(CODE))
import server as S  # noqa: E402

REAL_USER32 = S.user32
HIDDEN = {"creationflags": subprocess.CREATE_NO_WINDOW, "stdin": subprocess.DEVNULL}
PATCHES = []


class User32:
    'Takes the input instead of Windows.'
    DESKTOP = {76: -1920, 77: 0, 78: 6400, 79: 1440}

    def __init__(self):
        self.did, self.blocked, self.pos, self.rounds = [], False, (100, 100), False

    def GetSystemMetrics(self, n):
        return self.DESKTOP[n]

    def GetCursorPos(self, ref):
        ref._obj.x, ref._obj.y = self.pos
        return 1

    def _pixel(self, v, size):  # the two ways Windows may turn a number back into a pixel
        return round(v * (size - 1) / 65535) if self.rounds else v * size // 65536

    def SendInput(self, count, events, size):
        if self.blocked:
            return 0
        for e in events:
            if e.type != 0:
                self.did.append(("key", e.u.ki.wVk or e.u.ki.wScan))
                continue
            m = e.u.mi
            if m.dwFlags & S.MOVE:
                self.pos = self._pixel(m.dx, 6400) - 1920, self._pixel(m.dy, 1440)
                self.did.append(("move", *self.pos))
            for name, (down, up) in S.BUTTONS.items():
                if m.dwFlags & (down | up):
                    self.did.append((name, "down" if m.dwFlags & down else "up"))
        return count


def setUpModule():
    warnings.filterwarnings("ignore", r"unclosed <socket\.socket", ResourceWarning)  # sockets the tests drop on purpose
    async def idle(ws, c):
        await asyncio.sleep(3600)

    for name, stand_in in (("stream", idle), ("cursor_feed", idle), ("keep_awake", lambda: None),
                           ("on_a_monitor", lambda x, y: True), ("desktop_locked", lambda: False)):
        PATCHES.append(mock.patch.object(S, name, stand_in, create=True))
    for p in PATCHES:
        p.start()


def tearDownModule():
    for p in PATCHES:
        p.stop()


class Case(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.pc = User32()
        self.out = io.StringIO()
        for p in (mock.patch.object(S, "user32", self.pc), mock.patch.object(S, "PIN", "48210735"),
                  mock.patch.object(S, "KEY", "k" * 22), mock.patch.object(S, "VIEW_ONLY", False),
                  mock.patch.object(S, "ALL_LOCKS", 0), redirect_stdout(self.out)):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)
        for state in ("SESSIONS", "FAILS", "LOCKED", "RECENT_FAILS", "KNOWN_IPS", "LOGINS_IN_FLIGHT", "OPEN_SOCKETS",
                      "CLIENTS", "UNRELEASED", "KEYS_DOWN", "SAID", "LAST_HERE", "LAST_CONNECTED", "PAGE_CLOCKS"):
            getattr(S, state, set()).clear()
        S.SCREENS[:] = [mock.Mock(rect={"left": left, "top": 0, "width": w, "height": h}, next_gdi=0.0)
                        for left, w, h in ((0, 2560, 1440), (-1920, 1920, 1080), (2560, 1920, 1080))]
        self.addCleanup(S.SCREENS.clear)

    async def serve(self):
        app = web.Application(middlewares=[S.host_guard])
        app.on_response_prepare.append(S.security_headers)
        app.add_routes([web.get("/", S.index), web.post("/login", S.login), web.post("/logout", S.logout),
                        web.get("/ws", S.ws_handler), web.get("/{name}", S.static_file)])
        server = TestServer(app, host="127.0.0.1")
        await server.start_server()
        self.addAsyncCleanup(server.close)
        self.url = f"http://127.0.0.1:{server.port}"
        self.port = server.port

    def phone(self, ip="127.0.0.1"):
        s = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True), auto_decompress=False,
                                  connector=aiohttp.TCPConnector(local_addr=(ip, 0)))
        self.addAsyncCleanup(s.close)
        return s

    async def login(self, phone, headers=None, **body):
        async with phone.post(self.url + "/login", json=body or {"pin": S.PIN}, headers=headers) as r:
            return r.status, (await r.json()).get("error")

    async def connect(self, phone, query=""):
        """(socket, its Client)"""
        before = set(self.clients())
        ws = await phone.ws_connect(self.url + "/ws" + query)
        await self.until(lambda: set(self.clients()) - before)
        return ws, (set(self.clients()) - before).pop()

    def clients(self):
        if hasattr(S, "CLIENTS"):
            return S.CLIENTS
        import gc
        return [c for c in gc.get_objects() if type(c) is S.Client]

    async def until(self, test, seconds=5):
        end = time.monotonic() + seconds
        while not test():
            self.assertLess(time.monotonic(), end, "it never happened")
            await asyncio.sleep(0.01)

    async def settle(self, ws):
        """Everything sent on this socket has been dealt with."""
        await ws.send_json({"t": "ping", "n": 7})
        got = []
        while True:
            m = (await asyncio.wait_for(ws.receive(), 5))
            if m.type is not aiohttp.WSMsgType.TEXT:
                self.fail(f"the socket ended: {m}")
            m = m.json()
            if m["t"] == "pong":
                return got
            got.append(m)


class SignIn(Case):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.serve()

    async def test_the_scheme_is_part_of_the_origin(self):  # 0
        host = f"127.0.0.1:{self.port}"
        for origin, status in ((f"http://{host}", 200), (f"HTTP://{host}", 200), (f"https://{host}", 403),
                               ("null", 403), ("http://[", 403), ("http://evil.example", 403)):
            self.assertEqual((await self.login(self.phone(), {"Origin": origin}))[0], status, origin)
        req = mock.Mock(headers={"Origin": "http://192.168.1.5:8765"}, scheme="https", host="192.168.1.5:8765")
        self.assertFalse(S.same_origin(req))
        req.headers = {"Origin": "https://192.168.1.5:8765"}
        self.assertTrue(S.same_origin(req))

    async def test_each_copy_and_scheme_has_its_own_cookie(self):  # 1, 2
        names = {S.cookie_name(p, https) for p in (8765, 8766) for https in (True, False)}
        self.assertEqual(len(names | {"sid"}), 5)
        phone = self.phone()
        with mock.patch.object(S, "COOKIE", "sid_8765"):
            await self.login(phone)
            ws, c = await self.connect(phone)
        with mock.patch.object(S, "COOKIE", "sid_8766"):  # the other copy, same phone
            await self.login(phone)
        self.assertEqual({k.key for k in phone.cookie_jar}, {"sid_8765", "sid_8766"})
        with mock.patch.object(S, "COOKIE", "sid_8765"):
            async with phone.post(self.url + "/logout") as r:
                self.assertEqual(r.status, 200)
        m = await asyncio.wait_for(ws.receive(), 5)
        self.assertEqual((m.type, m.data), (aiohttp.WSMsgType.CLOSE, 4001))
        self.assertEqual(len(S.SESSIONS), 1)
        self.assertEqual([k.key for k in phone.cookie_jar], ["sid_8766"])

    async def test_signing_out_ends_control_at_once(self):
        phone = self.phone()
        await self.login(phone)
        ws, c = await self.connect(phone)
        await ws.send_json({"t": "down", "b": "left"})
        await self.settle(ws)
        async with phone.post(self.url + "/logout"):
            pass
        self.assertEqual(self.pc.did, [("left", "down"), ("left", "up")])
        m = await asyncio.wait_for(ws.receive(), 5)
        self.assertEqual(m.data, 4001)

    async def test_the_qr_key_works_while_pins_are_locked(self):  # 4
        S.LOCKED.update({"all": time.monotonic() + 600, "127.0.0.1": time.monotonic() + 600})
        self.assertEqual(await self.login(self.phone(), pin=S.PIN), (429, "locked"))
        self.assertEqual(await self.login(self.phone(), key="wrong"), (429, "locked"))
        self.assertEqual(await self.login(self.phone(), key=S.KEY), (200, None))
        self.assertNotIn("127.0.0.1", S.LOCKED)
        self.assertIn("all", S.LOCKED)

    async def test_an_empty_key_never_signs_in(self):
        with mock.patch.object(S, "KEY", ""):
            self.assertEqual(await self.login(self.phone(), key=""), (401, "wrong"))

    async def test_five_wrong_pins_still_lock(self):
        for _ in range(5):
            self.assertEqual(await self.login(self.phone(), pin="00000000"), (401, "wrong"))
        self.assertEqual(await self.login(self.phone(), pin=S.PIN), (429, "locked"))

    async def test_a_few_stalled_sign_ins_block_nobody_else(self):  # 5
        S.LOGINS_IN_FLIGHT.update(f"10.0.0.{i}" for i in range(8))
        self.assertEqual(await self.login(self.phone()), (200, None))
        S.LOGINS_IN_FLIGHT.update(f"10.0.0.{i}" for i in range(64))
        self.assertEqual(await self.login(self.phone()), (200, None))  # it has signed in before
        self.assertEqual(await self.login(self.phone("127.0.0.2")), (429, "busy"))
        S.LOGINS_IN_FLIGHT.clear()
        S.LOGINS_IN_FLIGHT.add("127.0.0.1")  # still one at a time per device
        self.assertEqual(await self.login(self.phone()), (429, "busy"))

    async def test_a_broken_request_is_no_wrong_pin(self):  # 6
        for body in (b"{", b"[]", b'"key"', b"{}", b"\xff"):
            async with self.phone().post(self.url + "/login", data=body) as r:
                self.assertEqual((r.status, await r.json()), (400, {"error": "unreadable"}), body)
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write(f"POST /login HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nContent-Length: 20\r\n\r\n".encode())
        self.assertIn(b" 400 ", await asyncio.wait_for(reader.readline(), 6))
        writer.close()
        self.assertEqual((S.FAILS, S.RECENT_FAILS, set(S.LOGINS_IN_FLIGHT)), ({}, [], set()))

    async def test_only_the_phones_doing_is_silent_at_the_sign_in(self):
        with self.assertNoLogs("aiohttp.server", "ERROR"):
            for body in (b"{", b"[]", b'"key"', b"{}", b"\xff", b"[" * 4000, b"1" * 5000):
                async with self.phone().post(self.url + "/login", data=body) as r:
                    self.assertEqual((r.status, await r.json()), (400, {"error": "unreadable"}), body[:9])
        with self.assertLogs("aiohttp.server", "ERROR") as said:  # aiohttp's own line: it is broken before the sign-in sees it
            reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
            writer.write(f"POST /login HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\n".encode())
            self.assertIn(b" 400 ", await asyncio.wait_for(reader.readline(), 6))
            writer.close()
        self.assertEqual([r.exc_info[0].__name__ for r in said.records], ["BadHttpMessage"])
        with mock.patch.object(S, "read_json", side_effect=AttributeError("a fault in here")), \
                self.assertLogs("aiohttp.server", "ERROR") as said:
            self.assertEqual(await self.login(self.phone()), (400, "unreadable"))
        self.assertEqual((len(said.records), said.records[0].exc_info[0]), (1, AttributeError))
        self.assertEqual((S.FAILS, S.RECENT_FAILS, set(S.LOGINS_IN_FLIGHT)), ({}, [], set()))

    async def test_a_message_that_fails_is_reported_and_the_next_one_counts(self):
        me = self.phone()
        await self.login(me)
        ws, c = await self.connect(me)
        short, out = S.RequestErrors(), io.StringIO()
        log = S.logging.getLogger("aiohttp.server")
        with mock.patch.object(log, "handlers", [short]), mock.patch.object(log, "propagate", False), redirect_stdout(out):
            for _ in range(3):
                await ws.send_json({"t": "rel", "dx": "a secret text"})
            await ws.send_json({"t": "click"})
            await self.settle(ws)
        self.assertEqual([d for d in self.pc.did if d[0] == "left"], [("left", "down"), ("left", "up")])
        self.assertEqual(out.getvalue().count("[!] a request went wrong (ValueError, server.py line"), 1, out.getvalue())
        self.assertNotIn("secret", out.getvalue())

    async def test_what_fails_in_the_background_is_reported(self):
        async def fails(e):
            raise e
        with self.assertLogs("aiohttp.server", "ERROR") as said:
            for e in (ConnectionResetError("the phone left"), KeyError("a fault")):
                task = S.background(fails(e))
                await asyncio.wait([task])
                await asyncio.sleep(0)
        self.assertEqual([r.exc_info[0] for r in said.records], [KeyError])

    async def test_a_goodbye_that_fails_still_cuts_the_connection(self):
        for error, out in ((ConnectionResetError(), None), (asyncio.TimeoutError(), None), (KeyError("a fault"), KeyError)):
            ws, line = mock.Mock(close=mock.AsyncMock(side_effect=error)), mock.Mock()
            if out:
                with self.assertRaises(out):
                    await S.hang_up(ws, line, 4001, b"signed out")
            else:
                await S.hang_up(ws, line, 4001, b"signed out")
            line.abort.assert_called_once_with()

    async def test_a_packed_body_is_never_unpacked(self):
        async def nothing(app):
            yield
        with mock.patch.object(S, "start_housekeeping", nothing):
            server = TestServer(S.make_app(), host="127.0.0.1")
        await server.start_server()
        self.addAsyncCleanup(server.close)
        me, url = self.phone(), f"http://127.0.0.1:{server.port}/login"
        body = json.dumps({"pin": S.PIN}).encode()
        async with me.post(url, data=gzip.compress(body), headers={"Content-Encoding": "gzip"}) as r:
            self.assertEqual((r.status, await r.json()), (400, {"error": "unreadable"}))
        async with me.post(url, data=body) as r:
            self.assertEqual(r.status, 200)

    async def test_strangers_cant_fill_the_window(self):
        log, t = logging.getLogger("aiohttp.server"), [1000.0]
        was = log.handlers[:], log.propagate
        try:
            S.short_request_errors()

            def fail(e):
                try:
                    raise e
                except Exception as e:
                    log.exception("Error handling request from %s", "192.168.1.9", exc_info=e)
            with mock.patch.object(S, "clock", lambda: t[0]):
                for _ in range(50):
                    fail(RuntimeError("Connection closed."))
                self.assertEqual(self.out.getvalue(), "")
                for _ in range(50):
                    fail(ValueError("what a stranger sent"))
                said = self.out.getvalue()
                self.assertEqual(said.count("\n"), 1)
                self.assertRegex(said, r"ValueError, test_life\.py line \d+")
                self.assertNotIn("stranger", said)
                t[0] += 100
                fail(KeyError("x"))
                self.assertIn("49 more", self.out.getvalue())
        finally:
            log.handlers[:], log.propagate = was

    async def test_page_files_are_compressed_and_kept(self):  # 120
        phone = self.phone()
        for name in ("", "app.js", "app.css", "manifest.json"):
            async with phone.get(f"{self.url}/{name}", headers={"Accept-Encoding": "gzip"}) as r:
                self.assertEqual((r.status, r.headers.get("Content-Encoding"), r.headers["Cache-Control"]),
                                 (200, "gzip", "no-cache"), name)
                self.assertIn("default-src 'none'", r.headers["Content-Security-Policy"])
                etag = r.headers["ETag"]
            async with phone.get(f"{self.url}/{name}", headers={"If-None-Match": etag, "Accept-Encoding": "gzip"}) as r:
                self.assertEqual((r.status, await r.read(), r.headers["Cache-Control"]), (304, b"", "no-cache"), name)
        async with phone.get(self.url + "/app.js", headers={"Accept-Encoding": "identity"}) as r:
            self.assertEqual((r.status, r.headers.get("Content-Encoding")), (200, None))
        page = (STAGING / "static" / "index.html").read_text(encoding="utf-8")
        for name in re.findall(r'(?:src|href)="([a-z0-9-]+\.[a-z0-9]+)"', page):
            async with phone.get(f"{self.url}/{name}") as r:
                self.assertEqual(r.status == 200, (CODE / "static" / name).exists(), name)
        async with phone.get(self.url + "/awake.mp4", headers={"Range": "bytes=0-9", "Accept-Encoding": "gzip"}) as r:
            self.assertEqual((r.status, len(await r.read()), r.headers.get("Content-Encoding")), (206, 10, None))
        async with phone.post(self.url + "/login", json={"pin": S.PIN}) as r:
            self.assertEqual(r.headers["Cache-Control"], "no-store")


class Connection(Case):
    PAGE = "p" * 20

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.serve()
        self.me = self.phone()
        await self.login(self.me)

    async def test_the_address_says_which_screen(self):  # 26
        for query, monitor in (("?mon=2", 2), ("?mon=3", 0), ("?mon=-1", 0), ("?mon=x", 0), ("?mon=", 0), ("", 0)):
            ws, c = await self.connect(self.me, query)
            self.assertEqual((c.monitor, c.rect), (monitor, S.SCREENS[monitor].rect), query)
            await ws.close()
        self.assertEqual(self.pc.did, [])  # connecting moves nobody's mouse

    async def test_the_same_page_replaces_its_old_connection(self):  # 29
        old, c1 = await self.connect(self.me, "?page=" + self.PAGE)
        await old.send_json({"t": "down", "b": "left"})
        await self.settle(old)
        new, c2 = await self.connect(self.me, "?page=" + self.PAGE)
        self.assertEqual(self.pc.did, [("left", "down"), ("left", "up")])
        await new.send_json({"t": "down", "b": "left"})
        await self.settle(new)
        try:
            await old.send_json({"t": "click", "b": "right"})
        except ConnectionError:
            pass
        await asyncio.sleep(0.2)
        self.assertEqual(self.pc.did[2:], [("left", "down")])
        self.assertEqual(c2.held, {"left"})
        self.assertNotIn(c1, S.CLIENTS)
        m = await asyncio.wait_for(old.receive(), 5)
        self.assertEqual((m.type, m.data), (aiohttp.WSMsgType.CLOSE, 4000))
        await self.until(lambda: len(S.OPEN_SOCKETS) == 1)
        self.assertEqual(await self.settle(new), [])  # and the new one lives on

    async def test_taps_that_were_already_under_way_are_ignored(self):  # 29
        ws, c = await self.connect(self.me, "?page=" + self.PAGE)
        c.dead = True
        await ws.send_json({"t": "click", "b": "left"})
        await ws.send_json({"t": "text", "s": "late"})
        await asyncio.sleep(0.2)
        self.assertEqual(self.pc.did, [])

    async def test_a_phone_that_is_gone_is_cut_off(self):  # 29: its goodbye is never answered
        old, c = await self.connect(self.me, "?page=" + self.PAGE)  # this client doesn't answer until it reads
        server_ws = c.ws
        await self.connect(self.me, "?page=" + self.PAGE)
        await self.until(lambda: server_ws not in S.OPEN_SOCKETS and c.transport.is_closing())

    async def test_only_the_same_page_and_session_are_replaced(self):  # 29
        other = self.phone()
        await self.login(other)
        sockets = [await self.connect(self.me, "?page=" + self.PAGE), await self.connect(self.me, "?page=" + "q" * 20),
                   await self.connect(self.me), await self.connect(self.me), await self.connect(self.me, "?page=short"),
                   await self.connect(self.me, "?page=short"), await self.connect(other, "?page=" + self.PAGE)]
        self.assertEqual(len(S.CLIENTS), 7)
        for ws, _ in sockets:
            await self.settle(ws)

    async def test_the_pointer_follows_to_the_chosen_screen(self):  # 27
        ws, c = await self.connect(self.me)
        await ws.send_json({"t": "monitor", "i": 1})
        await self.settle(ws)
        self.assertEqual(self.pc.did, [("move", -960, 540)])
        await ws.send_json({"t": "monitor", "i": 9})  # there is none
        await ws.send_json({"t": "monitor", "i": 1})
        await self.settle(ws)
        self.pc.pos = (3000, 5)
        await ws.send_json({"t": "monitor", "i": 2})  # it is there already
        await self.settle(ws)
        self.assertEqual(len(self.pc.did), 1)

    async def test_the_pointer_stays_during_a_hold_and_when_only_watching(self):  # 27
        ws, c = await self.connect(self.me)
        other, _ = await self.connect(self.me)
        await other.send_json({"t": "down", "b": "left"})
        await self.settle(other)
        await ws.send_json({"t": "monitor", "i": 1})
        await self.settle(ws)
        self.assertEqual(self.pc.did, [("left", "down")])
        await other.send_json({"t": "up", "b": "left"})
        await self.settle(other)
        with mock.patch.object(S, "VIEW_ONLY", True):
            await ws.send_json({"t": "monitor", "i": 2})
            await self.settle(ws)
        self.assertEqual(self.pc.did, [("left", "down"), ("left", "up")])
        self.assertEqual(c.monitor, 2)

    async def test_a_remembered_screen_gets_the_pointer_at_the_first_touch(self):  # 27
        slide, click = {"t": "rel", "dx": 10, "dy": 0}, {"t": "click", "b": "left"}
        scroll, press = {"t": "scroll", "dy": 120}, {"t": "down", "b": "left"}
        for first in (slide, click, scroll, press):
            self.pc.pos = (100, 100)
            ws, c = await self.connect(self.me, "?mon=1")
            await self.settle(ws)
            self.assertEqual(self.pc.did, [])  # connecting moves nobody's mouse
            await ws.send_json(first)
            await self.settle(ws)
            self.assertEqual(self.pc.did[0], ("move", -960, 540), first)
            self.pc.pos = (100, 100)  # somebody moved the PC's own mouse there: that is theirs to decide
            del self.pc.did[:]
            await ws.send_json({"t": "up", "b": "left"})
            await ws.send_json(click)
            await self.settle(ws)
            self.assertNotIn("move", [d[0] for d in self.pc.did])
            await ws.close()
            await self.until(lambda: not S.CLIENTS)
            del self.pc.did[:]

    async def test_a_touch_that_says_where_needs_no_pointer_first(self):  # 27
        ws, c = await self.connect(self.me, "?mon=1")
        await ws.send_json({"t": "click", "b": "left", "x": 0, "y": 0})
        await self.settle(ws)
        self.assertEqual(self.pc.did, [("move", -1920, 0), ("left", "down"), ("left", "up")])
        with mock.patch.object(S, "VIEW_ONLY", True):
            await ws.send_json({"t": "rel", "dx": 10, "dy": 0})
            await self.settle(ws)
        self.assertEqual(len(self.pc.did), 3)

    async def test_two_phones_and_one_button(self):  # 38
        a, ca = await self.connect(self.me)
        b, cb = await self.connect(self.me)
        await a.send_json({"t": "down", "b": "left"})
        self.assertEqual(await self.settle(a), [])
        await b.send_json({"t": "down", "b": "left"})
        self.assertEqual(await self.settle(b), [])
        self.assertEqual(await self.settle(a), [{"t": "released", "b": "left"}])
        self.assertEqual((ca.held, cb.held), (set(), {"left"}))
        await a.send_json({"t": "up", "b": "left"})  # a's finger lifts: b still holds it
        await self.settle(a)
        self.assertEqual(self.pc.did, [("left", "down"), ("left", "up"), ("left", "down")])
        await a.send_json({"t": "click", "b": "left"})
        await self.settle(a)
        self.assertEqual(await self.settle(b), [{"t": "released", "b": "left"}])
        self.assertEqual(self.pc.did[3:], [("left", "up"), ("left", "down"), ("left", "up")])
        await a.send_json({"t": "down", "b": "right"})
        await self.settle(a)
        await b.close()  # held nothing any more
        await self.until(lambda: cb not in S.CLIENTS)
        self.assertEqual(ca.held, {"right"})

    async def test_an_expired_session_lets_go(self):
        ws, c = await self.connect(self.me)
        await ws.send_json({"t": "down", "b": "left"})
        await self.settle(ws)
        c.expires = 0
        await ws.send_json({"t": "ping"})
        m = await asyncio.wait_for(ws.receive(), 5)
        self.assertEqual(m.data, 4001)
        self.assertEqual(self.pc.did[-1], ("left", "up"))


class Input(Case):
    async def client(self):
        c = S.Client(time.monotonic() + 1000)
        getattr(S, "CLIENTS", set()).add(c)
        self.addCleanup(c.close)
        return c

    async def test_a_click_on_a_held_button_keeps_the_hold(self):  # 30
        c = await self.client()
        c.handle({"t": "down", "b": "left"})
        c.handle({"t": "click", "b": "left", "x": 0, "y": 0})
        self.assertEqual(self.pc.did, [("left", "down"), ("move", 0, 0)])
        c.handle({"t": "click", "b": "right"})
        self.assertEqual(self.pc.did[2:], [("right", "down"), ("right", "up")])
        self.assertEqual(c.held, {"left"})

    async def test_an_up_nobody_is_waiting_for_does_nothing(self):  # a right "up" on its own opens a menu
        c = await self.client()
        c.handle({"t": "down", "b": "right"})
        c.release_buttons()
        c.handle({"t": "up", "b": "right"})
        self.assertEqual(self.pc.did, [("right", "down"), ("right", "up")])

    async def test_a_refused_up_is_sent_again(self):  # 37
        c = await self.client()
        c.handle({"t": "down", "b": "left"})
        self.pc.blocked = True
        c.handle({"t": "up", "b": "left"})
        self.assertEqual(c.held, set())
        task = asyncio.create_task(S.retry_releases())
        try:
            await asyncio.sleep(0.7)
            self.assertEqual(self.pc.did, [("left", "down")])
            self.pc.blocked = False
            await self.until(lambda: self.pc.did == [("left", "down"), ("left", "up")], 2)
            await asyncio.sleep(0.7)
            self.assertEqual(len(self.pc.did), 2)
        finally:
            task.cancel()

    async def test_retries_end(self):  # 37
        c = await self.client()
        c.handle({"t": "down", "b": "left"})
        self.pc.blocked = True
        c.release_buttons()
        self.assertIn("left", S.UNRELEASED)
        self.pc.blocked = False
        c.handle({"t": "down", "b": "left"})  # a new hold: a late "up" would end it
        self.assertEqual(S.UNRELEASED, {})
        self.pc.blocked = True
        c.release_buttons()
        with mock.patch.object(S, "RELEASE_FOR", 0):
            task = asyncio.create_task(S.retry_releases())
            with mock.patch.object(S, "desktop_locked", lambda: True):
                S.UNRELEASED["left"] = 0  # the minute doesn't run out while the PC is locked
                await asyncio.sleep(0.7)
                self.assertIn("left", S.UNRELEASED)
            await self.until(lambda: not S.UNRELEASED, 2)
            task.cancel()

    async def test_a_refused_down_is_no_hold(self):  # 37
        c = await self.client()
        c.ws = mock.Mock(send_json=mock.AsyncMock())
        self.pc.blocked = True
        c.handle({"t": "down", "b": "left"})
        await asyncio.sleep(0)
        self.assertEqual(c.held, set())
        c.ws.send_json.assert_called_once_with({"t": "released", "b": "left"})
        c.handle({"t": "click", "b": "left"})
        self.assertEqual(S.UNRELEASED, {})

    async def test_closing_the_window_lets_go(self):  # 36
        c = await self.client()
        c.handle({"t": "down", "b": "middle"})
        S.UNRELEASED["right"] = 1e12
        self.assertFalse(S._console_event(0))  # Ctrl+C: the ordinary way out does it
        self.assertEqual(len(self.pc.did), 1)
        self.assertFalse(S._console_event(2))
        self.assertEqual(sorted(self.pc.did[1:]), [("middle", "up"), ("right", "up")])

    async def test_every_pixel_can_be_reached(self):  # 42
        for self.pc.rounds in (False, True):
            wrong = 0
            for x in range(-1920, 4480):
                S.move_to(x, 0)
                wrong += self.pc.pos[0] != x
            for y in range(1440):
                S.move_to(0, y)
                wrong += self.pc.pos[1] != y
            self.assertEqual(wrong, 0, f"rounds: {self.pc.rounds}")
        S.move_to(99999.7, -5.2)
        self.assertEqual(self.pc.pos, (4479, 0))
        S.move_to(10.6, 20.4)
        self.assertEqual(self.pc.pos, (11, 20))


class KeysToo(User32):
    """Also says whether a key went down or up."""
    NAMES = {S.VK[k]: k for k in ("ctrl", "shift", "alt", "win", "v", "enter")}

    def SendInput(self, count, events, size):
        if self.blocked:
            return 0
        for e in events:
            if e.type == 0:
                super().SendInput(1, [e], size)
                if e.u.mi.dwFlags & (S.WHEEL | S.HWHEEL):
                    self.did.append(("wheel", ctypes.c_int32(e.u.mi.mouseData).value))
            else:
                self.did.append((self.NAMES.get(e.u.ki.wVk, "text"), "up" if e.u.ki.dwFlags & S.KEY_UP else "down"))
        return count

    def GetAsyncKeyState(self, vk):
        return -32768 if self.NAMES[vk] in self.down() else 0

    def down(self):
        """What is still pressed, by what was sent."""
        on = set()
        for d in self.did:
            if d[-1] == "down":
                on.add(d[0])
            elif d[-1] == "up":
                on.discard(d[0])
        return on


class KeysWithTheMouse(Case):
    """Ctrl, Shift and Alt that go along with a tap, a drag or scrolling: they always come up again."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.pc = KeysToo()
        p = mock.patch.object(S, "user32", self.pc)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.nothing_left)
        await self.serve()
        self.me = self.phone()
        await self.login(self.me)

    def nothing_left(self):
        self.assertEqual(S.KEYS_DOWN, {})
        S.KEYS_DOWN.clear()
        S.JUST_UP.clear()

    def took(self):
        did, self.pc.did = self.pc.did, []
        return [" ".join(map(str, d)) for d in did]

    async def tell(self, ws, *messages):
        for m in messages:
            await ws.send_json(m)
        return await self.settle(ws)

    async def test_a_click_with_keys(self):
        ws, c = await self.connect(self.me)
        await self.tell(ws, {"t": "click", "b": "left"})
        self.assertEqual(self.took(), ["left down", "left up"])
        await self.tell(ws, {"t": "click", "b": "left", "x": 0, "y": 0, "mods": ["shift", "ctrl"]})
        self.assertEqual(self.took(), ["move 0 0", "ctrl down", "shift down", "left down", "left up", "shift up", "ctrl up"])
        await self.tell(ws, {"t": "click", "b": "right", "mods": ["alt"]}, {"t": "click", "b": "middle", "mods": []})
        self.assertEqual(self.took(), ["alt down", "right down", "right up", "alt up", "middle down", "middle up"])

    async def test_a_drag_keeps_them_until_the_drop(self):
        ws, c = await self.connect(self.me)
        await self.tell(ws, {"t": "down", "b": "left", "mods": ["ctrl"]}, {"t": "move", "x": 0, "y": 0}, {"t": "rel", "dx": 9, "dy": 0})
        self.assertEqual(self.took(), ["ctrl down", "left down", "move 0 0", "move 9 0"])
        await self.tell(ws, {"t": "up", "b": "left"}, {"t": "up", "b": "left"})
        self.assertEqual(self.took(), ["left up", "ctrl up"])  # in this order, or a copy becomes a move
        await self.tell(ws, {"t": "down", "b": "left"}, {"t": "up", "b": "left"})
        self.assertEqual(self.took(), ["left down", "left up"])

    async def test_scrolling_presses_them_once(self):  # Shift 60 times a second would bring up Sticky Keys
        ws, c = await self.connect(self.me)
        await self.tell(ws, *[{"t": "scroll", "dy": 10, "mods": ["shift"]}] * 5)
        self.assertEqual(self.took(), ["shift down"] + ["wheel 10"] * 5)
        await self.until(lambda: self.pc.did)  # a moment after the last one
        self.assertEqual(self.took(), ["shift up"])
        await self.tell(ws, {"t": "scroll", "dy": 10, "mods": ["ctrl"]}, {"t": "scroll", "dy": 10, "mods": ["alt"]}, {"t": "scroll", "dy": 10})
        self.assertEqual(self.took(), ["ctrl down", "wheel 10", "ctrl up", "alt down", "wheel 10", "alt up", "wheel 10"])
        self.assertIsNone(c.scroll_end)

    async def test_whatever_comes_after_a_scroll_is_done_without_its_keys(self):
        ws, c = await self.connect(self.me)
        other, _ = await self.connect(self.me)
        scroll = {"t": "scroll", "dy": 10, "mods": ["ctrl"]}
        for who, m, first in ((ws, {"t": "text", "s": "a"}, "text down"), (ws, {"t": "key", "key": "enter"}, "enter down"),
                              (ws, {"t": "click", "b": "left"}, "left down"), (ws, {"t": "down", "b": "left"}, "left down"),
                              (other, {"t": "combo", "keys": ["shift", "v"]}, "shift down")):
            await self.tell(ws, scroll)
            await self.tell(who, m)
            self.assertEqual(self.took()[:4], ["ctrl down", "wheel 10", "ctrl up", first], m)
            await self.tell(ws, {"t": "up", "b": "left"})
            self.took()
        await self.tell(ws, scroll)
        await asyncio.get_running_loop().run_in_executor(None, S.combo, ["ctrl", "v"])  # as pasting does, in its thread
        self.assertEqual(self.took(), ["ctrl down", "wheel 10", "ctrl up", "ctrl down", "v down", "v up", "ctrl up"])

    async def test_anything_but_the_three_names_is_refused_whole(self):
        ws, c = await self.connect(self.me)
        bad = [["win"], ["ctrl", "win"], ["enter"], ["a"], ["Ctrl"], [""], [17], [None], [["ctrl"]], [True], "ctrl", {"ctrl": 1}, 1, True, None,
               ["ctrl"] * 4, ["ctrl", "shift", "alt", "ctrl"]]
        for mods in bad:
            for m in ({"t": "click", "b": "left", "x": 0, "y": 0}, {"t": "down", "b": "left"}, {"t": "scroll", "dy": 120}):
                await self.tell(ws, {**m, "mods": mods})
                self.assertEqual(self.pc.did, [], (mods, m))
        self.assertEqual((c.held, c.keys), (set(), {}))
        await self.tell(ws, {"t": "move", "x": 0, "y": 0, "mods": ["ctrl"]}, {"t": "up", "b": "left", "mods": ["ctrl"]})
        self.assertEqual(self.took(), ["move 0 0"])  # they only go with what presses something
        await self.tell(ws, {"t": "click", "b": "left", "mods": ["ctrl", "ctrl"]})
        self.assertEqual(self.took(), ["ctrl down", "left down", "left up", "ctrl up"])

    async def test_a_connection_cut_mid_drag_leaves_nothing_pressed(self):
        for cut in ("closed", "torn", "replaced", "signed out", "quiet", "screen gone"):
            phone = self.phone()
            await self.login(phone)
            page = "?page=" + "p" * 20
            ws, c = await self.connect(phone, page)
            await self.tell(ws, {"t": "down", "b": "middle", "mods": ["shift", "alt"]}, {"t": "down", "b": "left", "mods": ["shift"]},
                            {"t": "scroll", "dy": 10, "mods": ["ctrl"]})
            self.assertEqual(self.pc.down(), {"middle", "left", "shift", "alt", "ctrl"} - ({"ctrl"} if c.scroll_end is None else set()))
            if cut == "closed":
                await ws.close()
            elif cut == "torn":
                c.transport.abort()
            elif cut == "replaced":
                await self.connect(phone, page)
            elif cut == "signed out":
                async with phone.post(self.url + "/logout"):
                    pass
            elif cut == "quiet":
                c.last_msg -= S.HELD_TIMEOUT + 1
            else:
                c.lost_screen()
            await self.until(lambda: not self.pc.down())
            self.assertEqual((S.KEYS_DOWN, S.UNRELEASED), ({}, {}), cut)
            for old in list(S.CLIENTS):
                old.transport.abort()
            await self.until(lambda: not S.CLIENTS)
            self.took()

    async def test_an_error_in_the_middle_leaves_nothing_pressed(self):
        ws, c = await self.connect(self.me)
        with mock.patch.object(S, "press", side_effect=ValueError("odd")):
            await self.tell(ws, {"t": "click", "b": "left", "mods": ["ctrl", "alt"]})
        self.assertEqual(self.took(), ["ctrl down", "alt down", "alt up", "ctrl up"])
        with mock.patch.object(S, "press", side_effect=ValueError("odd")):
            await self.tell(ws, {"t": "down", "b": "left", "mods": ["ctrl", "alt"]})
        self.assertEqual(self.took(), ["ctrl down", "alt down", "alt up", "ctrl up"])
        self.assertEqual((c.held, c.keys), (set(), {}))

    async def test_a_combination_leaves_the_keys_of_a_drag_alone(self):
        ws, c = await self.connect(self.me)
        await self.tell(ws, {"t": "down", "b": "middle", "mods": ["shift", "ctrl"]})
        self.took()
        await self.tell(ws, {"t": "combo", "keys": ["ctrl", "v"]}, {"t": "combo", "keys": ["shift", "win"]}, {"t": "combo", "keys": ["ctrl", "shift"]})
        self.assertEqual(self.took(), ["v down", "v up", "win down", "win up"])
        await self.tell(ws, {"t": "up", "b": "middle"})
        self.assertEqual(self.took(), ["middle up", "shift up", "ctrl up"])

    async def test_an_up_that_windows_drops_without_a_word_is_sent_again(self):
        ws, c = await self.connect(self.me)
        await self.tell(ws, {"t": "down", "b": "left", "mods": ["ctrl"]})
        real = self.pc.SendInput
        with mock.patch.object(self.pc, "SendInput", lambda count, events, size: count):  # says yes, does nothing
            await self.tell(ws, {"t": "up", "b": "left"})
        self.assertIn("ctrl", self.pc.down())
        task = asyncio.create_task(S.retry_releases())
        try:
            await self.until(lambda: "ctrl" not in self.pc.down())
            n = len(self.pc.did)
            await asyncio.sleep(1.2)
            self.assertEqual(len(self.pc.did), n)  # and once it is up, it is left alone
            await self.tell(ws, {"t": "down", "b": "right", "mods": ["ctrl"]})  # a new hold isn't taken for the old one
            await asyncio.sleep(0.8)
            self.assertIn("ctrl", self.pc.down())
            await self.tell(ws, {"t": "up", "b": "right"})
        finally:
            task.cancel()

    async def test_two_phones_with_the_same_key(self):
        a, ca = await self.connect(self.me)
        b, cb = await self.connect(self.me)
        await self.tell(a, {"t": "down", "b": "left", "mods": ["shift"]})
        await self.tell(b, {"t": "down", "b": "right", "mods": ["shift"]})
        await self.tell(a, {"t": "up", "b": "left"})
        self.assertEqual(self.took(), ["shift down", "left down", "right down", "left up"])  # b still drags with it
        await self.tell(a, {"t": "down", "b": "right", "mods": ["ctrl"]})  # takes the button over
        self.assertEqual(self.took(), ["right up", "shift up", "ctrl down", "right down"])
        self.assertEqual((ca.keys, cb.keys), ({"right": ("ctrl",)}, {}))
        await self.tell(a, {"t": "up", "b": "right"})

    async def test_windows_refuses(self):  # the lock screen or a permission prompt is up
        ws, c = await self.connect(self.me)
        self.pc.blocked = True
        got = await self.tell(ws, {"t": "click", "b": "left", "mods": ["ctrl"]}, {"t": "scroll", "dy": 9, "mods": ["ctrl"]}, {"t": "down", "b": "left", "mods": ["ctrl"]})
        self.assertIn({"t": "released", "b": "left"}, got)
        self.assertEqual((c.held, c.keys, S.KEYS_DOWN, S.UNRELEASED), (set(), {}, {}, {}))
        self.pc.blocked = False
        await self.tell(ws, {"t": "down", "b": "left", "mods": ["ctrl"]})
        self.pc.blocked = True  # locked in the middle of the drag: both "up"s are refused, and sent again later
        await self.tell(ws, {"t": "up", "b": "left"})
        self.assertEqual(set(S.UNRELEASED), {"left", "ctrl"})
        self.assertEqual(self.pc.down(), {"left", "ctrl"})
        self.pc.blocked = False
        task = asyncio.create_task(S.retry_releases())
        try:
            await self.until(lambda: not self.pc.down(), 2)
            self.assertEqual(S.UNRELEASED, {})
        finally:
            task.cancel()

    async def test_the_end_of_the_program_lets_go(self):
        ws, c = await self.connect(self.me)
        await self.tell(ws, {"t": "down", "b": "left", "mods": ["ctrl", "alt"]})
        S.let_go_of_all()
        self.assertEqual(self.pc.down(), set())
        self.assertEqual(self.pc.did[-3], ("left", "up"))
        await self.tell(ws, {"t": "up", "b": "left"})

    def test_no_new_way_in(self):  # a phone can ask for nothing beyond this list
        self.assertEqual(sorted(r.path for r in S.PC_ROUTES), sorted("/pc/" + r for r in (
            "clipboard/get", "clipboard/set", "windows", "window", "front-rect", "power", "screenshot", "upload", "open-folder",
            *("taste/" + t for t in ("state", "boards", "board", "picture", "judge", "say", "remove", "undo", "done")))))
        self.assertEqual(S.INPUT_MSGS, {"move", "rel", "down", "up", "click", "scroll", "key", "combo", "text"})
        self.assertEqual(len(S.PUBLIC_FILES), 15)

    async def test_a_phone_that_only_watches_or_is_not_signed_in_can_do_none_of_it(self):
        everything = [{"t": t, "b": b, "dy": 10, "mods": ["ctrl", "shift", "alt"]} for t in ("click", "down", "scroll", "up") for b in ("left", "middle", "right")]
        ws, c = await self.connect(self.me)
        with mock.patch.object(S, "VIEW_ONLY", True):
            await self.tell(ws, *everything)
            self.assertEqual((self.pc.did, c.held, c.keys), ([], set(), {}))
        there = set(S.CLIENTS)
        for headers in ({}, {"Cookie": f"{S.COOKIE}=made-up"}, {"Origin": "http://evil.example"}):
            stranger = self.phone()
            bad = await stranger.ws_connect(self.url + "/ws?page=" + "p" * 20, headers=headers)
            for m in everything:
                try:
                    await bad.send_json(m)
                except (ConnectionError, aiohttp.ClientError):
                    break
            m = await asyncio.wait_for(bad.receive(), 5)
            self.assertEqual((m.type, m.data), (aiohttp.WSMsgType.CLOSE, 4001))
        await self.settle(ws)
        self.assertEqual((self.pc.did, S.KEYS_DOWN, set(S.CLIENTS)), ([], {}, there))


class Recorder:
    def __init__(self, card, name):
        self.card, self.name = card, name

    def __enter__(self):
        self.card.opened.append(self.name)
        if self.name in self.card.broken:
            raise RuntimeError("Error 0x88890004")
        return self

    def __exit__(self, *a):
        if self.name in self.card.broken:
            raise RuntimeError("Error 0x88890004")

    def record(self, numframes):
        time.sleep(0.005)
        if self.name in self.card.broken:
            raise RuntimeError("Error 0x88890004")
        return np.zeros((numframes, 2), "float32")


class Card:
    """soundcard, with speakers that come and go."""

    def __init__(self, default="old"):
        self.default, self.broken, self.opened = default, set(), []

    def default_speaker(self):
        if self.default is None:
            raise RuntimeError("Error 0x80070490")
        return mock.Mock(id=self.default)

    def get_microphone(self, id, include_loopback):
        return mock.Mock(recorder=lambda **k: Recorder(self, id))


class Sound(Case):
    async def record(self, card, script, retry=20.0):
        import threading
        got, stop = [], threading.Event()
        with mock.patch.object(S, "soundcard", card), mock.patch.object(S, "AUDIO_RETRY", retry, create=True), \
                mock.patch.object(S.ctypes.windll.ole32, "CoInitializeEx", lambda *a: 0), \
                mock.patch.object(S.ctypes.windll.ole32, "CoUninitialize", lambda *a: 0):
            thread = threading.Thread(target=S.record_audio, args=(asyncio.get_running_loop(), got.append, stop))
            thread.start()
            try:
                await script(got, thread)
            finally:
                stop.set()
                await asyncio.to_thread(thread.join, 5)
                await asyncio.sleep(0.05)
        return got

    async def test_it_moves_to_the_next_speaker(self):  # 44
        card = Card()

        async def script(got, thread):
            await self.until(lambda: len(got) > 5)
            card.default = None      # none at all for a moment
            card.broken.add("old")
            await asyncio.sleep(0.7)
            card.default = "new"
            n = len(got)
            await self.until(lambda: len(got) > n + 5)
        got = await self.record(card, script)
        self.assertEqual(card.opened, ["old", "new"])
        self.assertFalse([g for g in got if isinstance(g, Exception)])

    async def test_it_says_when_a_sound_has_ended(self):  # 50
        card, chunk, packets = Card(), S.AUDIO_CHUNK * 2, []
        for name in ("_capture_available_frames", "_capture_buffer", "_capture_release"):
            p = mock.patch.object(Recorder, name, None, create=True)
            p.start()
            self.addCleanup(p.stop)

        async def script(got, thread):
            for size in (chunk * 2, chunk + 10):  # the first ends with a full chunk, so nothing is left to send
                n = len(got)
                packets.append(np.zeros(size, "float32"))
                await self.until(lambda: S.QUIET in got[n:])
                await asyncio.sleep(0.15)
            packets.append(np.zeros(chunk, "float32"))
            await self.until(lambda: isinstance(got[-1], bytes))
            card.broken.add("old")
            packets.append(None)  # the speaker is gone in the middle of a sound

        def read(rec):
            part = packets.pop(0) if packets else ()
            if part is None:
                raise RuntimeError("Error 0x88890004")
            return [part] if len(part) else []
        with mock.patch.object(S, "audio_packets", read):
            got = await self.record(card, script)
        self.assertEqual(["quiet" if g is S.QUIET else len(g) // 2 for g in got],
                         [chunk, chunk, "quiet", chunk, 10, "quiet", chunk, "quiet"])

    async def test_the_phone_hears_that_a_sound_has_ended(self):  # 50
        def record(loop, push, stop):
            for item in (b"1234", S.QUIET, b"5678"):
                loop.call_soon_threadsafe(push, item)
        app = web.Application()
        app.add_routes([web.post("/login", S.login), web.get("/audio", S.audio_handler)])
        server = TestServer(app, host="127.0.0.1")
        await server.start_server()
        self.addAsyncCleanup(server.close)
        self.url, me = f"http://127.0.0.1:{server.port}", self.phone()
        await self.login(me)
        with mock.patch.object(S, "record_audio", record), mock.patch.object(S, "soundcard", object()):
            ws = await me.ws_connect(self.url + "/audio")
            got = [(await asyncio.wait_for(ws.receive(), 5)).data for _ in range(4)]
            await ws.close()
        self.assertEqual([json.loads(got[0])["t"], got[1], json.loads(got[2]), got[3]],
                         ["audio", b"1234", {"t": "quiet"}, b"5678"])

    async def test_it_gives_up_after_a_while(self):  # 44
        card = Card()
        card.broken.add("old")
        got = await self.record(card, lambda got, thread: self.until(lambda: not thread.is_alive()), retry=0.8)
        self.assertGreater(len(card.opened), 1)
        self.assertEqual([type(g) for g in got], [RuntimeError])

    async def test_the_watcher_survives_a_moment_without_a_speaker(self):  # 44
        card = Card()

        async def script(got, thread):
            await self.until(lambda: len(got) > 5)
            card.default = None
            await asyncio.sleep(2.3)
            card.default = "new"  # "old" still works, but Windows plays on another one now
            await self.until(lambda: "new" in card.opened, 4)
        await self.record(card, script)
        self.assertEqual(card.opened, ["old", "new"])


def icacls(*args):
    subprocess.run(["icacls", *map(str, args)], check=True, capture_output=True, **HIDDEN)


class Certificate(Case):
    'Details left out.'
    IPS = ["192.168.1.5"]

    def setUp(self):
        super().setUp()
        self.dir = Path(tempfile.mkdtemp(prefix="phoneremote-certs-")) / "PhoneRemote" / "certs"
        self.addCleanup(shutil.rmtree, self.dir.parents[1], True)
        self.assertNotIn("Local\\PhoneRemote", str(self.dir))
        for name, value in (("CERT_DIR", self.dir), ("OLD_CERT_DIR", None), ("CA_NAME", "PhoneRemote TEST CA")):  # the move from there: test_certs.py
            p = mock.patch.object(S, name, value)
            p.start()
            self.addCleanup(p.stop)

    def old_copy(self):
        'Details left out.'
        code = ("import sys, ssl; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import server as S\n"
                "S.CERT_DIR = Path(sys.argv[2]); ca, pem = S.ensure_certs(['192.168.1.5'])\n"
                "ssl.create_default_context(ssl.Purpose.CLIENT_AUTH).load_cert_chain(pem)")
        subprocess.run([sys.executable, "-c", code, str(STAGING.parent / "rebuild"), str(self.dir)], check=True,
                       capture_output=True, **HIDDEN)

    def others(self):
        mine = {S.user_sid(), S.SYSTEM_SID}
        return {p.name: S.who_may_open(p) - mine for p in [self.dir, *self.dir.iterdir()] if S.who_may_open(p) - mine}

    def test_first_start_next_to_the_old_copy(self):  # 3
        self.dir.mkdir(parents=True)
        icacls(self.dir.parent, "/grant", "*S-1-1-0:(OI)(CI)RX")  # as the sandbox's group has on the real one
        self.old_copy()
        pem, ca = self.dir / "server.pem", (self.dir / "ca.crt").read_bytes()
        was = pem.read_bytes()
        self.assertIn("server.pem", self.others())
        S.ensure_certs(self.IPS)
        new = pem.read_bytes()
        self.assertNotEqual(new, was)
        self.assertNotIn(was.split(b"-----BEGIN PRIVATE")[1], new)
        self.assertEqual((self.dir / "ca.crt").read_bytes(), ca)  # phones that have it installed notice nothing
        self.assertEqual(self.others(), {})
        self.assertIn("new one now", self.out.getvalue())
        S.ensure_certs(self.IPS)  # once only
        self.old_copy()           # and the old copy lives with it
        self.assertEqual(pem.read_bytes(), new)
        self.assertEqual((self.dir / "ca.crt").read_bytes(), ca)
        self.old_copy()
        S.ensure_certs(["192.168.1.77"])  # a file made later is private too
        self.assertNotEqual(pem.read_bytes(), new)
        self.assertEqual(self.others(), {})
        ssl.create_default_context(ssl.Purpose.CLIENT_AUTH).load_cert_chain(pem)

    def test_a_new_folder_is_private_from_the_start(self):  # 3
        self.dir.parent.mkdir(parents=True)
        icacls(self.dir.parent, "/grant", "*S-1-1-0:(OI)(CI)RX")
        S.ensure_certs(self.IPS)
        self.assertEqual(self.others(), {})
        self.assertNotIn("new one now", self.out.getvalue())
        self.assertFalse(list(self.dir.glob("*.tmp")))

    def test_a_file_with_an_entry_of_its_own(self):  # 3
        S.ensure_certs(self.IPS)
        pem = self.dir / "server.pem"
        was = pem.read_bytes()
        icacls(pem, "/grant", "*S-1-1-0:R")
        icacls(self.dir / "ca.crt", "/grant", "*S-1-1-0:R")
        S.ensure_certs(self.IPS)
        self.assertEqual(self.others(), {})
        self.assertNotEqual(pem.read_bytes(), was)

    def test_a_folder_that_cant_be_locked_doesnt_stop_the_start(self):  # 3
        self.dir.parent.mkdir(parents=True)
        icacls(self.dir.parent, "/grant", "*S-1-1-0:(OI)(CI)RX")
        with mock.patch.object(S, "_lock", side_effect=PermissionError("no")):
            _, pem = S.ensure_certs(self.IPS)
        self.assertTrue(pem.exists())
        self.assertIn("couldn't make the certificate folder private", self.out.getvalue())


class Startup(Case):
    def run_main(self, *args, agreed=True, pipe=None):
        """main() up to the search for screens, which finds none."""
        stdout = io.TextIOWrapper(io.BytesIO(), "utf-8")
        with mock.patch.object(sys, "argv", ["server.py", *args]), mock.patch.object(sys, "stdout", stdout), \
                mock.patch.object(S, "find_screens", lambda: []), \
                mock.patch.object(S, "keep_console_responsive", lambda: None), \
                mock.patch.object(S.consent.Consent, "settled", lambda _me: agreed), \
                mock.patch.object(S.consent, "ask_in_console", lambda _consent: False), \
                mock.patch.object(S, "MISSING", []), mock.patch.object(S, "PIPE", pipe), self.assertRaises(SystemExit) as end:
            S.main()
        return str(end.exception.code)

    def test_the_pin_is_always_a_new_one_of_8_digits(self):  # 7
        seen = set()
        for _ in range(3):
            self.assertIn("no screen", self.run_main())
            self.assertRegex(S.PIN, "^[0-9]{8}$")
            self.assertEqual(S.PIN_DIGITS, 8)
            seen.add(S.PIN)
        self.assertEqual(len(seen), 3)
        before, err = S.PIN, io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(self.run_main("--pin", "48210735"), "2")  # argparse: no such argument
        self.assertIn("--pin", err.getvalue())
        self.assertEqual(S.PIN, before)

    def test_without_a_yes_nothing_starts(self):
        before = S.PIN, S.KEY
        self.assertEqual(self.run_main(agreed=False), "0")
        self.assertEqual((S.PIN, S.KEY), before, "no code is made")
        for said, why in ((False, "not_agreed"), (True, "no_screen")):  # --window typed by hand: nobody has asked
            pipe = mock.Mock()
            pipe.fail.side_effect = lambda *_: sys.exit(1)
            self.run_main("--window", agreed=said, pipe=pipe)
            self.assertEqual(pipe.fail.call_args[0][0], why)
            self.assertEqual((S.PIN, S.KEY) == before, not said)

    def test_a_wrong_address_is_said(self):  # 31
        with mock.patch.object(S, "wifi_ip", lambda: "192.168.1.5"):
            self.assertEqual(S.find_ip(), ("192.168.1.5", None))
        with mock.patch.object(S, "wifi_ip", lambda: None), mock.patch.object(S, "other_ips", lambda ip: []):
            self.assertEqual(S.find_ip("10.1.1.1"), ("10.1.1.1", None))
            with mock.patch.object(S, "lan_ip", lambda: "10.10.10.4"):
                S.print_address(*S.find_ip(), "https", 8765)
                self.assertIn("Wi-Fi isn't connected", self.out.getvalue())
                self.assertIn("Open:  https://10.10.10.4:8765", self.out.getvalue())
            self.out.truncate(0)
            with mock.patch.object(S, "lan_ip", lambda: "127.0.0.1"):
                S.print_address(*S.find_ip(), "https", 8765)
            self.assertIn("isn't on any network", self.out.getvalue())
            self.assertNotIn("Open:", self.out.getvalue())

    def test_the_wifi_address(self):
        def ip(*adapters):
            with mock.patch.object(S, "wifi_adapters", lambda: list(adapters)):
                return S.wifi_ip()
        self.assertEqual(ip(("Wi-Fi 3", ["192.168.1.5"])), "192.168.1.5")
        self.assertIsNone(ip())
        self.assertIsNone(ip(("Wi-Fi", []), ("Wi-Fi 2", ["169.254.7.7"]), ("Wi-Fi 4", ["192.168.137.1"]),
                             ("Local Area Connection* 2", ["192.168.1.9"])))  # no address of the home Wi-Fi
        self.assertEqual(ip(("Local Area Connection* 2", ["192.168.1.9"]), ("Wi-Fi", ["169.254.7.7", "192.168.1.6"])), "192.168.1.6")
        with mock.patch.object(S, "wifi_adapters", mock.Mock(side_effect=OSError(5, "no"))):
            self.assertIsNone(S.wifi_ip())
        self.assertIn("couldn't ask Windows for the Wi-Fi address", self.out.getvalue())
        known = {i for _, ips in S.wifi_adapters() for i in ips}  # what Windows really says
        self.assertLessEqual({i for i in known if not i.startswith("169.254.")}, set(S.other_ips(None)))

    def test_loading_starts_no_program(self):
        """aiohttp and soundcard each make Python 3.10 start one, which held up every start for up to 2 s."""
        code = ("import subprocess as s, sys; real = s.Popen.__init__\n"
                "def init(self, args, *a, **k): print('started:', args); real(self, args, *a, **k)\n"
                "s.Popen.__init__ = init\n"
                "import server, platform\n"
                "print('version', platform.win32_ver()[1] == '%d.%d.%d' % sys.getwindowsversion().platform_version)\n"
                "print('files', [server.web.FileResponse(server.HERE / 'static' / n) and\n"
                "      __import__('aiohttp.web_fileresponse').web_fileresponse.CONTENT_TYPES.guess_type(n)[0]\n"
                "      for n in ('app.js', 'app.css', 'index.html', 'manifest.json', 'awake.mp4', 'icon-180-2.png')])")
        out = subprocess.run([sys.executable, "-B", "-c", code], cwd=CODE, capture_output=True, text=True, timeout=120, **HIDDEN)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertNotIn("started:", out.stdout)
        self.assertIn("version True", out.stdout)
        self.assertIn("files ['application/javascript', 'text/css', 'text/html', 'application/json', 'video/mp4', 'image/png']", out.stdout)

    async def test_the_wifi_joins_later(self):  # 31
        net = {"all": ["10.10.10.4"], "wifi": None}
        made, tls = [], mock.Mock()
        with mock.patch.object(S, "NETWORK_EVERY", 0.05), mock.patch.object(S, "other_ips", lambda ip: [
                a for a in net["all"] if a != ip]), mock.patch.object(S, "wifi_ip", lambda: net["wifi"]), \
                mock.patch.object(S, "lan_ip", lambda: net["all"][0] if net["all"] else "127.0.0.1"), \
                mock.patch.object(S, "ensure_certs", lambda ips: (made.append(ips), "pem")):
            task = asyncio.create_task(S.watch_network(["10.10.10.4"], "10.10.10.4", None, tls, 8766))
            await asyncio.sleep(0.3)
            self.assertEqual((made, self.out.getvalue()), ([], ""))
            net.update(all=["10.10.10.4", "192.168.1.5"], wifi="192.168.1.5")
            await self.until(lambda: "PIN:" in self.out.getvalue())
            self.assertIn("Open:  https://192.168.1.5:8766", self.out.getvalue())
            self.assertEqual(made, [["192.168.1.5", "10.10.10.4"]])
            tls.load_cert_chain.assert_called_once_with("pem")
            net.update(all=[], wifi=None)
            await self.until(lambda: "lost its network" in self.out.getvalue())
            said = len(self.out.getvalue())
            net.update(all=["10.10.10.4", "192.168.1.5"], wifi="192.168.1.5")
            await self.until(lambda: "still 192.168.1.5" in self.out.getvalue())
            self.assertNotIn("Open:", self.out.getvalue()[said:])
            await asyncio.sleep(0.3)
            self.assertFalse(task.done())
            task.cancel()


class Bat(unittest.TestCase):
    """The start script in a temp folder, with a server.py that only leaves a note, and an empty list of libraries."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="phoneremote bat "))
        self.addCleanup(shutil.rmtree, self.dir, True)
        shutil.copy(CODE / "Start PhoneRemote.bat", self.dir)
        (self.dir / "requirements.txt").write_text("")
        self.server(0)

    def server(self, code):
        (self.dir / "server.py").write_text(
            f"import sys\nopen('ran.txt', 'a').write(sys.prefix + '\\n')\nsys.exit({code})")

    def start(self):
        (self.dir / "ran.txt").write_text("")
        r = subprocess.run(["cmd", "/c", str(self.dir / "Start PhoneRemote.bat")], capture_output=True, text=True,
                           timeout=180, **HIDDEN)
        return r.stdout, [Path(p) for p in (self.dir / "ran.txt").read_text().split("\n") if p]

    def venv(self, folder, *args):
        subprocess.run([sys.executable, "-m", "venv", *args, str(folder)], check=True, **HIDDEN)

    def test_a_folder_without_pip_is_made_again(self):  # 43: its setup was interrupted
        self.venv(self.dir / ".venv", "--without-pip")
        self.server(3)  # libraries missing, for ever
        out, ran = self.start()
        self.assertIn("making a new one", out)
        self.assertEqual(len(ran), 2)  # before and after, once
        self.assertTrue((self.dir / ".venv/Lib/site-packages/pip").is_dir())
        self.assertIn("Could not set up", out)

    def test_a_folder_whose_python_is_gone_is_made_again(self):  # 43
        self.venv(self.dir / ".venv", "--without-pip")
        cfg = self.dir / ".venv" / "pyvenv.cfg"
        cfg.write_text("home = C:\\no\\such\\python\nversion = 3.10.6\n")
        out, ran = self.start()
        self.assertIn("making a new one", out)
        self.assertEqual(ran, [self.dir / ".venv"])

    def test_the_borrowed_folder_is_left_alone(self):  # 43
        self.venv(self.dir / ".venv", "--without-pip")
        copy = self.dir / "staging"
        copy.mkdir()
        for name in ("Start PhoneRemote.bat", "requirements.txt", "server.py"):
            shutil.move(self.dir / name, copy / name)
        cfg = self.dir / ".venv" / "pyvenv.cfg"
        cfg.write_text("home = C:\\no\\such\\python\nversion = 3.10.6\n")
        was, self.dir = self.dir, copy
        try:
            out, ran = self.start()
        finally:
            self.dir = was
        self.assertEqual(ran, [copy / ".venv"])
        self.assertIn("no\\such", cfg.read_text())

    def test_a_good_folder_is_never_touched(self):
        self.venv(self.dir / ".venv")
        for code in (0, 1):
            self.server(code)
            out, ran = self.start()
            self.assertEqual(len(ran), 1)
            self.assertNotIn("Installing", out)
            self.assertNotIn("new one", out)


if __name__ == "__main__":
    unittest.main()
