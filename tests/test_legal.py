"""Who may come in, who is told, and who was asked first: the home network check and the arrivals of server.py, the question of
tether/consent.py, and Windows' messages (tether/message.py) with a stand-in for the taskbar: nothing is shown here.

Run from staging/:  ../.venv/Scripts/python.exe -m unittest tests.test_legal
"""
import asyncio
import ctypes
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

STAGING = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STAGING))
import server as S  # noqa: E402
from tests.test_life import Case  # noqa: E402
from tether import consent, message  # noqa: E402


def adapter(*ips, type=71, about="Wi-Fi"):
    return {"name": about, "about": about, "type": type, "ips": list(ips)}


class Home(Case):
    def home(self, *found, error=None):
        h = S.Home()
        with mock.patch.object(S, "adapters", mock.Mock(return_value=list(found), side_effect=error)):
            h.read()
        return h

    def test_home_addresses_get_in_and_the_internet_doesnt(self):
        h = self.home(adapter(("192.168.1.24", 24)))
        for ip in ("127.0.0.1", "192.168.1.31", "192.168.77.1", "10.4.5.6", "172.16.0.1", "172.31.255.1", "169.254.3.3", "::1", "fe80::1%12",
                   "fdcd::5", "::ffff:192.168.1.31"):
            self.assertTrue(h.has(ip), ip)
        for ip in ("8.8.8.8", "203.0.113.9", "172.32.0.1", "172.15.0.1", "192.169.0.1", "11.0.0.1", "2001:db8::1", "::ffff:8.8.8.8",
                   "100.64.0.7", "0.0.0.0", "", "nonsense", None):
            self.assertFalse(h.has(ip), ip)

    def test_a_home_with_public_addresses(self):
        h = self.home(adapter(("203.0.113.24", 26), ("2001:db8:1:2::24", 64)))
        for ip, there in (("203.0.113.9", True), ("203.0.113.63", True), ("203.0.113.64", False), ("2001:db8:1:2:aaaa::1", True),
                          ("2001:db8:1:3::1", False), ("::ffff:203.0.113.9", True)):
            self.assertEqual(h.has(ip), there, ip)

    def test_tailscale_and_the_same_range_of_a_provider(self):
        self.assertTrue(self.home(adapter(("100.101.102.103", 32), type=53, about="Tailscale Tunnel")).has("100.64.0.7"))
        self.assertTrue(self.home(adapter(("100.101.102.103", 32), type=6, about="Tailscale Tunnel")).has("100.64.0.7"))
        provider = self.home(adapter(("100.70.1.2", 24), type=6, about="Ethernet"))
        self.assertTrue(provider.has("100.70.1.9"))
        self.assertFalse(provider.has("100.64.0.7"), "strangers at the same provider")
        self.assertFalse(self.home(adapter(("100.70.1.2", 32), type=6, about="Mobile")).has("100.64.0.7"))
        for about in ("wg0 WireGuard Tunnel", "Work VPN Wintun Userspace Tunnel"):  # 53: what every such tunnel says it is
            vpn = self.home(adapter(("100.70.1.2", 32), type=53, about=about))
            self.assertEqual((vpn.has("100.70.1.2"), vpn.has("100.64.0.7")), (True, False), about)

    def test_a_prefix_windows_has_none_for_opens_nothing(self):
        self.assertFalse(self.home(adapter(("203.0.113.24", 0), ("2001:db8::1", 0), ("0.0.0.0", 24))).has("8.8.8.8"))
        self.assertEqual(self.home(adapter(("203.0.113.24", 0))).own, set())

    def test_what_windows_really_says(self):
        h = S.Home()
        h.read()
        self.assertFalse(h.unread, self.out.getvalue())
        for ip in S.other_ips(None):  # asked another way
            self.assertTrue(any(S.ipaddress.ip_address(ip) in n for n in h.own if n.version == 4), ip)
        self.assertFalse(h.has("8.8.8.8"))

    async def test_read_again_before_anyone_is_turned_away(self):
        h = self.home(adapter(("192.168.1.24", 24)))
        h.read_at = time.monotonic() - h.AGAIN
        with mock.patch.object(S, "adapters", mock.Mock(return_value=[adapter(("203.0.113.24", 24))])) as read:
            self.assertTrue(await h.lets_in("203.0.113.9"))  # the PC has just joined that network
            self.assertEqual(read.call_count, 1)
            for _ in range(5):
                self.assertFalse(await h.lets_in("8.8.8.8"))
            self.assertEqual(read.call_count, 1, "strangers can't keep it busy")
            self.assertEqual(h.outside, "8.8.8.8")
        self.assertEqual(self.out.getvalue().count("turned away"), 1)
        self.assertFalse(await h.lets_in(None))

    async def test_windows_doesnt_say(self):
        """Neither everybody nor nobody: what was known counts on, home addresses get in, and the window is told."""
        h = self.home(adapter(("203.0.113.24", 24)))
        sent, pipe = [], mock.Mock()
        pipe.send = lambda t, **m: sent.append((t, m))
        window = S.Window("192.168.1.24", None, None, "https", 8765, None, "")
        with mock.patch.object(S, "adapters", mock.Mock(side_effect=OSError(5, "no"))), mock.patch.object(S, "HOME", h), \
                mock.patch.object(S, "PIPE", pipe), mock.patch.object(S, "WINDOW", window):
            h.read()
            self.assertTrue(h.unread)
            for ip, there in (("203.0.113.9", True), ("192.168.1.31", True), ("8.8.8.8", False)):
                self.assertEqual(await h.lets_in(ip), there, ip)
            self.assertEqual(sent, [("guard", {"unread": True, "outside": "8.8.8.8"})])
            for n in range(50):
                await h.lets_in(f"8.8.8.{n}")
            self.assertEqual(len(sent), 1, "strangers can't keep the window busy either")
        self.assertIn("didn't say which networks", self.out.getvalue())

    def test_no_error_gets_out_of_it(self):
        h = self.home(adapter(("203.0.113.24", 24)))
        for error in (MemoryError("x"), KeyError("ips"), AttributeError("x"), TypeError("x"), ctypes.ArgumentError("x")):
            S.SAID.clear()
            with mock.patch.object(S, "adapters", mock.Mock(side_effect=error)):
                h.read()
            self.assertTrue(h.unread)
            self.assertIn(f"({type(error).__name__})", self.out.getvalue())
            self.assertTrue(h.has("203.0.113.9"), "what was known counts on")
        with mock.patch.object(S, "adapters", lambda: [adapter(("203.0.113.24", 24))]):
            h.read()
        self.assertFalse(h.unread)

    async def test_the_watch_goes_on_whatever_happens(self):
        h, told = self.home(adapter(("192.168.1.24", 24))), []
        pipe = mock.Mock()
        pipe.send = lambda t, **m: told.append((t, m))
        reads = []

        def read():  # fails in every way there is, and then no more
            reads.append(1)
            if len(reads) in (1, 2):
                raise (KeyError("x"), RuntimeError("x"))[len(reads) - 1]
            return [adapter(("192.168.1.24", 24))]
        with mock.patch.object(S, "adapters", read), mock.patch.object(S, "HOME", h), mock.patch.object(S, "NETWORK_EVERY", 0.01), \
                mock.patch.object(S, "PIPE", pipe), mock.patch.object(S, "other_ips", lambda _ip: ["192.168.1.24"]), \
                mock.patch.object(S, "WINDOW", S.Window("192.168.1.24", None, None, "https", 8765, None, "")):
            task = asyncio.create_task(S.watch_network(["192.168.1.24"], "192.168.1.24", None, None, 8765))
            await self.until(lambda: len(reads) >= 5 or task.done())
            self.assertFalse(task.done(), "the watch is over")
            with mock.patch.object(h, "tell", side_effect=OSError("x")):
                n = len(reads)
                await self.until(lambda: len(reads) >= n + 3 or task.done())
            self.assertFalse(task.done(), "the watch is over")
            task.cancel()
        self.assertEqual([m["unread"] for t, m in told if t == "guard"], [True, False])
        self.assertIn("(KeyError)", self.out.getvalue())
        self.assertIn("OSError", self.out.getvalue())

    async def test_a_stranger_gets_nothing_at_all(self):
        await self.serve()
        phone = self.phone()
        self.assertEqual((await self.login(phone))[0], 200)
        h = self.home(adapter(("192.168.1.24", 24)))
        outside = [n for n in S.AT_HOME if n.version != 4 or not n.is_loopback]
        with mock.patch.object(S, "HOME", h), mock.patch.object(S, "AT_HOME", outside), \
                mock.patch.object(S, "adapters", lambda: [adapter(("192.168.1.24", 24))]):
            for path in ("/", "/app.js", "/ws", "/nothing"):
                async with phone.get(self.url + path) as r:
                    text = await r.text()
                    self.assertEqual((r.status, text), (403, "Tether only answers on this PC's home network."), path)
            async with phone.post(self.url + "/login", json={"pin": S.PIN}) as r:
                self.assertEqual(r.status, 403)
            self.assertEqual(S.FAILS, {})
            h.own.add(S.ipaddress.ip_network("127.0.0.0/8"))
            self.assertEqual((await self.login(self.phone()))[0], 200)


