"""server.py --window: the pipe between the PC window and the server (docs/window-design.md), with the real process and
real pipes on port 8861. Its input goes into a file, never to Windows, and its certificate folder is a temporary one.
"Ended" is the moment the server calls TerminateProcess; Windows and the graphics driver clear the process away after it.

Run from staging/:  ../.venv/Scripts/python.exe -m unittest tests.test_window_pipe
"""
import asyncio
import errno
import hashlib
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import aiohttp
import cv2
import numpy as np

STAGING = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STAGING))
import server as S  # noqa: E402
from tests import test_life  # noqa: E402
from tests.test_taste import helper_into  # noqa: E402
from tether import winapi  # noqa: E402

PORT = 8861
AGENTS = {"iPhone": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X)", "Android": "Mozilla/5.0 (Linux; Android 16)",
          "iPad": "Mozilla/5.0 (iPad; CPU OS 18_7 like Mac OS X)", "Browser": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

# Runs server.py as the main program, after what a test wants to be different. SendInput always writes to a file.
SHIM = r'''
import ctypes, os, runpy, sys, time
wants, record, script = sys.argv[1], sys.argv[2], sys.argv[3]
real = ctypes.windll.user32

class User32:
    def __getattr__(self, name):
        return getattr(real, name)
    def SendInput(self, count, events, size):
        with open(record, "a") as f:
            for e in events:
                f.write(f"{e.type} {e.u.mi.dwFlags if e.type == 0 else 0}\n")
        return count

ctypes.windll.user32 = User32()
WinDLL = ctypes.WinDLL

class Dll:
    """A library with the calls the tests watch or change; the rest is the real one."""
    def __init__(self, dll):
        self.__dict__["dll"] = dll
    def __setattr__(self, name, value):
        setattr(self.dll, name, value)
    def __getattr__(self, name):
        if name == "TerminateProcess":
            with open(record + ".end", "w") as f:
                f.write(str(time.time()))
        if name == "EnumDisplayMonitors" and "no_screen" in wants:
            return Nothing
        return getattr(self.dll, name)

class Nothing:
    argtypes = None
    def __new__(cls, *a):
        return 1

ctypes.WinDLL = lambda name, *a, **k: Dll(WinDLL(name, *a, **k)) if name in ("kernel32", "user32") else WinDLL(name, *a, **k)
if "library" in wants:
    sys.modules["simplejpeg"] = None
if "stuck" in wants:  # the event loop never gets to hear that it should stop
    import asyncio
    call = asyncio.BaseEventLoop.call_soon_threadsafe
    asyncio.BaseEventLoop.call_soon_threadsafe = lambda self, f, *a, **k: (
        None if getattr(f, "__name__", "") == "stopped" else call(self, f, *a, **k))
if "taken" in wants:  # 8765 belongs to another program; the next one is really the test's port
    import socket
    class Socket(socket.socket):
        def bind(self, at):
            if at[1] == 8765:
                raise OSError("taken")
            super().bind((at[0], %d if at[1] == 8766 else at[1]))
    socket.socket = Socket
sys.argv = [script, *sys.argv[4:]]
sys.path.insert(0, os.path.dirname(script))
from tether import message
message.Messages.show = lambda self, text: print("MESSAGE: " + text, flush=True)  # never a real one on the owner's screen
runpy.run_path(script, run_name="__main__")
''' % PORT


THROUGH = r'''
import json, sys, time
from pathlib import Path
from tether import child
def said(m):
    print(json.dumps(m), flush=True)
    if m["t"] == "on":
        said({"t": "pids", "pids": list(c.pids())})
c = child.Child(sys.argv[1:], Path.cwd(), said, lambda line: print(line, end="", file=sys.stderr, flush=True), lambda code: None)
time.sleep(120)
'''


