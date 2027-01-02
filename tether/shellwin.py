"""One window of the family, drawn by the shared Electron copy (no Edge, no WebView2). Part of the suite kit: change it
there, never in one app.

    sh = Shell(log=..., on_call=fn(name, args), on_closing=fn() -> bool, on_event=fn(dict))
    sh.open({...})      starts the window program and tells it what to show (see app/main.cjs, open())
    sh.wait()           until the window is closed; then sh.finish(): the page's calls and the window program have ended
    sh.js(code)         runs code in the page and returns its value (from any thread except a reader callback)
    sh.do("max")        a message to the window that waits for its answer; sh.post("max") does not wait

The app stays the main program; the window program is its child. They talk over a named pipe with a random name that
takes one connection, from that child only. When either side goes, the other one ends.

Each call from the page runs in a thread of its own. Those for which in_order(name, args) is True run one after another, in
the order the page sent them. guard(url, page) -> bool is asked before each request to the app's own web address."""
from __future__ import annotations

import _winapi
import ctypes
import itertools
import json
import os
import queue
import secrets
import subprocess
import threading
import time
import traceback
from ctypes import wintypes as W
from multiprocessing.connection import Client, Listener, wait
from pathlib import Path

# seconds
START_LIMIT = 30.0  # until the window program must have called back
STALL_LIMIT = 30.0  # a message the window program does not take: it hangs and is ended
GUARD_LIMIT = 5.0   # no answer from guard: the request is refused
CLOSE_WAIT = 3.0    # the window stays this long for calls that still run
CALL_LIMIT = 8.0    # and the app this long after it
END_LIMIT = 90.0    # for the window program to end. It waits until Windows has cleared its graphics process away: long on a full PC
ALONE_LIMIT = 30.0  # of that with no helper left to wait for: then it hangs
KILL_LIMIT = 10.0   # and this long after it was stopped
LOST_LIMIT = 1.0    # the same when it ended by itself or hangs: it puts nothing away any more
LOOK_EVERY = 0.5    # how often it is checked that the window is still there while its program says nothing
_k = ctypes.WinDLL("kernel32", use_last_error=True)
for _n, _a, _r in (
        ("GetNamedPipeClientProcessId", [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)], W.BOOL),
        ("GetCurrentThread", [], W.HANDLE), ("SetThreadPriority", [W.HANDLE, ctypes.c_int], W.BOOL),
        ("CancelIoEx", [W.HANDLE, ctypes.c_void_p], W.BOOL),
        ("CreateJobObjectW", [ctypes.c_void_p, W.LPCWSTR], W.HANDLE), ("CloseHandle", [W.HANDLE], W.BOOL),
        ("SetInformationJobObject", [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD], W.BOOL),
        ("QueryInformationJobObject", [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD, ctypes.c_void_p], W.BOOL),
        ("AssignProcessToJobObject", [W.HANDLE, W.HANDLE], W.BOOL)):
    _f = getattr(_k, _n)
    _f.argtypes, _f.restype = _a, _r
_adv = ctypes.WinDLL("advapi32", use_last_error=True)
_adv.GetNamedSecurityInfoW.argtypes = [W.LPCWSTR, ctypes.c_int, W.DWORD] + [ctypes.POINTER(ctypes.c_void_p)] * 5
_adv.GetNamedSecurityInfoW.restype = W.DWORD
_adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
_k.LocalFree.argtypes = [ctypes.c_void_p]
_u = ctypes.WinDLL("user32")
_u.GetWindowThreadProcessId.argtypes, _u.GetWindowThreadProcessId.restype = [W.HWND, ctypes.POINTER(W.DWORD)], W.DWORD


class ShellError(RuntimeError):
    pass


def _kind(e: BaseException) -> str:
    """The error's name and number for the log, without its text: that may hold a path."""
    n = getattr(e, "winerror", None) or getattr(e, "errno", None)
    return type(e).__name__ + (f" {n}" if n else "")


