"The PC window's Python side, without a window:"
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
import unittest.mock
from contextlib import redirect_stdout
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
STAGING = HERE.parent
sys.path.insert(0, str(STAGING))
from tether import about, clip, winapi  # noqa: E402
from tether import child as ch  # noqa: E402
from tether import consent as co  # noqa: E402
from tether import control as ct  # noqa: E402
from tether import message as msg  # noqa: E402
from tether import window as tw  # noqa: E402
from tether import shellwin, suitewin  # noqa: E402
from tether.selftest import spare_port, wait  # noqa: E402


def no_box(*_):
    raise AssertionError("a test opened a real message box")


tw.message_box = suitewin.StillClosing._show = no_box

HIDDEN = 0x08000000
KIT = Path(os.environ.get("OVERARCH_KIT", "D:/claude/claude app/kit"))  # the suite's shared kit, whose copies the window uses
LOGO_KIT = Path("D:/claude/claude app/kit")

# A server that speaks the pipe of docs/window-design.md, with /login and /ws just good enough for the scripted phone.
# Its first argument may name a way to misbehave.
STAND_IN = r'''
import base64, hashlib, json, os, random, re, socket, struct, subprocess, sys, threading, time
way = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else ""
port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 0
out, lock = sys.stdout.buffer, threading.Lock()
def tell(**m):
    with lock: out.write(json.dumps(m).encode() + b"\n"); out.flush()
def codes():
    global pin
    pin = "%08d" % random.randrange(10 ** 8)
    size = 25
    return dict(pin=pin, digits=8, url="http://127.0.0.1:%d" % (port or 8799), qr=["".join(random.choice("01") for _ in range(size)) for _ in range(size)],
                finger="", port=port or 8799, movedFrom=None, ip="127.0.0.1", viewOnly="--view-only" in sys.argv)
if way == "fail":
    tell(t="fail", why="no_screen", text="No screen here."); sys.exit(1)
if way == "nolib": sys.exit(3)
if way == "early": sys.exit(9)
if way == "slow": time.sleep(60)
if way == "odd": tell(t="on", pin=5); time.sleep(60)
if way == "noise":
    out.write(b"not json 12345678\n" + b"x" * 300000 + b"\n[1]\n" + b'{"t":"phones","list":5}\n{"t":"new thing"}\n\xff\xfe\n'); out.flush()
if way == "grandchild":
    g = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(60)"], stdin=subprocess.DEVNULL, creationflags=0x08000000)
phones, sessions = {}, {}
def show(): tell(t="phones", list=[dict(id=k, name="iPhone", ip="127.0.0.1", since=int(time.time()), watching=True) for k in phones])
def end(which):
    for k in which:
        s, sid = phones.pop(k); sessions.pop(sid, None)
        try: s.sendall(b"\x88\x02" + struct.pack(">H", 4001))
        except ConnectionError: pass
    show(); tell(t="codes", **codes())
def one(s):
    f = s.makefile("rb"); first = f.readline().decode(); head = {}
    while True:
        l = f.readline().decode().strip()
        if not l: break
        k, _, v = l.partition(":"); head[k.lower()] = v.strip()
    if first.startswith("POST /login"):
        right = json.loads(f.read(int(head["content-length"])))["pin"] == pin
        sid = "%030x" % random.getrandbits(120)
        if right: sessions[sid] = 1
        s.sendall(("HTTP/1.1 %s\r\n%sContent-Length: 2\r\nConnection: close\r\n\r\n{}" % ("200 OK" if right else "401 No", "Set-Cookie: s=%s; HttpOnly\r\n" % sid if right else "")).encode()); s.close(); return
    sid = head.get("cookie", "")[2:]
    if sid not in sessions: s.sendall(b"HTTP/1.1 403 No\r\n\r\n"); s.close(); return
    key = base64.b64encode(hashlib.sha1((head["sec-websocket-key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
    s.sendall(("HTTP/1.1 101 Switching\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: %s\r\n\r\n" % key).encode())
    k = "%016x" % random.getrandbits(64); phones[k] = (s, sid); show()
    try:
        while f.read(1): pass
    except ConnectionError: pass
    if phones.pop(k, None): show()
if port:
    l = socket.socket(); l.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1); l.bind(("127.0.0.1", port)); l.listen()
    def serve():
        while True: threading.Thread(target=one, args=(l.accept()[0],), daemon=True).start()
    threading.Thread(target=serve, daemon=True).start()
tell(t="net", ok=False, why="not_home", name="Cafe")
tell(t="on", **codes())
print("PIN: " + pin + " and " + pin + " at http://x/#k=abc-DEF", file=sys.stderr, flush=True)
if way == "crash": time.sleep(0.3); os._exit(7)
if way == "phones":
    tell(t="phones", list=[dict(id="a1", name="iPhone", ip="1.2.3.4", since=5.5, watching=True), dict(id="b2", name="<b>", ip="1.2.3.5", since=6, watching=False)])
if way == "away": tell(t="phones", list=[], away=2, absent=[dict(id="c3", name="iPhone", ip="1.2.3.6", since=7), dict(id="d4", name="iPad", ip="1.2.3.7", since=8)])
if way == "told": tell(t="guard", unread=True, outside="203.0.113.9"); tell(t="guard", unread=1); tell(t="arrived"); tell(t="arrived")
if way == "deaf": time.sleep(60)
for line in sys.stdin.buffer:
    m = json.loads(line); print("got " + json.dumps(m), file=sys.stderr, flush=True)
    if m["do"] == "stop": break
    if m["do"] == "disconnect" and m["id"] in phones: end([m["id"]])
    if m["do"] == "disconnect_all": end(list(phones))
'''


def mock_busy(_a, _b):
    raise PermissionError(13, "in use")


