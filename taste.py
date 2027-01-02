"The work behind PhoneRemote's /pc/taste/..."
import importlib
import os
import sys
import threading
import time
import types
from pathlib import Path

from pc_tools import PcError

# PHONEREMOTE_TEST_OVERARCH=<folder with link/ and data/taste>: for the tests only. The PC window never passes it on.
OVERARCH = Path(os.environ.get("PHONEREMOTE_TEST_OVERARCH") or Path(__file__).resolve().parent.parent / "Overarch")
SHOWN = 300                 # boards in the list
FIRST = 4                   # pictures of a board shown in the list
RETRY = 30                  # seconds until a helper that could not be loaded is tried again
TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
         ".mp4": "video/mp4", ".webm": "video/webm"}
ALIAS = "overarch_link_for_tether"  # what Overarch's folder "link" is called in here: no name of ours can clash with it
HELPER = ("safe.py", "tastekit/__init__.py", "tastekit/store.py")
_loading = threading.Lock()
_helper = [None, None, 0.0]  # which files, what came of them (None: they could not be loaded), when
_counted = [None, 0, 0.0]    # the state of the store, how many boards were open in it, and when they were counted
RECOUNT = 60                # seconds a count holds at most: a board whose file was held for a moment is missing in it


class Said(PcError):
    'Details left out.'
    def __init__(self, text):
        super().__init__("refused", 409)
        self.text = text


# ---------------------------------------------------------------- Overarch's helper
def _load(link):
    for name in [n for n in sys.modules if n == ALIAS or n.startswith(ALIAS + ".")]:
        del sys.modules[name]
    package = types.ModuleType(ALIAS)  # stands for the folder; its __init__.py is not run
    package.__path__ = [str(link)]
    sys.modules[ALIAS] = package
    importlib.invalidate_caches()
    was, sys.dont_write_bytecode = sys.dont_write_bytecode, True  # nothing of ours in Overarch's folder
    try:
        kit = importlib.import_module(ALIAS + ".tastekit.store")
        for name in ("Store", "BOARD", "ITEM", "VERDICTS", "MOST_WORDS", "Refused"):
            getattr(kit, name)
        return kit
    finally:
        sys.dont_write_bytecode = was


def helper():
    """Overarch's store module, or None. Looked up again when its files change: Overarch may be updated meanwhile."""
    link = OVERARCH / "link"
    try:
        files = str(link), *((s.st_mtime_ns, s.st_size) for s in ((link / name).stat() for name in HELPER))
    except FileNotFoundError:
        return None
    with _loading:
        if files != _helper[0] or (_helper[1] is None and time.monotonic() - _helper[2] > RETRY):
            try:
                kit = _load(link)
            except Exception as e:
                kit = None
                if files != _helper[0]:
                    print(f"[!] Overarch's taste helper could not be loaded ({type(e).__name__})")
            _helper[:] = files, kit, time.monotonic()
        return _helper[1]


def _open():
    """(the helper, its store). The store's own functions would make the folder, so nothing goes on without it."""
    kit, root = helper(), OVERARCH / "data" / "taste"
    if not kit or not root.is_dir():
        raise PcError("no_taste", 404)
    return kit, kit.Store(root)


def _run(work, body, form):
    """work(kit, store, what the phone said). `form`: each thing it has to say, and whether it is right."""
    kit, store = _open()
    said = {}
    for name in form:
        said[name] = value = body.get(name)
        if not RIGHT[name](kit, value):
            raise PcError("too_long" if name == "words" and type(value) is str else "bad_request",
                          413 if name == "words" and type(value) is str else 400)
    try:
        return work(kit, store, **said)
    except kit.Refused as e:
        raise Said(str(e)) from None


RIGHT = {"id": lambda kit, v: type(v) is str and kit.BOARD.fullmatch(v) is not None,
         "item": lambda kit, v: type(v) is str and kit.ITEM.fullmatch(v) is not None,
         "about": lambda kit, v: v == "" or RIGHT["item"](kit, v),  # "": the whole board
         "verdict": lambda kit, v: type(v) is str and (v == "" or v in kit.VERDICTS),  # "": taken back
         "words": lambda kit, v: type(v) is str and len(v) <= kit.MOST_WORDS,
         "n": lambda kit, v: type(v) is int and 0 < v < 10 ** 9,
         "small": lambda kit, v: type(v) is bool}