class Server:
    """The process, its pipes and what came out of them."""

    def __init__(self, *args, wants="", listen=True, port=True, window=True, env=None, through=False, code=STAGING, agreed=True):
        """agreed: the window has had its yes, and says where it keeps it. through: a process of its own starts it as the window does (tether.child) and hands on what it says.
        code: the folder Tether is in."""
        self.folder = Path(tempfile.mkdtemp(prefix="pr_window_"))
        self.record = self.folder / "input.txt"
        shim = self.folder / "shim.py"
        shim.write_text(SHIM)
        yes = self.folder / "agreed.json"
        if agreed:
            yes.write_text('{"agreed": true}')
        args = (*(["--window", "--agreed", str(yes)] if window else []), *(["--port", str(PORT)] if port else []), *args)
        command = [sys.executable, str(shim), wants, str(self.record), str(code / "server.py"), *args]
        if through:
            command = [sys.executable, "-B", "-c", THROUGH, *command]
        self.p = subprocess.Popen(
            command, cwd=code,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW,
            env={**os.environ, "LOCALAPPDATA": str(self.folder), "USERPROFILE": str(self.folder),
                 "PHONEREMOTE_TEST_CERTS": str(self.folder / "certs"), "PYTHONIOENCODING": "utf-8", **(env or {})})
        self.got, self.raw, self.log = [], [], []
        self.new = threading.Condition()
        self.threads = [threading.Thread(target=self._read, args=a, daemon=True)
                        for a in ((self.p.stdout, self.raw), (self.p.stderr, self.log))]
        if listen:
            self.listen()

    def listen(self):
        for t in self.threads:
            t.start()

    def _read(self, pipe, into):
        for line in iter(pipe.readline, b""):
            with self.new:
                into.append(line)
                if into is self.raw:
                    try:
                        self.got.append(json.loads(line))
                    except ValueError:
                        self.got.append({"t": "not a message"})
                self.new.notify_all()

    def wait(self, t, after=0, seconds=60, test=lambda m: True):
        """The first message of this kind after the first `after` messages."""
        def found():
            return next((m for m in self.got[after:] if m["t"] == t and test(m)), None)
        with self.new:
            self.new.wait_for(lambda: found() or not self.threads[0].is_alive(), seconds)
            if found() is None:
                raise AssertionError(f"no {t!r}; kinds: {[m['t'] for m in self.got]}; log: {self.text()[-1500:]}")
            return found()

    def text(self):
        return b"".join(self.log).decode("utf-8", "replace")

    def do(self, data):
        self.p.stdin.write(data if isinstance(data, bytes) else json.dumps(data).encode() + b"\n")
        self.p.stdin.flush()

    def ended(self, seconds):
        """(exit code, seconds until it ended itself)"""
        start = time.time()
        code = self.p.wait(seconds + 15)
        return code, float(Path(f"{self.record}.end").read_text()) - start

    def input(self):
        return [tuple(map(int, line.split())) for line in self.record.read_text().splitlines()] if self.record.exists() else []

    def close(self):
        if self.p.poll() is None:
            self.p.kill()  # .venv's python.exe takes the real one with it
            self.p.wait(10)
        for t in self.threads:
            if t.ident:
                t.join(5)
        for f in (self.p.stdin, self.p.stdout, self.p.stderr):
            try:
                f.close()
            except OSError as e:
                if e.errno not in (errno.EPIPE, errno.EINVAL):
                    raise
        shutil.rmtree(self.folder)


def read_qr(rows):
    dark = np.array([[c == "1" for c in row] for row in rows])
    picture = np.where(np.pad(dark, 4), 0, 255).astype(np.uint8)
    picture = cv2.resize(picture, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)
    # OpenCV has two QR detectors; a code counts as read when either reads it
    return cv2.QRCodeDetector().detectAndDecode(picture)[0] or cv2.QRCodeDetectorAruco().detectAndDecode(picture)[0]


