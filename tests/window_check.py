"""The real window, hidden (not to be seen, never active, no taskbar button), beyond what --selftest walks through: closing
with a phone connected in every way, a page or a window program that dies, the first start after 1.2.0, and where the codes
may not turn up. The server is the stand-in of test_tether.py on a spare port; codes, phone and folders are made up here.
Run, under the shared lock: python -B tests/window_check.py [part...]. One line per check; ends with 1 if one failed."""
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import wintypes as W
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
sys.dont_write_bytecode = True
from test_tether import STAND_IN  # noqa: E402
from tether import child as ch  # noqa: E402
from tether import winapi  # noqa: E402
from tether import window as tw  # noqa: E402
from tether.selftest import ASKED, Phone, clean, command, in_files, sign_out_window, spare_port, wait  # noqa: E402

u = ctypes.WinDLL("user32")
u.GetWindow.argtypes, u.GetWindow.restype = [W.HWND, W.UINT], W.HWND
u.GetWindowLongPtrW.argtypes, u.GetWindowLongPtrW.restype = [W.HWND, ctypes.c_int], ctypes.c_ssize_t
CLOSE, TASKBAR = 0x0010, (0x0112, 0xF060)  # WM_CLOSE; WM_SYSCOMMAND, SC_CLOSE
OLD = {"window.json": {"rect": [120, 90, 620, 860], "max": True}, "settings.json": {"theme": "light", "reduce_motion": True}}  # as 1.2.0 wrote them
bad, last, said_front = [], [""], []


def check(name, ok, more=""):
    last[0], more = name, "" if ok else ch.ServerLog(Path()).clean(str(more))  # not even a made-up code is printed
    print(("ok    " if ok else "FAIL  ") + name + (f"  [{more}]" if more != "" and not ok else ""), flush=True)
    if not ok:
        bad.append(name)
    return ok


def class_name(h) -> str:
    b = ctypes.create_unicode_buffer(80)
    u.GetClassNameW(W.HWND(h or 0), b, 80)
    return b.value


def titles(pids) -> list[str]:
    """The titles of all windows of these processes, seen or not."""
    out, owner, text = [], W.DWORD(), ctypes.create_unicode_buffer(300)

    def each(h, _l):
        u.GetWindowThreadProcessId(W.HWND(h), ctypes.byref(owner))
        if owner.value in pids:
            u.InternalGetWindowText(W.HWND(h), text, 300)
            out.append(text.value)
        return True
    u.EnumWindows(ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)(each), 0)
    return out


BEFORE = winapi.processes()  # what ran before this test's window


def family(pid: int) -> dict[int, str]:
    """This test's own window program and its helpers: process -> file name. Windows gives the ids of ended programs out again,
    so an older program may name one of ours as its parent (Roblox Studio did on 2026-12-28): what ran before isn't ours."""
    all_of, mine = {p: x for p, x in winapi.processes().items() if BEFORE.get(p) != x}, {pid}
    while True:
        more = {p for p, (_exe, parent) in all_of.items() if parent in mine} - mine
        if not more:
            return {p: all_of[p][0] for p in mine if p in all_of}
        mine |= more


def end_session(h, msg, really):
    got = ctypes.c_size_t(9)
    return got.value if h and u.SendMessageTimeoutW(W.HWND(h), msg, really, 0, 2, 8000, ctypes.byref(got)) else "none"