class Arrivals(Case):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.sent, pipe = [], mock.Mock()
        pipe.send = lambda t, **m: self.sent.append(t)
        for p in (mock.patch.object(S, "PIPE", pipe), mock.patch.object(message, "GAP", 0.4),
                  *(mock.patch.object(S, name, lambda _ws, _c: asyncio.sleep(60)) for name in ("stream", "cursor_feed"))):
            p.start()
            self.addCleanup(p.stop)
        await self.serve()

    def came(self):
        return self.sent.count("arrived")

    async def test_each_time_a_phone_comes(self):
        phone = self.phone()
        self.assertNotEqual((await self.login(phone, pin="00000000"))[0], 200)
        async with phone.get(self.url + "/") as r:
            self.assertEqual(r.status, 200)
        self.assertEqual(self.came(), 0, "nobody is in yet")
        self.assertEqual((await self.login(phone))[0], 200)
        self.assertEqual(self.came(), 1)
        ws, _ = await self.connect(phone)
        self.assertEqual(self.came(), 1, "signing in and connecting is one arrival")
        await asyncio.sleep(0.5)
        more, _ = await self.connect(phone)
        self.assertEqual(self.came(), 1, "a second connection of a phone that is here")
        await more.close()
        await ws.close()
        await self.until(lambda: not S.OPEN_SOCKETS)
        ws, _ = await self.connect(phone)
        self.assertEqual(self.came(), 1, "a reloaded page was never away")
        await ws.close()
        await self.until(lambda: not S.OPEN_SOCKETS)
        await asyncio.sleep(0.5)
        await self.connect(phone)
        self.assertEqual(self.came(), 2, "back after a while")
        other = self.phone("127.0.0.2")
        await self.login(other)
        self.assertEqual(self.came(), 3)

    async def test_asking_for_something_is_coming_too(self):
        phone = self.phone()
        await self.login(phone)
        (sid,) = S.SESSIONS
        req = mock.Mock(headers={"Origin": "x"})
        with mock.patch.object(S, "same_origin", lambda _req: True), mock.patch.object(S, "authed", lambda _req: True), \
                mock.patch.object(S, "session_id", lambda _req: sid):
            S.pc_admit(req, True, False)
            self.assertEqual(self.came(), 1)
            await asyncio.sleep(0.5)
            S.pc_admit(req, True, False)
        self.assertEqual(self.came(), 2)

    async def test_asking_doesnt_hide_that_it_connects(self):
        phone = self.phone()
        await self.login(phone)
        (sid,) = S.SESSIONS
        for _ in range(8):  # /pc requests, closer together than GAP
            await asyncio.sleep(0.1)
            S.arrived(sid, asking=True)
        self.assertEqual(self.came(), 1)
        await self.connect(phone)
        self.assertEqual(self.came(), 2)

    async def test_a_connection_that_is_dead_hides_nobody(self):
        with mock.patch.object(S, "SILENT", 0.6):
            phone = self.phone()
            await self.login(phone)
            ws, c = await self.connect(phone)
            self.assertEqual(self.came(), 1)
            await asyncio.sleep(0.8)  # the phone is gone, and its connection is still there
            self.assertEqual(len(S.OPEN_SOCKETS), 1)
            more, second = await self.connect(phone)
            self.assertEqual(self.came(), 2)
            await asyncio.sleep(0.5)
            await more.send_json({"t": "ping", "n": 1})
            await self.until(lambda: time.monotonic() - second.last_msg < 0.3)
            third, _ = await self.connect(phone)
            self.assertEqual(self.came(), 2, "the second one is alive")
            for w in (more, third):
                await w.close()
            await self.until(lambda: len(S.CLIENTS) == 1)
            c.last_msg = second.last_msg = time.monotonic() - 1  # the dead one ends at last: that is no visit
            S.LAST_CONNECTED[next(iter(S.SESSIONS))] -= 1
            await ws.close()
            await self.until(lambda: not S.OPEN_SOCKETS)
            await self.connect(phone)
            self.assertEqual(self.came(), 3)

    async def test_the_start_without_the_window_tells_it_itself(self):
        shown = mock.Mock()
        with mock.patch.object(S, "PIPE", None), mock.patch.object(S, "MESSAGES", shown):
            await self.login(self.phone())
        shown.show.assert_called_once_with("A phone is connected to this PC.")