class Real(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)
        self.url = f"http://127.0.0.1:{PORT}"
        self.sockets = []  # one that nobody refers to any more is closed by Python

    def server(self, *args, **more):
        s = Server(*args, **more)
        self.addCleanup(s.close)
        return s

    async def wait(self, s, *a, **k):
        return await asyncio.to_thread(s.wait, *a, **k)

    async def ended(self, s, seconds):
        return await asyncio.to_thread(s.ended, seconds)

    def phone(self, kind="iPhone", ip="127.0.0.1", **more):
        p = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True), headers={"User-Agent": AGENTS[kind]},
                                  connector=aiohttp.TCPConnector(local_addr=(ip, 0), **more))
        self.addAsyncCleanup(p.close)
        return p

    async def login(self, phone, **body):
        async with phone.post(self.url + "/login", json=body) as r:
            return r.status

    async def connect(self, phone, path="/ws"):
        ws = await phone.ws_connect(self.url + path, max_msg_size=0)
        self.sockets.append(ws)
        if path == "/audio":  # it reads all the time, like the page
            ws.reader = asyncio.create_task(self.closed(ws, 60))
        else:
            await ws.send_json({"t": "quality", "v": "low"})
            await ws.send_json({"t": "fps", "v": 5})
        return ws

    async def closed(self, ws, seconds=5):
        """The code it was closed with, as a browser would say it. aiohttp's own close_code turns into 1006 when the server
        has hung up before its answer to the goodbye is out."""
        async def drain():
            while not ws.closed:
                m = await ws.receive()
                if m.type is aiohttp.WSMsgType.CLOSE:
                    return m.data
            return ws.close_code
        return await asyncio.wait_for(drain(), seconds)

    def nothing_secret(self, s, *codes):
        text = s.text()
        for m in codes:
            self.assertNotIn(m["pin"], text)
            self.assertNotIn(read_qr(m["qr"]).split("#k=")[1], text)
        self.assertNotIn("#k=", text)
        self.assertNotRegex(text, "[█▄▀]")
        self.assertNotIn("not a message", [m["t"] for m in s.got])

    async def test_from_on_to_stop(self):
        s = self.server("--http", "--view-only", "--ip", "127.0.0.1")
        on = await self.wait(s, "on")
        self.assertEqual(set(on), {"t", "pin", "digits", "url", "qr", "finger", "port", "movedFrom", "ip", "viewOnly", "newCa"})
        self.assertRegex(on["pin"], "^[0-9]{8}$")
        self.assertEqual((on["digits"], on["url"], on["finger"], on["port"], on["movedFrom"], on["ip"], on["viewOnly"]),
                         (8, self.url, "", PORT, None, "127.0.0.1", True))
        self.assertTrue(all(len(row) == len(on["qr"]) and not row.strip("01") for row in on["qr"]))
        address, key = read_qr(on["qr"]).split("/#k=")
        self.assertEqual(address, self.url)
        self.assertEqual(await self.wait(s, "net"), {"t": "net", "ok": False, "why": "loopback", "name": None})

        # What isn't one of the three messages is ignored
        for junk in (b"\n", b"hello\n", b"\xff\xfe\x00\n", b"[]\n", b"5\n", b'{"do":"dance"}\n', b'{"do":["stop"]}\n',
                     b'{"do":{}}\n', b'{"stop":1}\n', b"[" * 3000 + b"\n", b"x" * 300_000 + b'{"do":"stop"}\n',
                     b'{"do":"disconnect"}\n', b'{"do":"disconnect","id":["a"]}\n', b'{"do":"disconnect","id":"nobody"}\n'):
            s.do(junk)

        phone = self.phone()
        self.assertEqual(await self.login(phone, pin="00000000" if on["pin"] != "00000000" else "11111111"), 401)
        self.assertEqual(await self.login(phone, pin=on["pin"]), 200)
        before = int(time.time())
        ws = await self.connect(phone)
        m = await self.wait(s, "phones", test=lambda m: m["list"])
        (one,) = m["list"]
        self.assertEqual(m["away"], 0)
        self.assertEqual(set(one), {"id", "name", "ip", "since", "watching"})
        self.assertEqual((one["name"], one["ip"], one["watching"]), ("iPhone", "127.0.0.1", True))
        self.assertTrue(before - 1 <= one["since"] <= time.time() + 1)
        (cookie,) = phone.cookie_jar
        self.assertNotIn(one["id"], cookie.value)
        await ws.send_json({"t": "pause", "on": True})
        m = await self.wait(s, "phones", test=lambda m: m["list"] and not m["list"][0]["watching"])
        self.assertEqual(m["list"][0]["id"], one["id"])
        other = self.phone("Android", "127.0.0.2")
        self.assertEqual(await self.login(other, key=key), 200)
        await self.connect(other)
        m = await self.wait(s, "phones", test=lambda m: len(m["list"]) == 2)
        self.assertEqual([p["name"] for p in m["list"]], ["iPhone", "Android"])
        await ws.close()
        await self.wait(s, "phones", test=lambda m: [p["name"] for p in m["list"]] == ["Android"])
        m = await self.wait(s, "phones", test=lambda m: m["away"] == 1)  # the iPhone is still signed in
        (gone,) = m["absent"]
        self.assertEqual((gone["id"], gone["name"], gone["ip"]), (one["id"], "iPhone", "127.0.0.1"))
        self.assertTrue(one["since"] <= gone["since"] <= time.time() + 1)
        self.assertEqual([m["t"] for m in s.got].count("arrived"), 2)  # each of the two, once
        self.assertNotIn("guard", [m["t"] for m in s.got], "only said when something is wrong")
        self.assertEqual([m["t"] for m in s.got].count("codes"), 0)  # nothing was disconnected by the junk

        s.do({"do": "stop"})
        code, took = await self.ended(s, 5)
        self.assertEqual(code, 0)
        self.assertLess(took, 2)
        self.nothing_secret(s, on)
        self.assertIn(f"running on port {PORT}", s.text())
        self.assertEqual(s.input(), [])

    async def test_disconnect(self):
        s = self.server("--http", "--view-only", "--ip", "127.0.0.1")
        on = await self.wait(s, "on")
        key = read_qr(on["qr"]).split("#k=")[1]
        phone, other = self.phone("iPhone"), self.phone("iPad", "127.0.0.2")
        old = self.phone("iPhone")  # the same phone, signed in earlier in another browser and not connected now
        for p in (phone, other, old):
            self.assertEqual(await self.login(p, key=key), 200)
        ws, sound, ws2 = await self.connect(phone), await self.connect(phone, "/audio"), await self.connect(other)
        reading = asyncio.create_task(self.closed(ws2, 60))
        m = await self.wait(s, "phones", test=lambda m: len(m["list"]) == 2)
        ids = {p["name"]: p["id"] for p in m["list"]}
        seen = len(s.got)
        s.do({"do": "disconnect", "id": ids["iPhone"]})
        new = await self.wait(s, "codes", seen)
        self.assertEqual({k: v for k, v in new.items() if k not in ("t", "pin", "qr")},
                         {k: v for k, v in on.items() if k not in ("t", "pin", "qr")})
        new_key = read_qr(new["qr"]).split("#k=")[1]
        self.assertNotEqual((new["pin"], new_key), (on["pin"], key))
        self.assertEqual((await self.closed(ws), await sound.reader), (4001, 4001))
        m = await self.wait(s, "phones", seen)
        self.assertEqual([p["id"] for p in m["list"]], [ids["iPad"]])
        # Neither its session nor the old codes let it back in; the other device never noticed
        for p in (phone, old):
            async with p.get(self.url + "/api/check") as r:
                self.assertFalse((await r.json())["ok"])
        self.assertEqual(await self.closed(await self.connect(phone)), 4001)
        self.assertEqual(await self.login(phone, pin=on["pin"]), 401)
        self.assertEqual(await self.login(phone, key=key), 401)
        async with other.get(self.url + "/api/check") as r:
            self.assertTrue((await r.json())["ok"])
        self.assertFalse(ws2.closed)
        self.assertEqual(await self.login(phone, pin=new["pin"]), 200)

        ws = await self.connect(phone)
        await self.wait(s, "phones", seen, test=lambda m: len(m["list"]) == 2)
        await ws.close()
        m = await self.wait(s, "phones", seen, test=lambda m: m["absent"])
        s.do({"do": "disconnect", "id": m["absent"][0]["id"]})  # also one that is away
        now = await self.wait(s, "codes", s.got.index(m))
        self.assertNotEqual(now["pin"], new["pin"])
        async with phone.get(self.url + "/api/check") as r:
            self.assertFalse((await r.json())["ok"])
        self.assertEqual((await self.wait(s, "phones", s.got.index(now)))["absent"], [])
        self.assertEqual(await self.login(phone, pin=now["pin"]), 200)
        seen = len(s.got)
        await self.connect(phone)
        await self.wait(s, "phones", seen, test=lambda m: len(m["list"]) == 2)
        seen = len(s.got)
        s.do({"do": "disconnect_all"})
        last = await self.wait(s, "codes", seen)
        m = await self.wait(s, "phones", seen, test=lambda m: m["list"] == [])
        self.assertEqual(m["away"], 0)
        self.assertEqual(await reading, 4001)
        for p in (phone, other):
            async with p.get(self.url + "/api/check") as r:
                self.assertFalse((await r.json())["ok"])
        s.p.stdin.close()
        self.assertEqual((await self.ended(s, 5))[0], 0)
        self.nothing_secret(s, on, new, last)

    async def hold(self, s):
        """A phone that holds the left button and then never answers again."""
        on = await self.wait(s, "on")
        phone = self.phone()
        await self.login(phone, pin=on["pin"])
        ws = await self.connect(phone)
        await ws.send_json({"t": "down", "b": "left", "x": 0.5, "y": 0.5})
        end = time.monotonic() + 5
        while (0, 2) not in s.input():
            self.assertLess(time.monotonic(), end)
            await asyncio.sleep(0.02)
        return on, ws

    async def test_disconnect_lets_go(self):
        s = self.server("--http", "--ip", "127.0.0.1")
        await self.hold(s)
        s.do({"do": "disconnect", "id": (await self.wait(s, "phones", test=lambda m: m["list"]))["list"][0]["id"]})
        await self.wait(s, "codes")
        self.assertEqual([i for i in s.input() if i[1] in (2, 4)], [(0, 2), (0, 4)])

    async def test_the_window_is_gone(self):
        s = self.server("--http", "--ip", "127.0.0.1")
        on, _ = await self.hold(s)
        s.p.stdin.close()
        code, took = await self.ended(s, 6)
        print(f"\n[end of file, a phone that doesn't answer: {took:.2f} s]", file=sys.stderr)
        self.assertEqual(code, 0)
        self.assertLess(took, 2)
        self.assertEqual([i for i in s.input() if i[1] in (2, 4)], [(0, 2), (0, 4)])  # once: a second "up" opens menus
        self.nothing_secret(s, on)

    async def test_the_window_is_killed(self):
        """Its process ends without a word (a crash, Task Manager) while the phone holds a button. With the server as the
        window really starts it."""
        s = self.server("--http", "--ip", "127.0.0.1", through=True)
        await self.hold(s)
        pids = set(map(int, (await self.wait(s, "pids"))["pids"]))
        self.assertTrue(pids)
        s.p.kill()
        end = time.monotonic() + 4
        while any(winapi.alive(p) for p in pids) and time.monotonic() < end:
            await asyncio.sleep(0.05)
        print(f"\n[window killed: its server gone after {time.monotonic() - end + 4:.2f} s]", file=sys.stderr)
        self.assertFalse([p for p in pids if winapi.alive(p)])
        self.assertEqual([i for i in s.input() if i[1] in (2, 4)], [(0, 2), (0, 4)])

    async def test_the_window_is_gone_and_the_loop_is_stuck(self):
        s = self.server("--http", "--ip", "127.0.0.1", wants="stuck")
        await self.hold(s)
        s.p.stdin.close()
        code, took = await self.ended(s, 8)
        print(f"\n[end of file, event loop stuck: {took:.2f} s]", file=sys.stderr)
        self.assertEqual(code, 0)
        self.assertTrue(2.8 < took < 3.9, took)
        self.assertEqual([i for i in s.input() if i[1] in (2, 4)], [(0, 2), (0, 4)])

    async def test_the_window_is_gone_during_the_start(self):
        s = self.server("--http", "--view-only", "--ip", "127.0.0.1")
        s.p.stdin.close()
        self.assertEqual((await self.ended(s, 60))[0], 0)
        self.assertEqual(s.got, [])

    async def test_nobody_reads_the_pipes(self):
        s = self.server("--http", "--view-only", "--ip", "127.0.0.1", listen=False)
        on = json.loads(await asyncio.to_thread(s.p.stdout.readline))
        phone = self.phone()
        self.assertEqual(await self.login(phone, pin=on["pin"]), 200)
        slowest, pictures = 0, 0

        async def pings(ws, seconds):
            nonlocal slowest, pictures
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                start = time.monotonic()
                await ws.send_json({"t": "ping", "n": 1})
                while True:
                    m = await asyncio.wait_for(ws.receive(), 5)
                    self.assertIn(m.type, (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY))
                    if m.type is aiohttp.WSMsgType.BINARY:
                        pictures += 1
                        await ws.send_json({"t": "ack"})
                    elif m.json()["t"] == "pong":
                        break
                slowest = max(slowest, time.monotonic() - start)
                await asyncio.sleep(0.02)

        watcher = await self.connect(phone)
        stranger = self.phone("Android", "127.0.0.3")

        async def noise():  # far more than both pipes hold: a new list for stdout and a line for stderr, over and over
            for _ in range(150):
                (await stranger.post(self.url + "/login", json={"key": "wrong"})).release()
                ws = await self.connect(phone)
                await ws.close()

        await asyncio.gather(pings(watcher, 6), noise())
        for _ in range(12):
            s.do({"do": "disconnect", "id": "nobody"})
        self.assertGreater(pictures, 0)
        self.assertLess(slowest, 1)
        s.p.stdout.close()  # and now they break
        s.p.stderr.close()
        await asyncio.gather(pings(watcher, 2), noise())
        self.assertLess(slowest, 1)
        print(f"\n[nobody reads the pipes: slowest answer {slowest * 1000:.0f} ms, {pictures} pictures]", file=sys.stderr)
        s.do({"do": "disconnect_all"})
        self.assertEqual(await self.closed(watcher), 4001)
        s.do({"do": "stop"})
        code, took = await self.ended(s, 6)
        self.assertEqual(code, 0)
        self.assertLess(took, 2.5)

    async def test_with_https(self):
        s = self.server("--view-only", "--ip", "127.0.0.1")
        on = await self.wait(s, "on")
        self.assertEqual(on["url"], f"https://127.0.0.1:{PORT}")
        self.assertTrue((s.folder / "certs" / "server.pem").exists())
        tls = ssl.create_default_context()
        tls.check_hostname, tls.verify_mode = False, ssl.CERT_NONE
        async with self.phone(ssl=tls).get(on["url"] + "/phoneremote-ca.cer") as r:
            self.assertEqual(hashlib.sha256(await r.read()).hexdigest(), on["finger"].lower())
        s.do({"do": "stop"})
        self.assertEqual((await self.ended(s, 5))[0], 0)
        self.nothing_secret(s, on)

    async def fails(self, why, *args, code=1, **more):
        s = self.server(*args, **more)
        m = await self.wait(s, "fail")
        self.assertEqual(set(m), {"t", "why", "text"})
        self.assertEqual((await self.ended(s, 10))[0], code)
        self.assertEqual(m["why"], why, m)
        self.assertEqual([m["t"] for m in s.got], ["fail"])
        self.assertTrue(m["text"])
        self.assertNotIn("\n", m["text"])
        return m["text"]

    async def test_it_says_why_it_cant_start(self):
        view = "--http", "--view-only", "--ip", "127.0.0.1"
        with socket.socket() as taken:
            taken.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            taken.bind(("127.0.0.1", PORT))
            taken.listen()
            self.assertIn(str(PORT), await self.fails("ports", *view))
        await self.fails("no_screen", *view, wants="no_screen")
        self.assertIn("simplejpeg", await self.fails("libraries", *view, wants="library", code=S.NEEDS_SETUP))
        handle, nowhere = tempfile.mkstemp()  # a file where a folder is needed
        os.close(handle)
        self.addCleanup(os.unlink, nowhere)
        await self.fails("cert_read", "--view-only", "--ip", "127.0.0.1", env={"PHONEREMOTE_TEST_CERTS": nowhere})
        await self.fails("other", *view, "--pin", "48210735")  # there is none any more
        await self.fails("other", *view, "--nonsense")

    async def test_another_port(self):
        s = self.server("--http", "--view-only", "--ip", "127.0.0.1", port=False, wants="taken")
        on = await self.wait(s, "on")
        self.assertEqual((on["port"], on["movedFrom"], on["url"]), (8766, 8765, "http://127.0.0.1:8766"))
        async with self.phone().get(self.url + "/api/check") as r:
            self.assertEqual(r.status, 200)

    async def test_without_window_nothing_changes(self):
        s = self.server("--http", "--view-only", "--ip", "127.0.0.1", window=False)
        s.p.stdin.write(b"Yes\r\n")  # the question before the first time
        s.p.stdin.close()  # the .bat's console has nothing to do with it
        end = time.monotonic() + 60
        while b"Capture:" not in b"".join(s.raw):
            self.assertLess(time.monotonic(), end, s.text())
            await asyncio.sleep(0.05)
        said = b"".join(s.raw).decode()
        pin = re.search(r"PIN:   ([0-9]{8})", said).group(1)
        self.assertIn("Close this window to stop", said)
        await asyncio.sleep(1)
        self.assertIsNone(s.p.poll())
        self.assertLess(said.index(S.consent.YES), said.index("PIN:   "), "asked before any code is there")
        self.assertNotIn("MESSAGE", said)
        self.assertEqual(await self.login(self.phone(), pin=pin), 200)
        end = time.monotonic() + 10
        while (b"MESSAGE: " + S.message.CONNECTED.encode()) not in b"".join(s.raw):
            self.assertLess(time.monotonic(), end, "whoever is at the PC isn't told")
            await asyncio.sleep(0.05)
        self.assertTrue(json.loads((s.folder / "certs.agreed.json").read_text())["agreed"])

    async def test_with_the_window_it_wants_to_see_the_yes(self):
        s = self.server("--http", "--view-only", "--ip", "127.0.0.1", agreed=False)
        self.assertEqual((await self.wait(s, "fail"))["why"], "not_agreed")
        self.assertEqual(s.p.wait(20), 1)
        self.assertEqual([m["t"] for m in s.got], ["fail"], "no code, no QR code")
        self.assertFalse((s.folder / "certs").exists())

    async def test_without_window_only_a_yes_turns_it_on(self):
        for said in (b"no\r\n", b"\r\n", b""):
            s = self.server("--http", "--view-only", "--ip", "127.0.0.1", window=False)
            s.p.stdin.write(said)
            s.p.stdin.close()
            self.assertEqual(s.p.wait(60), 0)
            for t in s.threads:
                t.join(5)
            text = b"".join(s.raw).decode()
            self.assertIn("Tether stays off.", text)
            self.assertIn("is a crime in many countries", " ".join(text.split()))
            self.assertNotIn("PIN:", text)
            self.assertFalse((s.folder / "certs.agreed.json").exists() or (s.folder / "certs").exists())

    # ---- a friend's PC: Tether in a folder of its own, with or without the folder Overarch beside it
    async def told(self, apps, *paths):
        """What the Tether in `apps` tells a signed-in phone."""
        shutil.copytree(STAGING, apps / "Tether", ignore=shutil.ignore_patterns("__pycache__", "tests", "tools", "go-live.py"))
        s = self.server("--http", "--ip", "127.0.0.1", code=apps / "Tether", env={"PHONEREMOTE_TEST_OVERARCH": ""})
        on = await self.wait(s, "on")
        phone = self.phone()
        self.assertEqual(await self.login(phone, pin=on["pin"]), 200)
        got = []
        for path in paths:
            async with phone.post(self.url + path, json={}, headers={"Origin": self.url}) as r:
                got.append((r.status, await r.json()))
        s.do({"do": "stop"})
        self.assertEqual((await self.ended(s, 10))[0], 0)
        self.assertNotIn("Traceback", s.text())
        return got

    def apps(self):
        apps = Path(tempfile.mkdtemp(prefix="pr_apps_"))
        self.addCleanup(shutil.rmtree, apps)
        return apps

    async def test_without_overarch_the_server_runs_and_says_there_is_no_taste(self):
        self.assertEqual(await self.told(self.apps(), "/pc/taste/state", "/pc/taste/boards"),
                         [(200, {"on": False}), (404, {"error": "no_taste"})])

    async def test_with_overarch_beside_it_the_boards_are_there(self):
        apps = self.apps()
        helper_into(apps / "Overarch")
        (apps / "Overarch" / "data" / "taste").mkdir(parents=True)
        (state, said), (boards, got) = await self.told(apps, "/pc/taste/state", "/pc/taste/boards")
        self.assertEqual((state, said["on"], said["open"]), (200, True, 0))
        self.assertEqual((boards, got["boards"]), (200, []), got)