class _Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [("times", ctypes.c_int64 * 2), ("flags", W.DWORD), ("sets", ctypes.c_size_t * 2), ("active", W.DWORD),
                ("affinity", ctypes.c_size_t), ("classes", W.DWORD * 2), ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]


class _Counts(ctypes.Structure):  # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
    _fields_ = [("times", ctypes.c_int64 * 4), ("faults", W.DWORD), ("total", W.DWORD), ("active", W.DWORD), ("ended", W.DWORD)]


class _Job:
    """The window program and its helpers. Windows ends what is left of them when close() or the end of this process lets go."""

    def __init__(self, process: int):
        self.h = _k.CreateJobObjectW(None, None)
        lim = _Limits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        self.ok = bool(self.h and _k.SetInformationJobObject(self.h, 9, ctypes.byref(lim), ctypes.sizeof(lim))
                       and _k.AssignProcessToJobObject(self.h, process))

    def active(self) -> int:
        c = _Counts()
        return c.active if self.ok and _k.QueryInformationJobObject(self.h, 1, ctypes.byref(c), ctypes.sizeof(c), None) else 0

    def close(self) -> None:
        h, self.h, self.ok = self.h, None, False
        if h:
            _k.CloseHandle(h)


def _owner(path: Path) -> str:
    "The account a file or folder belongs to, as Windows' own number for it (SID)."
    sid, held, text = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    code = _adv.GetNamedSecurityInfoW(str(path), 1, 1, ctypes.byref(sid), None, None, None, ctypes.byref(held))
    if code:
        raise OSError(None, "owner", None, code)
    try:
        if not sid or not _adv.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            return ""
        try:
            return ctypes.wstring_at(text)
        finally:
            _k.LocalFree(text)
    finally:
        _k.LocalFree(held)


# Windows itself, its administrators and its installer: who can act as one of them needs no trick
WINDOWS = ("S-1-5-18", "S-1-5-32-544", "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464")


def _ours(place: Path) -> bool:
    """Any account may make folders at the root of a drive. So the program found there must belong to whoever owns this app's
    own files, or to Windows: each folder down to it, and what it starts with."""
    app = place / "resources" / "app"
    mine = {_owner(Path(__file__).resolve()), *WINDOWS}
    return all(_owner(p) in mine for p in (place.parent.parent, place.parent, place, place / "electron.exe", app.parent, app, *app.iterdir()))


def runtime(test: bool = False) -> Path:
    """The one shared copy of the window program on this PC. OVERARCH_SHELL names another one, for checks only."""
    here = Path(__file__).resolve()
    places = [os.environ.get("OVERARCH_SHELL") or "" if test else ""] + [p / "overarch" / "shell" / "runtime" for p in here.parents]
    for p in places:
        exe = Path(p) / "electron.exe" if p else None
        if exe and exe.is_file():
            if p == places[-1] and not _ours(p):
                raise ShellError(f"The window program at {exe} belongs to another account of this PC and was not started.")
            return exe
    raise ShellError("The shared window program is missing (overarch\\shell\\runtime\\electron.exe).")