def load_go_live():
    spec = importlib.util.spec_from_file_location("go_live", STAGING / "go-live.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class Temp(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="tetherunit-"))
        self.addCleanup(self.clean)

    def clean(self):
        for _ in range(39):
            shutil.rmtree(self.dir, ignore_errors=True)
            if not self.dir.exists():
                return
            time.sleep(0.1)
        if self.dir.exists():
            shutil.rmtree(self.dir)  # raises what keeps it

    def agreed(self, yes=True):
        """The question before the first time, answered or still open."""
        consent = co.Consent(self.dir / co.FILE)
        self.assertTrue(not yes or consent.agree())
        return consent

    def control(self, way="", *args, agreed=True, **more):
        script = self.dir / "stand_in.py"
        script.write_text(STAND_IN, encoding="utf-8")
        self.pushes, self.logs, self.put, self.came = [], [], [], []
        c = ct.Control(self.dir, lambda: self.pushes.append(c.status), lambda t, s: self.put.append((t, s)) or True,
                       self.agreed(agreed), lambda: self.came.append(c.status), command=[sys.executable, "-B", str(script), *([way] if way else []), *args], folder=self.dir,
                       find=lambda mine: [], log=self.logs.append, **more)
        self.addCleanup(c.close)
        return c

    def on(self, way="", *args, **more):
        c = self.control(way, *args, **more)
        self.assertTrue(c.turn_on())
        self.assertTrue(wait(lambda: c.status == "on", 20), c.state()["fail"])
        return c

    def server_log(self):
        return (self.dir / "server.log").read_text(encoding="utf-8")


class Server(Temp):
    def test_on_and_off(self):
        c = self.on()
        s = c.state()
        self.assertEqual(set(s), {"status", "codes", "net", "phones", "away", "absent", "ask", "guard", "fail", "others", "version", "name"})
        self.assertEqual(set(s["codes"]), {"pin", "digits", "url", "qr", "finger", "port", "movedFrom", "ip", "viewOnly", "newCa"})
        self.assertEqual(s["net"], {"ok": False, "why": "not_home", "name": "Cafe"})
        pids = c.pids()
        self.assertTrue(pids)
        self.assertTrue(c.turn_on(), "a second click is harmless")
        self.assertEqual(c.pids(), pids)
        self.assertTrue(c.turn_off())
        self.assertIsNone(c.state()["codes"])
        self.assertTrue(wait(lambda: c.status == "off", 6))
        self.assertIsNone(c.state()["fail"])
        self.assertFalse(any(winapi.alive(p) for p in pids))
        self.assertEqual([x for i, x in enumerate(self.pushes) if i == 0 or self.pushes[i - 1] != x],
                         ["starting", "on", "stopping", "off"])
        self.assertIn('got {"do": "stop"}', self.server_log())
        self.assertEqual(self.logs, [])

    def test_codes_stay_out_of_the_log(self):
        c = self.on()
        pin = c.state()["codes"]["pin"]
        self.assertTrue(wait(lambda: "#k=" in self.server_log(), 5))
        self.assertNotIn(pin, self.server_log())
        self.assertNotIn("abc-DEF", self.server_log())
        self.assertNotIn(pin, repr(vars(c.child)))

    def test_a_pin_the_pipe_has_not_named_yet(self):
        clean = ch.ServerLog(self.dir / "server.log").clean
        self.assertEqual(clean("code 12345678, 192.168.1.20:8765, 1766600000"), "code (hidden), 192.168.1.20:8765, 1766600000")

    def test_noise_on_the_pipe(self):
        c = self.on("noise")
        self.assertEqual(c.state()["phones"], [])
        self.assertIn("isn't a message", self.server_log())
        self.assertNotIn("12345678", self.server_log())

    def test_reasons(self):
        for way, why, text in (("fail", "no_screen", "No screen here."), ("nolib", "libraries", "Start PhoneRemote.bat"),
                               ("early", "other", "Turn it on again")):
            with self.subTest(way):
                c = self.control(way)
                c.turn_on()
                self.assertTrue(wait(lambda: c.status == "off", 15))
                self.assertEqual(c.state()["fail"]["why"], why)
                self.assertIn(text, c.state()["fail"]["text"])

    def test_crash_while_on(self):
        c = self.on("crash")
        self.assertTrue(wait(lambda: c.status == "off", 6))
        s = c.state()
        self.assertEqual((s["codes"], s["phones"], s["fail"]["why"]), (None, [], "other"))
        time.sleep(0.5)
        self.assertEqual(c.status, "off", "never started again by itself")
        self.assertTrue(c.turn_on())
        self.assertIsNone(c.state()["fail"])

    def test_too_slow(self):
        c = self.control("slow", start_seconds=1, stop_seconds=0.5)
        c.turn_on()
        self.assertTrue(wait(lambda: c.status == "off", 10))
        self.assertIn("too long", c.state()["fail"]["text"])
        self.assertEqual(c.pids(), set())

    def test_parts_that_dont_fit(self):
        c = self.control("odd", stop_seconds=0.5)
        c.turn_on()
        self.assertTrue(wait(lambda: c.status == "off", 10))
        self.assertIn("don't fit", c.state()["fail"]["text"])

    def test_off_while_starting(self):
        c = self.control("slow", stop_seconds=0.5)
        c.turn_on()
        c.turn_off()
        self.assertTrue(wait(lambda: c.status == "off", 10))
        self.assertIsNone(c.state()["fail"])
        self.assertTrue(c.turn_on())
        self.assertTrue(wait(lambda: c.pids(), 5))
        c.turn_off()
        self.assertTrue(wait(lambda: c.status == "off" and not c.pids(), 10))

    def test_deaf_server_is_ended(self):
        c = self.on("deaf", stop_seconds=0.7)
        pids = c.pids()
        began = time.monotonic()
        c.close()
        self.assertLess(time.monotonic() - began, 4)
        self.assertEqual(c.status, "off")
        self.assertFalse(any(winapi.alive(p) for p in pids))
        self.assertFalse(c.turn_on(), "nothing starts once the window closes")

    def test_nothing_it_started_stays(self):
        c = self.on("grandchild")
        pids = c.pids()
        self.assertGreaterEqual(len(pids), 2)
        c.close()
        self.assertTrue(wait(lambda: not any(winapi.alive(p) for p in pids), 3))

    def test_phones_and_copy(self):
        c = self.on("phones")
        self.assertTrue(wait(lambda: len(c.state()["phones"]) == 2, 5))
        self.assertEqual(c.state()["phones"][1]["name"], "Browser", "an unknown kind isn't shown as it came")
        self.assertFalse(c.disconnect("zz"))
        self.assertTrue(c.disconnect("a1"))
        self.assertTrue(c.disconnect_all())
        self.assertTrue(wait(lambda: '"disconnect_all"' in self.server_log(), 5))
        self.assertIn('got {"do": "disconnect", "id": "a1"}', self.server_log())
        self.assertNotIn("zz", self.server_log())
        codes = c.state()["codes"]
        self.assertTrue(c.copy("pin") and c.copy("address"))
        self.assertEqual(self.put, [(codes["pin"], True), (codes["url"], False)])
        c.close()
        self.assertFalse(c.copy("pin"))

    def test_phones_that_are_away_can_be_signed_out(self):
        c = self.on()
        self.assertFalse(c.disconnect_all(), "nobody is signed in")
        c.close()
        c = self.on("away")
        self.assertTrue(wait(lambda: c.state()["away"] == 2, 5))
        self.assertEqual(c.state()["phones"], [])
        self.assertEqual([(p["id"], p["name"], p["ip"], p["since"]) for p in c.state()["absent"]],
                         [("c3", "iPhone", "1.2.3.6", 7), ("d4", "iPad", "1.2.3.7", 8)])
        self.assertTrue(c.disconnect("c3"), "one of them alone")
        self.assertFalse(c.disconnect("zz"))
        self.assertTrue(wait(lambda: '{"do": "disconnect", "id": "c3"}' in self.server_log(), 5))
        self.assertTrue(c.disconnect_all())
        self.assertTrue(wait(lambda: '"disconnect_all"' in self.server_log(), 5))
        c.close()
        self.assertEqual((c.state()["away"], c.state()["absent"]), (0, []))

    def test_what_the_server_says_about_who_comes(self):
        c = self.on("told")
        self.assertTrue(wait(lambda: len(self.came) == 2, 5), "each arrival is passed on")
        self.assertEqual(c.state()["guard"], {"unread": True, "outside": "203.0.113.9"})
        self.assertTrue(wait(lambda: "\"guard\" message couldn't be used" in self.server_log(), 5))
        c.close()
        self.assertIsNone(c.state()["guard"])

    def test_before_the_first_time_it_asks_and_makes_no_code(self):
        c = self.control(agreed=False)
        self.assertFalse(c.agree(), "nobody has asked anything")
        for _ in range(2):
            self.assertFalse(c.turn_on())
            self.assertEqual((c.status, c.state()["ask"], c.state()["codes"], c.pids()), ("off", True, None, set()))
        self.assertFalse((self.dir / "server.log").exists(), "no server was started")
        self.assertTrue(c.decline())
        self.assertFalse(c.state()["ask"] or c.agree())
        self.assertFalse(c.turn_on(), "a no is no yes the next time")
        with unittest.mock.patch.object(co.os, "replace", side_effect=PermissionError):
            self.assertFalse(c.agree(), "an answer that can't be kept doesn't count")
        self.assertEqual((c.status, c.state()["ask"]), ("off", True))
        self.assertTrue(c.agree())
        self.assertTrue(wait(lambda: c.status == "on", 20))
        self.assertFalse(c.state()["ask"])
        c.turn_off()
        self.assertTrue(wait(lambda: c.status == "off", 6))
        self.assertTrue(c.turn_on(), "asked once, not again")

    def test_the_server_is_told_where_the_yes_is(self):
        """It wants to see the yes itself, and nothing else of the window's goes on its command line."""
        c = self.control()
        c.command = None
        with unittest.mock.patch.object(ct.ch, "python", lambda _folder: Path("py.exe")), \
                unittest.mock.patch.object(ct.ch, "Child", side_effect=OSError) as start:
            c.turn_on()
            self.assertTrue(wait(lambda: c.status == "off", 10))
        self.assertEqual(start.call_args[0][0], ["py.exe", str(self.dir / "server.py"), "--window", "--agreed", str(c.consent.path)])
        self.assertIn("first question", ct.WHY["not_agreed"])

    def test_no_python_folder(self):
        c = self.control()
        c.command = None
        c.turn_on()
        self.assertTrue(wait(lambda: c.status == "off", 5))
        self.assertEqual(c.state()["fail"]["why"], "libraries")

    def test_start_that_fails(self):
        c = self.control()
        c.command = [str(self.dir / "none.exe")]
        c.turn_on()
        self.assertTrue(wait(lambda: c.status == "off", 5))
        self.assertIn("couldn't be started", c.state()["fail"]["text"])

    def test_owner_killed(self):
        """The process that has the job is killed: the server ends by itself, and what it started ends with it."""
        code = (f"import sys,time;sys.path.insert(0,{str(STAGING)!r});from tether import child;from pathlib import Path;"
                f"c=child.Child([sys.executable,'-B',{str(self.dir / 's.py')!r},'grandchild'],Path({str(self.dir)!r}),"
                "lambda m:print(*c.pids(),flush=True) if m['t']=='on' else None,lambda t:None,lambda n:None);time.sleep(60)")
        (self.dir / "s.py").write_text(STAND_IN, encoding="utf-8")
        p = subprocess.Popen([sys.executable, "-B", "-c", code], stdout=subprocess.PIPE, text=True, creationflags=HIDDEN)
        pids = [int(x) for x in p.stdout.readline().split()]
        self.assertTrue(len(pids) > 1 and all(winapi.alive(x) for x in pids))
        p.kill()
        p.wait(5)
        p.stdout.close()
        self.assertTrue(wait(lambda: not any(winapi.alive(x) for x in pids), 5))

    def test_closing_during_the_start(self):
        """close() while a start looks around, or is just making the process: afterwards nothing is left and nothing comes."""
        made, real = [], ch.Child

        class Slow(real):
            def __init__(self, *a):
                super().__init__(*a)
                made.append(self)
                time.sleep(0.3)
        ch.Child = Slow
        try:
            for looks, then in ((0.5, 0), (0, 0.15)):
                with self.subTest(looks=looks):
                    del made[:]
                    c = self.control()
                    c.find = lambda mine: time.sleep(looks) or []
                    c.turn_on()
                    time.sleep(0.1 + then)
                    c.close()
                    self.assertEqual((c.status, c.pids()), ("off", set()))
                    self.assertEqual(len(made), 0 if looks else 1)
                    self.assertTrue(all(m.gone.is_set() for m in made))
                    time.sleep(0.3)
                    self.assertEqual(len(made), 0 if looks else 1)
        finally:
            ch.Child = real

    def test_in_the_job_from_the_start(self):
        """Its arguments, folder, variables and pipes arrive, and its exit code comes back."""
        job, folder = winapi.Job(), self.dir / "a b\u0151"
        folder.mkdir()
        self.addCleanup(job.close)
        code = ("import os,sys;sys.stdout.buffer.write(ascii([sys.argv[1:],os.getcwd()[-3:],os.environ['X'],"
                "sys.stdin.readline()]).encode());sys.stderr.write('e');sys.exit(3)")
        args = ['say "hi" \\', "", "a b"]
        p = winapi.Process([sys.executable, "-c", code, *args], str(folder), {**os.environ, "X": "\u0151="}, job)
        self.assertEqual(job.pids(), {p.pid})
        p.stdin.write(b"in\n")
        p.stdin.close()
        self.assertEqual(p.stdout.read().decode(), ascii([args, "a b\u0151"[-3:], "\u0151=", "in\n"]))
        self.assertEqual((p.stderr.read(), p.wait()), (b"e", 3))
        p.stdout.close()
        p.stderr.close()

    def test_the_same_port_again(self):
        """Waits while the last server's process still has the port, never for another program's."""
        real, asked = winapi.listeners, []
        winapi.listeners = lambda a, b: asked.append(a) or ({a: 7} if len(asked) < 4 else {})
        try:
            ch.wait_for_port(8765, {7, 8})
            self.assertEqual(len(asked), 4)
            del asked[:]
            ch.wait_for_port(8765, {9})
            self.assertEqual(len(asked), 1)
            ch.wait_for_port(0, set())
        finally:
            winapi.listeners = real

    def test_an_api_error_isnt_nobody(self):
        table = unittest.mock.Mock()
        table.GetExtendedTcpTable.return_value = 87
        with unittest.mock.patch.object(winapi, "_ip", table):
            with self.assertRaises(OSError):
                winapi.listeners(1, 65535)
            c = self.control()
            c.find = lambda mine: ch.others(mine)
            c.look()
            c._start()  # the port it had can't be looked at: said, and it starts all the same
        try:
            self.assertIn("looking for other servers failed: OSError", self.logs)
        finally:
            c.turn_off()

    def test_log_starts_over(self):
        log = ch.ServerLog(self.dir / "server.log")
        for _ in range(25):
            log.add("x" * 50_000)
            self.assertLessEqual((self.dir / "server.log").stat().st_size, ch.LOG_CAP)
        self.assertLess((self.dir / "server.log").stat().st_size, 400_000)

    def test_environment(self):
        os.environ["PHONEREMOTE_SETUP"] = os.environ["WEBVIEW2_X"] = "1"
        try:
            e = ch.environment()
        finally:
            del os.environ["PHONEREMOTE_SETUP"], os.environ["WEBVIEW2_X"]
        self.assertFalse([k for k in e if k.startswith(("PHONEREMOTE_", "WEBVIEW2_"))])
        self.assertIn("SYSTEMROOT", {k.upper() for k in e})


class Others(Temp):
    def test_which_servers_are_phoneremote(self):
        py = r"C:\Python310\python.exe"
        yes = [([".venv\\Scripts\\python.exe", "server.py"], "D:\\claude\\PhoneRemote\\", py),
               (["python", "server.py", "--port", "8766"], "D:\\claude\\PhoneRemote\\rebuild\\", py),
               (["python", r"E:\stuff\PhoneRemote\server.py"], "C:\\", py)]
        no = [(["python", "server.py"], "D:\\claude\\another project\\", py), (["python"], "D:\\claude\\PhoneRemote\\", py),
              (["node", "server.py"], "D:\\claude\\PhoneRemote\\", r"C:\node.exe"),
              (["python", "x.py"], "D:\\claude\\PhoneRemote\\", py),
              (["python", "server.py"], "D:\\claude\\PhoneRemoteOther\\", py)]
        for want, cases in ((True, yes), (False, no)):
            for argv, folder, exe in cases:
                with self.subTest(argv=argv, folder=folder):
                    self.assertIs(ch.is_phoneremote({"argv": argv, "folder": folder, "exe": exe}), want)
        p = {"argv": ["x", "server.py"], "folder": "", "exe": py}
        self.assertTrue(ch.is_phoneremote(p, {"exe": r"D:\claude\PhoneRemote\.venv\Scripts\python.exe"}))
        self.assertFalse(ch.is_phoneremote(p, None))

    def test_found_for_real_and_left_alone(self):
        folder = self.dir / "PhoneRemote" / "rebuild"
        folder.mkdir(parents=True)
        (folder / "server.py").write_text(STAND_IN, encoding="utf-8")
        port = spare_port()
        p = subprocess.Popen([sys.executable, "-B", "server.py", "--port", str(port)], cwd=folder, stdin=subprocess.PIPE,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=HIDDEN)
        try:
            self.assertTrue(wait(lambda: port in winapi.listeners(port, port), 10))
            self.assertEqual(ch.others(set(), (port, port)), [{"port": port}])
            mine = {p.pid, winapi.listeners(port, port)[port]}  # two in a .venv, whose python.exe only starts the real one
            self.assertEqual(ch.others(mine, (port, port)), [], "this window's own isn't another one")
            self.assertIsNone(p.poll())
        finally:
            p.stdin.close()
            p.wait(10)

    def test_look(self):
        c = self.control()
        c.find = lambda mine: [{"port": 8765}]
        c.look()
        c.look()
        self.assertEqual((c.state()["others"], len(self.pushes)), ([{"port": 8765}], 1))


class Bridge(unittest.TestCase):
    def test_fixed_list(self):
        allowed = object.__new__(tw.Window).allowed
        ok = lambda _me, name, args: allowed(name, args)
        for name in ("state", "turn_on", "turn_off", "disconnect_all", "win_state", "win_min", "win_zoom", "win_fullscreen",
                     "win_close", "quit"):
            self.assertTrue(ok(None, name, []))
            self.assertFalse(ok(None, name, ["x"]))
        for name, good, bad in (("disconnect", ["a1", "x-_9"], ["", "a b", "a" * 65, "a\n", 5, None]),
                                ("copy", ["pin", "address"], ["qr", "", 1]), ("win_theme", ["dark", "light"], ["blue", 1, None, ["dark"]]),
                                ("win_motion", [True, False], ["true", 1, 0, None]),
                                ("win_drag", ["move", "n"], ["s", 2])):
            for a in good:
                self.assertTrue(ok(None, name, [a]), (name, a))
            for a in bad:
                self.assertFalse(ok(None, name, [a]), (name, a))
            self.assertFalse(ok(None, name, []))
        self.assertTrue(ok(None, "win_frame", [400, 760, True]))
        for a in ([400, 760], [400, -1, True], [400.5, 760, True], [True, 760, True], [400, 760, 1], [400, 760, True, 1], []):
            self.assertFalse(ok(None, "win_frame", a), a)
        for name in ("_me", "_win", "_do", "__init__", "state.x", "close", "theme", "look_save", "win_post", "win_allowed", "pywebviewStateUpdate", ""):
            self.assertFalse(ok(None, name, []))
        self.assertFalse(ok(None, "state", {}))

    def test_what_decides_keeps_its_order(self):
        order = object.__new__(tw.Window).in_order
        self.assertEqual({n for n in dir(tw.Api) if not n.startswith("_") and order(n, [])}, {"turn_on", "turn_off", "copy", "agree", "decline"})

    def test_every_action_exists(self):
        api = {n for n in dir(tw.Api) if not n.startswith("_")}
        self.assertEqual(api, {"state", "turn_on", "turn_off", "disconnect", "disconnect_all", "copy", "quit", "agree", "decline", "open_folder",
                               "win_state", "win_frame", "win_theme", "win_motion", "win_min", "win_zoom", "win_fullscreen",
                               "win_close", "win_drag"})

    def test_page_text(self):
        for f in ("index.html", "tether.css", "tether.js"):
            self.assertTrue((tw.PAGE / f).is_file(), f)
        text = tw.build_page("light", {"name": "</script><b>"})
        self.assertNotRegex(text, r"/\*(SUITE_\w+|CSS|DATA|EXTRA)\*/|class=\"THEME")
        self.assertNotIn("</script><b>", text)
        self.assertIn('class="light"', text)
        self.assertIn('class="light oa-reduced"', tw.build_page("light oa-reduced", None))
        self.assertIn("/*JS*/", tw.build_page("dark", {"name": "/*JS*/"}), "what is put in isn't looked at again")
        self.assertNotRegex(text, r'(?i)<(link|script)[^>]+(href|src)=')

    def test_codes_are_checked(self):
        good = {"pin": "12", "digits": 8, "url": "https://1.2.3.4:8765", "qr": ["01" * 10 + "1"] * 21, "finger": "AB", "port": 8765,
                "movedFrom": None, "ip": "1.2.3.4", "viewOnly": False, "newCa": True}
        self.assertEqual(ct.read_codes(good), good)
        for k, v in (("pin", 5), ("pin", ""), ("url", "https://1.2.3.4/#k=x"), ("url", "javascript:1"), ("qr", ["012"] * 21),
                     ("qr", ["0" * 20] * 21), ("qr", "0"), ("port", 0), ("port", True), ("movedFrom", "x"), ("digits", None)):
            with self.subTest(k=k, v=v), self.assertRaises(ValueError):
                ct.read_codes({**good, k: v})

    def test_question(self):
        self.assertEqual(tw.ask_text(["iPhone"]), "Your iPhone is connected. Turn off and close?")
        self.assertEqual(tw.ask_text(["iPhone", "iPad"]), "2 phones are connected. Turn off and close?")


class Kit(unittest.TestCase):
    def test_copies_are_the_kits(self):
        r = subprocess.run([sys.executable, "-B", str(KIT / "sync.py"), str(STAGING), "--check"], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, creationflags=HIDDEN)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_bar_logo_is_the_family_one(self):
        r = subprocess.run([sys.executable, "-B", str(LOGO_KIT / "logo.py"), str(LOGO_KIT.parent / "logo" / "family" / "tether" / "svg"), "tether"],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL, creationflags=HIDDEN)
        self.assertIn('class="wlogo"', r.stdout)
        self.assertIn(f'<span class="wtitle">{r.stdout.strip()}</span>', (tw.PAGE / "index.html").read_text(encoding="utf-8"))


class Silent(Temp):
    """No check is ever heard."""

    def flags(self, silent, **more):
        """What a window would start its program with. It is not started."""
        args = []

        def stop(a, **_more):
            args.extend(a)
            raise InterruptedError
        with unittest.mock.patch.dict(os.environ), unittest.mock.patch.object(subprocess, "Popen", stop), \
                unittest.mock.patch.object(shellwin, "runtime", lambda test=False: self.dir / "none.exe"):
            os.environ.pop("TESTS_SILENT", None)
            if silent:
                os.environ["TESTS_SILENT"] = "1"
            me = tw.Window(self.dir, **more)
            with self.assertRaises(InterruptedError):
                shellwin.Shell(log=me.log).open({"hidden": me.hidden}, self.dir / ".window", me.app_id)
        return args[1:]

    def test_the_window_program_of_a_check_is_mute(self):
        'Details left out.'
        folder = f"--user-data-dir={(self.dir / '.window').resolve()}"
        self.assertEqual(self.flags(False), [folder, f"--shell-name={tw.APP_ID}"])
        self.assertEqual(self.flags(False, hidden=True)[2:], ["--mute-audio"])
        self.assertEqual(self.flags(True)[2:], ["--mute-audio"])

    def test_every_browser_of_a_check_is_mute(self):
        kit = Path("D:/claude/claude app/kit/check/cdp.mjs")
        starts = 0
        for f in (*sorted((STAGING / "tests").glob("*.mjs")), *sorted((STAGING / "tools").glob("*.mjs")), kit):
            for line in f.read_text(encoding="utf-8").splitlines():
                if "spawn(" in line:
                    starts += 1
                    self.assertIn("'--mute-audio'", line, f.name)
        self.assertEqual(starts, 2, "a browser is started in a way this test doesn't know")


class Look(Temp):
    def test_a_saved_theme_is_kept(self):
        for kept, look in (({}, "dark"), ({"theme": "light"}, "light"), ({"theme": "x"}, "dark"),
                           ({"theme": "light", "reduce_motion": True}, "light oa-reduced")):
            with self.subTest(kept=kept):
                (self.dir / "settings.json").write_text(json.dumps(kept), encoding="utf-8")
                me = tw.Window(self.dir, hidden=True)
                self.assertEqual(me.look_class(), look)
                self.assertIn(f'class="{look}"', me.page())
        me = tw.Window(self.dir, hidden=True)
        me.look_save(reduce_motion=False)
        self.assertEqual(json.loads((self.dir / "settings.json").read_text(encoding="utf-8")), {"theme": "light", "reduce_motion": False})


class Closing(Temp):
    """Closing with a phone connected, and a window whose program ends by itself. No window exists here."""

    def setUp(self):
        super().setUp()
        self.boxes, self.asked = [], []
        self.real = tw.message_box
        tw.message_box = self.boxes.append
        self.me = me = tw.Window(self.dir, find=lambda mine: [])  # not hidden: that one shows no box
        me.first = lambda: True
        me.in_sight = lambda: self.asked.append("forward")

    def tearDown(self):
        tw.message_box = self.real
        super().tearDown()

    def phone(self, page, owner=None):
        'A phone is connected; page:'
        self.me.control.status = "on"
        self.me.control.phones = [{"id": "a", "name": "iPhone", "ip": "", "since": 1, "watching": False}]
        self.me._ask_page = lambda names: self.asked.append(("page", names)) or page
        self.me.question = lambda text: self.asked.append(("box", text)) or owner

    def test_off_closes_at_once(self):
        self.assertIs(self.me.on_close(), True)
        self.assertTrue(self.me.going and self.me.control.shut)
        self.assertFalse(self.me.control.turn_on(), "a late click can't start a server any more")
        self.assertEqual(self.asked, [])

    def test_the_page_asks(self):
        self.phone(page=True)
        self.assertIs(self.me.on_close(), False)
        self.assertEqual(self.asked, ["forward", ("page", ["iPhone"])])
        self.assertEqual((self.me.going, self.me.control.status), (False, "on"))

    def test_the_owner_says_no(self):
        self.phone(page=False, owner=False)
        self.assertIs(self.me.on_close(), False)
        self.assertEqual(self.asked[-1], ("box", tw.ask_text(["iPhone"])))
        self.assertEqual((self.me.going, self.me.control.shut, self.me.control.status), (False, False, "on"))

    def test_the_owner_says_yes(self):
        self.phone(page=False, owner=True)
        order = []
        self.me.control.close = lambda *a: order.append(self.me.going)
        self.assertIs(self.me.on_close(), True)
        self.assertEqual((order, self.me.going), ([False], True), "the server goes first")

    def test_signing_out_asks_nothing(self):
        self.phone(page=True)
        closed = []
        self.me.control.close = lambda *a: closed.append(a)
        self.me.signing_out()
        self.assertIs(self.me.on_close(), True)
        self.assertEqual((closed, self.asked), ([(2.5,)], []))

    def run_with(self, lost):
        def shown(_api, **_k):
            if lost:
                self.me.lost = True
                self.me.window_lost("no answer")
            else:
                self.me.on_close()
        self.me.show_window = shown
        self.assertEqual(self.me.run(), 0)
        p = self.dir / "app.log"
        self.assertTrue(self.me.control.shut)
        return p.read_text(encoding="utf-8") if p.is_file() else ""

    def test_a_lost_window_is_said_once(self):
        self.assertIn("the window is gone: no answer", self.run_with(True))
        self.assertEqual(len(self.boxes), 1)

    def test_a_lost_window_takes_its_server_along_at_once(self):
        """Not only when what is left of the window program is cleared away, and without holding up the kit's thread."""
        gone, hold = tw.threading.Event(), tw.threading.Event()
        self.me.control.close = lambda *a: (hold.wait(5), gone.set())
        t0 = time.monotonic()
        self.me.window_lost("no answer")
        self.assertLess(time.monotonic() - t0, 1)
        hold.set()
        self.assertTrue(gone.wait(5))

    def test_a_closed_one_is_not(self):
        self.assertEqual((self.run_with(False), self.boxes), ("", []))

    def test_states_go_out_only_while_there_is_a_page(self):
        class Shell:
            sent = []

            def post(self, do, **kw):
                self.sent.append((do, kw["code"]))
        me = self.me
        me.shell = Shell()
        me.push()
        self.assertEqual(Shell.sent, [], "before the page is there")
        me.window_event({"ev": "loaded"})
        self.assertEqual(len(Shell.sent), 1)
        self.assertEqual(json.loads(Shell.sent[0][1].split(".show(", 1)[1].rsplit(");0", 1)[0]), me.control.state())
        me.closed.set()
        me.push()
        self.assertEqual(len(Shell.sent), 1)


class Beside(Temp):
    """The icon beside the clock, Quit and the start with Windows. No window and no icon exist here."""

    def setUp(self):
        super().setUp()
        self.me = me = tw.Window(self.dir, hidden=True, find=lambda mine: [])
        self.did = did = []
        self.put = put = []

        class More:
            tray, away = True, True

            def put(self, tip=None, icon=None):
                put.append((tip, Path(icon).relative_to(about.ROOT).as_posix()))
                return True

        class Shell:
            def post(self, do, **kw):
                did.append((do, kw.get("code", "")))
        me.more, me.shell = More(), Shell()
        me.forward = lambda: did.append("forward")
        self.phone = {"id": "a1", "name": "iPhone", "ip": "192.168.1.31", "since": 1, "watching": True}

    def tearDown(self):
        self.me.closed.set()
        self.me.icon_due.set()
        super().tearDown()

    def state(self, status="on", **more):
        c = self.me.control
        c.status = status
        c.codes = {"pin": "48210735", "url": "https://192.168.1.24:8765/#k=TESTkey"} if status == "on" else None
        c.net = {"ok": True, "why": "", "name": "Home"} if status == "on" else None
        c.phones, c.away, c.fail = more.get("phones", []), more.get("away", 0), more.get("fail")
        if "net" in more:
            c.net = more["net"]
        return self.me.control.state()

    def test_what_it_says(self):
        none, cable = ({"ok": False, "why": w, "name": None} for w in ("none", "no_wifi"))
        pad, web = {**self.phone, "id": "b"}, {**self.phone, "name": "Browser"}
        for s, late, say in ((self.state("off"), False, "Tether is off"), (self.state("starting"), False, "Tether is starting"),
                             (self.state("stopping"), False, "Tether is turning off"),
                             (self.state("off", fail={"why": "ports", "text": ""}), False, "Tether is off because of a problem. Click to see it."),
                             (self.state(), True, "Tether is on, no phone connected"),
                             (self.state(phones=[self.phone]), True, "Tether: your iPhone is connected"),
                             (self.state(phones=[self.phone, pad]), False, "Tether: 2 phones are connected"),
                             (self.state(phones=[web]), False, "Tether: a browser is connected"),
                             (self.state(net=none), False, "Tether is on and waits for this PC's Wi-Fi"),
                             (self.state(net=none), True, "Tether is on, but this PC has no network. It keeps looking."),
                             (self.state(net=cable), True, "Tether is on, but this PC isn't on Wi-Fi. It keeps looking."),
                             (self.state(net=cable, phones=[self.phone]), True, "Tether: your iPhone is connected"),
                             (self.state(net={"ok": False, "why": "not_home", "name": "x"}), False,
                              "Tether is on, but your phone may not reach this PC. Click to see why.")):
            self.assertEqual(tw.icon_text(s, late), say)
            self.assertLess(len(say), 120, "Windows cuts it")

    def test_a_connected_phone_shows_while_put_away(self):
        self.state()
        self.me.ready.set()
        real, tw.LOOK_EVERY = tw.LOOK_EVERY, 60
        try:
            threading.Thread(target=self.me.watch_icon, daemon=True).start()
            self.me.push()
            self.assertTrue(wait(lambda: self.put == [("Tether is on, no phone connected", about.ICON)], 5), self.put)
            self.state(phones=[self.phone])
            self.me.push()
            self.assertTrue(wait(lambda: len(self.put) == 2, 5))
            self.assertEqual(self.put[-1], ("Tether: your iPhone is connected", about.ICON_PHONE))
            self.me.push()
            self.state()
            self.me.push()
            self.assertTrue(wait(lambda: self.put[-1][1] == about.ICON, 5))
            self.assertEqual(len(self.put), 3, "only what changed goes out")
        finally:
            tw.LOOK_EVERY = real
        self.assertNotEqual((about.ROOT / about.ICON).read_bytes(), (about.ROOT / about.ICON_PHONE).read_bytes())

    def test_no_code_in_the_icon_or_its_menu(self):
        s = self.state(phones=[self.phone], away=1)
        text = tw.icon_text(s) + json.dumps(self.me.tray_menu())
        for secret in ("4821", "0735", "TESTkey", "192.168"):
            self.assertNotIn(secret, text)

    def test_menu(self):
        ids = lambda: [r["id"] for r in self.me.tray_menu()]
        self.state("off")
        self.assertEqual(ids(), ["state", "qr", "on"])
        self.assertTrue(self.me.tray_menu()[0]["off"], "only to read")
        self.state()
        self.assertEqual(ids(), ["state", "qr", "off"])
        self.state(away=1)
        self.assertEqual(ids(), ["state", "qr", "off", "all"])
        self.assertEqual(self.me.tray_menu()[-1]["text"], "Disconnect all, also those away")
        self.state(phones=[self.phone])
        self.assertEqual(self.me.tray_menu()[-1]["text"], "Disconnect all")

    def test_clicks(self):
        c = self.me.control
        for name in ("turn_on", "turn_off", "disconnect_all"):
            setattr(c, name, lambda name=name: self.did.append(name))
        for item, want in (("on", ["turn_on"]), ("off", ["turn_off"]), ("all", ["disconnect_all"]), ("state", []), ("x", []),
                           ("qr", ["turn_on", "forward", ("js", "window.tether&&window.tether.codes();0")])):
            self.did.clear()
            self.me.tray_click(item)
            self.assertEqual(self.did, want, item)

    def test_the_question_waits_in_the_window(self):
        """Turned on from the icon, or by Windows, before anybody has answered: nothing starts, and the icon says why."""
        self.assertEqual(self.me.control.consent.folders, ())
        for item in ("on", "qr"):
            self.did.clear()
            self.me.tray_click(item)
            self.assertEqual(self.did[0], "forward")
            self.assertEqual((self.me.control.status, self.me.control.ask), ("off", True))
        self.assertEqual(tw.icon_text(self.me.control.state()), "Tether is off until you have answered a question. Click to see it.")
        self.did.clear()
        self.me.started_quietly()
        self.assertEqual((self.me.control.status, self.me.told, self.did), ("off", [], []))

    def test_windows_messages(self):
        """Each phone that comes, and the start with Windows; not a start by hand."""
        c = self.me.control
        c.arrived()
        self.assertEqual(self.me.told, ["A phone is connected to this PC."])
        c.turn_on = lambda: self.state("on") and True
        self.me.started_quietly()
        self.assertEqual(self.me.told[1:], ["Tether is on. Phones with your code can see and control this PC."])
        self.me.tray_click("on")
        self.assertEqual(len(self.me.told), 2)
        shown = []
        self.me.hidden, self.me.messages.show = False, shown.append
        c.arrived()
        self.assertEqual(shown, [msg.CONNECTED], "the real window hands it to Windows")
        self.assertEqual(self.me.messages.click.__func__, tw.Window.forward, "a click on it brings the window")

    def test_quit_asks_nothing_and_leaves_no_server(self):
        self.state(phones=[self.phone])
        order = []
        self.me._ask_page = self.me.question = lambda *_: self.fail("Quit doesn't ask")

        def close(*_):
            order.append("server")
            self.me.control.status = "off"
        self.me.control.close = close
        self.me.shell.post = lambda do, **kw: order.append(do)
        self.me.quit()
        self.assertEqual(order[0], "server")
        self.assertIs(self.me.on_close(), True)

    def test_a_quiet_start_turns_on_and_tries_again_only_after_a_problem(self):
        c, tries = self.me.control, []

        def turn_on(fails):
            def f():
                tries.append(1)
                bad = len(tries) <= fails
                self.state("off" if bad else "on", fail={"why": "no_screen", "text": ""} if bad else None)
                return True
            return f
        real, tw.AGAIN_SECONDS = tw.AGAIN_SECONDS, 0.01
        try:
            for fails, want in ((0, 1), (2, 3)):
                tries.clear()
                c.turn_on = turn_on(fails)
                self.me.started_quietly()
                self.assertEqual((len(tries), c.status), (want, "on"))
            wait_was, tw.WAIT_SECONDS = tw.WAIT_SECONDS, 0.2
            try:
                tries.clear()
                c.turn_on = turn_on(10**6)
                t0 = time.monotonic()
                self.me.started_quietly()
                self.assertTrue(1 < len(tries) and time.monotonic() - t0 < 5, "it gives up, and the icon says so")
            finally:
                tw.WAIT_SECONDS = wait_was
        finally:
            tw.AGAIN_SECONDS = real

    def test_the_owner_is_quicker(self):
        """Turned off by hand between two tries: it stays off."""
        c, tries = self.me.control, []

        def turn_on():
            tries.append(1)
            self.state("off", fail={"why": "ports", "text": ""})
            threading.Timer(0.05, lambda: self.state("off")).start()
            return True
        c.turn_on = turn_on
        real, tw.AGAIN_SECONDS = tw.AGAIN_SECONDS, 0.4
        try:
            self.me.started_quietly()
        finally:
            tw.AGAIN_SECONDS = real
        self.assertEqual(len(tries), 1)

    def test_put_away_it_doesnt_look_around(self):
        looks = []
        self.me.control.look = lambda: looks.append(1)
        self.me.hwnd = 0
        real, tw.LOOK_EVERY = tw.LOOK_EVERY, 0.02
        try:
            threading.Thread(target=self.me.look_out, daemon=True).start()
            time.sleep(0.3)
            self.assertEqual(looks, [])
            self.me.more.away = False
            self.assertTrue(wait(lambda: looks, 5))
        finally:
            tw.LOOK_EVERY = real

    def test_the_start_entry_names_the_launcher_and_nothing_secret(self):
        s = self.me._relaunch()
        self.assertIn(about.LAUNCHER, s)
        self.assertNotRegex(s, r"(?i)pin|key|\d{6}")


class First(Temp):
    """A second start while the first one ends."""

    def setUp(self):
        super().setUp()
        self.boxes, self.real, self.sleep, self.time = [], tw.message_box, tw.time.sleep, tw.time.time
        tw.message_box = self.boxes.append
        self.one, self.two = (tw.Window(self.dir, find=lambda mine: []) for _ in range(2))
        self.one.app_id = self.two.app_id = f"PhoneRemote.Test{os.getpid()}"
        self.assertTrue(self.one.first())
        self.now, self.end = [1000.0], None  # a clock of its own: nobody waits

        def sleep(s):
            self.now[0] += s
            if self.end and self.now[0] >= self.end and self.one.mutex:
                self.free(self.one)
        tw.time = type("Clock", (), {"sleep": staticmethod(sleep), "time": staticmethod(lambda: self.now[0]),
                                     "strftime": staticmethod(time.strftime), "monotonic": staticmethod(time.monotonic)})

    def free(self, w):
        if w.mutex:
            tw._k.CloseHandle(w.mutex)
            w.mutex = None

    def tearDown(self):
        tw.time, tw.message_box = time, self.real
        self.free(self.one)
        self.free(self.two)
        super().tearDown()

    def test_waits_until_the_first_has_ended(self):
        self.end = 1000 + tw.FREE_SECONDS - 1
        self.assertTrue(self.two.first())
        self.assertEqual(self.boxes, [])

    def test_a_start_by_windows_leaves_the_open_one_alone(self):
        h, posted = 4242, []
        self.two.app_id = self.one.app_id
        real, argv = tw.find_window, sys.argv
        tw.find_window = lambda *_: h
        u = tw._u
        tw._u = type("U", (), {"__getattr__": lambda _s, n: lambda *a: posted.append(n) or 1})()
        sys.argv = [about.LAUNCHER, tw.QUIET]
        try:
            self.assertFalse(self.two.first())
        finally:
            tw.find_window, sys.argv, tw._u = real, argv, u
        self.assertEqual((posted, self.boxes), ([], []))

    def test_waits_longer_than_the_window_may_take_to_end(self):
        from tether import shellwin
        self.assertGreater(tw.FREE_SECONDS, shellwin.END_LIMIT + shellwin.KILL_LIMIT)

    def test_says_so_when_it_never_does(self):
        self.assertFalse(self.two.first())
        self.assertTrue(tw.FREE_SECONDS <= self.now[0] - 1000 < tw.FREE_SECONDS + 1, self.now[0])
        self.assertEqual(len(self.boxes), 1)
        self.assertIn("another start holds the lock", (self.dir / "app.log").read_text(encoding="utf-8"))


class Kept(Temp):
    def test_a_file_somebody_reads_just_now_is_written_a_moment_later(self):
        me = tw.Window(self.dir, hidden=True)
        self.assertTrue(me._write("window.json", {"max": False}))
        p, real, tries = self.dir / "window.json", os.replace, []

        def busy(a, b):
            tries.append(b)
            if len(tries) < 4:
                raise PermissionError(13, "in use")
            real(a, b)
        with unittest.mock.patch.object(tw.os, "replace", busy):
            self.assertTrue(me._write(p.name, {"max": True}))
        self.assertEqual((len(tries), json.loads(p.read_text(encoding="utf-8"))), (4, {"max": True}))
        self.assertFalse((self.dir / "app.log").exists())
        with unittest.mock.patch.object(tw.os, "replace", mock_busy):
            self.assertFalse(me._write(p.name, {"max": False}))
        self.assertEqual(json.loads(p.read_text(encoding="utf-8")), {"max": True})
        self.assertIn("PermissionError", (self.dir / "app.log").read_text(encoding="utf-8"))

    def test_a_look_or_place_that_was_not_saved_is_said(self):
        me, log = tw.Window(self.dir, hidden=True), self.dir / "app.log"
        self.assertTrue(me.look_save(theme="light"))
        self.assertFalse(log.exists())
        with unittest.mock.patch.object(tw.os, "replace", mock_busy):
            self.assertIs(me.look_save(theme="dark"), False)
        self.assertIn("theme not saved in settings.json", log.read_text(encoding="utf-8"))
        self.assertEqual(json.loads((self.dir / "settings.json").read_text(encoding="utf-8")), {"theme": "light"})
        place = unittest.mock.Mock(on=True)
        place.place.show, place.place.flags = 1, 0
        place.place.normal = unittest.mock.Mock(left=10, top=20, right=510, bottom=720)
        me.shell, me.full = unittest.mock.Mock(), place
        log.unlink()
        me.save_place()
        self.assertFalse(log.exists())
        self.assertEqual(json.loads((self.dir / "window.json").read_text(encoding="utf-8")), {"rect": [10, 20, 510, 720], "max": False})
        with unittest.mock.patch.object(tw.os, "replace", mock_busy):
            me.save_place()
        self.assertIn("the window's place was not saved", log.read_text(encoding="utf-8"))

    def test_logs_that_cant_be_written_are_said(self):
        me, err = tw.Window(self.dir, hidden=True), io.StringIO()
        (self.dir / "app.log").mkdir()
        with unittest.mock.patch.object(sys, "stderr", err):
            me.log("a made-up line")
        self.assertIn("app.log couldn't be written (PermissionError)", err.getvalue())
        self.assertIn("a made-up line", err.getvalue())
        (self.dir / "app.log").rmdir()
        path = self.dir / "server.log"
        path.mkdir()
        for _ in range(3):
            me.control.server_log.add("x")
        self.assertEqual((self.dir / "app.log").read_text(encoding="utf-8").count("server.log couldn't be written (PermissionError)"), 1)
        path.rmdir()
        me.control.server_log.add("x")
        self.assertEqual(path.read_text(encoding="utf-8"), "x\n")

    def test_no_code_gets_into_the_log(self):
        """The kit logs the start of a message it couldn't use, and a state holds the codes."""
        me = tw.Window(self.dir, hidden=True)
        me.control.server_log.secrets.add("made-up")
        me.log("window: {'ev': 'bad-line', 'text': 'pin made-up, 12345678, https://1.2.3.4/#k=TESTkey'}")
        text = (self.dir / "app.log").read_text(encoding="utf-8")
        for s in ("made-up", "12345678", "TESTkey"):
            self.assertNotIn(s, text)
        self.assertEqual(text.count("(hidden)"), 3)

    def test_what_is_saved_is_never_lost_to_a_file_in_use(self):
        me = tw.Window(self.dir, hidden=True)
        p = self.dir / "settings.json"
        self.assertEqual(me._read(p.name), {}, "no file")
        p.mkdir()  # there, and can't be read
        with self.assertRaises(OSError):
            me._read(p.name)
        p.rmdir()
        p.write_text("{oh", encoding="utf-8")
        self.assertEqual(me._read(p.name), {})
        self.assertEqual((self.dir / "settings.json.damaged").read_text(encoding="utf-8"), "{oh")


class Clipboard(unittest.TestCase):
    def test_marks_on_a_clipboard_of_its_own(self):
        """In a process on a new window station: that has its own clipboard. It stops before touching anything unless it
        really is on another one."""
        code = f"import sys;sys.path.insert(0,{str(STAGING)!r})\n" + textwrap.dedent("""
            import ctypes
            from ctypes import wintypes as W
            u, k = ctypes.WinDLL('user32', use_last_error=True), ctypes.WinDLL('kernel32')
            u.CreateWindowStationW.restype = u.GetProcessWindowStation.restype = u.GetClipboardData.restype = ctypes.c_void_p
            u.SetProcessWindowStation.argtypes = [ctypes.c_void_p]
            u.GetUserObjectInformationW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, W.DWORD, ctypes.c_void_p]
            k.GlobalLock.argtypes, k.GlobalLock.restype = [ctypes.c_void_p], ctypes.c_void_p
            def name():
                b = ctypes.create_unicode_buffer(200)
                assert u.GetUserObjectInformationW(u.GetProcessWindowStation(), 2, b, 400, None)
                return b.value
            old = name()
            st = u.CreateWindowStationW(None, 0, 0x37F, None)
            if not st or not u.SetProcessWindowStation(st) or name() == old or name().lower() == 'winsta0':
                print('skip'); sys.exit()
            from tether import clip
            def read():
                assert u.OpenClipboard(None)
                h = u.GetClipboardData(13); text = ctypes.wstring_at(k.GlobalLock(h)) if h else None
                marks = []
                for n in clip.PRIVATE:
                    h = u.GetClipboardData(u.RegisterClipboardFormatW(n))
                    marks.append(ctypes.string_at(k.GlobalLock(h), 4).hex() if h else None)
                u.CloseClipboard()
                return text, marks
            print(clip.put('test-pin', True), read())
            print(clip.put('test-address', False), read())
        """)
        r = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, creationflags=HIDDEN, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        if r.stdout.strip() == "skip":
            self.fail("Windows gave no window station of its own: the clipboard was not checked")
        self.assertEqual(r.stdout.splitlines(), ["True ('test-pin', ['00000000', '00000000', '00000000'])",
                                                 "True ('test-address', [None, None, None])"])


class Files(Temp):
    def test_entry_fits(self):
        e = json.loads((STAGING / "overarch-entry.json").read_text(encoding="utf-8"))
        self.assertEqual((e["name"], e["icon"], e["run"][1]), (about.NAME, about.ICON, about.LAUNCHER))
        self.assertTrue((STAGING / e["icon"]).is_file())
        self.assertTrue(Path(e["run"][0]).is_file())
        for f in e["wordmark"]["dark"], e["wordmark"]["light"]:
            self.assertTrue((STAGING / f).is_file(), f)
        self.assertRegex(about.version(), r"^\d+\.\d+\.\d+$")

    def test_a_damaged_version_file_is_said(self):
        self.assertEqual(about.version(self.dir), "", "no file")
        (self.dir / "version.json").write_text("{oh", encoding="utf-8")
        with self.assertRaises(ValueError):
            about.version(self.dir)
        with unittest.mock.patch.object(ct, "version", lambda: about.version(self.dir)):
            c = self.control()
        self.assertEqual((c.state()["version"], [l for l in self.logs if "version.json" in l]), ("", ["version.json couldn't be read (JSONDecodeError)"]))

    def test_the_leak_check_counts_a_file_it_cant_read(self):
        from tether.selftest import in_files
        (self.dir / "a.log").write_text("pin 12345678", encoding="utf-8")
        (self.dir / "b.log").write_text("nothing", encoding="utf-8")
        real = Path.read_bytes

        def read(p):
            if p.name == "b.log":
                raise PermissionError(13, "in use")
            return real(p)
        self.assertEqual(in_files(self.dir, ["12345678"]), ["a.log"])
        with unittest.mock.patch.object(Path, "read_bytes", read):
            self.assertEqual(sorted(in_files(self.dir, ["12345678"])), ["a.log", "unreadable: b.log"])

    def test_name_in_one_place(self):
        for p in [*(STAGING / "tether").glob("*.py"), STAGING / "go-live.py"]:
            if p.name != "about.py":
                code = re.sub(r'(?s)""".*?"""|#[^\n]*', "", p.read_text(encoding="utf-8"))
                self.assertNotIn(f'"{about.NAME}', code, p.name)

    def test_the_phone_page_has_the_same_name(self):
        static = STAGING / "static"
        page, m = (static / "index.html").read_text(encoding="utf-8"), json.loads((static / "manifest.json").read_text(encoding="utf-8"))
        for part in (f'app-title" content="{about.NAME}"', f"<title>{about.NAME}</title>", f'<h1><svg class="wordmark" viewBox="0 0 1173.78 320" role="img" aria-label="{about.NAME}">'):
            self.assertIn(part, page)
        self.assertEqual({m["name"], m["short_name"]}, {about.NAME})
        for icon in [i["src"].strip("/") for i in m["icons"]] + re.findall(r'touch-icon" href="([^"]+)', page):
            self.assertTrue((static / icon).is_file(), icon)

    def test_shortcut(self):
        from tether import make_shortcut as ms
        (self.dir / "x y").mkdir()
        root = (self.dir / "x y").resolve()
        lnk = ms.main(root)
        self.assertEqual(lnk, root / f"{about.NAME}.lnk")
        self.assertTrue(ms.ours(lnk, root))
        self.assertFalse(ms.ours(lnk, self.dir))
        ms.main(root)
        shutil.copy(lnk, self.dir / lnk.name)
        with self.assertRaises(SystemExit):
            ms.main(self.dir)


class GoLive(Temp):
    def setUp(self):
        super().setUp()
        self.g = load_go_live()
        self.root = self.dir / "PhoneRemote"
        self.staging = self.root / "staging"
        self.write(self.root, {"server.py": "old", "README.md": "old", "static/app.js": "old", "static/dead/old.js": "gone soon",
                               "CLAUDE.md": "notes", "docs/x.md": "d", "rebuild/server.py": "reb", ".venv/Scripts/python.exe": "py",
                               "data/server.log": "log", "__pycache__/server.pyc": "c", "requirements.txt": "same"})
        self.write(self.staging, {f: f"new {f}" for f in self.g.NEEDED})
        self.write(self.staging, {"version.json": '{"version": "1.0.0"}', "requirements.txt": "same", "README.md": "new",
                                  "static/app.js": "new", "tests/t.py": "t", "docs/y.md": "y", "data/app.log": "l",
                                  "tether/__pycache__/a.pyc": "c", "static/__pycache__/b.pyc": "c", "HANDOFF.md": "h"})
        self.before = self.files()
        self.shortcuts = []
        app = self.dir / "shell" / "resources" / "app"
        app.mkdir(parents=True)
        (app / "parts.cjs").write_text("x")
        self.g.runtime = lambda: self.dir / "shell" / "Suite.exe"

    def write(self, folder, files):
        for rel, text in files.items():
            (folder / rel).parent.mkdir(parents=True, exist_ok=True)
            (folder / rel).write_text(text, encoding="utf-8")

    def files(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes() for p in self.root.rglob("*")
                if p.is_file() and p.relative_to(self.root).parts[0] not in ("staging", "backups")}

    def run_it(self, *argv):
        out = io.StringIO()

        def shortcut(root):
            self.shortcuts.append(root)
            (root / f"{about.NAME}.lnk").write_text("lnk")
        with redirect_stdout(out):
            code = self.g.main(list(argv), self.root, self.staging, shortcut)
        return code, out.getvalue()

    def test_check_changes_nothing(self):
        code, out = self.run_it("--check")
        self.assertEqual((code, self.files(), self.shortcuts), (0, self.before, []))
        self.assertIn("static/dead/old.js", out)
        self.assertFalse((self.root / "backups").exists())

    def test_a_version_file_that_cant_be_read_is_said(self):
        self.write(self.staging, {"version.json": "{oh"})
        code, out = self.run_it("--check")
        self.assertNotEqual(code, 0)
        self.assertIn("can't be read (JSONDecodeError)", out)
        self.assertEqual(self.files(), self.before)
        self.write(self.staging, {"version.json": '{"version": "1.0.0"}'})
        self.write(self.root, {"version.json": "[]"})  # the one that is replaced: said, and no reason to stop
        code, out = self.run_it()
        self.assertEqual(code, 0, out)
        self.assertIn("can't be read (TypeError)", out)

    def test_nothing_of_the_app_can_be_missing(self):
        """A file that is not in staging goes from the root too, so each file of code is one it asks for first."""
        have = {p.relative_to(STAGING).as_posix() for d in ("static", "tether", "tether/page") for p in (STAGING / d).glob("*.*")
                if p.suffix in (".py", ".js", ".css", ".html", ".json")} - {"tether/selftest.py", "tether/make_shortcut.py"}
        self.assertEqual(have - set(self.g.NEEDED), set())
        for f in self.g.NEEDED:
            self.assertTrue((STAGING / f).is_file(), f)

    def test_in_and_back(self):
        code, out = self.run_it()
        self.assertEqual((code, self.shortcuts), (0, [self.root]), out)
        now = self.files()
        for f in self.g.NEEDED:
            self.assertEqual(now[f], (self.staging / f).read_bytes())
        for f in ("CLAUDE.md", "docs/x.md", "rebuild/server.py", ".venv/Scripts/python.exe", "data/server.log"):
            self.assertEqual(now[f], self.before[f])
        for f in ("tests/t.py", "docs/y.md", "data/app.log", "HANDOFF.md", "tether/__pycache__/a.pyc", "static/__pycache__/b.pyc",
                  "static/dead/old.js", "go-live.py"):
            self.assertNotIn(f, now)
        self.assertFalse((self.root / "static/dead").exists())
        kept = list((self.root / "backups").iterdir())
        self.assertEqual(len(kept), 1)
        self.assertEqual((kept[0] / "files/server.py").read_text(), "old")
        self.assertIn("already in", self.run_it()[1])
        code, out = self.run_it("--back")
        self.assertEqual((code, self.files()), (0, self.before), out)
        self.assertFalse((self.root / "tether").exists())
        self.assertEqual(self.run_it("--back")[0], 1, "a backup is used once")

    def test_back_keeps_later_edits(self):
        self.run_it()
        self.write(self.root, {"server.py": "edited", "tether/window.py": "edited too", "static/dead/old.js": "made again"})
        now = self.files()
        code, out = self.run_it("--back")
        self.assertEqual((code, self.files()), (0, self.before), out)
        self.assertIn("server.py, static/dead/old.js, tether/window.py", out.replace("\n", " "))
        self.assertNotIn("static/app.js", out)
        (after,) = (self.root / "backups").glob("*/after")
        kept = {p.relative_to(after).as_posix(): p.read_bytes() for p in after.rglob("*") if p.is_file()}
        for f in ("server.py", "tether/window.py", "static/dead/old.js", "static/app.js"):
            self.assertEqual(kept[f], now[f])

    def test_failure_halfway_is_undone(self):
        real, n = self.g.replace, []

        def fails(src, dst):
            n.append(dst)
            if len(n) == 4:
                raise PermissionError("in use")
            real(src, dst)
        self.g.replace = fails
        code, _ = self.run_it()
        self.assertEqual((code, self.files(), self.shortcuts), (1, self.before, []))

    def test_incomplete_staging(self):
        (self.staging / "tether/page/tether.js").unlink()
        self.assertEqual((self.run_it()[0], self.files()), (1, self.before))

    def test_needs_the_window_program(self):
        """The one copy all apps share. Without it the new version would have no window."""
        def missing():
            raise self.g.ShellError("The shared window program is missing.")
        self.g.runtime = missing
        for way in ([], ["--check"]):
            code, out = self.run_it(*way)
            self.assertEqual((code, self.files(), self.shortcuts), (1, self.before, []))
            self.assertIn("window program is missing", out)

    def test_needs_a_window_program_that_knows_the_icon(self):
        (self.dir / "shell/resources/app/parts.cjs").unlink()
        for way in ([], ["--check"]):
            code, out = self.run_it(*way)
            self.assertEqual((code, self.files(), self.shortcuts), (1, self.before, []))
            self.assertIn("older than this version needs", out)

    def test_from_the_version_before(self):
        """What 1.2.0 left behind: its files go in and come back, its data stays."""
        self.write(self.root, {"data/window.json": '{"rect": [1, 2, 3, 4], "max": false}', "data/settings.json": '{"theme": "light"}',
                               "data/.webview/EBWebView/x": "old profile", "tether/window.py": "old window", "tether/suitewin.py": "old kit"})
        self.before = self.files()
        self.assertEqual(self.run_it()[0], 0)
        now = self.files()
        self.assertIn("tether/shellwin.py", now)
        self.assertEqual({f: b for f, b in now.items() if f.startswith("data/")}, {f: b for f, b in self.before.items() if f.startswith("data/")})
        self.assertEqual((self.run_it("--back")[0], self.files()), (0, self.before))

    def test_refuses_while_a_server_runs(self):
        for where in ("", "rebuild"):
            with self.subTest(where):
                (self.root / where / "server.py").write_text("import sys;sys.stdin.read()")
                now = self.files()
                p = subprocess.Popen([sys.executable, "-B", "server.py"], cwd=self.root / where, stdin=subprocess.PIPE, creationflags=HIDDEN)
                try:
                    for way in ([], ["--back"]):
                        self.assertEqual((self.run_it(*way)[0], self.files()), (1, now))
                    self.assertTrue(self.g.running(self.root, self.staging))
                finally:
                    p.stdin.close()
                    p.wait(10)
                self.assertEqual(self.g.running(self.root, self.staging), [])

    def test_staging_server_isnt_in_the_way(self):
        (self.staging / "server.py").write_text("import sys;sys.stdin.read()")
        p = subprocess.Popen([sys.executable, "-B", "server.py"], cwd=self.staging, stdin=subprocess.PIPE, creationflags=HIDDEN)
        try:
            self.assertEqual(self.g.running(self.root, self.staging), [])
        finally:
            p.stdin.close()
            p.wait(10)

    def test_only_from_staging(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.g.main([], self.dir, self.root), 1)

    def test_real_shortcut_step(self):
        """With the real window files: the step runs in a process of its own, in the program folder."""
        for f in (STAGING / "tether").glob("*.py"):
            shutil.copy(f, self.staging / "tether" / f.name)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(self.g.main([], self.root, self.staging), 0)
        self.assertTrue((self.root / f"{about.NAME}.lnk").is_file(), out.getvalue())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.g.main(["--back"], self.root, self.staging), 0)
        self.assertEqual(self.files(), self.before)


def window():
    """The hidden self-test of the real window, with the stand-in server."""
    folder = Path(tempfile.mkdtemp(prefix="tetherunit-"))
    try:
        (folder / "stand_in.py").write_text(STAND_IN, encoding="utf-8")
        return subprocess.run([sys.executable, "-B", str(STAGING / about.LAUNCHER), "--selftest", "--server",
                               str(folder / "stand_in.py")], creationflags=HIDDEN, stdin=subprocess.DEVNULL).returncode
    finally:
        shutil.rmtree(folder)


if __name__ == "__main__":
    if sys.argv[1:] == ["window"]:
        sys.exit(window())
    unittest.main()