class Hand:
    """What a test does to the window and reads from it."""

    def __init__(self, me, port):
        self.me, self.port, self.c, self.js, self.phone, self.pins = me, port, me.control, me.shell.js, None, set()

    @property
    def h(self):
        return self.me.hwnd

    def body(self):
        return "".join((self.js("document.body.innerText") or "").replace("\u00a0", "").split())

    def opens(self):
        return check("the window opens", self.me.ready.wait(60))

    def on(self, phone=True):
        """Turned on by the page's own button; phone: one is signed in and connected."""
        self.opens()
        self.js("document.getElementById('on').click()")
        check("on", wait(lambda: self.c.status == "on", 95), self.c.state()["fail"])
        pin = self.c.state()["codes"]["pin"]
        self.pins.add(pin)
        check("the page shows the PIN", wait(lambda: pin in self.body(), 8))
        if phone:
            self.phone = Phone(self.port)
            check("a phone is connected", self.phone.sign_in(pin) == 200 and self.phone.connect()
                  and wait(lambda: len(self.c.state()["phones"]) == 1 and "iPhone" in self.body(), 8))

    def close(self):
        u.PostMessageW(W.HWND(self.h), CLOSE, 0, 0)

    def taskbar(self):
        """What Alt+F4 and the taskbar send. A test's window is switched off, so that it can never take the keyboard, and
        Windows gives such a window no commands: it is on for that moment."""
        h, got = W.HWND(self.h), ctypes.c_size_t()
        u.EnableWindow(h, True)
        u.SendMessageTimeoutW(h, *TASKBAR, 0, 2, 5000, ctypes.byref(got))
        u.EnableWindow(h, False)

    def there(self):
        return bool(u.IsWindow(W.HWND(self.h)) and u.IsWindowVisible(W.HWND(self.h)))

    def asks(self):
        return wait(lambda: not self.there() or self.js(ASKED) is True, 8) and self.there()

    def keep(self):
        self.js("document.getElementById('askno').click()")
        return wait(lambda: self.js(ASKED) is False, 5) and self.there() and self.c.status == "on" and len(self.c.state()["phones"]) == 1

    def above(self):
        """Visible windows over this one that are not always on top."""
        n, x = 0, u.GetWindow(W.HWND(self.h), 3)
        while x:
            n += bool(u.IsWindowVisible(W.HWND(x)) and not u.GetWindowLongPtrW(W.HWND(x), -20) & 8)
            x = u.GetWindow(W.HWND(x), 3)
        return n

    def off_for_good(self, pids, seconds=12):
        return wait(lambda: not any(winapi.alive(p) for p in pids), seconds) and ch.wait_port_free(self.port, 15)


# ---- the parts ---------------------------------------------------------------------------------------------------------
def asked(t):
    'Closing with a phone connected, in every way:'
    t.on()
    pids, one = t.c.pids(), "document.querySelectorAll('.veil:not(.leaving) #ask').length"
    t.close()
    check("a close message asks", t.asks())
    t.close()
    t.taskbar()
    time.sleep(1)
    check("asked twice more: still one question, still on", t.there() and t.js(one) == 1 and t.c.status == "on")
    check("signing out isn't held up by it", [end_session(h, 0x0011, 0) for h in (t.h, sign_out_window(os.getpid()))] == [1, 1])
    end_session(sign_out_window(os.getpid()), 0x0016, 0)
    check("somebody else called the sign-out off: the question is still there", t.there() and t.js(one) == 1 and t.c.status == "on")
    check("Keep it on keeps window and phone", t.keep())
    t.taskbar()
    check("Alt+F4 and the taskbar ask too", t.asks() and t.keep())
    u.ShowWindow(W.HWND(t.h), 7)  # minimized, nothing else becomes active
    check("minimized", wait(lambda: u.IsIconic(W.HWND(t.h)), 5))
    t.taskbar()
    check("closed from the taskbar while minimized: it comes back and asks", t.asks() and not u.IsIconic(W.HWND(t.h)) and t.keep())
    u.SetWindowPos(W.HWND(t.h), W.HWND(1), 0, 0, 0, 0, 0x0013)  # below all others
    behind = wait(lambda: t.above() > 0, 3)
    t.close()
    check("closed while behind others: it comes above them, not for good",
          t.asks() and (not behind or wait(lambda: t.above() == 0, 3)) and not u.GetWindowLongPtrW(W.HWND(t.h), -20) & 8, t.above())
    t.js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));1")
    check("Esc keeps it on", wait(lambda: t.js(ASKED) is False, 5) and t.there() and t.c.status == "on")
    t.js("setTimeout(()=>document.getElementById('wclose').click(),50);1")
    check("the red button asks the same", t.asks())
    t.js("setTimeout(()=>document.getElementById('askyes').click(),50);1")
    check("Turn off and close: the server first, then the window", wait(lambda: not t.there(), 20) and not any(winapi.alive(p) for p in pids))
    check("the phone was let go", wait(lambda: t.phone.closed is not None, 5))
    check("the port is free again", t.off_for_good(pids))


def alone(t):
    """On without a phone: closes without a question, and the server goes along."""
    t.on(phone=False)
    pids, t0 = t.c.pids(), time.monotonic()
    t.close()
    check("closes without a question", wait(lambda: not t.there(), 12), f"{time.monotonic() - t0:.1f} s")
    print(f"      closed {time.monotonic() - t0:.1f} s after being asked", flush=True)
    check("the server is gone, its port free", t.off_for_good(pids))