# ---------------------------------------------------------------- reading
def state(body):
    """Asked every few seconds: one small file, and the boards themselves only after a change."""
    kit = helper()
    if not kit:
        return {"on": False}
    root = OVERARCH / "data" / "taste"
    if not root.is_dir():  # no session has put up a board yet
        return {"on": True, "rev": 0, "open": 0}
    store = kit.Store(root)
    rev = store.rev()
    if _counted[0] != (kit, str(root), rev) or time.monotonic() - _counted[2] > RECOUNT:
        _counted[:] = (kit, str(root), rev), sum(b["kind"] == "pictures" and not b["done"] for b in store.boards()), time.monotonic()
    return {"on": True, "rev": rev, "open": _counted[1]}


def _has_small(i):  # of a picture without a small one the store gives the picture itself
    return bool(i["small"]) or not i["film"]


def _short(kit, b):
    said = [n["words"] for n in b["notes"]] + [n["words"] for i in b["items"] for n in i["notes"] + i["marks"] if n["words"]]
    return {**{k: b[k] for k in ("id", "project", "title", "question", "made", "changed", "judged", "done")},
            "count": len(b["items"]), "votes": {v: sum(i["verdict"] == v for i in b["items"]) for v in kit.VERDICTS},
            "pictures": [{"item": i["id"], "film": i["film"], "small": _has_small(i), "verdict": i["verdict"]}
                         for i in b["items"][:FIRST]],
            "said": said[0][:200] if said else ""}


def _full(b):
    return {**{k: b[k] for k in ("id", "project", "title", "question", "made", "judged", "done", "last", "notes")},
            "items": [{**{k: i[k] for k in ("id", "label", "about", "film", "sound", "width", "height", "verdict", "notes", "marks")},
                       "small": _has_small(i)} for i in b["items"]]}


def boards(body):
    if helper() and not (OVERARCH / "data" / "taste").is_dir():
        return {"rev": 0, "boards": []}

    def work(kit, store):
        rev = store.rev()  # before the boards: a change in between is then news the next time
        return {"rev": rev, "boards": [_short(kit, b) for b in store.boards() if b["kind"] == "pictures"][:SHOWN]}
    return _run(work, body, ())


def _board(store, id):
    b = store.board(id)
    if b["kind"] != "pictures":  # the store's own shelf for verdicts from before it
        raise PcError("no_board", 404)
    return b


def board(body):
    def work(kit, store, id):
        rev = store.rev()
        return {"rev": rev, "board": _full(_board(store, id))}
    return _run(work, body, ("id",))


def picture(body):
    """(where it is, its type): for server.py to send, never for the phone."""
    def work(kit, store, id, item, small):
        if small and any(i["id"] == item and not _has_small(i) for i in store.board(id)["items"]):
            raise PcError("no_small", 404)  # a film without a still picture
        path = store.picture(f"{id}/{item}", small)
        kind = TYPES.get(path.suffix)
        root = os.path.normcase(os.path.realpath(store.root))
        if not kind or os.path.commonpath([root, os.path.normcase(os.path.realpath(path))]) != root:
            raise PcError("no_board", 404)
        return path, kind
    return _run(work, body, ("id", "item", "small"))


def _now(store, b):
    return {"rev": store.rev(), "board": _full(b)}


def judge(body):
    """The verdict he wants there to be, "" for none. The same one twice (a double tap, an answer that got lost) is kept once."""
    def work(kit, store, id, item, verdict):
        b = _board(store, id)
        now = next((i["verdict"] for i in b["items"] if i["id"] == item), None)
        if now is None:
            raise PcError("no_board", 404)
        if now == verdict:
            return _now(store, b)
        if verdict:
            return _now(store, store.add_verdict(id, item, verdict, via="phone"))
        every = [e["n"] for e in b["events"] if e["item"] == item and e["verdict"] in kit.VERDICTS]
        return _now(store, store.add_verdict(id, item, "removed", via="phone", of=every))
    return _run(work, body, ("id", "item", "verdict"))


def say(body):
    def work(kit, store, id, about, words):
        _board(store, id)
        return _now(store, store.add_verdict(id, about, "note", words, via="phone"))
    return _run(work, body, ("id", "about", "words"))


def remove(body):
    """One line that he wrote or marked."""
    def work(kit, store, id, n):
        e = next((e for e in _board(store, id)["events"] if e["n"] == n), None)
        return _now(store, store.add_verdict(id, e["item"] if e else "", "removed", via="phone", of=[n]))
    return _run(work, body, ("id", "n"))


def undo(body):
    """n: the newest line the phone showed. When something newer was said meanwhile, the store takes nothing back."""
    def work(kit, store, id, n):
        _board(store, id)
        return _now(store, store.undo(id, via="phone", last=n))
    return _run(work, body, ("id", "n"))


def done(body):
    def work(kit, store, id):
        b = _board(store, id)
        return _now(store, b if b["done"] else store.add_verdict(id, "", "done", via="phone"))
    return _run(work, body, ("id",))
