"""What an app can ask for beyond its window (kit/shell/README.md, "Parts"). suitewin.py loads this file only for an app whose
window class says parts = {...}. Part of the suite kit: change it there, never in one app.

    "text": True              right-click in text: Cut, Copy, Paste, Select all
    "size": True              Ctrl and + - 0: everything larger or smaller, 80 to 150 %
    "keep": {...}             what the page may remember until next time: a tuple of choices, a range, bool or "id"
    "words": True             red lines under misspelled words, from the kit's own list
    "drag": True              files dragged out of the window: the app defines drag_file(id) and drag_folders()
    "tray": True              an icon beside the clock; the X puts the window away
    "startup": True           (with tray) a switch "Start with Windows"
    "hotkey": "Super+Alt+O"   (with tray) shows and hides the window from anywhere

The app may define: tray_menu() -> [{"id", "text", "on", "off", "items"} or "-"], tray_click(id), own_words() -> words,
own_word(word, add), started_quietly(). quit() ends the app for good."""
from __future__ import annotations

import ctypes
import math
import os
import re
import sys
import threading
import traceback
import winreg
from pathlib import Path

from . import suitewin

_kind = suitewin.shellwin._kind
QUIET = "--quiet-start"  # what Windows adds when it starts the app at sign-in: only the icon comes
SIZES = range(80, 151, 10)
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"  # Task Manager's switch; only read
LOOKS = 1.5  # seconds an app may take to end while its window is away before the window comes back: it may be asking something
KNOWN = {"text", "size", "keep", "words", "drag", "tray", "startup", "hotkey"}
_ID, _WORD = re.compile(r"[\w.:\-]{1,80}"), re.compile(r"[^\W\d_](?:[^\W\d_]|['\u2019\-]){0,59}")


def key_ok(key) -> bool:
    """Two of Win, Ctrl, Alt, Shift and a letter, digit, F key or Space. Never Ctrl+Alt without Win: that is AltGr, with which
    many keyboards type. Never one key alone: every other program would lose it."""
    if type(key) is not str:
        return False
    *mods, last = key.split("+")
    return (mods == [m for m in ("Super", "Ctrl", "Alt", "Shift") if m in mods] and len(mods) >= 2 and mods != ["Alt", "Shift"]
            and not ("Ctrl" in mods and "Alt" in mods and "Super" not in mods)
            and bool(re.fullmatch(r"[A-Z0-9]|F([1-9]|1\d|2[0-4])|Space", last)))


