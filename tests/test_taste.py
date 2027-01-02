"""The /pc/taste routes: who may use them, what goes in, what comes out, and what happens when Overarch's store is missing
or damaged. Overarch's own helper runs here, copied into a temp folder with a store of its own; the real store is never
opened. It needs a copy of the helper on this PC (Overarch 2.0.0).

Run from staging/:  ../.venv/Scripts/python.exe -m unittest tests.test_taste
"""
import _winapi
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.test_routes import BODIES, Routes, S  # noqa: E402

T = S.taste
SOURCES = [Path(p) for p in (r"D:\claude\overarch\link", r"D:\claude\claude app\work\claude-needs\overarch\link")]
SOURCE = next((p for p in SOURCES if (p / "tastekit" / "store.py").is_file()), None)
print(f"[taste helper: {SOURCE}]", file=sys.stderr)
TASTE = {p: b for p, b in BODIES.items() if p.startswith("/pc/taste/")}
READS, WRITES = ("boards", "board", "picture"), ("judge", "say", "remove", "undo", "done")
FILM = b"\x00\x00\x00\x18ftypmp42" + bytes(200)
TITLE = "<img src=x onerror=alert(1)> Ember & Frost"


def helper_into(folder):
    link = folder / "link"
    (link / "tastekit").mkdir(parents=True)
    (link / "__init__.py").write_text("raise RuntimeError('the package itself is not run')", encoding="utf-8")
    for name in T.HELPER:
        shutil.copyfile(SOURCE / name, link / name)