def stuck(t):
    """The page doesn't answer: after three seconds the window's own question comes (a hidden one asks nobody and closes)."""
    t.on()
    pids = t.c.pids()
    try:
        t.me.shell.js("{const e=Date.now()+9000;while(Date.now()<e);}", timeout=0.2)
    except tw.ShellError:
        pass
    asked_, t.me.question = [], lambda text: asked_.append(text)
    t0 = time.monotonic()
    t.close()
    gone = wait(lambda: not t.there(), 25)
    took = time.monotonic() - t0
    check("it closes and doesn't wait for the page for good", gone and 2.5 < took, f"{gone} {took:.1f} s")
    check("a hidden one asks nobody", asked_ == [])
    check("the server is gone", t.off_for_good(pids))


def crashed(t):
    """The page's process dies: it is drawn again with the same codes, the phone stays connected."""
    t.on()
    pin, pids = t.c.state()["codes"]["pin"], t.c.pids()
    t.me.ready.clear()
    n = 0
    own = f"--user-data-dir={(t.me.data / '.window').resolve()}".lower()
    for p, exe in family(t.me.shell.pid).items():
        argv = [a.lower() for a in (winapi.process(p) or {"argv": []})["argv"]]
        if exe == "electron.exe" and own in argv and "--type=renderer" in argv:  # nobody else's page is ever ended
            n += 1
            subprocess.run(["taskkill", "/PID", str(p), "/F"], capture_output=True, timeout=60, creationflags=0x08000000)
    check("this test's own page process was ended", n >= 1, n)
    check("the page is there again and shows the same PIN", wait(lambda: t.me.ready.is_set(), 30) and wait(lambda: pin in t.body(), 10))
    check("the server and the phone never noticed", t.c.pids() == pids and t.phone.closed is None and len(t.c.state()["phones"]) == 1)
    t.close()
    check("closing asks as usual", t.asks())
    t.js("setTimeout(()=>document.getElementById('askyes').click(),50);1")
    check("and closes", wait(lambda: not t.there(), 20) and t.off_for_good(pids))


def lost(t):
    """The window's program dies with a phone connected: the server goes at once, and nothing holds up a new start."""
    t.on()
    pids, other = t.c.pids(), tw.Window(t.me.data, hidden=True, find=lambda mine: [])
    other.app_id, t0 = t.me.app_id, time.monotonic()
    t.me.shell.proc.kill()
    check("the server goes", wait(lambda: not any(winapi.alive(p) for p in pids), 12))
    print(f"      {time.monotonic() - t0:.1f} s after its window died", flush=True)
    check("the phone was let go", wait(lambda: t.phone.closed is not None, 5))
    check("a new start gets its turn", other.first())
    check("not sooner than the old one had ended", t.me.mutex is None and t.me.shell.proc.poll() is not None)
    tw._k.CloseHandle(other.mutex)


def moved(t):
    """The first start after 1.2.0: its place and look are there and are kept the same way."""
    t.opens()
    check("opens maximized", wait(lambda: u.IsZoomed(W.HWND(t.h)), 8))
    check("light and with less motion", t.js("document.documentElement.className") == "light oa-reduced", t.js("document.documentElement.className"))
    t.js("setTimeout(()=>document.getElementById('wzoom').click(),50);1")
    wait(lambda: not u.IsZoomed(W.HWND(t.h)), 8)
    time.sleep(0.5)
    r = W.RECT()
    u.GetWindowRect(W.HWND(t.h), ctypes.byref(r))
    check("restores to the old place", [r.left, r.top, r.right, r.bottom] == OLD["window.json"]["rect"], [r.left, r.top, r.right, r.bottom])
    t.js("setTimeout(()=>document.getElementById('wzoom').click(),50);1")
    check("maximizes again", wait(lambda: u.IsZoomed(W.HWND(t.h)), 8))
    t.close()
    check("closes", wait(lambda: not t.there(), 12))