class Shell:
    def __init__(self, log=print, on_call=None, on_closing=None, on_event=None, guard=None, in_order=None):
        self.log, self.on_call, self.on_closing, self.on_event = log, on_call, on_closing, on_event
        self.guard, self.in_order = guard, in_order
        self.hwnd = self.pid = 0
        self.leaving = False  # the window has been told that it may close
        self.by_hand = False  # the running question about closing comes from the X, Alt+F4 or the taskbar (parts only)
        self.patient = False  # a file is being dragged out: the window may take no messages for as long as that lasts
        self.proc = self.conn = self.job = None
        self.ids, self.waiting, self.lock = itertools.count(1), {}, threading.Lock()
        self.out, self.line = queue.SimpleQueue(), queue.SimpleQueue()  # messages to the window; calls that keep their order
        self.running, self.calls = 0, threading.Condition()
        self.shown, self.loaded, self.gone, self.has_window = (threading.Event() for _ in range(4))
        self.focused = self.closed = False  # closed: the window went the usual way, its program did not just die
        self.ended_itself = False  # it ended the pipe too: its last act
        self.laps: dict[str, int] = {}
        self.told: set[str] = set()

    def _once(self, text: str) -> None:
        """For what can come again and again: one line in the log per run."""
        if text not in self.told:
            self.told.add(text)
            self.log(text)

    # ---- start and end
    def open(self, cfg: dict, profile: Path, name: str = "app") -> None:
        exe = runtime(bool(cfg.get("hidden")))
        first = self._line({"do": "open", **cfg, "guard": int(GUARD_LIMIT * 1000) if self.guard else 0})
        address = r"\\.\pipe\overarch-shell-" + secrets.token_hex(16)
        listener = Listener(address, "AF_PIPE")
        got: list = []

        def accept():
            try:
                got.append(listener.accept())
            except Exception as e:  # noqa: BLE001
                got.append(e)
        t = threading.Thread(target=accept, name="accept", daemon=True)
        try:
            env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("ELECTRON_", "NODE_", "CHROME_"))}
            env.update(OVERARCH_SHELL_PIPE=address, OVERARCH_SHELL_T0=str(int(time.time() * 1000)))
            Path(profile).mkdir(parents=True, exist_ok=True)
            self.proc = subprocess.Popen([str(exe), f"--user-data-dir={Path(profile).resolve()}", f"--shell-name={name}",
                                          *(["--mute-audio"] if cfg.get("hidden") or os.environ.get("TESTS_SILENT") == "1" else [])], env=env,
                                         cwd=str(exe.parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL)
            self.job = _Job(int(self.proc._handle))
            if not self.job.ok:
                self.log("The window program could not be tied to this app; it ends by itself.")
            t.start()
            end = time.time() + START_LIMIT
            while not got and time.time() < end and self.proc.poll() is None:
                t.join(0.05)
            if not got or isinstance(got[0], Exception):
                why = f", {_kind(got[0])}" if got else ""
                raise ShellError(f"The window program did not start (exit code {self.proc.poll()}{why}).")
            pid = ctypes.c_ulong()
            if not _k.GetNamedPipeClientProcessId(got[0].fileno(), ctypes.byref(pid)) or pid.value != self.proc.pid:
                raise ShellError("A stranger answered instead of the window program.")
        except BaseException:
            self.kill()
            if self.job:
                self.job.close()
            listener.close()
            if t.is_alive():
                try:  # accept() can't be called off: it gets this connection
                    Client(address).close()
                except OSError as e:
                    self.log(f"window: the unused pipe could not be called off: {_kind(e)}")
                t.join(2)
            if got and not isinstance(got[0], Exception):
                got[0].close()
            raise
        listener.close()
        self.conn = got[0]
        self.out.put(first)
        self.writer = threading.Thread(target=self._write, name="window-out", daemon=True)
        self.writer.start()
        for name, work in (("window", self._read), ("in-order", self._in_order)):
            threading.Thread(target=work, name=name, daemon=True).start()

    def wait(self, timeout: float | None = None) -> bool:
        return self.gone.wait(timeout)

    def calls_done(self, limit: float) -> bool:
        """Waits until no call from the page is running any more."""
        with self.calls:
            return self.calls.wait_for(lambda: self.running == 0, limit)

    def finish(self) -> None:
        """After wait(). The app may end or open the same profile again only when this has returned."""
        if not self.calls_done(CALL_LIMIT):
            self.log(f"window: {self.running} call(s) of the page still running after {CALL_LIMIT:.0f} s, left behind")
        self.line.put(None)
        begun = time.monotonic()
        if not self._ended(END_LIMIT if self.closed or self.leaving else LOST_LIMIT):
            # never stop it before the limit: its page's last change reaches the disk after the pipe's end
            self.laps["stopped"] = 1
            self.log(f"window: its program had not ended after {time.monotonic() - begun:.0f} s and was stopped")
            self.kill()
            self.job.close()  # its helpers too
            if not self._ended(KILL_LIMIT):
                self.log(f"window: its program was still there {KILL_LIMIT:.0f} s after that")
        self.laps["ended"] = round((time.monotonic() - begun) * 1000)
        self.job.close()

    def _ended(self, limit: float) -> bool:
        me = _k.GetCurrentThread()
        _k.SetThreadPriority(me, 2)  # above normal while it waits, so it gets its turns
        try:
            return self._ends(limit)
        finally:
            _k.SetThreadPriority(me, 0)

    def _ends(self, limit: float) -> bool:
        begun = helped = time.monotonic()  # never raise the child's thread priorities: a scanner takes that for malware
        while self.proc.poll() is None or self.job.active():
            now = time.monotonic()
            if self.job.active() > 1:
                helped = now
            if now - begun > limit or now - helped > ALONE_LIMIT:
                return False
            time.sleep(0.02)
        return True

    def kill(self) -> None:
        """Our own child, at once. Its helpers end by themselves without it; job.close() ends what is left."""
        if self.proc and self.proc.poll() is None:
            self.proc.kill()

    # ---- messages
    @staticmethod
    def _line(o: dict) -> bytes:
        return (json.dumps(o, allow_nan=False) + "\n").encode("utf-8")  # NaN is no JSON: the window could not read it

    def _send(self, o: dict) -> bool:
        data = self._line(o)
        if self.gone.is_set():
            return False
        self.out.put(data)
        return True

    def _write(self) -> None:
        """The only thread that writes, so a window that takes nothing holds up nobody else."""
        while (data := self.out.get()) is not None and not self.gone.is_set():
            try:
                ov, err = _winapi.WriteFile(self.conn.fileno(), data, overlapped=True)
                stuck = err == _winapi.ERROR_IO_PENDING and self._stuck(ov)
                while stuck and self.patient and not self.gone.is_set():
                    stuck = self._stuck(ov)
                if stuck:
                    ov.cancel()
                    ov.GetOverlappedResult(True)  # Windows has let go of the message
                    self.log(f"window: it took no message for {STALL_LIMIT:.0f} s and was stopped")
                    self.kill()
                    return
                if ov.GetOverlappedResult(True)[1]:
                    return
            except OSError as e:
                if not (self.gone.is_set() or self.leaving or self.closed):
                    self.log(f"window: a message could not be sent: {_kind(e)}")
                return

    @staticmethod
    def _stuck(ov) -> bool:
        return _winapi.WaitForMultipleObjects([ov.event], False, int(STALL_LIMIT * 1000)) != _winapi.WAIT_OBJECT_0

    def post(self, do: str, **kw) -> bool:
        return self._send({"do": do, **kw})

    def do(self, do: str, timeout: float = 10.0, **kw):
        i, box = next(self.ids), {"e": threading.Event()}
        with self.lock:
            self.waiting[i] = box
        try:
            if not self._send({"do": do, "id": i, **kw}) or self.gone.is_set():
                raise ShellError("The window is closed.")
            if not box["e"].wait(timeout):
                raise ShellError(f"The window did not answer ({do}).")
        finally:
            with self.lock:
                self.waiting.pop(i, None)
        if box.get("err"):
            raise ShellError(box["err"])
        return box.get("value")

    def js(self, code: str, timeout: float = 30.0, gesture: bool = False):
        return self.do("js", timeout, code=code, gesture=gesture)

    def _read(self) -> None:
        """Until the pipe ends or the window has gone without a word. A killed program's pipe can stay open after its window
        has gone."""
        rest = b""
        try:
            while True:
                if not wait([self.conn], LOOK_EVERY):
                    if self._there():
                        continue
                    break
                rest += self.conn.recv_bytes()
                *lines, rest = rest.split(b"\n")
                for line in lines:
                    self._take(json.loads(line))
        except EOFError:
            self.ended_itself = self.closed
        except OSError as e:
            self.ended_itself = self.closed
            if not self.closed:
                self.log(f"window: its pipe broke: {_kind(e)}")
        except Exception:  # noqa: BLE001
            self.log(traceback.format_exc())
        finally:
            self.gone.set()
            with self.lock:
                for box in self.waiting.values():
                    box["err"] = "The window is closed."
                    box["e"].set()
            self.out.put(None)
            try:
                while self.writer.is_alive():  # a killed program's pipe can stay open: its last message is called off first
                    _k.CancelIoEx(self.conn.fileno(), None)
                    self.writer.join(0.05)
                self.conn.close()
            except OSError as e:
                self.log(f"window: its pipe could not be closed: {_kind(e)}")

    def _there(self) -> bool:
        """Is the window still there? One that may close, or has not come yet, says so itself: its pipe ends."""
        pid = W.DWORD()
        return not self.hwnd or self.leaving or bool(_u.GetWindowThreadProcessId(self.hwnd, ctypes.byref(pid)) and pid.value == self.pid)

    def _take(self, m: dict) -> None:
        ev = m.get("ev")
        if ev == "done":
            with self.lock:
                box = self.waiting.get(m.get("id"))
            if box:
                box.update(value=m.get("value"), err=m.get("err"))
                box["e"].set()
            return
        if ev == "call":
            with self.calls:
                self.running += 1
            if self._keeps_order(m):
                self.line.put(m)
            else:
                threading.Thread(target=self._call, args=(m,), name=str(m.get("name"))[:40], daemon=True).start()
            return
        if ev == "guard":
            threading.Thread(target=self._guard, args=(m,), name="guard", daemon=True).start()
            return
        if ev == "closing":
            threading.Thread(target=self._closing, args=(m,), name="closing", daemon=True).start()
            return
        if ev == "lap":
            self.laps[m["name"]] = m["ms"]
        elif ev == "window":
            self.pid, self.hwnd = int(m["pid"]), int(m["hwnd"])
            self.has_window.set()
        elif ev == "shown":
            self.shown.set()
        elif ev == "loaded":
            self.loaded.set()
        elif ev == "closed":
            self.closed = True
        elif ev in ("focus", "blur"):
            self.focused = ev == "focus"
        if self.on_event:
            try:
                self.on_event(m)
            except Exception:  # noqa: BLE001
                self.log(traceback.format_exc())

    def _keeps_order(self, m: dict) -> bool:
        try:
            return bool(self.in_order and self.in_order(m["name"], m["args"]))
        except Exception as e:  # noqa: BLE001  odd arguments; the call itself refuses them
            self._once(f"window: in_order failed for {str(m.get('name'))[:40]}: {_kind(e)}")
            return True

    def _in_order(self) -> None:
        while (m := self.line.get()) is not None:
            self._call(m)

    def _call(self, m: dict) -> None:
        try:
            out = {"ok": self.on_call(m["name"], m["args"])}
            self._line(out)
        except PermissionError as e:
            out = {"err": "refused"}
            if e.errno is not None:  # Windows refused a file, not the kit the call
                self.log(f"window: {str(m.get('name'))[:40]} failed: {_kind(e)}")
                out = {"err": "failed"}
        except Exception:  # noqa: BLE001
            self.log(traceback.format_exc())
            out = {"err": "failed"}
        self._send({"do": "answer", "id": m["id"], "value": out})
        with self.calls:
            self.running -= 1
            self.calls.notify_all()

    def _guard(self, m: dict) -> None:
        try:
            yes = self.guard(m["url"], m["page"]) is True
        except Exception:  # noqa: BLE001
            self.log(traceback.format_exc())
            yes = False
        self._send({"do": "answer", "id": m["id"], "value": yes})

    def _closing(self, m: dict) -> None:
        self.by_hand = m.get("hand") is True
        try:
            yes = self.on_closing() is not False if self.on_closing else True
        except Exception:  # noqa: BLE001
            self.log(traceback.format_exc())
            yes = False  # nobody knows what is unsaved: the window stays
        if yes:
            self.calls_done(CLOSE_WAIT)
            self.leaving = True
        self._send({"do": "answer", "id": m["id"], "value": yes})
