"""The server as the window's child: starting it, reading its pipe, stopping it, and finding other PhoneRemote servers.

It and everything it starts run in a job object (winapi.Job). When the window is gone, however that happened, the server's
stdin ends: it lets go of held mouse buttons and ends within some seconds, in a thread of its own if need be, and the job
ends the rest. What it says on its stdout (JSON lines, the PIN and the QR code among them) is handed on and never written
anywhere; what it says on stderr is for the log."""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

from . import winapi
from .about import ROOT

LOG_CAP = 1_000_000
LINE_CAP = 200_000
PORTS = (8765, 8784)  # where a server without --port looks for a free one


def python(root: Path = ROOT) -> Path | None:
    """The Python with the server's libraries: the program folder's own, or the one a folder up while this copy sits
    in its own folder inside the PhoneRemote folder."""
    for folder in (root, root.parent):
        exe = folder / ".venv" / "Scripts" / "python.exe"
        if exe.is_file():
            return exe
    return None


def environment() -> dict[str, str]:
    """The window's own, without what would change how the server's Python runs and what is meant for the window."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "PHONEREMOTE_", "WEBVIEW2_"))}
    return {**env, "PYTHONIOENCODING": "utf-8"}


class ServerLog:
    """data/server.log: at most 1 MB, then started over. No sign-in code gets in, even if the server printed one."""

    def __init__(self, path: Path, log=lambda text: None):
        self.path, self.lock, self.secrets = path, threading.Lock(), set()
        self.log, self.failed = log, False

    def clean(self, text: str) -> str:
        for s in tuple(self.secrets):
            text = text.replace(s, "(hidden)")
        text = re.sub(r"(#k=)[\w-]+", r"\1(hidden)", text)
        text = re.sub(r"(?i)(\bPIN:\s*)\S+", r"\1(hidden)", text)
        return re.sub(r"(?<!\d)\d{8}(?!\d)", "(hidden)", text)  # looks like a PIN: it may come before the pipe named it

    def add(self, text: str) -> None:
        data = (self.clean(text.rstrip("\r\n")) + "\n").encode("utf-8", "replace")
        why = None
        with self.lock:
            try:
                over = self.path.is_file() and self.path.stat().st_size + len(data) > LOG_CAP
                with open(self.path, "wb" if over else "ab") as f:
                    f.write(data[-LOG_CAP:])
                self.failed = False
            except OSError as e:
                why, self.failed = None if self.failed else type(e).__name__, True
        if why:  # once, until it works again
            self.log(f"server.log couldn't be written ({why})")


class Child:
    """One run of the server. said(message), printed(line) and ended(exit code) are called from its own threads;
    ended comes last and once."""

    def __init__(self, command: list[str], folder: Path, said, printed, ended):
        self.said, self.printed, self.ended = said, printed, ended
        self.write_lock = threading.Lock()
        self.gone = threading.Event()
        self.job = winapi.Job()
        try:
            self.p = winapi.Process(command, str(folder), environment(), self.job)
        except BaseException:
            self.job.close()
            raise
        self.readers = [threading.Thread(target=f, name=n, daemon=True)
                        for f, n in ((self._read, "server-pipe"), (self._read_log, "server-log"))]
        for t in self.readers:
            t.start()
        threading.Thread(target=self._watch, name="server-watch", daemon=True).start()

    def _lines(self, pipe):
        """Lines as text; one that is too long comes as None."""
        try:
            while True:
                raw = pipe.readline(LINE_CAP)
                if not raw:
                    return
                if len(raw) >= LINE_CAP and not raw.endswith(b"\n"):
                    while raw and not raw.endswith(b"\n"):
                        raw = pipe.readline(LINE_CAP)
                    yield None
                    continue
                yield raw.decode("utf-8", "replace")
        except (OSError, ValueError):
            return

    def _read(self) -> None:
        for line in self._lines(self.p.stdout):
            m = None
            if line is not None:
                try:
                    m = json.loads(line)
                except (ValueError, RecursionError):
                    pass
            try:
                if isinstance(m, dict):
                    self.said(m)
                elif line is None or line.strip():  # its text stays out of the log: it could hold a code
                    self.printed(f"[window] a line from the server that isn't a message ({len(line or '')} characters)")
            except Exception as e:  # only its kind, for the same reason
                self.printed(f"[window] a message from the server couldn't be used ({type(e).__name__})")

    def _read_log(self) -> None:
        for line in self._lines(self.p.stderr):
            if line:
                self.printed(line)

    def _watch(self) -> None:
        code = self.p.wait()
        for t in self.readers:  # its last words (why it stopped) count
            t.join(2)
        self.job.end()  # nothing it started stays either
        for t in self.readers:  # what it started may have held the pipes open
            t.join(1)
        self.job.close()
        self.gone.set()
        self._close_pipes()
        self.ended(code)

    def _close_pipes(self) -> None:
        for f in (self.p.stdin, self.p.stdout, self.p.stderr):
            if f is self.p.stdin or not any(t.is_alive() for t in getattr(self, "readers", ())):
                try:
                    f.close()
                except OSError:
                    pass

    def send(self, **message) -> bool:
        if self.gone.is_set():
            return False
        try:
            with self.write_lock:
                self.p.stdin.write(json.dumps(message).encode("ascii") + b"\n")
                self.p.stdin.flush()
            return True
        except (OSError, ValueError):  # it has just ended
            return False

    def pids(self) -> set[int]:
        return self.job.pids()

    def stop(self, wait: float = 10) -> bool:
        """Asks it to stop, waits, then ends it. True when it went by itself."""
        # In its own thread: a server that hangs doesn't read its pipe
        threading.Thread(target=self.send, kwargs={"do": "stop"}, name="server-stop", daemon=True).start()
        if self.gone.wait(wait):
            return True
        self.job.end()
        self.gone.wait(5)
        return False


# ---- other servers ---------------------------------------------------------------------------------------------------
def is_phoneremote(p: dict | None, starter: dict | None = None, root: Path = ROOT) -> bool:
    """Whether a process is a server.py in or under a PhoneRemote folder. starter: the process that started it."""
    if not p:
        return False
    scripts = [a for a in p["argv"][1:] if a.replace("\\", "/").rsplit("/", 1)[-1].lower() == "server.py"]
    if not scripts or not p["exe"].lower().rsplit("\\", 1)[-1].startswith("python"):
        return False
    script = scripts[0]
    where = os.path.dirname(os.path.normpath(os.path.join(p["folder"], script)))
    if not os.path.isabs(where):  # Windows didn't give its folder: the .venv it was started from says it too
        where = (starter or {}).get("exe", "")
    parts = [x.lower() for x in Path(where).parts]
    return "phoneremote" in parts or [x.lower() for x in root.parts] == parts[:len(root.parts)]


def others(mine: set[int] = frozenset(), ports: tuple[int, int] = PORTS) -> list[dict]:
    """[{"port": n}] of the PhoneRemote servers that aren't this window's. Only looks; nothing is ever done to them."""
    out, tree = [], None
    for port, pid in winapi.listeners(*ports).items():
        if pid in mine:
            continue
        p = winapi.process(pid)
        if p and tree is None:
            tree = winapi.processes()
        if p and is_phoneremote(p, winapi.process(tree.get(pid, ("", 0))[1])):
            out.append({"port": port})
    return out


def wait_port_free(port: int, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while winapi.listeners(port, port):
        if time.monotonic() > end:
            return False
        time.sleep(0.05)
    return True


def wait_for_port(port: int, pids: set[int], seconds: float = 8, wanted=lambda: True) -> None:
    """Windows gives a port back up to some seconds after its process has ended (the graphics driver tidies up first). The
    next server would take another port, with another address, so wait for that; for a port that someone else has, not.
    Ends early once it isn't wanted() any more."""
    end = time.monotonic() + seconds
    while port and wanted() and winapi.listeners(port, port).get(port) in pids and time.monotonic() < end:
        time.sleep(0.05)
