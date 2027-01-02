"""What comes late isn't carried out: presses on /ws, and the /pc requests that do something, when they were under way much
longer than the quickest ping of the last minute. And nothing is refused without that evidence.

Run from staging/:  ../.venv/Scripts/python.exe -m unittest tests.test_late
"""
import asyncio
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

STAGING = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STAGING))
import server as S  # noqa: E402
from tests import test_routes  # noqa: E402
from tests.test_life import Case  # noqa: E402

PAGE = "p" * 32
PRESSED = ({"t": "key", "key": "enter"}, {"t": "combo", "keys": ["ctrl", "v"]}, {"t": "text", "s": "x"}, {"t": "click", "b": "left"},
           {"t": "down", "b": "left"}, {"t": "scroll", "dy": 120})


class Page:
    """A page and the way to the PC: what it says at `page` (its own clock, in seconds) arrives `way` seconds later."""

    def __init__(self, test, c):
        self.test, self.c, self.now, self.ahead, self.era = test, c, 5000.0, 4321.0, 0
        test.enter(mock.patch.object(S, "clock", lambda: self.now))
        c.ws = mock.Mock()
        self.told = []
        test.enter(mock.patch.object(S.Client, "tell", lambda _c, m: self.told.append(m)))

    def stamp(self):
        return round((self.now - self.ahead) * 1000)

    def arrive(self, m, way, **stamped):
        sent = self.stamp()
        self.now += way
        self.c.handle({**m, **({"n": sent} if m["t"] == "ping" else {"pt": sent}), "e": self.era, **stamped})

    def did(self):
        """What happened on the PC since the last look."""
        done, self.test.pc.did = self.test.pc.did, []
        self.c.brought = -1e9
        return done