class Question(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()) if hasattr(self, "enterContext") else self.temp())
        self.logs = []
        self.certs = self.dir / "certs"

    def temp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        return t.name

    def consent(self):
        return consent.Consent(self.dir / "data" / consent.FILE, (self.dir / "nowhere", self.certs), self.logs.append)

    def test_the_words(self):
        self.assertEqual(consent.TEXT, "Use Tether only on a PC that nobody but you uses, or when everybody who uses it knows that Tether is on "
                                       "and has said yes. Owning the PC is not enough. Watching somebody without their knowledge is a crime in many countries.")
        self.assertEqual(consent.YES, "Nobody else uses this PC, or everybody who does has agreed")

    def test_asked_once(self):
        self.assertFalse(self.consent().settled())
        self.assertFalse(self.consent().settled(), "looking is no yes")
        self.assertTrue(self.consent().agree())
        self.assertTrue(self.consent().settled())
        self.assertEqual(self.logs, [])

    def test_whoever_used_it_before_isnt_asked(self):
        self.certs.mkdir()
        self.assertFalse(self.consent().settled(), "an empty folder says nothing")
        (self.certs / "ca.crt").write_text("x")
        self.assertTrue(self.consent().settled())
        with mock.patch.object(consent.Path, "exists", side_effect=PermissionError):  # a folder that Windows doesn't open
            self.assertTrue(self.consent().settled())

    def test_a_broken_answer_is_none(self):
        (self.dir / "data").mkdir()
        for text in ("", "{", "[]", "true", '{"agreed": 1}', '{"agreed": "yes"}', "\udcff"):
            (self.dir / "data" / consent.FILE).write_bytes(text.encode("utf-8", "surrogateescape"))
            self.assertFalse(self.consent().settled(), text)
        self.assertTrue(self.logs)
        self.assertTrue(self.consent().agree())
        self.assertTrue(self.consent().settled())

    def test_only_the_folders_of_this_start_count(self):
        with mock.patch.dict(consent.os.environ, {"PHONEREMOTE_TEST_CERTS": "X:/test"}):
            self.assertEqual(consent.cert_dirs(), (Path("X:/test"),))
        with mock.patch.dict(consent.os.environ):
            consent.os.environ.pop("PHONEREMOTE_TEST_CERTS", None)
            self.assertEqual(consent.cert_dirs(), consent.CERT_DIRS)
        self.assertEqual(S.REAL_CERT_DIRS, consent.CERT_DIRS, "one list for both")