class Inside(test_life.Case):
    'Details left out.'

    @classmethod
    def setUpClass(cls):
        test_life.setUpModule()
        cls.addClassCleanup(test_life.PATCHES.clear)
        cls.addClassCleanup(test_life.tearDownModule)

    def setUp(self):
        super().setUp()
        self.sent = []
        pipe = mock.Mock(send=lambda t, **m: self.sent.append({"t": t, **m}))
        for name, value in (("PIPE", pipe), ("WINDOW", None), ("network_name", lambda ip: "Home")):
            p = mock.patch.object(S, name, value)
            p.start()
            self.addCleanup(p.stop)

    async def test_the_network_changes(self):
        net = {"all": ["10.10.10.4"], "wifi": None}
        with mock.patch.object(S, "NETWORK_EVERY", 0.05), \
                mock.patch.object(S, "other_ips", lambda ip: [a for a in net["all"] if a != ip]), \
                mock.patch.object(S, "wifi_ip", lambda: net["wifi"]), \
                mock.patch.object(S, "lan_ip", lambda: net["all"][0] if net["all"] else "127.0.0.1"):
            ip, wrong = S.find_ip()
            S.WINDOW = S.Window(ip, wrong, None, "http", 8765, None, "")
            S.WINDOW.ready()
            await self.until(lambda: len(self.sent) == 2)
            self.assertEqual([m["t"] for m in self.sent], ["on", "net"])
            self.assertEqual(self.sent[1], {"t": "net", "ok": False, "why": "no_wifi", "name": None})
            task = asyncio.create_task(S.watch_network(["10.10.10.4"], ip, None, None, 8765))
            self.addCleanup(task.cancel)
            net.update(all=["10.10.10.4", "192.168.1.5"], wifi="192.168.1.5")
            await self.until(lambda: len(self.sent) == 4)
            self.assertEqual((self.sent[2]["t"], self.sent[2]["url"]), ("codes", "http://192.168.1.5:8765"))
            self.assertEqual(self.sent[3], {"t": "net", "ok": True, "why": "", "name": "Home"})
            net.update(all=[], wifi=None)
            await self.until(lambda: len(self.sent) == 5)
            self.assertEqual(self.sent[4], {"t": "net", "ok": False, "why": "none", "name": None})
            net.update(all=["10.10.10.4", "192.168.1.5"], wifi="192.168.1.5")
            await self.until(lambda: len(self.sent) == 6)
            self.assertEqual(self.sent[5], {"t": "net", "ok": True, "why": "", "name": "Home"})
        self.assertNotIn(S.PIN, self.out.getvalue())
        self.assertNotIn(S.KEY, self.out.getvalue())

    async def test_another_network_than_home(self):
        S.WINDOW = S.Window("10.10.10.4", "", None, "http", 8765, None, "")
        with mock.patch.object(S, "on_home_net", lambda ip: False):
            await S.WINDOW.tell_net()
        self.assertEqual(self.sent, [{"t": "net", "ok": False, "why": "not_home", "name": "Home"}])

    def test_the_log_from_inside_the_log(self):
        """Python may clear an object away while a line is being written, and that may print something itself."""
        outlet = mock.Mock()
        log = S.LogLines(outlet)

        class Text(str):
            def __radd__(self, other):
                log.write("inner\n")
                return other + str(self)
        t = threading.Thread(target=log.write, args=(Text("outer\n"),), daemon=True)
        t.start()
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertEqual(sorted(c.args[0] for c in outlet.put.call_args_list), [b"inner\n", b"outer\n"])

    def test_the_networks_name_is_only_looked_up(self):
        mock.patch.stopall()
        got = []
        t = threading.Thread(target=lambda: got.extend(REAL_NETWORK_NAME(ip) for ip in (S.lan_ip(), "203.0.113.7")))
        t.start()
        t.join(10)
        self.assertEqual(len(got), 2)
        self.assertTrue(got[0] is None or 0 < len(got[0]) <= 80)
        self.assertIsNone(got[1])

    async def client(self, at):
        self.pc.pos = at
        c = S.Client(time.monotonic() + 1000)
        c.ws = mock.Mock(send_json=mock.AsyncMock())
        S.CLIENTS.add(c)
        self.addCleanup(c.close)
        return c

    async def test_a_tap_at_a_place_never_seen_only_brings_the_pointer(self):
        middle = ("move", 1280, 720)
        for b in ("left", "right"):
            with mock.patch.object(S, "UNSEEN", 0.3):
                c = await self.client((-500, 300))  # on the screen to the left; the phone shows the main one
                self.pc.did.clear()
                c.handle({"t": "click", "b": b})
                c.handle({"t": "click", "b": b})  # the second half of a double click
                self.assertEqual(self.pc.did, [middle])
                await asyncio.sleep(0.35)
                c.handle({"t": "click", "b": b})  # now it has been seen there
                self.assertEqual(self.pc.did[1:], [(b, "down"), (b, "up")])

    async def test_a_press_at_a_place_never_seen_is_no_hold(self):
        c = await self.client((-500, 300))
        c.handle({"t": "down", "b": "left"})
        c.handle({"t": "up", "b": "left"})
        await asyncio.sleep(0)
        self.assertEqual(self.pc.did, [("move", 1280, 720)])
        self.assertEqual(c.held, set())
        c.ws.send_json.assert_called_once_with({"t": "released", "b": "left"})

    async def test_other_first_touches_still_count(self):
        c = await self.client((-500, 300))
        c.handle({"t": "click", "b": "left", "x": 0, "y": 0})  # Touch mode: the place is the finger's
        self.assertEqual(self.pc.did, [("move", 0, 0), ("left", "down"), ("left", "up")])
        c = await self.client((100, 100))  # the pointer was in sight all along
        self.pc.did.clear()
        c.handle({"t": "click", "b": "left"})
        self.assertEqual(self.pc.did, [("left", "down"), ("left", "up")])
        c = await self.client((-500, 300))
        self.pc.did.clear()
        c.handle({"t": "rel", "dx": 5, "dy": 0})
        self.assertEqual(self.pc.did, [("move", 1280, 720), ("move", 1285, 720)])


REAL_NETWORK_NAME = S.network_name

if __name__ == "__main__":
    unittest.main()
