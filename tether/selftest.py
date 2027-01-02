"""The real window, hidden (cloaked, never active, no taskbar button), with a real server on a spare port that phones could
only watch (--http --view-only). Nothing is clicked, typed, copied or shown on this PC, and the certificates stay shut.
Run: python Tether.pyw --selftest (one to two minutes). One line per check; ends with 1 if one failed. No code is ever printed.
--server <file.py>: that script in place of server.py (the tests' stand-in).
Only closing a window in its first second, and the window's program ending under an open one (half a minute, no server):
python Tether.pyw --selftest-early [folder]: folder holds another version's tether/ (1.3.0 or later), to compare with."""
from __future__ import annotations

import base64
import ctypes
import http.client
import json
import os
import random
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import wintypes as W
from pathlib import Path

from . import child as ch
from . import winapi
from .about import LAUNCHER, NAME, ROOT, version
from .consent import FILE, Consent
from .window import Api, Window

FIRST_PORT = int(os.environ.get("TETHER_TEST_PORT") or 8862)  # runs side by side get a range of their own, 60 ports each
PORTS = 60 if os.environ.get("TETHER_TEST_PORT") else 600
AGENT = "Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Mobile Safari/604.1"
ASKED = "!!document.querySelector('.veil:not(.leaving) #ask')"  # the question is on the screen
u = ctypes.WinDLL("user32")


def window_title(hwnd: int) -> str:
    """Without a message to the window: an answer isn't needed from it."""
    b = ctypes.create_unicode_buffer(200)
    u.InternalGetWindowText(W.HWND(hwnd), b, 200)
    return b.value


def sign_out_window(pid: int) -> int:
    'Details left out.'
    found, owner, name = [], W.DWORD(), ctypes.create_unicode_buffer(64)

    def each(h, _l):
        u.GetWindowThreadProcessId(W.HWND(h), ctypes.byref(owner))
        u.GetClassNameW(W.HWND(h), name, 64)
        if owner.value == pid and name.value == "Overarch.SignOut":
            found.append(h)
        return True
    u.EnumWindows(ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)(each), 0)
    return found[0] if len(found) == 1 else 0


def wait(test, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.05)
    return False


def spare_port() -> int:
    """A free one, picked at random: two tests that start together don't go for the same."""
    for port in random.sample(range(FIRST_PORT, FIRST_PORT + PORTS), 60):
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                s.bind(("0.0.0.0", port))
                return port
            except OSError:
                pass
    raise OSError("no spare port")


def command(port: int, script: str | None, agreed: Path | None = None) -> list[str]:
    """agreed: the file with the yes to the first question, which the real server wants to see."""
    py = ch.python()
    if not py and not script:
        raise OSError("no .venv for the server")
    return [str(py or sys.executable), "-B", script or str(ROOT / "server.py"), "--window", "--http", "--view-only",
            "--port", str(port), *(["--agreed", str(agreed)] if agreed else [])]