class Presses(Case):
    def enter(self, patch):
        patch.start()
        self.addCleanup(patch.stop)

    async def page(self):
        self.enter(mock.patch.object(S, "on_a_monitor", lambda x, y: True))
        c = S.Client(time.monotonic() + 1000)
        c.astray = False
        S.CLIENTS.add(c)
        self.addCleanup(c.close)
        return Page(self, c)

    async def test_what_comes_out_of_a_stalled_link_isnt_carried_out(self):
        p = await self.page()
        p.arrive({"t": "ping"}, 0.02)
        for m in PRESSED:
            p.now += 1
            p.arrive(m, 2.5)
            self.assertEqual(p.did(), [], m)
            self.assertIn({"t": "late"}, p.told, m)
            self.assertEqual({"t": "released", "b": "left"} in p.told, m["t"] == "down", m)
            p.told.clear()
        self.assertEqual(p.c.held, set())
        p.arrive({"t": "up", "b": "left"}, 2.5)
        self.assertEqual(p.did(), [], "a release without its press does nothing")
        for m in PRESSED[:4]:
            p.arrive(m, 1.8)
            self.assertNotEqual(p.did(), [], m)
        self.assertEqual(p.told, [])

    async def burst(self, p, *pressed):
        """The wire holds everything back, and is back 5 seconds after the first of these: (seconds after that one, message)."""
        p.arrive({"t": "ping"}, 0.02)
        start, sent = p.now, p.stamp()
        p.now = start + 5
        for after, m in pressed:
            p.arrive(m, 0.001, pt=sent + round(after * 1000))

    async def test_a_burst_goes_together(self):
        p = await self.page()
        click, typed = {"t": "click", "b": "left"}, lambda s: {"t": "text", "s": s}
        await self.burst(p, (0, click), (1, typed("hel")), (3.5, typed("lo")), (4.5, {"t": "key", "key": "enter"}))
        self.assertEqual((p.did(), p.told), ([], [{"t": "late"}]), "a field that was never clicked gets nothing")
        p.arrive(typed("hi"), 0.02)  # pressed after it
        self.assertEqual((len(p.did()), p.told), (4, [{"t": "late"}]), "a press after the refusal works")

    async def test_a_burst_that_would_delete_the_older_choice(self):
        p = await self.page()
        await self.burst(p, (0, {"t": "click", "b": "left"}), (4, {"t": "key", "key": "delete"}), (4.2, {"t": "down", "b": "left"}))
        self.assertEqual((p.did(), p.told), ([], [{"t": "late"}, {"t": "released", "b": "left"}]))
        p.arrive({"t": "key", "key": "delete"}, 0.02)
        self.assertEqual(len(p.did()), 2)

    async def test_letting_go_counts_in_a_burst_too(self):
        p = await self.page()
        p.arrive({"t": "ping"}, 0.02)
        p.arrive({"t": "down", "b": "left"}, 0.02)
        await self.burst(p, (0, {"t": "key", "key": "a"}), (4.5, {"t": "up", "b": "left"}), (4.6, {"t": "key", "key": "a"}))
        self.assertEqual(p.did(), [("left", "down"), ("left", "up")])

    async def test_a_refusal_is_forgotten_with_its_era(self):
        p = await self.page()
        await self.burst(p, (0, {"t": "key", "key": "a"}))
        p.ahead += 600  # the clock stood still: what it says now lies before the refusal
        p.era += 1
        p.arrive({"t": "key", "key": "a"}, 0.02)
        p.arrive({"t": "ping"}, 0.02)
        p.arrive({"t": "key", "key": "a"}, 0.02)
        self.assertEqual((len(p.did()), p.told), (4, [{"t": "late"}]))

    async def test_a_refusal_is_one_page_s_own(self):
        p = await self.page()
        await self.burst(p, (0, {"t": "key", "key": "a"}))
        other = S.Client(time.monotonic() + 1000)
        self.addCleanup(other.close)
        other.astray = False
        other.handle({"t": "ping", "n": p.stamp() - 1000, "e": 0})
        other.handle({"t": "key", "key": "a", "pt": p.stamp() - 500, "e": 0})
        self.assertEqual(len(p.did()), 2)

    async def test_typing_on_while_a_link_becomes_slow_for_good(self):
        """Every refusal comes while the next presses are on their way. They don't refuse each other for ever."""
        p = await self.page()
        p.arrive({"t": "ping"}, 0.02)
        way, start, did = [], p.now, []
        for tick in range(900):  # 90 seconds, each message 3 seconds on its way
            p.now = start + tick / 10
            while way and way[0][0] <= p.now:
                _, sent, m = way.pop(0)
                p.arrive(m, 0, **{"n" if m["t"] == "ping" else "pt": sent})
                if m["t"] == "key":
                    did.append((tick / 10, bool(p.did())))
            way.append((p.now + 3, p.stamp(), {"t": "ping"} if tick % 20 == 0 else {"t": "key", "key": "a"}))
        self.assertFalse(any(ok for at, ok in did if at < 59))
        self.assertTrue(all(ok for at, ok in did if at > 64), [at for at, ok in did if not ok][-1])

    async def test_typing_on_over_a_link_that_is_slower_after_the_stall(self):
        """1.5 seconds is not too late. But each press was made before the one in front of it arrived."""
        p = await self.page()
        await self.burst(p, (0, {"t": "key", "key": "a"}))
        refused, did = p.now, []
        for tick in range(300):
            p.now = refused + tick / 10
            p.arrive({"t": "key", "key": "a"}, 0, pt=p.stamp() - 1500)
            did.append(bool(p.did()))
        self.assertEqual((any(did[:15]), all(did[16:])), (False, True), did.index(True) if True in did else "never again")

    async def test_an_older_era_is_late(self):
        p = await self.page()
        p.era = 2
        p.arrive({"t": "ping"}, 0.02)
        p.arrive({"t": "key", "key": "a"}, 0.02, e=1)
        self.assertEqual((p.did(), p.told), ([], [{"t": "late"}]))
        for era in (3, None, "1", 1.5, True, [1]):  # a newer one, or none: nothing is known
            p.arrive({"t": "key", "key": "a"}, 30, e=era)
            self.assertEqual(len(p.did()), 2, era)

    async def test_a_number_that_is_too_big(self):
        p = await self.page()
        huge = int("9" * 400)
        p.arrive({"t": "ping"}, 0.02)
        self.assertEqual(p.c.handle({"t": "ping", "n": huge, "e": 0}), {"t": "pong", "n": 0})
        for pt in (huge, -huge):
            p.c.handle({"t": "key", "key": "a", "pt": pt, "e": 0})
            self.assertEqual(len(p.did()), 2, "like any time that is no use")
        p.arrive({"t": "key", "key": "a"}, 2.5)
        self.assertEqual(p.did(), [], "and what was known still is")

    async def test_letting_go_always_counts(self):
        p = await self.page()
        p.arrive({"t": "ping"}, 0.02)
        p.arrive({"t": "down", "b": "left"}, 0.02)
        self.assertEqual((p.did(), p.c.held), ([("left", "down")], {"left"}))
        p.arrive({"t": "down", "b": "left"}, 9)  # a late one while it is held: the phone goes on holding it
        self.assertEqual((p.told, p.c.held), ([{"t": "late"}], {"left"}))
        p.arrive({"t": "up", "b": "left"}, 25)
        self.assertEqual((p.did(), p.c.held), ([("left", "up")], set()))

    async def test_told_once_for_all_that_comes_out_together(self):
        p = await self.page()
        p.arrive({"t": "ping"}, 0.02)
        sent = p.stamp()
        p.now += 8
        for _ in range(30):
            p.arrive({"t": "key", "key": "a"}, 0.001, pt=sent)
        self.assertEqual((p.did(), p.told), ([], [{"t": "late"}]))
        p.arrive({"t": "key", "key": "a"}, 3)
        self.assertEqual(p.told, [{"t": "late"}] * 2)

    async def test_late_pings_prove_nothing_new(self):
        """A burst holds the pings of the stall as well."""
        p = await self.page()
        p.arrive({"t": "ping"}, 0.02)
        sent = p.stamp()
        p.now += 29
        for after in range(0, 28, 2):
            p.arrive({"t": "ping"}, 0, n=sent + after * 1000)
        p.arrive({"t": "key", "key": "enter"}, 0, pt=sent + 1000)
        self.assertEqual(p.did(), [])

    async def test_a_slow_but_steady_link(self):
        p = await self.page()
        for _ in range(100):
            p.arrive({"t": "ping"}, 4)
            p.arrive({"t": "key", "key": "a"}, 4.3)
            self.assertEqual(len(p.did()), 2)
        self.assertEqual(p.told, [])

    async def test_a_link_that_has_become_slow_for_good(self):
        p = await self.page()
        p.arrive({"t": "ping"}, 0.02)
        since = p.now
        while p.now - since < 70:
            p.arrive({"t": "ping"}, 3)
        p.arrive({"t": "key", "key": "a"}, 3)
        self.assertEqual((len(p.did()), p.told), (2, []))

    async def test_clocks_that_drift_apart(self):
        p = await self.page()
        for _ in range(12 * 60):  # 12 hours; the phone's clock is slower by a second in an hour
            p.now += 60
            p.ahead += 1 / 60
            p.arrive({"t": "ping"}, 0.02)
            p.arrive({"t": "key", "key": "a"}, 0.02)
        self.assertEqual((len(p.did()), p.told), (12 * 60 * 2, []))

    async def test_the_phones_clock_stood_still(self):
        p = await self.page()
        p.arrive({"t": "ping"}, 0.02)
        p.now += 600
        p.ahead += 600
        p.era += 1
        p.arrive({"t": "key", "key": "a"}, 0.02)  # before the first ping of the new era
        p.arrive({"t": "pause", "on": False}, 0.02)
        p.arrive({"t": "ping"}, 0.02)
        p.arrive({"t": "key", "key": "a"}, 0.02)
        self.assertEqual((len(p.did()), p.told), (4, []))
        p.arrive({"t": "key", "key": "a"}, 2.5)
        self.assertEqual((p.did(), p.told), ([], [{"t": "late"}]), "and from then on it counts again")

    async def test_waking_up_into_a_stalled_link(self):
        """pause:false alone is no new beginning: it may have waited in the phone as long as the press behind it."""
        p = await self.page()
        p.arrive({"t": "ping"}, 0.02)
        sent = p.stamp()
        p.now += 10
        p.arrive({"t": "pause", "on": False}, 0)
        p.arrive({"t": "ping"}, 0, n=sent)
        p.arrive({"t": "key", "key": "enter"}, 0, pt=sent + 100)
        self.assertEqual((p.did(), p.told), ([], [{"t": "late"}]))

    async def test_a_page_that_says_no_time(self):
        p = await self.page()
        p.arrive({"t": "ping"}, 0.02)
        p.now += 30
        for more in ({}, {"pt": None}, {"pt": "1"}, {"pt": True}, {"pt": float("nan")}, {"pt": [1]}):
            p.c.handle({"t": "key", "key": "a", **more})
            self.assertEqual(len(p.did()), 2, more)
        for n in ("x", None, True, float("inf"), [1]):  # and pings that say none
            p.c.handle({"t": "ping", "n": n, "e": 0})
        p.arrive({"t": "key", "key": "a"}, 0.02)
        self.assertEqual((len(p.did()), p.told), (2, []))

    async def test_presses_before_any_ping(self):
        p = await self.page()
        p.arrive({"t": "key", "key": "a"}, 30)
        self.assertEqual((len(p.did()), p.told), (2, []))

    async def test_a_real_link_that_stalls(self):
        """A phone, a server and a wire between them that holds back what the phone says for 3 seconds."""
        for name in ("stream", "cursor_feed"):
            self.enter(mock.patch.object(S, name, lambda _ws, _c: asyncio.sleep(60)))
        self.enter(mock.patch.object(S, "desktop_locked", lambda: False))
        await self.serve()
        flows = asyncio.Event()
        flows.set()

        async def carry(reader, writer, gate=None):
            try:
                while data := await reader.read(65536):
                    if gate:
                        await gate.wait()
                    writer.write(data)
            except ConnectionError:
                pass
            finally:
                writer.close()

        async def wire(reader, writer):
            there, back = await asyncio.open_connection("127.0.0.1", self.port)
            await asyncio.gather(carry(reader, back, flows), carry(there, writer))

        w = await asyncio.start_server(wire, "127.0.0.1", 0)
        self.addCleanup(w.close)
        self.url = "http://127.0.0.1:%d" % w.sockets[0].getsockname()[1]
        phone = self.phone()
        self.assertEqual((await self.login(phone))[0], 200)
        ws, c = await self.connect(phone, "?page=" + PAGE)
        c.astray, now = False, lambda: round(time.perf_counter() * 1000) - 99000
        await ws.send_json({"t": "ping", "n": now(), "e": 0})
        await ws.send_json({"t": "down", "b": "left", "pt": now(), "e": 0})
        await self.until(lambda: self.pc.did)
        flows.clear()
        await ws.send_json({"t": "key", "key": "enter", "pt": now(), "e": 0})
        await ws.send_json({"t": "up", "b": "left"})
        await asyncio.sleep(3)
        await ws.send_json({"t": "key", "key": "b", "pt": now() - 100, "e": 0})
        flows.set()
        got = [await asyncio.wait_for(ws.receive_json(), 5) for _ in range(2)]
        self.assertEqual([m["t"] for m in got], ["pong", "late"])
        await ws.send_json({"t": "key", "key": "a", "pt": now(), "e": 0})
        await self.until(lambda: len(self.pc.did) >= 4)
        self.assertEqual(self.pc.did, [("left", "down"), ("left", "up"), ("key", 65), ("key", 65)])