class Parts:
    def __init__(self, win, icon, relaunch: str):
        self.win, self.want, self.relaunch = win, dict(win.parts), relaunch
        odd = set(self.want) - KNOWN
        if odd:
            raise ValueError(f"parts: unknown {sorted(odd)}")
        if not self.want.get("tray") and (self.want.get("startup") or self.want.get("hotkey")):
            raise ValueError("parts: startup and hotkey need tray")
        if self.want.get("startup") and not relaunch:
            raise ValueError("parts: startup needs show_window(relaunch=...), the command that starts the app")
        if self.want.get("hotkey") and not key_ok(self.want["hotkey"]):
            raise ValueError("parts: hotkey")
        kept = win.kept(win.LOOK)
        self.size = kept.get("text_size") if self.want.get("size") and kept.get("text_size") in SIZES else 100
        self.stay = kept.get("stay_by_clock") is not False
        self.told = kept.get("stay_told") is True
        self.key = kept.get("hotkey") if key_ok(kept.get("hotkey")) or kept.get("hotkey") == "" else self.want.get("hotkey", "")
        self.key_free = True
        self.red = kept.get("spelling") is not False
        self.icon = str(icon) if icon else ""
        self.quiet = bool(self.want.get("startup")) and QUIET in sys.argv
        self.tray, self.away, self.asking = bool(self.want.get("tray")), False, False
        self._spelling, self._own, self._ignored, self._lock = None, None, set(), threading.Lock()
        self._dragging, self._said = threading.Lock(), set()
        on = lambda part, *names: names if self.want.get(part) else ()  # noqa: E731
        self.names = [*(on("text", "win_edit") or on("words", "win_edit")), *on("size", "win_size"), *on("keep", "win_keep", "win_kept"),
                      *on("words", "win_words", "win_spell", "win_word", "win_spelling"), *on("drag", "win_dragout"),
                      *on("tray", "win_stay"), *on("startup", "win_startup"), *on("hotkey", "win_hotkey"), "win_parts"]
        self.saves = {"win_size", "win_keep", "win_word", "win_spelling", "win_stay", "win_startup", "win_hotkey"}

    def config(self) -> dict:
        w, out = self.want, {}
        if w.get("text") or w.get("words"):
            out["text"] = True
        if w.get("size"):
            out["size"] = self.size
        if w.get("words"):
            out["words"] = True
        if w.get("drag"):
            out["drag"] = {}
        if w.get("tray"):
            out.update(tray={"icon": self.icon}, quiet=self.quiet)
        if w.get("hotkey"):
            out["hotkey"] = self.key
        return {**out, **(getattr(self.win, "check_parts", {}) if self.win.hidden else {})}

    def allowed(self, name: str, args: list) -> bool:
        one = args[0] if len(args) == 1 else None
        if name in ("win_parts", "win_kept"):
            return not args
        if name == "win_edit":
            return one in ("cut", "copy", "paste", "selectAll")
        if name == "win_size":
            return type(one) is int and one in SIZES
        if name == "win_keep":
            return len(args) == 2 and type(args[0]) is str and args[0] in (self.want["keep"] or {}) and self._fits(*args)
        if name == "win_words":
            return type(one) is list and len(one) <= 400 and all(type(w) is str and len(w) <= 60 for w in one)
        if name == "win_spell":
            return type(one) is str and len(one) <= 60
        if name == "win_word":
            return len(args) == 2 and type(args[0]) is str and bool(_WORD.fullmatch(args[0])) and args[1] in ("add", "remove", "ignore")
        if name in ("win_spelling", "win_stay", "win_startup"):
            return type(one) is bool
        if name == "win_dragout":
            return type(one) is list and 1 <= len(one) <= 50 and all(type(i) is str and 0 < len(i) <= 200 for i in one)
        return name == "win_hotkey" and (one == "" or key_ok(one))

    def _save(self, **new) -> bool:
        w = self.win
        try:
            with suitewin._saving:
                if w._write(w.LOOK, {**w._read(w.LOOK), **new}) is not False:
                    return True
            w.log(f"{', '.join(new)} not saved in {w.LOOK}")
        except OSError as e:
            w.log(f"{', '.join(new)} not saved in {w.LOOK}: {_kind(e)}")
        return False

    def _once(self, text: str) -> None:
        """For what is asked again and again: one line in the log per run."""
        if text not in self._said:
            self._said.add(text)
            self.win.log(text)

    def _own_thread(self, fn, *a) -> None:
        def run():
            try:
                fn(*a)
            except suitewin.shellwin.ShellError as e:
                sh = self.win.shell
                if not (sh.gone.is_set() or sh.leaving):  # else the window has gone meanwhile
                    self.win.log(f"{getattr(fn, '__name__', 'part').strip('_')}: {e}")
            except Exception:
                self.win.log(traceback.format_exc())
        threading.Thread(target=run, name=getattr(fn, "__name__", "part"), daemon=True).start()

    # ---- the page's messages -------------------------------------------------------------------------------------------
    def win_parts(self) -> dict:
        w, out = self.want, {}
        if w.get("size"):
            out["size"] = self.size
        if w.get("words"):
            out["words"] = self.red
        if self.tray:
            out["stay"] = self.stay
            if w.get("startup"):
                out["startup"] = self.startup()
            if w.get("hotkey"):
                out["hotkey"] = {"key": self.key, "usual": w["hotkey"], "free": self.key_free}
        return out

    def win_edit(self, what: str) -> dict:
        self.win.shell.do("edit", what=what)
        return {"ok": True}

    def win_size(self, percent: int) -> dict:
        self.size = percent
        self.win.shell.do("size", percent=percent)
        return {"ok": self._save(text_size=percent)}

    def slack(self) -> int:
        """How many pixels the page's size may differ from the window's: one of the page's own is that large."""
        return max(2, math.ceil(3 * self.size / 100)) if self.want.get("size") else 2

    # ---- what the page remembers
    def _fits(self, name: str, value) -> bool:
        kind = self.want["keep"].get(name)
        if kind == "id":
            return type(value) is str and bool(_ID.fullmatch(value))
        if kind is bool:
            return type(value) is bool
        if isinstance(kind, range):
            return type(value) is int and value in kind
        return kind is not None and any(type(value) is type(k) and value == k for k in kind)

    def win_kept(self) -> dict:
        return {k: v for k, v in self.win.kept("left.json").items() if self._fits(k, v)}

    def win_keep(self, name: str, value) -> dict:
        w = self.win
        try:
            old = w._read("left.json")
            if old.get(name) != value:
                if w._write("left.json", {**{k: v for k, v in old.items() if self._fits(k, v)}, name: value}) is False:
                    w.log(f"{name} not kept")
                    return {"ok": False}
            return {"ok": True}
        except OSError as e:
            w.log(f"{name} not kept: {_kind(e)}")
            return {"ok": False}

    # ---- spelling
    def spelling(self):
        with self._lock:
            if self._spelling is None:
                from . import spelling
                self._spelling = spelling.Spelling(Path(__file__).resolve().parent / "words")
            return self._spelling

    def own(self) -> set[str]:
        'Details left out.'
        from .spelling import plain
        if self._own is None:
            f = getattr(self.win, "own_words", None)
            got = f() if f else self.win.kept("words.json").get("words") or []
            self._own = {plain(str(x)).lower() for x in got}
        return self._own

    def new_words(self) -> None:
        """The app's own words are others now (another book): the red lines are drawn again."""
        self._own = None
        self.win.shell.post("again")

    def _mine(self, word: str) -> str | None:
        from .spelling import plain
        w = plain(word).lower()
        ways = (w, w[:-2] if w.endswith("'s") else w)
        return next((x for x in ways if x in self.own()), None) or next((x for x in ways if x in self._ignored), None)

    def win_words(self, words: list) -> list:
        """Which of these words are wrong."""
        if not self.red:
            return []
        s = self.spelling()
        return [w for w in words if not s.right(w) and self._mine(w) is None]

    def win_spell(self, word: str) -> dict:
        s = self.spelling()
        wrong = self.red and not s.right(word)
        mine = self._mine(word) if wrong else None
        return {"wrong": wrong and mine is None, "mine": mine is not None and mine in self.own(), "near": s.near(word) if wrong and mine is None else []}

    def win_word(self, word: str, what: str) -> dict:
        from .spelling import plain
        w = plain(word)
        if what == "ignore":  # until the app is closed
            self._ignored.add(w.lower())
            self.new_words()
            return {"ok": True}
        if what == "remove":
            w = self._mine(word) or w.lower()
        f = getattr(self.win, "own_word", None)
        if f:
            ok = f(w, what == "add") is not False
        else:
            try:
                old = [x for x in self.win._read("words.json").get("words") or [] if str(x).lower() != w.lower()]
                ok = self.win._write("words.json", {"words": sorted(old + [w] if what == "add" else old, key=str.lower)}) is not False
                why = ""
            except OSError as e:
                ok, why = False, f": {_kind(e)}"
            if not ok:
                self.win.log(f"words.json not saved{why}")
        self.new_words()
        return {"ok": ok}

    def win_spelling(self, on: bool) -> dict:
        self.red = on
        self.win.shell.post("again")
        return {"ok": self._save(spelling=on)}

    # ---- a file dragged out: the page names ids, the app says which files those are, and they have to lie where it allows
    def _files(self, ids: list) -> list[str] | None:
        roots = [Path(os.path.realpath(f)) for f in self.win.drag_folders()]
        out = []
        for i in ids:
            f = self.win.drag_file(i)
            real = Path(os.path.realpath(f)) if f else None
            if not real or not real.is_file() or not any(r in real.parents for r in roots):
                why = "the app knows no such file" if not f else "the file is gone" if not real.is_file() else "outside the app's folders"
                self.win.log(f"not dragged out, {why}: {str(i)[:80]!r}")
                return None
            out.append(str(real))
        return list(dict.fromkeys(out))

    def win_dragout(self, ids: list) -> dict:
        files, sh = self._files(ids), self.win.shell
        if not files:
            return {"ok": False, "why": "gone"}
        if not self._dragging.acquire(blocking=False):
            return {"ok": False, "why": "busy"}
        sh.patient = True  # until drag-end
        ok = False
        try:
            ok = sh.do("drag", files=files) is True
        finally:
            if not ok:
                self._dragged()
        return {"ok": ok}

    def _dragged(self) -> None:
        self.win.shell.patient = False
        if self._dragging.locked():
            self._dragging.release()

    # ---- beside the clock ----------------------------------------------------------------------------------------------
    def event(self, m: dict) -> None:
        """Reader thread: short work only."""
        ev = m.get("ev")
        if ev in ("away", "back"):
            self.away = ev == "away"
        elif ev == "quiet":
            self.away = True
            if f := getattr(self.win, "started_quietly", None):
                self._own_thread(f)
        elif ev == "shown":
            self.away = False
        elif ev == "tray-failed":
            self.tray = False
            self.win.log(f"no icon beside the clock: {m.get('why')}")
        elif ev == "tray-menu":
            self._own_thread(self._menu, m["id"])
        elif ev == "tray":
            self._own_thread(self._click, str(m.get("id")))
        elif ev == "hotkey":
            self._own_thread(self._hotkey)
        elif ev == "hotkey-state":
            self.key_free = m.get("ok") is True
        elif ev in ("drag-end", "drag-failed"):
            if ev == "drag-failed":
                self.win.log(f"drag: {m.get('why')}")
            else:
                self._dragged()

    def put(self, tip: str | None = None, icon: Path | None = None) -> bool:
        """Another text or picture for the icon beside the clock."""
        return self.tray and self.win.shell.do("tray", **({"tip": tip} if tip is not None else {}), **({"icon": str(icon)} if icon else {})) is True

    def _menu(self, ask: int) -> None:
        own = []
        if f := getattr(self.win, "tray_menu", None):
            try:
                own = list(f())
            except Exception:
                self.win.log(traceback.format_exc())
        out = [{"id": "k:open", "text": f"Open {self.win.title}"}, *(["-", *own] if own else []), "-"]
        if self.want.get("startup"):
            out.append({"id": "k:startup", "text": "Start with Windows", "on": self.startup()["on"]})
        out.append({"id": "k:quit", "text": f"Quit {self.win.title}"})
        self.win.shell._send({"do": "answer", "id": ask, "value": out})

    def _click(self, item: str) -> None:
        if item == "k:open":
            self.win.forward()
        elif item == "k:quit":
            self.win.quit()
        elif item == "k:startup":
            self.win_startup(not self.startup()["on"])
        elif f := getattr(self.win, "tray_click", None):
            f(item)

    def hide(self) -> bool:
        """Puts the window away; it stays loaded."""
        if not self.tray:
            return False
        try:
            self.win.save_place()
        except Exception:
            self.win.log(traceback.format_exc())
        if self.win.shell.do("away") is True:
            return True
        self.win.log("the window could not be put away: there is no icon beside the clock")
        return False

    def stays(self) -> bool:
        """Asked at every closing. True: only put away. That is so for the X, Alt+F4 and the taskbar's Close, never for a
        close message from another program (a restart, Overarch's Close): two copies would run otherwise."""
        if not (self.tray and self.win.shell.by_hand and self.stay):
            if self.away:
                t = threading.Timer(LOOKS, self.show_why)
                t.daemon = True
                t.start()
            return False
        self._own_thread(self._put_away)
        return True

    def _put_away(self) -> None:
        if not self.told:
            if self.asking:
                return
            self.asking = True
            try:
                sh = self.win.shell
                there = sh.js("!!(window.Suite&&Suite.stays)", 3)  # a page that hangs is put away without a word
                if there and sh.js("Suite.stays()", 86400) == "quit":
                    self.told = True
                    self._save(stay_told=True)
                    self.win.quit()
                    return
                if there:
                    self.told = True
                    self._save(stay_told=True)
            except suitewin.shellwin.ShellError as e:
                if self.win.shell.gone.is_set() or self.win.shell.leaving:
                    return
                self.win.log(f"put away without the first question: {e}")
            finally:
                self.asking = False
        self.hide()

    def show_why(self) -> None:
        'The app does not end, or asks something first:'
        if self.away and not self.win.shell.leaving:
            self.win.forward()

    def win_stay(self, on: bool) -> dict:
        self.stay = on
        return {"ok": self._save(stay_by_clock=on)}

    # ---- start with Windows
    def _run(self) -> tuple[str, str, str] | None:
        """Key, Task Manager's key, name. A check has to name its own made-up key: never the real one."""
        if self.win.hidden:
            base = getattr(self.win, "check_run_key", "")
            if not base or "currentversion" in base.lower():
                return None
            return base + r"\Run", base + r"\Approved", self.win.title
        return RUN, APPROVED, self.win.title

    def startup(self) -> dict:
        'on:'
        at = self._run()
        if not at:
            return {"on": False, "blocked": False}
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, at[0]) as k:
                there = winreg.QueryValueEx(k, at[2])[0] == self._command()
        except FileNotFoundError:
            there = False  # no entry
        except OSError as e:
            there = False
            self._once(f"start with Windows can't be read: {_kind(e)}")
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, at[1]) as k:
                state = winreg.QueryValueEx(k, at[2])[0]
                blocked = there and isinstance(state, bytes) and bool(state) and state[0] % 2 == 1
        except FileNotFoundError:
            blocked = False  # never switched off there
        except OSError as e:
            blocked = False
            self._once(f"Task Manager's switch for the start can't be read: {_kind(e)}")
        return {"on": there and not blocked, "blocked": blocked}

    def _command(self) -> str:
        return f"{self.relaunch} {QUIET}"

    def win_startup(self, on: bool) -> dict:
        at = self._run()
        if at:
            try:
                if on:
                    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, at[0]) as k:
                        winreg.SetValueEx(k, at[2], 0, winreg.REG_SZ, self._command())
                else:
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, at[0], 0, winreg.KEY_SET_VALUE) as k:
                        winreg.DeleteValue(k, at[2])
            except OSError as e:
                if on or not isinstance(e, FileNotFoundError):  # switched off with no entry there: done already
                    self.win.log(f"start with Windows not changed: {_kind(e)}")
        return self.startup()

    # ---- the hotkey
    def win_hotkey(self, key: str) -> dict:
        """'' switches it off. A taken one is not kept: the old one stays."""
        if self.win.shell.do("hotkey", key=key) is not True:
            return {"ok": False, "why": "taken"}
        self.key, self.key_free = key, True
        return {"ok": self._save(hotkey=key)}

    def _hotkey(self) -> None:
        w = self.win
        if not self.away and (w.hidden or w.shell.focused):
            if not self.hide():
                w.shell.post("min")
            return
        if self._full_screen():
            return
        w.forward()
        w.shell.post("js", code="window.Suite&&Suite.summoned&&Suite.summoned()")

    def _full_screen(self) -> bool:
        """A game, a film or a talk fills the screen: the key does nothing then."""
        if self.win.hidden:
            return bool(getattr(self.win, "check_full_screen", False))
        state = ctypes.c_int()
        hr = ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
        if hr:
            self._once(f"Windows didn't say whether a program fills the screen: {hr & 0xFFFFFFFF:#x}")
        return state.value in (2, 3, 4)  # busy, Direct3D full screen, presentation