class Taste(Routes):
    data = True  # is there a store at all?

    async def asyncSetUp(self):
        self.assertIsNotNone(SOURCE, "no copy of Overarch's taste helper on this PC")
        await super().asyncSetUp()
        self.over = T.OVERARCH  # Routes has put it into the temp folder
        helper_into(self.over)
        self.enter(mock.patch.object(T, "_helper", [None, None, 0.0]))
        self.enter(mock.patch.object(T, "_counted", [None, 0, 0.0]))
        self.root = self.over / "data" / "taste"
        if self.data:
            self.kit = T.helper()
            self.store = self.kit.Store(self.root)
            self.id = self.make()

    def picture_file(self, folder, name, size=(40, 60)):
        ok, png = cv2.imencode(".png", np.full((*size, 3), 90, np.uint8))
        (folder / name).write_bytes(png.tobytes())
        return png.tobytes()

    def make(self, count=3, film=False, kind="pictures", **about):
        folder = self.store.new_folder()
        items = []
        for i in range(1, count + 1):
            self.big = self.picture_file(folder, f"{i}.png", (400, 600))
            self.small = self.picture_file(folder, f"{i}.small.png")
            items.append({"id": str(i), "label": f"Version {i}", "file": f"{i}.png", "small": f"{i}.small.png", "width": 600, "height": 400})
        if film:
            (folder / f"{count + 1}.mp4").write_bytes(FILM)
            items.append({"id": str(count + 1), "label": "Moving", "file": f"{count + 1}.mp4", "film": True, "sound": True})
        return self.store.create(folder, items, kind=kind, **{"project": "Game", "title": TITLE, "question": "Which one?", **about})["id"]

    async def taste(self, name, _status=200, **body):
        S.PC_USED.clear()
        status, answer = await self.ask("/pc/taste/" + name, body)
        self.assertEqual(status, _status, (name, body, answer if status != 200 else ""))
        return answer

    def lines(self, id=None):
        p = self.root / (id or self.id) / "verdicts.jsonl"
        return [json.loads(r) for r in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def files(self):  # nothing_happened() asks: nothing written into the store either
        return super().files() + ([str(x) for x in self.lines()] if self.data else [])


class WhoMay(Taste):
    async def test_no_session_or_another_page(self):
        good = f"{S.COOKIE}={self.sid}"
        for headers, want in (({"Cookie": None}, (401, "sign_in")), ({"Cookie": f"{S.COOKIE}=wrong"}, (401, "sign_in")),
                              ({"Origin": None}, (403, "origin")), ({"Origin": "http://evil.example"}, (403, "origin")),
                              ({"Origin": "http://evil.example", "Cookie": good}, (403, "origin"))):
            for path, body in TASTE.items():
                status, answer = await self.ask(path, {**body, **({"id": self.id} if "id" in body else {})}, headers)
                self.assertEqual((status, answer), (want[0], {"error": want[1]}), path)
        S.SESSIONS[self.sid] = time.monotonic() - 1
        for path, body in TASTE.items():
            self.assertEqual(await self.ask(path, {**body, "id": self.id}), (401, {"error": "sign_in"}), path)
        self.assertEqual(self.lines(), [])

    async def test_a_get_is_never_answered(self):
        for path in TASTE:
            async with self.client.get(path, params={"id": self.id, "item": "1"}, headers={"Cookie": f"{S.COOKIE}={self.sid}"}) as r:
                self.assertEqual(r.status, 405, path)

    async def test_view_only_looks_and_answers_nothing(self):
        with mock.patch.object(S, "VIEW_ONLY", True):
            self.assertEqual((await self.taste("state"))["open"], 1)
            self.assertEqual(len((await self.taste("boards"))["boards"]), 1)
            self.assertEqual((await self.taste("board", id=self.id))["board"]["title"], TITLE)
            self.assertEqual(await self.taste("picture", id=self.id, item="1", small=True), self.small)
            for name in WRITES:
                body = {**BODIES["/pc/taste/" + name], "id": self.id}
                self.assertEqual(await self.taste(name, 403, **body), {"error": "view_only"})
        self.assertEqual(self.lines(), [])

    async def test_too_many_pictures_at_once(self):
        for others, status in ((dict.fromkeys(range(S.TASTE_PICTURES), self.sid), 429), (dict.fromkeys(range(S.TASTE_PICTURES), "another phone"), 200),
                               (dict.fromkeys(range(S.TASTE_PICTURES_ALL), "another phone"), 429)):
            with mock.patch.dict(S.TASTE_SENDING, others):
                got = await self.taste("picture", status, id=self.id, item="1", small=True)
                self.assertEqual(got, self.small if status == 200 else {"error": "busy"})
        await self.until(lambda: not S.TASTE_SENDING)

    async def stuck(self, size=30_000_000):
        """A phone that asked for a picture, read its beginning and then takes nothing more."""
        (self.root / self.id / "1.png").write_bytes(bytes(size))
        host = self.origin.split("//")[1]
        body = json.dumps({"id": self.id, "item": "1", "small": False})
        r, w = await asyncio.open_connection("127.0.0.1", int(host.rsplit(":", 1)[1]), limit=4096)
        self.addCleanup(w.close)
        w.write(f"POST /pc/taste/picture HTTP/1.1\r\nHost: {host}\r\nOrigin: {self.origin}\r\nCookie: {S.COOKIE}={self.sid}\r\nContent-Length: {len(body)}\r\n\r\n{body}".encode())
        self.assertIn(b"200", await asyncio.wait_for(r.readline(), 10))
        await self.until(lambda: len(S.TASTE_SENDING) == 1)
        return r

    async def test_a_phone_that_stops_reading_loses_its_place(self):
        with mock.patch.object(S, "TASTE_STALL", 0.5):
            await self.stuck()
            await self.until(lambda: not S.TASTE_SENDING)

    async def test_signing_out_frees_the_place_of_a_phone_that_stopped_reading(self):
        await self.stuck()
        await asyncio.sleep(0.5)
        self.assertEqual(len(S.TASTE_SENDING), 1)  # it waits, and its time is not over
        S.SESSIONS.pop(self.sid)
        S.stop_uploads({self.sid})
        await self.until(lambda: not S.TASTE_SENDING)

    async def test_a_picture_that_gets_shorter_breaks_off(self):
        real = S.os.fstat
        with mock.patch.object(S.os, "fstat", lambda f: mock.Mock(st_size=real(f).st_size + 5)):
            with self.assertRaises(Exception):
                await asyncio.wait_for(self.taste("picture", id=self.id, item="1", small=True), 10)
        await self.until(lambda: not S.TASTE_SENDING)

    async def test_looking_goes_on_while_an_answer_waits_for_the_store(self):
        go, inside = threading.Event(), threading.Semaphore(0)
        self.addCleanup(go.set)
        real = self.kit.Store.add_verdict

        def slow(*a, **k):
            inside.release()
            go.wait(20)
            return real(*a, **k)
        with mock.patch.object(self.kit.Store, "add_verdict", slow):
            waiting = [asyncio.create_task(self.taste("say", id=self.id, about="1", words=f"word {n}")) for n in range(2)]
            for _ in waiting:
                await asyncio.to_thread(inside.acquire, timeout=10)
            await asyncio.wait_for(self.taste("board", id=self.id), 5)
            go.set()
            await asyncio.gather(*waiting)
        self.assertEqual(len(self.lines()), 2)

    async def test_signing_out_ends_a_picture_under_way(self):
        (self.root / self.id / "1.png").write_bytes(bytes(30_000_000))
        async with self.client.post("/pc/taste/picture", data=json.dumps({"id": self.id, "item": "1", "small": False}),
                                    headers={"Origin": self.origin, "Cookie": f"{S.COOKIE}={self.sid}"}) as r:
            self.assertEqual(r.status, 200)
            await r.content.read(1000)
            del S.SESSIONS[self.sid]
            with self.assertRaises(Exception):
                while await r.content.read(1_000_000):
                    pass
        await self.until(lambda: not S.TASTE_SENDING)


class WhatComesIn(Taste):
    async def test_wrong_ids_and_path_tricks(self):
        (self.over / "data" / "secret.png").write_bytes(b"secret")
        ids = ("", ".", "..", "../secret", "..\\secret", self.id + "/..", self.id.upper(), self.id + "\n", " " + self.id, "C:\\Windows",
               "//evil/share", "%2e%2e", self.id + "\0", "t261230-zzzzz", None, 1, True, [self.id], {"id": self.id}, "t" * 3000)
        for bad in ids:
            for name in ("board", *WRITES, "picture"):
                body = {**BODIES["/pc/taste/" + name], "id": bad}
                self.assertEqual(await self.taste(name, 400, **body), {"error": "bad_request"}, (name, bad))
        items = ("", "0", "01", "-1", "1.png", "1.small", "../1", "..\\..\\secret", "1/../1", "1\n", "１", "board.json", "99999", None, 1, 1.0, ["1"])
        for bad in items:
            self.assertEqual(await self.taste("picture", 400, id=self.id, item=bad, small=False), {"error": "bad_request"}, bad)
            self.assertEqual(await self.taste("judge", 400, id=self.id, item=bad, verdict="yes"), {"error": "bad_request"}, bad)
            if bad != "":
                self.assertEqual(await self.taste("say", 400, id=self.id, about=bad, words="x"), {"error": "bad_request"}, bad)
        for bad in (None, 0, 1, "true"):
            await self.taste("picture", 400, id=self.id, item="1", small=bad)
        for bad in ("YES", "nearly", "done", "removed", "undo", "note", None, True, ["yes"]):  # the store's own words and no other
            await self.taste("judge", 400, id=self.id, item="1", verdict=bad)
        for bad in (0, -1, True, "1", 1.0, 10 ** 9, None):
            await self.taste("remove", 400, id=self.id, n=bad)
        self.assertEqual(self.lines(), [])

    async def test_right_in_form_and_not_there(self):
        for name in ("board", *WRITES, "picture"):
            answer = await self.taste(name, 409, **BODIES["/pc/taste/" + name])
            self.assertEqual(answer["error"], "refused")
            self.assertIn("There is no board", answer["text"])
        self.assertEqual((await self.taste("picture", 409, id=self.id, item="9", small=False))["error"], "refused")
        self.assertEqual(await self.taste("judge", 404, id=self.id, item="9", verdict="yes"), {"error": "no_board"})
        self.assertEqual((await self.taste("say", 409, id=self.id, about="9", words="x"))["error"], "refused")
        self.assertEqual((await self.taste("undo", 409, id=self.id, n=1))["text"], "There is nothing to undo.")
        self.assertEqual((await self.taste("remove", 409, id=self.id, n=5))["text"], "That is gone already.")
        self.assertEqual(self.lines(), [])

    async def test_words(self):
        for fits in ("x" * 2000, "\U0001f642" * 2000, "\x01" + "ö" * 1999):
            await self.taste("say", id=self.id, about="1", words=fits)
        self.assertEqual(self.lines()[1]["words"], "\U0001f642" * 2000)
        for name in (3, None, ["x"], {"x": 1}):
            self.assertEqual(await self.taste("say", 400, id=self.id, about="1", words=name), {"error": "bad_request"})
        self.assertEqual(await self.taste("say", 413, id=self.id, about="1", words="x" * 2001), {"error": "too_long"})
        self.assertEqual(await self.taste("say", 413, id=self.id, about="1", words="x" * 40_000), {"error": "too_long"})
        self.assertEqual((await self.taste("say", 409, id=self.id, about="1", words=" \n "))["text"], "There is nothing to keep.")
        self.assertEqual(len(self.lines()), 3)

    async def test_a_board_that_leads_elsewhere_is_not_followed(self):
        outside, inside = self.over / "outside", self.root / self.id
        inside.rename(outside)
        _winapi.CreateJunction(str(outside), str(inside))
        for name in ("board", "picture", *WRITES):
            self.assertEqual((await self.taste(name, 409, **{**BODIES["/pc/taste/" + name], "id": self.id}))["error"], "refused")
        self.assertEqual((await self.taste("boards"))["boards"], [])
        os.rmdir(inside)  # the link alone
        self.assertTrue((outside / "1.png").is_file())


class WhatComesOut(Taste):
    async def test_the_list_and_a_board(self):
        got = await self.taste("boards")
        b = got["boards"][0]
        self.assertEqual((b["id"], b["title"], b["question"], b["count"], b["judged"], b["done"]), (self.id, TITLE, "Which one?", 3, 0, False))
        self.assertEqual(b["pictures"][0], {"item": "1", "film": False, "small": True, "verdict": ""})
        got = await self.taste("board", id=self.id)
        self.assertEqual([i["verdict"] for i in got["board"]["items"]], ["", "", ""])  # none is ever filled in
        text = json.dumps(got) + json.dumps(await self.taste("boards"))
        for inside in ("file", "sha256", "session", "source", str(self.over).replace("\\", "\\\\"), "1.png"):
            self.assertNotIn(inside, text)

    async def test_exactly_what_the_page_reads(self):  # static/taste.js and tests/taste.test.mjs count on these names
        await self.taste("say", id=self.id, about="1", words="x")
        self.store.add_verdict(self.id, "1", "note", "", [{"x": .1, "y": .1, "w": .2, "h": .2, "words": "here"}], via="hub")
        b, full = (await self.taste("boards"))["boards"][0], (await self.taste("board", id=self.id))["board"]
        self.assertEqual(set(b), {"id", "project", "title", "question", "made", "changed", "judged", "done", "count", "votes", "pictures", "said"})
        self.assertEqual((set(b["votes"]), set(b["pictures"][0])), ({"yes", "no", "maybe"}, {"item", "film", "small", "verdict"}))
        self.assertEqual(set(full), {"id", "project", "title", "question", "made", "judged", "done", "last", "notes", "items"})
        self.assertEqual(set(full["items"][0]), {"id", "label", "about", "film", "sound", "width", "height", "small", "verdict", "notes", "marks"})
        self.assertLessEqual({"n", "t", "words"}, set(full["items"][0]["notes"][0]))
        self.assertLessEqual({"n", "words", "x", "y", "w", "h"}, set(full["items"][0]["marks"][0]))
        self.assertLess(abs(b["made"] / 1000 - time.time()), 60, "milliseconds")

    async def test_pictures(self):
        self.assertEqual(await self.taste("picture", id=self.id, item="2", small=False), self.big)
        self.assertEqual((self.headers["Content-Type"], self.headers["Content-Length"]), ("image/png", str(len(self.big))))
        self.assertEqual(await self.taste("picture", id=self.id, item="2", small=True), self.small)
        film = self.make(1, film=True)
        self.assertEqual(await self.taste("picture", id=film, item="2", small=False), FILM)
        self.assertEqual(self.headers["Content-Type"], "video/mp4")
        self.assertEqual(await self.taste("picture", 404, id=film, item="2", small=True), {"error": "no_small"})
        self.assertEqual([i["small"] for i in (await self.taste("board", id=film))["board"]["items"]], [True, False])
        folder = self.store.new_folder()
        whole = self.picture_file(folder, "1.png")
        bare = self.store.create(folder, [{"id": "1", "label": "x", "file": "1.png"}], project="p", title="t", question="q")["id"]
        self.assertTrue((await self.taste("boards"))["boards"][0]["pictures"][0]["small"])
        self.assertEqual(await self.taste("picture", id=bare, item="1", small=True), whole)

    async def test_his_answers_and_a_change_of_mind(self):
        got = await self.taste("judge", id=self.id, item="1", verdict="yes")
        self.assertEqual([i["verdict"] for i in got["board"]["items"]], ["yes", "", ""])
        self.assertEqual((self.lines()[0]["via"], self.lines()[0]["by"]), ("phone", "owner"))
        await self.taste("judge", id=self.id, item="1", verdict="yes")
        self.assertEqual(len(self.lines()), 1, "a double tap is one answer")
        got = await self.taste("judge", id=self.id, item="1", verdict="maybe")
        self.assertEqual(got["board"]["items"][0]["verdict"], "maybe")
        got = await self.taste("judge", id=self.id, item="1", verdict="")  # both go, not back to "yes"
        self.assertEqual(got["board"]["items"][0]["verdict"], "")
        await self.taste("judge", id=self.id, item="1", verdict="")
        self.assertEqual(len(self.lines()), 3)
        got = await self.taste("undo", id=self.id, n=3)
        self.assertEqual(got["board"]["items"][0]["verdict"], "maybe")

    async def test_undo_leaves_what_the_phone_never_showed(self):
        seen = (await self.taste("judge", id=self.id, item="1", verdict="yes"))["board"]["last"]
        newer = self.store.add_verdict(self.id, "2", "no")["last"]  # on the PC
        self.assertIn("nothing was taken back", (await self.taste("undo", 409, id=self.id, n=seen))["text"])
        self.assertEqual([i["verdict"] for i in (await self.taste("board", id=self.id))["board"]["items"]], ["yes", "no", ""])
        S.PC_USED.clear()
        both = await asyncio.gather(*(self.ask("/pc/taste/undo", {"id": self.id, "n": newer}) for _ in range(2)))
        self.assertEqual(sorted(status for status, _ in both), [200, 409])
        self.assertEqual([i["verdict"] for i in (await self.taste("board", id=self.id))["board"]["items"]], ["yes", "", ""])
        await self.taste("undo", 400, id=self.id)

    async def test_words_and_taking_one_back(self):
        got = await self.taste("say", id=self.id, about="2", words="too flat")
        note = got["board"]["items"][1]["notes"][0]
        self.assertEqual((note["words"], got["board"]["items"][1]["verdict"]), ("too flat", ""))
        got = await self.taste("say", id=self.id, about="", words="all of them are too dark")
        self.assertEqual(got["board"]["notes"][0]["words"], "all of them are too dark")
        self.assertEqual((await self.taste("boards"))["boards"][0]["said"], "all of them are too dark")
        got = await self.taste("remove", id=self.id, n=note["n"])
        self.assertEqual((got["board"]["items"][1]["notes"], len(got["board"]["notes"])), ([], 1))

    async def test_done_and_open_again(self):
        self.assertEqual((await self.taste("state"))["open"], 1)
        got = await self.taste("done", id=self.id)
        self.assertTrue(got["board"]["done"])
        await self.taste("done", id=self.id)
        self.assertEqual(len(self.lines()), 1)
        self.assertEqual((await self.taste("state"))["open"], 0)
        self.assertTrue((await self.taste("boards"))["boards"][0]["done"])  # still there to look at
        got = await self.taste("judge", id=self.id, item="1", verdict="no")  # and to change
        self.assertEqual(got["board"]["items"][0]["verdict"], "no")
        self.assertEqual(got["board"]["last"], 2)
        await self.taste("undo", id=self.id, n=2)
        self.assertFalse((await self.taste("undo", id=self.id, n=1))["board"]["done"])

    async def test_state_only_counts_again_after_a_change(self):
        first = await self.taste("state")
        with mock.patch.object(self.kit.Store, "boards", side_effect=AssertionError("counted for nothing")):
            self.assertEqual(await self.taste("state"), first)
        T._counted[1:] = 0, T._counted[2] - T.RECOUNT - 1  # counted wrong, because a file was held for a moment
        self.assertEqual(await self.taste("state"), first)
        self.make()
        second = await self.taste("state")
        self.assertGreater(second["rev"], first["rev"])
        self.assertEqual(second["open"], 2)

    async def test_what_was_said_before_the_store_is_no_board(self):
        folder = self.store.new_folder()
        old = self.store.create(folder, [{"id": "1", "label": "old", "earlier": {"verdict": "yes"}}], kind="import", project="x", title="x")["id"]
        self.assertEqual(await self.taste("board", 404, id=old), {"error": "no_board"})
        self.assertEqual([b["id"] for b in (await self.taste("boards"))["boards"]], [self.id])

    async def test_nothing_of_it_in_the_window(self):
        await self.taste("say", id=self.id, about="1", words="my private words")
        with mock.patch.object(self.kit.Store, "board", side_effect=OSError(5, "no", str(self.root))):
            self.assertEqual(await self.taste("board", 500, id=self.id), {"error": "failed"})
        said = self.out.getvalue()
        self.assertIn("/pc/taste/board failed (OSError)", said)
        for private in ("private", "Ember", str(self.root), self.id):
            self.assertNotIn(private, said)


class Damaged(Taste):
    async def test_the_copy_takes_over(self):
        (self.root / self.id / "board.json").write_bytes(b"{ broken")
        self.assertEqual((await self.taste("board", id=self.id))["board"]["title"], TITLE)

    async def test_both_are_gone(self):
        other = self.make(title="Whole")
        for name in ("board.json", "board.bak.json"):
            (self.root / self.id / name).write_bytes(b"\xff\x00[")
        self.assertEqual([b["title"] for b in (await self.taste("boards"))["boards"]], ["Whole"])
        self.assertEqual((await self.taste("state"))["open"], 1)
        for name in ("board", *WRITES, "picture"):
            answer = await self.taste(name, 409, **{**BODIES["/pc/taste/" + name], "id": self.id})
            self.assertIn("damaged", answer["text"])
            self.assertNotIn(str(self.root), answer["text"])
        self.assertTrue(await self.taste("board", id=other))

    async def test_a_file_name_in_board_json_that_leads_away(self):
        for name in ("board.json", "board.bak.json"):
            p = self.root / self.id / name
            p.write_text(p.read_text(encoding="utf-8").replace('"1.png"', '"../../secret.png"'), encoding="utf-8")
        (self.over / "data" / "secret.png").write_bytes(b"secret")
        await self.taste("picture", 409, id=self.id, item="1", small=False)

    async def test_damaged_lines_and_clock(self):
        await self.taste("judge", id=self.id, item="1", verdict="yes")
        with open(self.root / self.id / "verdicts.jsonl", "ab") as f:
            f.write(b"\xff\xffgarbage\n")
        (self.root / "clock.json").write_bytes(b"")
        self.assertEqual((await self.taste("board", id=self.id))["board"]["items"][0]["verdict"], "yes")
        self.assertGreater((await self.taste("state"))["rev"], 0)
        await self.taste("judge", id=self.id, item="2", verdict="no")
        self.assertEqual([r["verdict"] for r in self.lines()], ["yes", "no"])


class NoStoreYet(Taste):
    data = False

    async def test_the_helper_alone(self):  # Overarch 2.0.0 is there, and no session has put up a board
        self.assertEqual(await self.taste("state"), {"on": True, "rev": 0, "open": 0})
        self.assertEqual(await self.taste("boards"), {"rev": 0, "boards": []})
        for name in ("board", *WRITES, "picture"):
            self.assertEqual(await self.taste(name, 404, **BODIES["/pc/taste/" + name]), {"error": "no_taste"})
        self.assertFalse((self.over / "data").exists(), "Tether never makes the store")
        self.assertFalse(list((self.over / "link").rglob("__pycache__")), "and leaves nothing beside the helper")

    async def test_no_overarch(self):
        shutil.rmtree(self.over)
        self.assertEqual(await self.taste("state"), {"on": False})
        for name in (*READS, *WRITES):
            self.assertEqual(await self.taste(name, 404, **BODIES["/pc/taste/" + name]), {"error": "no_taste"})
        self.assertFalse(self.over.exists())
        self.assertEqual((await self.ask("/pc/windows", {}))[0], 200)

    async def test_it_comes_and_goes_while_tether_runs(self):
        away = self.over.with_name("away")
        self.over.rename(away)
        self.assertEqual(await self.taste("state"), {"on": False})
        away.rename(self.over)
        self.assertTrue((await self.taste("state"))["on"])
        first = T.helper()
        self.assertIs(T.helper(), first)
        with open(self.over / "link" / "tastekit" / "store.py", "a", encoding="utf-8") as f:
            f.write("\nNEW = 1\n")
        self.assertEqual(T.helper().NEW, 1, "an updated helper is used without a restart")

    async def test_a_helper_that_cannot_be_loaded(self):
        p = self.over / "link" / "tastekit" / "store.py"
        whole = p.read_bytes()
        for bad in (b"def (", b"raise SystemError('C:/secret')", b"Store = 1"):
            p.write_bytes(bad)
            self.assertEqual(await self.taste("state"), {"on": False})
            self.assertEqual(await self.taste("state"), {"on": False})
        self.assertEqual(self.out.getvalue().count("could not be loaded"), 3)
        self.assertNotIn("secret", self.out.getvalue())
        self.assertEqual((await self.ask("/pc/windows", {}))[0], 200)
        p.write_bytes(whole)
        self.assertTrue((await self.taste("state"))["on"])


class TheRealPlace(unittest.TestCase):
    def test_beside_tethers_own_folder_and_the_one_way_to_change_it(self):
        env = {k: v for k, v in os.environ.items() if k != "PHONEREMOTE_TEST_OVERARCH"}
        here = Path(T.__file__).resolve().parent
        say = "import runpy, sys; print(runpy.run_path(sys.argv[1])['OVERARCH'])"
        with tempfile.TemporaryDirectory() as temp:
            tether = Path(temp).resolve() / "Apps" / "Tether"
            tether.mkdir(parents=True)
            shutil.copyfile(here / "taste.py", tether / "taste.py")
            for more, want in (({}, tether.parent / "Overarch"), ({"PHONEREMOTE_TEST_OVERARCH": r"C:\nowhere"}, r"C:\nowhere")):
                got = subprocess.run([sys.executable, "-B", "-c", "import sys; sys.path.insert(0, sys.argv[2]); " + say, str(tether / "taste.py"), str(here)],
                                     env={**env, **more}, capture_output=True, text=True, timeout=30)
                self.assertEqual(os.path.normcase(got.stdout.strip()), os.path.normcase(want), got.stderr)
        at = eval(re.search(r"(?m)^OVERARCH = (.+)$", (here / "taste.py").read_text("utf-8"))[1],
                  {"os": mock.Mock(environ={}), "Path": Path, "__file__": r"D:\claude\PhoneRemote\taste.py"})
        self.assertEqual(os.path.normcase(at), os.path.normcase(r"D:\claude\overarch"))
        from tether import child
        with mock.patch.dict(os.environ, {"PHONEREMOTE_TEST_OVERARCH": "x"}):
            self.assertNotIn("PHONEREMOTE_TEST_OVERARCH", child.environment())


del Routes  # imported for its helpers; its own tests run in test_routes.py
if __name__ == "__main__":
    unittest.main()