class Taskbar:
    'In place of shell32:'

    def __init__(self, does=None, missing=0):
        self.does, self.missing, self.calls, self.real = does, missing, [], message._library()

    def library(self):
        u, _, k = self.real
        return u, self, k

    def Shell_NotifyIconW(self, what, data):
        d = data._obj
        self.calls.append((what, d.title, d.info, d.info_flags, bool(d.icon)))
        if what == 0 and self.missing:
            self.missing -= 1
            return 0
        if what == 0 and self.does:
            self.real[0].PostMessageW(d.hwnd, d.message, 0, self.does)
        return 1


class Messages(unittest.TestCase):
    def show(self, taskbar, seconds=20):
        """(clicks, log) once the message's thread has ended."""
        clicks, logs = [], []
        m = message.Messages(logs.append, lambda: clicks.append(1))
        with mock.patch.object(message, "_library", taskbar.library), mock.patch.object(message, "SECONDS", seconds), \
                mock.patch.object(message.time, "sleep", lambda _s: None):
            before = set(threading.enumerate())
            m.show(message.CONNECTED)
            for t in set(threading.enumerate()) - before:
                t.join(10)
                self.assertFalse(t.is_alive())
        self.assertEqual(m.open, {})
        return clicks, logs

    def test_shown_clicked_and_gone(self):
        for does, clicks in ((0x0405, [1]), (0x0202, [1]), (0x0404, []), (0x0403, [])):
            bar = Taskbar(does)
            self.assertEqual(self.show(bar), (clicks, []))
            self.assertEqual([c[0] for c in bar.calls], [0, 2], "the icon goes with it")
            self.assertEqual(bar.calls[0][1:3], ("Tether", "A phone is connected to this PC."))
            self.assertTrue(bar.calls[0][3] & 0x10 and bar.calls[0][4], "silent, with Tether's icon")

    def test_nobody_touches_it(self):
        bar = Taskbar()
        self.assertEqual(self.show(bar, 1), ([], []))
        self.assertEqual([c[0] for c in bar.calls], [0, 2])

    def test_no_taskbar_yet_and_none_at_all(self):
        bar = Taskbar(0x0404, missing=3)
        self.assertEqual(self.show(bar), ([], []))
        self.assertEqual([c[0] for c in bar.calls], [0, 0, 0, 0, 2])
        with mock.patch.object(message, "PATIENCE", 0):
            clicks, logs = self.show(Taskbar(missing=10 ** 9))
        self.assertEqual(clicks, [])
        self.assertIn("there is no taskbar", logs[0])

    def test_at_most_five_at_once(self):
        bar, logs = Taskbar(), []
        m = message.Messages(logs.append)
        with mock.patch.object(message, "_library", bar.library):
            before = set(threading.enumerate())
            for _ in range(40):
                m.show(message.CONNECTED)
            threads = set(threading.enumerate()) - before
            self.assertEqual(len(threads), 5)
            self.assertEqual(len(logs), 1, logs)
            end = time.monotonic() + 10
            while len(bar.calls) < 5 and time.monotonic() < end:
                time.sleep(0.01)
            m.close()
            for t in threads:
                t.join(10)
            self.assertEqual(sorted(c[0] for c in bar.calls), [0] * 5 + [2] * 5)
            bar.does = 0x0404  # once some are gone there is room again
            m.show(message.CONNECTED)
            end = time.monotonic() + 10
            while len(bar.calls) < 12 and time.monotonic() < end:
                time.sleep(0.01)
        self.assertEqual(len(bar.calls), 12)
        self.assertEqual(len(logs), 1)

    def test_the_program_ends(self):
        bar, m = Taskbar(), message.Messages(self.fail)
        with mock.patch.object(message, "_library", bar.library):
            m.show(message.CONNECTED)
            end = time.monotonic() + 10
            while not bar.calls and time.monotonic() < end:
                time.sleep(0.01)
            m.close()
        self.assertEqual([c[0] for c in bar.calls], [0, 2])
        self.assertEqual(m.open, {})


if __name__ == "__main__":
    unittest.main()