class Phone:
    """A scripted phone: signs in with a PIN and holds a /ws connection open, over plain HTTP on this PC."""

    def __init__(self, port: int):
        self.port, self.cookie, self.sock, self.closed = port, "", None, None

    def sign_in(self, pin: str) -> int:
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            c.request("POST", "/login", json.dumps({"pin": pin}),
                      {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.port}", "User-Agent": AGENT})
            r = c.getresponse()
            r.read()
            self.cookie = (r.getheader("Set-Cookie") or "").split(";")[0] or self.cookie
            return r.status
        finally:
            c.close()

    def connect(self) -> bool:
        s = socket.create_connection(("127.0.0.1", self.port), 10)
        s.sendall((f"GET /ws HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}\r\nSec-WebSocket-Version: 13\r\n"
                   f"Origin: http://127.0.0.1:{self.port}\r\nUser-Agent: {AGENT}\r\nCookie: {self.cookie}\r\n\r\n").encode())
        f = s.makefile("rb")
        first = f.readline()
        while f.readline().strip():
            pass
        self.sock, self.closed = s, None
        s.settimeout(None)
        threading.Thread(target=self._listen, args=(f,), daemon=True).start()
        return b" 101 " in first

    def _send(self, op: int, data: bytes) -> None:
        mask = os.urandom(4)
        self.sock.sendall(bytes([0x80 | op, 0x80 | len(data)]) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _listen(self, f) -> None:
        code = 0
        try:
            while True:
                a, b = f.read(2)
                n = b & 127
                if n > 125:
                    n = struct.unpack(">H", f.read(2))[0] if n == 126 else struct.unpack(">Q", f.read(8))[0]
                data = f.read(n)
                if a & 15 == 9:
                    self._send(10, data)
                elif a & 15 == 8:
                    code = struct.unpack(">H", data[:2])[0] if len(data) > 1 else 1005
                    self._send(8, data[:2])
                    break
        except (OSError, ValueError):
            pass
        self.closed = code
        self.hang_up()

    def hang_up(self) -> None:
        try:
            self.sock.close()
        except (OSError, AttributeError):
            pass


def in_files(folder: Path, secrets: list[str]) -> list[str]:
    """The files that hold one of these texts (as UTF-8 or UTF-16), and those that can't be read."""
    want = [s.encode(e) for s in secrets for e in ("utf-8", "utf-16-le")]
    bad = []
    for p in folder.rglob("*"):
        try:
            data = p.read_bytes() if p.is_file() else b""
        except OSError:
            bad.append(f"unreadable: {p.relative_to(folder)}")
            continue
        if any(w in data for w in want):
            bad.append(str(p.relative_to(folder)))
    return bad


def clean(folder: Path) -> bool:
    end = time.monotonic() + 45  # the window's program may take this long to end
    while True:
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return True
        if time.monotonic() > end:
            return False
        time.sleep(0.25)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    script = str(Path(argv[argv.index("--server") + 1]).resolve()) if "--server" in argv else None
    if argv[0] == "--selftest-victim":
        return victim(Path(argv[1]), int(argv[2]), script)
    if argv[0] == "--selftest-early":
        return early_only(Path(argv[1]).resolve() if len(argv) > 1 else ROOT)
    bad, last = [], ["start"]

    def check(name, ok, more=""):
        last[0] = name
        print(("ok    " if ok else "FAIL  ") + name + (f"  [{more}]" if more != "" and not ok else ""), flush=True)
        if not ok:
            bad.append(name)
        return ok

    port, data = spare_port(), Path(tempfile.mkdtemp(prefix="tethertest-"))
    copied, secrets, done = [], [], threading.Event()
    Consent(data / FILE).agree()
    me = Window(data, hidden=True, put=lambda text, secret: copied.append((text, secret)) or True,
                command=command(port, script, data / FILE), find=lambda mine: [])
    c = me.control
    on = lambda: c.status == "on"

    def turn_on(js):
        js("document.getElementById('on').click()")
        ok = wait(on, 95)
        if ok:
            codes = c.state()["codes"]
            secrets.append(codes["pin"])
        return ok

    def drive(me):
        js = lambda text: me.shell.js(text)
        body = lambda: js("document.body.innerText") or ""
        shows = lambda text: text.replace(" ", "") in "".join(body().replace("\u00a0", "").split())
        phone = lambda: c.state()["phones"]
        press = lambda label: js("(()=>{const n=[...document.querySelectorAll('button')].find(x=>x.offsetParent&&"
                                 f"(x.getAttribute('aria-label')||x.textContent).trim().startsWith({json.dumps(label)}));"
                                 "if(!n)return false;n.click();return true})()")
        title = lambda: window_title(me.hwnd)
        try:
            if not check("the window opens", me.ready.wait(60)):
                return
            check("cloaked, no taskbar button, not active", u.GetWindowLongW(W.HWND(me.hwnd), -20) & 0x08000080 == 0x08000080)
            check("off at the start, nothing runs", c.status == "off" and not c.pids() and title() == NAME)
            check("the page says off", wait(lambda: "Turn on" in body(), 10))
            me._relaunch()  # the taskbar identity; a problem would be in the log
            code = (f"import sys;sys.path.insert(0,{str(ROOT)!r});from tether.window import Window;"
                    f"w=Window({str(data)!r},hidden=True);w.app_id={me.app_id!r};print(w.run())")
            r = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, timeout=40,
                               stdin=subprocess.DEVNULL, creationflags=0x08000000)
            check("a second start brings this window forward and ends", r.stdout.strip() == "0" and wait(lambda: me.brought == 1, 5))
            js("document.getElementById('gear').click();document.querySelector('.seg [data-v=light]').click();1")
            check("the look is kept", wait(lambda: me._read("settings.json") == {"theme": "light"}
                  and js("document.documentElement.classList.contains('light')") is True, 5))
            js("document.querySelector('.switch').click()")
            check("and Reduce motion", wait(lambda: me._read("settings.json") == {"theme": "light", "reduce_motion": True}, 5)
                  and me.look_class() == "light oa-reduced")
            js("document.querySelector('.switch').click();document.getElementById('gear').click()")
            check("Settings closes again", wait(lambda: "Turn on" in body() and me.reduce_motion is False, 5))
            js("document.getElementById('wfull').click()")
            check("full screen", wait(lambda: me.full.on and not me.full.hidden, 8))
            js("document.getElementById('wfull').click()")
            check("and back", wait(lambda: not me.full.on and not me.full.hidden, 8))
            n = me.refused
            names = {k for k in dir(Api) if not k.startswith("_")} | set(me.more.names)
            check("the page reaches the named calls and nothing else", js("Object.keys(window.pywebview.api).sort().join()") == ",".join(sorted(names))
                  and js("typeof window.chrome?.webview+typeof window.require+typeof window.process") == "undefined" * 3)
            js("""window.no=0;for (const [f,...a] of [['turn_on',1],['turn_on','a);alert(1'],['disconnect','a b'],['disconnect'],['copy','qr'],['copy',null],
                ['win_theme','x'],['win_theme',['dark']],['win_motion','true'],['win_frame',1,-2,true],['win_fullscreen',true],['win_drag','s'],
                ['state',{}],['disconnect_all','x'],['win_close',0],['turn_off',null]]) window.pywebview.api[f](...a).catch(()=>window.no++);1""")
            check("odd calls are refused", wait(lambda: me.refused == n + 16 and js("window.no") == 16, 6) and me.theme == "light" and c.status == "off",
                  f"{me.refused - n} of 16")
            before = len(me.blocked)
            js("location.href='https://example.com/'")
            check("no other page", wait(lambda: len(me.blocked) > before, 6))

            if not check("turning on", turn_on(js), c.state()["fail"]):
                return
            codes = c.state()["codes"]
            pids = c.pids()
            check("the server runs in the job, on its port", pids and winapi.listeners(port, port).get(port) in pids)
            check("codes are whole", codes["port"] == port and codes["viewOnly"] and len(codes["qr"]) >= 21
                  and codes["url"].startswith("http://") and "#" not in codes["url"])
            check("the title stays the name", title() == NAME)
            check("the page shows PIN and address", wait(lambda: shows(codes["pin"]) and shows(codes["url"].split("//")[1]), 8))
            check("no code on a command line", not any(codes["pin"] in a for p in pids for a in (winapi.process(p) or {"argv": []})["argv"]))
            me.redraw()
            check("a page that had to be loaded again shows them again", wait(lambda: me.ready.is_set() and shows(codes["pin"]), 15)
                  and codes["pin"] not in me.page())
            js("window.pywebview.api.copy('pin');window.pywebview.api.copy('address');1")
            check("copy: the PIN marked as secret, the address not (into a stand-in clipboard)",
                  wait(lambda: sorted(copied) == sorted([(codes["pin"], True), (codes["url"], False)]), 5), len(copied))

            a = Phone(port)
            check("a scripted phone signs in and connects", a.sign_in(codes["pin"]) == 200 and a.connect())
            check("the window knows it", wait(lambda: [p["name"] for p in phone()] == ["iPhone"], 8), len(phone()))
            check("and shows it", wait(lambda: "iPhone" in body(), 5))
            check("the codes are one line now", wait(lambda: not shows(codes["pin"]) and "Connect another phone" in body(), 5))
            js("document.getElementById('another').click()")
            check("and there for another phone", wait(lambda: shows(codes["pin"]), 5))
            js("window.pywebview.api.win_stay(false)")  # the X ends it: how it is put away is in tests/window_check.py
            wait(lambda: not me.more.stay, 5)
            js("document.getElementById('wclose').click()")
            check("closing asks first", wait(lambda: js(ASKED) is True, 8) and on())
            press("Keep it on")
            check("and may be called off", wait(lambda: js(ASKED) is False, 5) and on() and len(phone()) == 1)
            js(f"window.pywebview.api.disconnect({json.dumps(phone()[0]['id'])});1")
            check("disconnect: the phone is out", wait(lambda: a.closed == 4001 and not phone(), 8), a.closed)
            check("with a new PIN and QR code", wait(lambda: (c.state()["codes"] or codes)["pin"] != codes["pin"]
                  and c.state()["codes"]["qr"] != codes["qr"], 5))
            new = c.state()["codes"]["pin"]
            secrets.append(new)
            check("the page shows the new PIN, not the old", wait(lambda: shows(new) and not shows(codes["pin"]), 5))
            check("the old PIN and session are no good", Phone(port).sign_in(codes["pin"]) == 401
                  and (not a.connect() or wait(lambda: a.closed is not None, 5)))
            check("the new one is", a.sign_in(new) == 200 and a.connect() and wait(lambda: len(phone()) == 1, 8))
            js("window.pywebview.api.disconnect_all();1")
            check("disconnect all", wait(lambda: a.closed == 4001 and not phone(), 8), a.closed)
            newest = lambda: (c.state()["codes"] or {}).get("pin", new)
            wait(lambda: newest() != new, 5)
            secrets.append(newest())

            js("document.getElementById('off').click()")
            began = time.monotonic()
            check("turning off", wait(lambda: c.status == "off", 12) and c.state()["fail"] is None)
            check("within the time it has", time.monotonic() - began < 10, f"{time.monotonic() - began:.1f} s")
            check("nothing of the server is left", not any(winapi.alive(p) for p in pids) and ch.wait_port_free(port, 15))
            check("codes are gone from Python and the page", c.codes is None and wait(
                lambda: not any(s in js("document.documentElement.outerHTML") for s in secrets), 5) and title() == NAME)

            check("on again", turn_on(js), c.state()["fail"])
            codes, pids = c.state()["codes"], c.pids()
            check("with codes of its own", codes["pin"] not in secrets[:-1])
            check("the phone is back", a.sign_in(codes["pin"]) == 200 and a.connect() and wait(lambda: len(phone()) == 1, 8))
            out = sign_out_window(os.getpid())
            check("signing out of Windows isn't held up", out and all(u.SendMessageTimeoutW(
                W.HWND(h), 0x0011, 0, 0, 2, 5000, ctypes.byref(ctypes.c_size_t())) != 0 for h in (out, me.hwnd)) and on())
            u.PostMessageW(W.HWND(me.hwnd), 0x0010, 0, 0)  # as the taskbar or Overarch closes it
            check("closing from outside asks too", wait(lambda: js(ASKED) is True, 8))
            js("setTimeout(()=>document.getElementById('askyes').click(),100);1")
            check("turn off and close", wait(lambda: not u.IsWindow(W.HWND(me.hwnd)), 20))
            check("the phone was let go, the server is gone", wait(lambda: a.closed is not None
                  and not any(winapi.alive(p) for p in pids), 5) and ch.wait_port_free(port, 15))
        except Exception as e:
            check("the check itself, after: " + last[0], False, type(e).__name__)
        finally:
            c.close()
            me.may_close = True
            u.PostMessageW(W.HWND(me.hwnd), 0x0010, 0, 0)
            if not wait(lambda: not u.IsWindow(W.HWND(me.hwnd)), 20):
                check("the window closes", False)
                me.shell.kill()

    def watch():
        while not done.wait(0.1):
            if me.hwnd and u.GetForegroundWindow() == me.hwnd:
                print("FAIL  took the focus, stopped at once after:", last[0], flush=True)
                os._exit(1)  # the server ends with its pipe
    threading.Thread(target=watch, daemon=True).start()

    def stuck():
        if not done.is_set():
            print("FAIL  stuck after:", last[0], flush=True)
            os._exit(1)
    guard = threading.Timer(420, stuck)
    guard.daemon = True
    guard.start()
    try:
        check("the window ends cleanly", me.run(drive) == 0)
    finally:
        done.set()
    where = in_files(data, [s for s in secrets if len(s) >= 6])
    check("no PIN in any file it wrote", secrets and not where, where)
    check("the version it shows", c.version == version() != "")
    log = data / "app.log"
    check("nothing went wrong on the way", not log.exists(), log.exists() and log.read_text(encoding="utf-8")[-600:])
    check("its files can be deleted", clean(data))
    crash(check, script)
    crash(check, script, signing_out=True)
    early(check)
    print(f"{len(bad)} failed" if bad else "all ok")
    return 1 if bad else 0


def crash(check, script, signing_out=False) -> None:
    """A second window in a process of its own, killed while its server runs, or told that Windows is signing out: no
    server may stay behind."""
    port, data = spare_port(), Path(tempfile.mkdtemp(prefix="tethertest-"))
    p = subprocess.Popen([sys.executable, "-B", str(ROOT / LAUNCHER), "--selftest-victim", str(data), str(port),
                          *(["--server", script] if script else [])], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, text=True, creationflags=0x08000000)
    killer = threading.Timer(180, p.kill)
    killer.start()
    try:
        line = p.stdout.readline().split()
        hwnd, *pids = [int(x) for x in line[1:]] if line[:1] == ["on"] else [0]
        if check("a second window with its server is on", bool(pids) and all(winapi.alive(x) for x in pids)
                 and port in winapi.listeners(port, port)):
            if signing_out:
                out = sign_out_window(p.pid)
                check("Windows can ask it", out != 0)
                u.SendMessageTimeoutW(W.HWND(out), 0x0016, 1, 0, 2, 8000, ctypes.byref(ctypes.c_size_t()))
            else:
                p.kill()
                p.wait(10)
            ended = wait(lambda: not any(winapi.alive(x) for x in pids), 12)
            check("Windows signs out: the server is gone" if signing_out else "that window killed: its server is gone too", ended)
            check("and its port is free again", ch.wait_port_free(port, 15))
    finally:
        killer.cancel()
        p.kill()
        p.wait(10)
        check("and its files can be deleted", clean(data))


def victim(data: Path, port: int, script) -> int:
    Consent(data / FILE).agree()
    me = Window(data, hidden=True, command=command(port, script, data / FILE), find=lambda mine: [])

    def drive(me):
        if me.ready.wait(60):
            me.control.turn_on()
            if wait(lambda: me.control.status == "on", 95):
                print("on", me.hwnd, *me.control.pids(), flush=True)
                time.sleep(170)
        else:
            print("no window", flush=True)
        me.control.close()
        me.may_close = True
        u.PostMessageW(W.HWND(me.hwnd), 0x0010, 0, 0)
    return me.run(drive)


# In a process of its own, also with the code of another version. how: seconds after the window exists until it is asked to
# close, or "engine": the window's own program is ended while it is open.
ONE = r"""
import ctypes, sys, threading, time
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from ctypes import wintypes as W
from tether.window import Window
u, how, me = ctypes.WinDLL('user32'), sys.argv[3], Window(Path(sys.argv[2]), hidden=True, find=lambda mine: [])
over = threading.Event()
def drive(me):
    try:
        act(me)
    finally:
        over.set()
def act(me):
    end = time.monotonic() + 40
    while not me.hwnd and time.monotonic() < end:
        time.sleep(.005)
    if how == 'engine':
        if me.ready.wait(40):
            me.shell.proc.kill()
            if me.closed.wait(30):
                print('closed itself', flush=True)
                return
    else:
        time.sleep(float(how))
        print('page there' if me.ready.is_set() else 'page not there', flush=True)
    me.may_close = how == 'engine'
    u.PostMessageW(W.HWND(me.hwnd), 0x10, 0, 0)
me.run(drive)
over.wait(10)  # its last word is out before this program ends
"""


def one(folder: Path, how) -> tuple[str, str]:
    """(what it said, its app.log) of one window."""
    data = Path(tempfile.mkdtemp(prefix="tethertest-"))
    try:
        r = subprocess.run([sys.executable, "-B", "-c", ONE, str(folder), str(data), str(how)], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=90, creationflags=0x08000000)
        said = r.stdout.strip() if r.returncode == 0 else f"ended with code {r.returncode:#x} after “{r.stdout.strip()}”: " + r.stderr[-300:]
    except subprocess.TimeoutExpired:
        said = "did not end"
    log = data / "app.log"
    text = log.read_text(encoding="utf-8") if log.exists() else ""
    return said, text if clean(data) else text + "its files could not be deleted"


def early(check, folder: Path = ROOT) -> None:
    """Closed at once: not a word. The window's program gone while it is open: logged, and Tether ends."""
    first = 0
    for after in (0, 0.05, 0.1, 0.2, 0.3, 0.5, 0.8, 1.2):
        said, log = one(folder, after)
        first += said == "page not there"
        check(f"closed {after} s after opening, {said}: nothing in the log", said.startswith("page") and not log, (said + " " + log)[-300:])
    check("some of them before the page was there", first > 0)
    said, log = one(folder, "engine")
    check("the window's program ends: the log says so and nothing is left open", said == "closed itself"
          and "the window is gone" in log and "Traceback" not in log, (said + " " + log)[-300:])


def early_only(folder: Path) -> int:
    bad = []

    def check(name, ok, more=""):
        print(("ok    " if ok else "FAIL  ") + name + (f"  [{more}]" if more != "" and not ok else ""), flush=True)
        if not ok:
            bad.append(name)
    print("the window of", folder, flush=True)
    early(check, folder)
    print(f"{len(bad)} failed" if bad else "all ok")
    return 1 if bad else 0