class Asked(test_routes.Routes):
    ACTS = {"/pc/clipboard/set", "/pc/window", "/pc/power", "/pc/open-folder",
            *("/pc/taste/" + r for r in ("judge", "say", "remove", "undo", "done"))}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.now = 1000.0
        self.enter(mock.patch.object(S, "clock", lambda: self.now))
        S.page_clock(self.sid, PAGE).ping(400_000, 3)  # the page's clock: 600 s behind

    def at(self, ago, page=PAGE, era=3):
        return {"X-Page-Time": f"{page}.{era}.{round((self.now - ago - 600) * 1000)}"}

    async def test_late_requests_do_nothing(self):
        for path, (status, answer) in (await self.ask_all(self.at(6))).items():
            self.assertEqual((status, answer) == (409, {"error": "late"}), path in self.ACTS, path)
            S.PC_USED.clear()
        self.assertEqual({name for name, *_ in self.calls} & {"clipboard_set", "bring_forward", "power_check", "power", "open_folder"}, set())
        self.assertEqual(self.keys.did, [])

    async def test_in_time_or_without_evidence_they_do(self):
        other = S.page_clock("x" * 43, "q" * 32)
        other.ping(0, 3)
        for headers in (self.at(4.5), self.at(900, era=4), self.at(900, page="z" * 32), self.at(900, page="q" * 32), {}, {"X-Page-Time": ""},
                        {"X-Page-Time": PAGE}, {"X-Page-Time": PAGE + ".3.-5"}, {"X-Page-Time": PAGE + ".3.nan"}, {"X-Page-Time": "." * 90}):
            self.assertEqual(await self.ask("/pc/window", {"id": 7}, headers), (200, {"ok": True}), headers)
            S.PC_USED.clear()

    async def test_it_counts_after_the_connection_has_ended_too(self):
        self.now += 300  # the page's connection is long gone
        self.assertEqual(await self.ask("/pc/power", {"do": "lock"}, self.at(290)), (409, {"error": "late"}))

    async def test_a_text_that_stalls_on_its_way(self):
        for stall, size, status in ((20, 10, 409), (3, 10, 200), (20, 600_000, 200)):  # a long one over a slow link takes its time
            async def body(_req, limit):
                self.now += stall
                return {"text": "x" * size, "paste": True}
            text = b"x" * size
            with mock.patch.object(S, "read_json", body):
                self.assertEqual((await self.ask("/pc/clipboard/set", headers=self.at(0.1), data=text))[0], status, (stall, size))
            self.assertEqual(bool(self.keys.did), status == 200)
            self.keys.did.clear()
            self.now += 1

    async def test_every_request_that_stalls_on_its_way(self):
        """Its head comes at once and its body late."""
        real = S.read_json
        for stall in (4, 6):
            async def slow(req, limit):
                self.now += stall
                return await real(req, limit)
            with mock.patch.object(S, "read_json", slow):
                for path, body in test_routes.BODIES.items():
                    if body is None:
                        continue
                    self.calls.clear()
                    got = await self.ask(path, body, self.at(0.1))
                    self.assertEqual(got == (409, {"error": "late"}), stall == 6 and path in self.ACTS, (path, stall))
                    if got[1] == {"error": "late"}:
                        self.assertEqual((self.calls, self.keys.did), ([], []), path)
                    await self.until(lambda: not S.ON_IT["power"])  # it locks a moment after its answer
                    self.keys.did.clear()
                    S.PC_USED.clear()
                    S.page_clock(self.sid, PAGE).refused = -1e9

    async def test_from_an_era_that_is_over(self):
        self.assertEqual(await self.ask("/pc/power", {"do": "lock"}, self.at(0, era=2)), (409, {"error": "late"}))
        self.assertEqual(await self.ask("/pc/window", {"id": 7}, self.at(0, era=4)), (200, {"ok": True}))

    async def test_presses_and_requests_go_together(self):
        known, page = S.page_clock(self.sid, PAGE), lambda ago: (self.now - ago - 600) * 1000
        self.now += 10
        before, text = self.at(3), {"text": "hi", "paste": True}
        self.assertTrue(known.late(page(4), 3, S.LATE))  # the click on the field was refused
        self.assertEqual(await self.ask("/pc/clipboard/set", text, before), (409, {"error": "late"}))
        self.assertEqual(self.keys.did, [])
        self.now += 0.1
        self.assertEqual((await self.ask("/pc/clipboard/set", text, self.at(0)))[0], 200)
        self.assertEqual(await self.ask("/pc/window", {"id": 7}, self.at(6)), (409, {"error": "late"}))
        self.assertTrue(known.late(page(1), 3, S.LATE), "typed for the window that didn't come")
        self.now += 0.1
        self.assertFalse(known.late(page(0), 3, S.LATE))

    async def test_a_long_text_isnt_refused_for_a_press_made_after_it(self):
        async def body(_req, limit):
            self.now += 10
            S.page_clock(self.sid, PAGE).late((self.now - 3 - 600) * 1000, 3, S.LATE)  # the text fills the wire
            return {"text": "x"}
        with mock.patch.object(S, "read_json", body):
            self.assertEqual((await self.ask("/pc/clipboard/set", headers=self.at(0.1), data=b"x" * 600_000))[0], 200)
            self.now += 1
            self.assertEqual((await self.ask("/pc/clipboard/set", headers=self.at(0.1), data=b"x" * 600))[0], 409)

    async def test_not_every_page_there_ever_was(self):
        for n in range(500):
            S.page_clock(self.sid, f"{n:032}")
        self.assertEqual(len(S.PAGE_CLOCKS), 200)
        S.SESSIONS.clear()
        S.page_clock("new", PAGE)
        self.assertEqual(list(S.PAGE_CLOCKS), [("new", PAGE)])


if __name__ == "__main__":
    unittest.main()