def secrets(t):
    """On, with a phone: the codes are in the page and nowhere else around the window program."""
    t.on()
    pin, url = t.c.state()["codes"]["pin"], t.c.state()["codes"]["url"].split("//")[1]
    near = family(t.me.shell.pid)
    check("the window program and its helpers, nothing else", len(near) > 2 and set(near.values()) == {"electron.exe"}, sorted(near.values()))
    lines = {p: " ".join((winapi.process(p) or {"argv": []})["argv"]) for p in near}
    check("their command lines can be read", all(lines.values()))
    check("no code on any of them", not any(s in x for x in lines.values() for s in (pin, url, "#k=")))
    first = (winapi.process(t.me.shell.pid) or {"argv": []})["argv"][1:]
    check("the program gets its folder and its name, nothing else", first == [f"--user-data-dir={(t.me.data / '.window').resolve()}", f"--shell-name={t.me.app_id}"], len(first))
    names = titles({*near, os.getpid()})
    check("the window's title is the name", tw.NAME in names)
    check("no code in the title of any window", not any(s in x for x in names for s in (pin, url)))
    t.js("document.title='x '+document.getElementById('pin').textContent;1")
    time.sleep(1)
    check("not even when the page puts it into its own", not any(pin in "".join(x.split()) for x in titles({*near, os.getpid()})))
    t.js(f"console.log({json.dumps(pin)});setTimeout(()=>{{throw new Error({json.dumps(pin)})}});1")
    t.me.log(f"made up for this check: {pin}")
    time.sleep(1)
    for f in ("app.log", "server.log"):
        text = (t.me.data / f).read_text(encoding="utf-8")
        check(f"{f}: hidden", pin not in text and "(hidden)" in text)
    check("nothing of Edge's and no pywebview in this program", not {"webview", "clr", "clr_loader", "pythonnet"} & set(sys.modules))
    t.js("setTimeout(()=>document.getElementById('off').click(),50);1")
    check("off", wait(lambda: t.c.status == "off", 12))
    t.close()
    check("closes", wait(lambda: not t.there(), 12))


def calls(t):
    """Quick clicks keep their order, links lead nowhere, and focus or being seen again brings the newest state."""
    t.opens()
    seen, real = [], {n: getattr(t.c, n) for n in ("turn_on", "turn_off", "copy")}
    slow = lambda n: lambda *a: (time.sleep(0.12 if n == "turn_on" else 0), seen.append((n, *a)), True)[-1]
    for n in real:
        setattr(t.c, n, slow(n))
    want = [("turn_on",), ("turn_off",), ("copy", "pin"), ("turn_on",), ("copy", "address"), ("turn_off",)] * 3
    t.js("for(const [n,...a] of " + json.dumps(want) + ")window.pywebview.api[n](...a);1")
    check("turning on and off and copying run as clicked", wait(lambda: len(seen) == len(want), 10) and seen == want, seen)
    for n, f in real.items():
        setattr(t.c, n, f)
    n, opened, was = len(t.me.blocked), [], os.startfile
    os.startfile = lambda *a, **k: opened.append(a)
    t.js("window.open('https://example.com/a');const a=document.createElement('a');a.href='https://example.com/b';document.body.append(a);a.click();a.remove();1")
    check("links open neither here nor elsewhere", wait(lambda: len(t.me.blocked) >= n + 2, 6) and not opened and t.js("location.href").startswith("app://"), t.me.blocked[n:])
    os.startfile = was
    asked_, state = [], t.c.state
    t.c.state = lambda: asked_.append(1) or state()
    for name in ("window.dispatchEvent(new Event('focus'))", "document.dispatchEvent(new Event('visibilitychange'))"):
        k = len(asked_)
        t.js(name + ";1")
        check(f"the page asks for the state: {name[:28]}", wait(lambda: len(asked_) > k, 4))
    t.c.state = state
    looks = t.looks
    k = len(looks)
    check("looks for other servers while it is on the screen", wait(lambda: len(looks) > k, tw.LOOK_EVERY + 3))
    u.ShowWindow(W.HWND(t.h), 7)
    wait(lambda: u.IsIconic(W.HWND(t.h)), 5)
    time.sleep(0.5)
    k = len(looks)
    time.sleep(tw.LOOK_EVERY * 2 + 1)
    check("not while it is minimized", len(looks) == k, len(looks) - k)
    u.ShowWindow(W.HWND(t.h), 4)
    check("and again afterwards", wait(lambda: len(looks) > k, tw.LOOK_EVERY + 3))
    t.close()
    check("closes", wait(lambda: not t.there(), 12))


def signout(t):
    """Windows signs out while a phone is connected and the question is open."""
    t.on()
    pids, place = t.c.pids(), t.me.data / "window.json"
    t.close()
    t.asks()
    place.unlink(missing_ok=True)
    t0 = time.monotonic()
    end_session(sign_out_window(os.getpid()), 0x0016, 1)
    took = time.monotonic() - t0
    check("within the time Windows gives", took < 4, f"{took:.1f} s")
    check("the server is gone by then and the phone let go", not any(winapi.alive(p) for p in pids) and wait(lambda: t.phone.closed is not None, 2))
    check("the window's place is saved", place.is_file())
    t.ended = True  # Windows ends this program now; one() does it in its place


PARTS = {f.__name__: f for f in (asked, alone, stuck, crashed, lost, moved, secrets, calls, signout)}
LOG = {"crashed": ["window: {'ev': 'page-gone'"], "lost": ["the window is gone", "window: its program had not ended after 1 s and was stopped"],
       "secrets": ["made up for this check: (hidden)"]}  # what else the log may hold


def one(name: str, data: Path) -> None:
    (data / "stand_in.py").write_text(STAND_IN, encoding="utf-8")
    home, port, looks, over = data / "data", spare_port(), [], threading.Event()
    home.mkdir()
    if name == "moved":
        for n, d in OLD.items():
            (home / n).write_text(json.dumps(d), encoding="utf-8")
        (home / ".webview").mkdir()
        (home / ".webview" / "x").write_text("the old window's", encoding="utf-8")
    began = time.monotonic()
    me = tw.Window(home, hidden=True, command=command(port, str(data / "stand_in.py")), find=lambda mine: looks.append(1) or [])
    hands = []

    def drive(me):
        try:
            wait(lambda: me.hwnd, 40)
            hands.append(Hand(me, port))
            hands[0].looks, hands[0].ended = looks, False
            if me.ready.wait(60):
                print(f"      the page was there {time.monotonic() - began:.1f} s after the start", flush=True)
            PARTS[name](hands[0])
        except Exception as e:  # its kind only: a code may be in it
            check("the check itself, after: " + last[0], False, type(e).__name__)
        if hands and hands[0].ended:
            print("window", me.hwnd, flush=True)
            os._exit(1 if bad else 0)
        if hands and hands[0].there():
            check("the window is gone", False)
            me.may_close = True
            me.control.close()
            me.shell.kill()
        over.set()

    def watch():
        front, end = [], time.monotonic() + 240
        while not over.wait(0.05):
            h = u.GetForegroundWindow() or 0
            if not front or front[-1][1] != h:
                front = [*front[-5:], (round(time.monotonic() - began, 2), h, class_name(h))]
            if (me.hwnd and h == me.hwnd) or time.monotonic() > end:
                print("FAIL  " + ("took the focus" if h == me.hwnd else "took too long") + ", stopped after:", last[0], front, time.strftime("%I:%M:%S %p"), flush=True)
                os._exit(1)
    threading.Thread(target=watch, daemon=True).start()
    me.run(drive)
    over.wait(30)
    f = home / "app.log"
    rest = [x for x in (f.read_text(encoding="utf-8").splitlines() if f.exists() else []) if x.strip() and not x.startswith("---")]
    want = LOG.get(name, [])
    check("the log says only what it should", all(any(x.startswith(w) for w in want) for x in rest) and bool(rest) == bool(want), "\n".join(rest[-12:]))
    check("no PIN in any file it wrote", not (hands and in_files(home, sorted(hands[0].pins))))
    if name == "moved":
        check("the same files afterwards", {n: json.loads((home / n).read_text(encoding="utf-8")) for n in OLD} == OLD,
              [(home / n).read_text(encoding="utf-8") for n in OLD])
        check("the old window's folder is left alone, the new one has its own", [p.name for p in (home / ".webview").iterdir()] == ["x"] and (home / ".window").is_dir())
    sys.stdout.flush()
    os._exit(1 if bad else 0)


def main() -> int:
    if len(sys.argv) == 3 and Path(sys.argv[2]).is_dir():
        one(sys.argv[1], Path(sys.argv[2]))
    failed, names = [], sys.argv[1:] or list(PARTS)
    for name in names:
        print(f"== {name}: {PARTS[name].__doc__.splitlines()[0]}", flush=True)
        data = Path(tempfile.mkdtemp(prefix="tetherwin-"))
        r = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), name, str(data)], timeout=300, creationflags=0x08000000,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        said = r.stdout.decode("utf-8", "replace").replace("\r", "")
        print(said, end="", flush=True)
        if name == "signout" and not r.returncode:
            at = [int(x.split()[1]) for x in said.splitlines() if x.startswith("window ")]
            check("the window goes with its program", len(at) == 1 and wait(lambda: not u.IsWindow(W.HWND(at[0])), 10), at)
        check("its files can be deleted", clean(data))
        if r.returncode or bad:
            failed.append(name)
            bad.clear()
    print("failed: " + ", ".join(failed) if failed else f"all ok, {len(names)} parts", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
