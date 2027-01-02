"""The video half of server.py: capture, encoder, pacing, what goes out when. No real screen, mouse, keyboard or phone:
a made-up screen, a socket that answers like the page, and stand-ins for every call that would change something in Windows.

Run from staging/:  ../.venv/Scripts/python.exe -m unittest tests.test_stream
"""
import asyncio
import base64
import gc
import io
import random
import sys
import time
import unittest
import weakref
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server as S  # noqa: E402

av = S.av
clock = time.perf_counter
AWAKE_CALLS = []
PATCHES = []


def setUpModule():
    def refuse(*a, **k):
        raise AssertionError("a test tried to use the real mouse or keyboard")

    windll = mock.Mock()
    windll.kernel32.SetThreadExecutionState.side_effect = lambda v: AWAKE_CALLS.append(v.value)
    for name in ("move_to", "move_rel", "button"):
        PATCHES.append(mock.patch.object(S, name, refuse))
    PATCHES.append(mock.patch.object(S, "_own_process", lambda *a: True))
    PATCHES.append(mock.patch.object(S.ctypes, "windll", windll))
    PATCHES.append(mock.patch.object(S, "cursor_state", lambda: (10, 10, "arrow")))
    PATCHES.append(mock.patch.object(S, "desktop_locked", lambda: False))
    PATCHES.append(mock.patch.object(S, "on_a_monitor", lambda x, y: True))
    for p in PATCHES:
        p.start()


def tearDownModule():
    for p in PATCHES:
        p.stop()
    S.SHELF.clear()


def text(w, h, seed=1):
    rng = np.random.default_rng(seed)
    return np.kron(rng.integers(0, 255, (h // 8 + 1, w // 8 + 1, 4), np.uint8), np.ones((8, 8, 1), np.uint8))[:h, :w].copy()


class FakeScreen(S.Screen):
    """Scrolls `hz` times a second until `until` seconds after its start."""

    def __init__(self, w=640, h=360, hz=60, until=1e9, left=0, name="fake"):
        super().__init__(name, {"left": left, "top": 0, "width": w, "height": h})
        self.cam, self.hz, self.until, self.t0, self.broken = object(), hz, until, clock(), None
        self.src = text(w, h * 2, seed=left + 1)

    def latest(self):
        if self.broken:
            raise self.broken
        n = int(min(clock() - self.t0, self.until) * self.hz)
        y = n * 6 % self.rect["height"]
        return self.src[y:y + self.rect["height"]].copy(), n, self.rect


class Phone:
    """The page's side: acknowledges every frame after `rtt` seconds."""

    def __init__(self, rtt=0.01, answers=True):
        self.rtt, self.answers, self.closed = rtt, answers, False
        self.frames, self.json = [], []

    async def send_json(self, m):
        self.json.append((clock(), m))

    async def send_bytes(self, data):
        self.frames.append((clock(), data))
        if self.answers:
            asyncio.get_running_loop().call_later(self.rtt, self.c.handle, {"t": "ack"})

    async def close(self, **k):
        self.closed = True

    def told(self, t):
        return [m for _, m in self.json if m["t"] == t]


def play(script, screens=None, phone=None, codec="h264", quality="low", fps=60):
    """Runs stream() with a phone while script(client, phone) goes on."""
    phone = phone or Phone()

    async def go():
        S.SCREENS[:] = screens or [FakeScreen()]
        c = phone.c = S.Client(time.monotonic() + 1000)
        c.ws = phone
        S.CLIENTS.add(c)
        for m in ({"t": "codec", "v": codec}, {"t": "quality", "v": quality}, {"t": "fps", "v": fps}):
            c.handle(m)
        task = asyncio.create_task(S.stream(phone, c))
        try:
            script_task = asyncio.create_task(script(c, phone))
            await asyncio.wait({task, script_task}, return_when=asyncio.FIRST_COMPLETED)
            if task.done():
                task.result()
            await script_task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            S.CLIENTS.discard(c)
            c.close()
            c.encoder.shutdown(wait=True)
            c.looker.shutdown(wait=True)

    loop = S.EvenLoop()
    out = io.StringIO()
    try:
        with redirect_stdout(out):
            loop.run_until_complete(asyncio.wait_for(go(), 60))
    finally:
        loop.close()
        phone.printed = out.getvalue()
    return phone


async def until(test, seconds=8):
    end = clock() + seconds
    while not test():
        if clock() > end:
            raise AssertionError("it never happened")
        await asyncio.sleep(0.01)


class Clock:
    """A clock the test moves."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class WithClock(unittest.TestCase):
    def setUp(self):
        self.t = Clock()
        p = mock.patch.object(S, "clock", self.t)
        p.start()
        self.addCleanup(p.stop)


class Pacing(unittest.TestCase):
    def test_the_loop_clock_moves_evenly(self):  # 8, 105
        loop = S.EvenLoop()
        try:
            steps = set()
            end = clock() + 0.05
            while clock() < end:
                steps.add(loop.time())
            self.assertGreater(len(steps), 50)  # time.monotonic() makes 3 or 4 of them
            self.assertLess(loop._clock_resolution, 0.001)
        finally:
            loop.close()

    def test_a_timer_isnt_early_while_the_loop_is_busy(self):  # 8, 105
        async def go():
            async def noise():
                while True:
                    await asyncio.sleep(0.001)
            n = asyncio.create_task(noise())
            early = 0
            for _ in range(40):
                t = clock()
                await asyncio.sleep(0.012)
                early = max(early, 0.012 - (clock() - t))
            n.cancel()
            return early
        loop = S.EvenLoop()
        try:
            self.assertLess(loop.run_until_complete(go()), 0.002)
        finally:
            loop.close()

    def test_a_long_way_to_the_phone_keeps_the_frame_rate(self):  # 10
        async def script(c, p):
            await until(lambda: len(p.frames) > 3)
            p.mark = clock()
            await asyncio.sleep(1.5)
        p = play(script, phone=Phone(rtt=0.12), codec="jpeg")
        n = sum(t > p.mark for t, _ in p.frames)
        self.assertGreater(n / 1.5, 32)  # three frames under way: at most 25 a second


    def test_a_decoder_that_keeps_a_frame_isnt_waited_for(self):  # the line then never runs empty
        class Keeps(Phone):
            async def send_bytes(self, data):
                self.answers = len(self.frames) > 0  # the first is never acknowledged
                await super().send_bytes(data)

        async def script(c, p):
            await until(lambda: len(p.frames) > 10)
            c.link.probes, c.link.probed = 3, S.math.inf
            n = len(p.frames)
            await until(lambda: len(p.frames) > n + 10, 3)
            self.assertEqual(c.link.probes, 0)
        play(script, phone=Keeps(), codec="jpeg")


class LoopErrors(unittest.TestCase):
    def test_a_dropped_connection_is_no_crash_in_the_window(self):
        loop, said = S.EvenLoop(), []
        lost = "Exception in callback _ProactorBasePipeTransport._call_connection_lost(None)"
        try:
            with mock.patch.object(loop, "default_exception_handler", said.append):
                loop.call_exception_handler({"message": lost, "exception": ConnectionResetError(10054, "reset")})
                self.assertEqual(said, [])
                for other in ({"message": lost, "exception": ValueError()},
                              {"message": "Exception in callback tick()", "exception": ConnectionResetError()},
                              {"message": "no exception"}):
                    loop.call_exception_handler(other)
                    self.assertIs(said.pop(), other)
        finally:
            loop.close()


class LinkWindow(WithClock):
    def run_line(self, trip, fps=60, size=10_000, n=60):
        link = S.Link()
        for _ in range(n):
            link.sent(size)
            self.t.now += trip
            link.acked()
        return link

    def frames_that_fit(self, link, size, mbps=16, fps=60):
        n = 0
        while link.room(fps, mbps):
            link.sent(size)
            n += 1
        return n

    def test_between_3_and_10_frames(self):  # 10
        self.assertEqual(self.frames_that_fit(self.run_line(0.004), 100), 3)
        self.assertEqual(self.frames_that_fit(self.run_line(0.06), 100), 6)
        self.assertEqual(self.frames_that_fit(self.run_line(0.5), 100), 10)

    def test_a_slow_line_queues_no_more_than_it_can_carry_soon(self):  # 10, 116
        link = self.run_line(0.1, size=30_000)  # 300 kB a second
        self.assertLess(self.frames_that_fit(link, 30_000), 4)

    def test_one_frame_may_always_go(self):
        link = self.run_line(0.1, size=1000)
        self.assertTrue(link.room(60, 4))
        link.sent(5_000_000)
        self.assertFalse(link.room(60, 4))
        link.acked()
        self.assertTrue(link.room(60, 4))

    def test_frames_from_before_a_pause_teach_nothing(self):
        link = self.run_line(0.02)
        link.sent(1000)
        self.t.now += 0.001
        link.void()
        self.t.now += 30
        self.assertIsNone(link.acked())
        self.assertAlmostEqual(link.trip, 0.02, places=3)

    def play_line(self, link, mbit, mbps, way, seconds, fps=60):
        """A line that carries `mbit` megabits a second, and pictures that ask for `mbps`. The delay of every picture."""
        rng, start, free, due, flight, delays = random.Random(1), self.t.now, 0.0, self.t.now, [], []
        while self.t.now < start + seconds:
            self.t.now += 0.001
            while flight and flight[0][1] <= self.t.now:
                sent, arrived = flight.pop(0)
                delays.append((sent - start, arrived - sent))
                link.acked()
            if self.t.now >= due and link.room(fps, mbps):
                size = int(mbps * 125_000 / fps * rng.uniform(0.6, 1.4))
                free = max(free, self.t.now) + size / (mbit * 125_000)
                flight.append((self.t.now, free + way))
                link.sent(size)
                due = max(due + 1 / fps, self.t.now - 1 / fps)
        for sent, arrived in flight:
            self.t.now = arrived
            link.acked()
        return delays

    def median(self, delays, start, end):
        some = sorted(d for t, d in delays if start <= t < end)
        return some[len(some) // 2]

    def test_a_full_line_doesnt_queue_more_and_more(self):
        for mbit, mbps in ((3, 4), (12, 16), (8, 16)):
            link = S.Link()
            delays = self.play_line(link, mbit, mbps, 0.006, 6 * S.Link.MEMORY)
            first = self.median(delays, 5, S.Link.MEMORY)
            self.assertLess(self.median(delays, 4 * S.Link.MEMORY, 6 * S.Link.MEMORY), first * 1.15, (mbit, mbps))

    def test_a_way_that_got_longer_is_believed(self):
        link = S.Link()
        self.play_line(link, 100, 4, 0.006, 20)
        self.assertLess(link.trip, 0.02)
        self.play_line(link, 100, 4, 0.12, 40)
        self.assertGreater(link.trip, 0.11)
        self.play_line(link, 100, 4, 0.006, 5)
        self.assertLess(link.trip, 0.02)

    def test_a_line_with_room_is_never_held_up_to_measure_it(self):
        link = S.Link()
        self.play_line(link, 200, 4, 0.12, 20)
        with mock.patch.object(S.Link, "PROBES", None):  # needing one would raise
            self.play_line(link, 200, 4, 0.12, 60)

    def test_an_ack_too_many_does_no_harm(self):
        link = S.Link()
        self.assertIsNone(link.acked())
        self.assertEqual(link.bytes, 0)


class Auto(WithClock):
    def feed(self, auto, level, seconds, fps=30, waited=0.0, late=0.0, size=30_000, blocked=0.0):
        """`waited` and `blocked`: seconds held up per second. Returns the levels it went through."""
        levels = [level]
        for _ in range(int(seconds * fps)):
            self.t.now += 1 / fps
            auto.sent += 1
            auto.wait(waited / fps)
            auto.blocked += blocked / fps
            auto.ack(size, late)
            level = auto.step(level)
            if level != levels[-1]:
                levels.append(level)
        return levels

    def test_a_long_way_isnt_a_slow_line(self):  # 11
        self.assertEqual(self.feed(S.AutoQuality(), "high", 30, waited=0.8, late=0.01), ["high"])

    def test_a_full_line_steps_down(self):  # 11
        self.assertEqual(self.feed(S.AutoQuality(), "high", 3, waited=0.6, late=0.3), ["high", "med"])

    def test_a_connection_that_backs_up_steps_down(self):
        self.assertEqual(self.feed(S.AutoQuality(), "high", 3, blocked=0.6), ["high", "med"])

    def test_two_frames_a_second_step_down_too(self):  # 57
        self.assertIn("med", self.feed(S.AutoQuality(), "high", 12, fps=2, waited=0.9, late=0.5))

    def test_a_step_down_that_doesnt_help_is_taken_back(self):  # 11
        self.assertEqual(self.feed(S.AutoQuality(), "high", 40, waited=0.6, late=0.3), ["high", "med", "high"])

    def test_a_phone_that_went_away_isnt_slow(self):  # 11
        auto = S.AutoQuality()
        self.feed(auto, "high", 1)
        self.t.now += 9
        auto.wait(9)
        self.assertEqual(self.feed(auto, "high", 6), ["high"])

    def test_calm_steps_up(self):
        self.assertEqual(self.feed(S.AutoQuality(), "med", 20), ["med", "high"])

    def still(self, auto, level, seconds):
        """Nothing moves on the PC."""
        levels = [level]
        for _ in range(int(seconds * 60)):
            self.t.now += 1 / 60
            level = auto.step(level)
            if level != levels[-1]:
                levels.append(level)
        return levels

    def test_a_still_picture_gets_sharp_again(self):
        self.assertEqual(self.still(S.AutoQuality(), "low", 40), ["low", "med", "high"])
        self.assertEqual(self.feed(S.AutoQuality(), "low", 40, fps=1, size=500), ["low", "med", "high"])

    def test_a_step_up_on_a_still_screen_stays_on_probation(self):  # 25
        auto = S.AutoQuality()
        self.assertEqual(self.still(auto, "med", 300), ["med", "high"])
        self.assertEqual(self.feed(auto, "high", 2.5, waited=0.6, late=0.3)[-1], "med")
        self.assertEqual(self.still(auto, "med", 50), ["med"])  # barred, for a minute
        self.assertEqual(self.still(auto, "med", 30), ["med", "high"])

    def test_a_failed_step_up_bars_only_itself(self):  # 25
        auto = S.AutoQuality()
        self.assertEqual(self.feed(auto, "med", 16)[-1], "high")
        self.assertEqual(self.feed(auto, "high", 2.5, waited=0.6, late=0.3)[-1], "med")
        self.assertEqual(self.feed(auto, "med", 2.5, fps=60, waited=0.4, late=0.3)[-1], "low")
        self.assertIn("high", auto.barred)
        self.assertNotIn("med", auto.barred)


class Crop(unittest.TestCase):
    VIEWS = [(x / 10, y / 10, w, h) for w, h in ((1, 1), (.8, .8), (.5, .5), (.53, .4), (.2, .2), (.3, 1), (.12, .5), (.05, .05))
             for x in range(0, 10, 3) for y in range(0, 10, 3) if x / 10 + w <= 1 and y / 10 + h <= 1]

    def test_two_sizes_whatever_the_zoom(self):  # 12, 109
        for W, H in ((1920, 1080), (2560, 1440), (1080, 1920), (3440, 1440), (1366, 768)):
            for width in (960, 1280, 1920, 3840):
                sizes = {S.video_box(W, H, width, v)[1] for v in self.VIEWS}
                self.assertLessEqual(len(sizes), 2, (W, H, width))
                for w, h in sizes:
                    self.assertEqual((w % 2, h % 2), (0, 0))

    def test_the_box_holds_what_the_phone_shows(self):
        for W, H in ((1920, 1080), (2560, 1440), (1080, 1920)):
            for v in self.VIEWS:
                (x0, y0, x1, y1), (tw, th) = S.video_box(W, H, 1280, v)
                self.assertTrue(0 <= x0 < x1 <= W and 0 <= y0 < y1 <= H)
                self.assertLessEqual(x0, v[0] * W + 1.5)
                self.assertLessEqual(y0, v[1] * H + 1.5)
                self.assertGreaterEqual(x1, (v[0] + v[2]) * W - 1.5)
                self.assertGreaterEqual(y1, (v[1] + v[3]) * H - 1.5)
                self.assertAlmostEqual((x1 - x0) / (y1 - y0) / (tw / th), 1, delta=0.03)  # not squashed

    def test_the_header_says_which_part_it_is(self):
        img, head = S.prepare(text(1920, 1080), 960, (0.25, 0.25, 0.5, 0.5), True)
        self.assertEqual(S.struct.unpack(">4H", head), (16384, 16384, 49151, 49151))
        self.assertEqual(img.shape, (540, 960, 4))
        self.assertTrue(np.array_equal(img, text(1920, 1080)[270:810, 480:1440]))  # the screen's own pixels


def avcc_parts(config):
    a = base64.b64decode(config["desc"])
    n = int.from_bytes(a[6:8], "big")
    return a, a[8:8 + n]


class Sps(unittest.TestCase):
    def test_says_no_reordering_and_still_decodes(self):  # research: latency-video
        tried = 0
        for one in S.H264_ENCODERS:
            with mock.patch.object(S, "H264_ENCODERS", [one]):
                try:
                    enc = S.H264(320, 240, 4, 30)
                except RuntimeError as e:
                    print(f"\n[{one[0]}: not on this PC: {e}]", file=sys.stderr)
                    continue
            tried += 1
            src, config, frames = cv2.GaussianBlur(text(320, 480), (0, 0), 6), None, []
            for i in range(12):
                data, conf = enc.encode(src[i * 4:i * 4 + 240].copy(), bytes(8), i == 6)
                if data:
                    config = config or conf
                    frames.append(data)
            avcc, sps = avcc_parts(config)
            facts = S.read_sps(sps)
            self.assertEqual(facts["reorder"], 0, one[0])
            self.assertEqual(facts["buffered"], facts["refs"], one[0])
            dec = av.CodecContext.create("h264", "r")
            dec.extradata = avcc
            shown = [f for d in frames for f in dec.decode(av.Packet(d[9:]))] + dec.decode(None)
            self.assertEqual(len(shown), len(frames), one[0])
            last = shown[-1].to_ndarray(format="bgra")[:, :, :3].astype(int)
            want = src[44:284, :, :3].astype(int)
            self.assertLess(min(np.abs(last - want).mean(), np.abs(last - src[40:280, :, :3]).mean()), 10, one[0])
        self.assertGreater(tried, 0)

    def bits(self, s):
        s = s.replace(" ", "") + "1"
        s += "0" * (-len(s) % 8)
        return S._escape(int(s, 2).to_bytes(len(s) // 8, "big"))

    # Baseline, level 3.1: id 0, log2 frame num 4, order type 2, 1 reference, no gaps, 40 x 23 blocks, frames only,
    # direct 8x8, no cropping
    BASE = "01100111 01000010 11000000 00011111" + "1 1 011 010 0" + "00000101000" + "000010111" + "1 1 0"

    def test_without_a_vui(self):
        new = S.sps_no_reorder(self.bits(self.BASE + "0"))
        facts = S.read_sps(new)
        self.assertEqual((facts["vui"], facts["reorder"], facts["buffered"], facts["refs"]), (1, 0, 1, 1))

    def test_with_timing_that_needs_escaping(self):
        timing = "1" + f"{1:032b}" + f"{120:032b}" + "1"
        was = self.bits(self.BASE + "1" + "0000" + timing + "0 0 0" + "0")
        self.assertIn(b"\0\0\3", was)
        new = S.sps_no_reorder(was)
        facts = S.read_sps(new)
        self.assertEqual((facts["reorder"], facts["buffered"]), (0, 1))
        self.assertEqual(facts["bits"][:facts["limits_at"]], S.read_sps(was)["bits"][:facts["limits_at"]])
        self.assertNotIn(b"\0\0\0", new)
        self.assertNotIn(b"\0\0\1", new)

    def test_an_sps_that_says_so_already_is_left_alone(self):
        sps = S.sps_no_reorder(self.bits(self.BASE + "0"))
        self.assertIs(S.sps_no_reorder(sps), sps)

    def test_anything_odd_is_left_alone(self):
        good = self.bits(self.BASE + "0")
        rng = random.Random(4)
        odd = [b"", b"\x67", good[:6], good + b"\x55\x55", b"\x68" + good[1:]]
        odd += [bytes([0x67]) + bytes(rng.randrange(256) for _ in range(rng.randrange(40))) for _ in range(500)]
        for sps in odd:
            new = S.sps_no_reorder(sps)  # must not raise
            if new != sps:
                self.assertEqual(S.read_sps(new)["reorder"], 0)
        self.assertEqual([S.sps_no_reorder(s) for s in odd[:5]], odd[:5])


class Encoder(unittest.TestCase):
    def mbps(self, fps):
        enc = S.H264(640, 360, 4, fps)
        noise = np.random.default_rng(1).integers(0, 255, (720, 640, 4), np.uint8)
        total = 0
        with mock.patch.object(S, "clock", Clock()) as t:
            for i in range(fps * 3):
                t.now += 1 / fps
                data, _ = enc.encode(np.roll(noise, i * 7, 0)[:360].copy(), bytes(8))
                total += len(data or b"") if i >= fps else 0
        return total * 8 / 2e6

    def test_30_fps_gets_the_whole_bitrate(self):  # 24, 107
        self.assertGreater(self.mbps(30), 0.75 * self.mbps(60))

    def test_no_frame_is_a_second_of_video(self):  # 9, 116
        enc = S.H264(1280, 720, 8, 60)
        page = np.random.default_rng(1).integers(0, 255, (720, 1280, 4), np.uint8)
        sizes = []
        for i in range(6):
            data, _ = enc.encode(page if i % 2 else 255 - page, bytes(8), i == 0)
            sizes.append(len(data or b""))
        self.assertLess(max(sizes), 400_000)

    def test_no_key_frame_comes_by_itself(self):  # 9
        enc = S.H264(320, 180, 4, 60)
        src = text(320, 360)
        kinds = [enc.encode(src[i % 180:i % 180 + 180].copy(), bytes(8), i == 0)[0] for i in range(700)]
        self.assertEqual(sum(d is not None and d[0] == S.H264_KEY for d in kinds), 1)

    def test_a_read_only_picture(self):  # what GDI capture gives
        enc = S.H264(320, 180, 4, 60)
        img = np.frombuffer(bytes(320 * 180 * 4), np.uint8).reshape(180, 320, 4)
        for i in range(3):
            enc.encode(img, bytes(8), i == 0)


class FakeEncoder:
    """Encodes to text. Remembers every one that is alive."""
    alive = weakref.WeakSet()
    opened = 0
    fail = 0      # so many of the next pictures raise
    delay = 0.0
    name = "fake"
    more = ()     # what it gives out beside the one picture

    def __init__(self, w, h, mbps, fps=60):
        FakeEncoder.opened += 1
        self.id, self.n = FakeEncoder.opened, 0
        self.size, self.want = (w, h), (w, h, mbps, fps)
        FakeEncoder.alive.add(self)

    def encode(self, img, head, key=False):
        assert img.shape[:2] == self.size[::-1]
        if FakeEncoder.fail:
            FakeEncoder.fail -= 1
            raise RuntimeError("the graphics driver restarted")
        time.sleep(FakeEncoder.delay)
        self.n += 1
        key = key or self.n == 1
        body = f"{self.id} {self.n}".encode()
        config = {"t": "vconf", "id": self.id, "w": self.size[0], "h": self.size[1]}
        return bytes([S.H264_KEY if key else S.H264_DELTA]) + head + body, config if key else None


class WithFakeEncoder(unittest.TestCase):
    def setUp(self):
        S.SHELF.clear()
        S.SHELF.best = None
        FakeEncoder.alive.clear()
        FakeEncoder.opened = FakeEncoder.fail = 0
        FakeEncoder.delay = 0.0
        for p in (mock.patch.object(S, "H264", FakeEncoder), mock.patch.object(S, "av", object())):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(S.SHELF.clear)

    def check_decodable(self, phone):
        """Every delta builds on the frame sent just before it, and every key frame's size was announced."""
        last, keys = None, 0
        for _, data in phone.frames:
            if data[0] == S.JPEG_FRAME:
                continue
            enc, n = map(int, data[9:].split())
            if data[0] == S.H264_KEY:
                keys += 1
            else:
                self.assertEqual((enc, n - 1), last, "a delta frame without the one before it")
            last = enc, n
        self.assertEqual(keys, len(phone.told("vconf")))
        return keys


class KeyFrames(WithFakeEncoder):
    def test_switching_quickly_never_leaves_a_delta_alone(self):
        FakeEncoder.delay = 0.004
        rng = random.Random(7)

        async def script(c, p):
            for _ in range(400):
                c.handle(rng.choice([
                    {"t": "quality", "v": rng.choice(["low", "med", "high"])},
                    {"t": "monitor", "i": rng.randrange(3)},
                    {"t": "view", "x": 0.1, "y": 0.1, "w": rng.choice([0.2, 0.5, 0.9]), "h": rng.choice([0.2, 0.5, 0.9])},
                    {"t": "codec", "v": rng.choice(["h264", "h264", "jpeg"])},
                    {"t": "keyframe"},
                    {"t": "fps", "v": rng.choice([30, 60])},
                    {"t": "pause", "on": rng.random() < 0.5}]))
                await asyncio.sleep(rng.choice([0, 0.003, 0.02]))
            c.handle({"t": "pause", "on": False})
            c.handle({"t": "codec", "v": "h264"})
            n = len(p.frames)
            await until(lambda: any(d[0] == S.H264_KEY for _, d in p.frames[n:]))
        phone = play(script, screens=[FakeScreen(640, 360), FakeScreen(480, 640, left=640), FakeScreen(640, 360, left=1120)])
        self.assertGreater(self.check_decodable(phone), 10)
        gc.collect()
        self.assertLessEqual(len(FakeEncoder.alive), S.SHELF.KEEP)

    def test_a_request_during_an_encode_isnt_lost(self):
        FakeEncoder.delay = 0.03

        async def script(c, p):
            await until(lambda: len(p.frames) > 4)
            for _ in range(8):
                n = sum(d[0] == S.H264_KEY for _, d in p.frames)
                c.handle({"t": "keyframe"})
                await until(lambda: sum(d[0] == S.H264_KEY for _, d in p.frames) > n, 1)
                await asyncio.sleep(0.011)
        self.check_decodable(play(script))

    def test_an_encoder_that_gives_pictures_out_one_late(self):  # h264_amf does
        class Late(FakeEncoder):
            def encode(self, img, head, key=False):
                now, self.held = super().encode(img, head, key), getattr(self, "held", (None, None))
                self.held, out = now, self.held
                return out
        with mock.patch.object(S, "H264", Late):
            async def script(c, p):
                await until(lambda: len(p.frames) > 15)
            phone = play(script)
        self.assertGreater(self.check_decodable(phone), 0)
        self.assertEqual(FakeEncoder.opened, 1)

    def test_with_a_real_encoder_and_decoder(self):
        rng = random.Random(3)

        async def script(c, p):
            for i in range(24):
                c.handle([{"t": "quality", "v": "med" if i % 8 else "low"}, {"t": "view", "x": 0, "y": 0, "w": .3, "h": .9},
                          {"t": "keyframe"}, {"t": "monitor", "i": i // 4 % 2}][i % 4])
                await asyncio.sleep(rng.choice([0.01, 0.05]))
            n = len(p.frames)
            await until(lambda: len(p.frames) > n + 10)
        with mock.patch.object(S, "H264", REAL_H264), mock.patch.object(S, "av", av):
            phone = play(script, screens=[FakeScreen(640, 360), FakeScreen(360, 640, left=640)])
            S.SHELF.clear()
        configs, dec, shown, fed = phone.told("vconf"), None, 0, 0
        for _, data in phone.frames:
            if data[0] == S.JPEG_FRAME:
                continue
            if data[0] == S.H264_KEY:
                dec = av.CodecContext.create("h264", "r")
                config = configs.pop(0)
                dec.extradata = base64.b64decode(config["desc"])
                dec.flags |= 0x80000  # AV_CODEC_FLAG_LOW_DELAY, like a phone's hardware
            fed += 1
            for f in dec.decode(av.Packet(data[9:])):
                shown += 1
                self.assertEqual((f.width, f.height), (config["w"], config["h"]))
                self.assertFalse(f.is_corrupt)
        self.assertEqual(configs, [])
        self.assertEqual(shown, fed)


REAL_H264 = S.H264


class TwoAtOnce(unittest.TestCase):
    """h264_amf can give no picture for one it is handed and two for the next. A phone's decoder takes one message for one
    picture."""
    SPS, PPS = bytes.fromhex("6742c01fda014016e84000000300400000 0f23c60ca8".replace(" ", "")), bytes.fromhex("68ce3c80")

    class Late:  # an encoder context that hands out `plan[i]` packets at the i-th picture
        pix_fmt = "bgra"

        def __init__(self, plan, glued, stamps=True):
            self.plan, self.glued, self.stamps, self.waiting, self.n = list(plan), glued, stamps, [], 0

        def encode(self, vf):
            key = self.n == 0 or vf.pict_type == av.video.frame.PictureType.I
            start, body = b"\0\0\0\1", bytes([self.n + 1]) * 5
            self.n += 1
            kind = 0x65 if key else 0x41
            data = (start + TwoAtOnce.SPS + start + TwoAtOnce.PPS if key else b"")
            data += start + bytes([kind, 0x88]) + body + start + bytes([kind, 0x40]) + body  # a picture in two slices
            self.waiting.append((vf.pts, data))
            now, self.waiting = self.waiting[:self.plan[0]], self.waiting[self.plan.pop(0):]
            if self.glued and now:
                now = [(now[0][0], b"".join(d for _, d in now))]
            out = []
            for pts, data in now:
                p = av.Packet(data)
                p.pts = pts if self.stamps else None
                out.append(p)
            return out

    def encoder(self, *a, **k):
        enc = S.H264.__new__(S.H264)
        enc.cc, enc.name, enc.size, enc.want = self.Late(*a, **k), "late", (32, 32), (32, 32, 4, 60)
        enc.pts, enc.config, enc.heads, enc.more = -1, None, {}, []
        return enc

    def run_it(self, enc, n, keys=(0,)):
        img, out = np.zeros((32, 32, 4), np.uint8), []
        for i in range(n):
            first = enc.encode(img, bytes([i]) * 8, i in keys)
            out.append([m for m in (first, *enc.more) if m[0] is not None])
        return out

    def test_each_picture_is_a_message_of_its_own(self):
        for glued in (False, True):
            out = self.run_it(self.encoder([1, 0, 2, 1, 0, 0, 3], glued), 7, keys=(0, 4))
            self.assertEqual([len(o) for o in out], [1, 0, 2, 1, 0, 0, 3], glued)
            flat = [m for o in out for m in o]
            self.assertEqual([d[0] for d, _ in flat], [S.H264_KEY] + [S.H264_DELTA] * 3 + [S.H264_KEY] + [S.H264_DELTA] * 2)
            self.assertEqual([bool(c) for _, c in flat], [d[0] == S.H264_KEY for d, _ in flat])
            for i, (data, _) in enumerate(flat):
                self.assertEqual(data[9:].count(bytes([i + 1]) * 5), 2, "both slices of this picture")
                self.assertEqual(data[1:9], bytes([i]) * 8, "the part of the screen it shows")
                self.assertEqual(int.from_bytes(data[9:13], "big"), 7)
                self.assertEqual(len(data), 9 + 2 * (4 + 7), "and nothing of another")

    def test_each_says_which_part_of_the_screen_it_shows(self):
        flat = [m for o in self.run_it(self.encoder([1, 0, 2, 0, 2], False), 5) for m in o]
        self.assertEqual([d[1:9] for d, _ in flat], [bytes([i]) * 8 for i in range(5)])
        enc = self.encoder([1] * 200, False, stamps=False)  # one that forgets the time stamps: the newest is the best guess
        self.assertEqual([o[0][0][1:9] for o in self.run_it(enc, 200)], [bytes([i]) * 8 for i in range(200)])
        self.assertLess(len(enc.heads), 100)


class TwoAtOnceOnTheWay(WithFakeEncoder):
    def test_both_go_out_in_order_and_a_key_frame_is_never_behind_a_delta(self):
        class Bursts(FakeEncoder):
            def encode(self, img, head, key=False):
                self.queue = getattr(self, "queue", []) + [super().encode(img, head, key)]
                if self.n % 5 == 0:  # nothing this time, two the next
                    self.more = ()
                    return None, None
                now, self.queue = self.queue, []
                self.more = now[1:]
                return now[0]

        async def script(c, p):
            for i in range(12):
                n = len(p.frames)
                if i % 3 == 2:
                    c.handle({"t": "keyframe"})
                await until(lambda: len(p.frames) > n + 6)
        with mock.patch.object(S, "H264", Bursts):
            phone = play(script)
        self.assertGreater(self.check_decodable(phone), 3)


class Shelf(WithFakeEncoder):
    def test_zooming_in_and_out_opens_no_new_encoder(self):  # 12, 109
        async def script(c, p):
            await until(lambda: any(d[0] == S.H264_KEY for _, d in p.frames))
            for k in range(20):
                c.handle({"t": "view", "x": 0.02 * k, "y": 0, "w": 0.5, "h": 0.5} if k % 2 else
                         {"t": "view", "x": 0, "y": 0, "w": 1, "h": 1})
                await asyncio.sleep(0.03)
        phone = play(script, screens=[FakeScreen(1280, 720)])
        self.assertEqual(FakeEncoder.opened, 1)
        self.assertEqual(self.check_decodable(phone), 1)

    def test_an_upright_phone_gets_no_wider_picture_than_it_shows(self):
        full, near = {"t": "view", "x": 0, "y": 0, "w": 1, "h": 1}, {"t": "view", "x": .3, "y": 0, "w": .4, "h": .9}
        sizes = []

        async def script(c, p):
            for m in ({"t": "seen", "w": 1170}, near, full, near, {"t": "seen", "w": 2532}, full):
                c.handle(m)
                n = len(p.frames)
                await until(lambda: len(p.frames) > n + 5)
                sizes.append((p.told("vconf")[-1]["w"], p.told("vconf")[-1]["h"], FakeEncoder.opened))
        phone = play(script, screens=[FakeScreen(1920, 1080)], quality="high")
        self.check_decodable(phone)
        self.assertEqual(sizes[0][:2], (1280, 720))
        near_by = sizes[1][:2]
        self.assertGreaterEqual(near_by[1], 1080 * .9 - 2)  # zoomed in, it is as sharp as ever
        opened = [n for _, _, n in sizes]
        self.assertEqual([s[:2] for s in sizes[1:4]], [near_by, (1280, 720), near_by])
        self.assertEqual(len(set(opened[1:4])), 1)  # and zooming out and in again opens none
        self.assertEqual(sizes[5][:2], (1920, 1080))  # turned on its side

    def test_enough_is_a_preset_and_never_more_than_the_level(self):
        for level in S.QUALITY:
            self.assertEqual(S.enough(level, 0, S.FULL_VIEW), level)  # a page that has not said it
            self.assertEqual(S.enough(level, 300, (0.1, 0.0, 0.5, 1.0)), level)
            self.assertEqual(S.enough(level, 5000, S.FULL_VIEW), level)
        self.assertEqual([S.enough("high", w, S.FULL_VIEW) for w in (300, 960, 1008, 1009, 1290, 1320, 1344, 1345)], ["low", "low", "low", "med", "med", "med", "med", "high"])  # 1290, 1320: the large iPhones
        self.assertEqual([S.enough(level, 1170, S.FULL_VIEW) for level in ("low", "med")], ["low", "med"])
        self.assertEqual(S.enough("max", 1170, S.FULL_VIEW), "max")  # picked by hand for the sharpest picture: 117

    def test_automatic_steps_down_from_the_size_that_goes_out(self):
        async def script(c, p):
            c.handle({"t": "seen", "w": 1170})
            asked = []
            c.auto.step = lambda level: asked.append(level) or ("low" if len(asked) == 3 else level)
            await until(lambda: len(asked) > 6)
            self.assertEqual((set(asked[:3]), c.level), ({"med"}, "low"))
        play(script, screens=[FakeScreen(1920, 1080)], quality="auto")

    def test_automatic_stepping_up_while_upright_keeps_the_level_for_when_it_is_turned(self):
        async def script(c, p):
            await until(lambda: c.level == "high")
            c.handle({"t": "seen", "w": 900})
            asked = []
            c.auto.step = lambda level: asked.append(level) or ("med" if level == "low" else level)
            await until(lambda: asked.count("low") > 3)
            self.assertEqual(c.level, "high")
            c.handle({"t": "seen", "w": 2532})
            await until(lambda: asked[-1] == "high")
        play(script, screens=[FakeScreen(1920, 1080)], quality="auto")

    def test_going_back_to_a_level_uses_the_old_encoder(self):  # 12
        async def script(c, p):
            for level in ("low", "med", "low", "med", "low"):
                c.handle({"t": "quality", "v": level})
                n = len(p.frames)
                await until(lambda: len(p.frames) > n + 5)
        phone = play(script, screens=[FakeScreen(1920, 1080)])
        self.assertEqual(FakeEncoder.opened, 2)
        self.check_decodable(phone)

    def test_a_spare_nobody_wants_goes_while_a_phone_watches(self):  # each holds 400 MB
        threads = []

        class Watched(FakeEncoder):
            def __del__(self):
                threads.append(S.threading.current_thread())

        async def wait():
            real, c = asyncio.sleep, mock.Mock()
            c.running.is_set.return_value = True
            with mock.patch.object(S.asyncio, "sleep", lambda s: real(0.001)), mock.patch.object(S, "CLIENTS", {c}), \
                    mock.patch.object(S, "check_screens", lambda: False), mock.patch.object(S, "clock", t):
                task = asyncio.create_task(S.housekeeping())
                t.now += 20
                await real(0.05)
                self.assertEqual(len(S.SHELF.spares), 1)
                t.now += 60
                await real(0.2)
                task.cancel()
        t = Clock()
        with mock.patch.object(S, "clock", t):
            for level in (4, 8):
                S.SHELF.give(Watched(320, 180, level, 60))
        gc.collect()
        self.assertEqual(len(S.SHELF.spares), 1)
        asyncio.run(wait())
        self.assertEqual(S.SHELF.spares, [])
        self.assertEqual(len(threads), 2)
        self.assertIsNot(threads[1], S.threading.main_thread())

    def test_all_are_freed_once_nobody_watches(self):  # 21, contract: "the encoder must always be freed"
        async def script(c, p):
            await until(lambda: len(p.frames) > 5)
        for _ in range(5):
            play(script)
        gc.collect()
        self.assertEqual(len(FakeEncoder.alive), 1)

        async def wait():
            real = asyncio.sleep
            with mock.patch.object(S.asyncio, "sleep", lambda s: real(0)), \
                    mock.patch.object(S, "check_screens", lambda: False):
                task = asyncio.create_task(S.housekeeping())
                for _ in range(20):
                    await real(0)
                task.cancel()
        asyncio.run(wait())
        gc.collect()
        self.assertEqual(len(FakeEncoder.alive), 0)

    def test_a_card_that_is_full_makes_room(self):
        class Full(FakeEncoder):
            def __init__(self, *want):
                gc.collect()
                if len(FakeEncoder.alive) >= 2:
                    raise RuntimeError("no session left")
                super().__init__(*want)
        with mock.patch.object(S, "H264", Full):
            for i in range(4):
                S.SHELF.give(S.SHELF.open((320, 180, 4 + i, 60)))
        self.assertLessEqual(len(S.SHELF.spares), 2)

    def test_the_event_loop_never_waits_for_an_encoder_to_close(self):  # 21
        where = []

        class Slow(FakeEncoder):
            def __del__(self):
                where.append(S.threading.current_thread() is S.threading.main_thread())

        with mock.patch.object(S, "H264", Slow), mock.patch.object(S.EncoderShelf, "KEEP", 1):
            async def script(c, p):
                for level in ("low", "med", "high"):
                    c.handle({"t": "quality", "v": level})
                    n = len(p.frames)
                    await until(lambda: len(p.frames) > n + 3)
            play(script, screens=[FakeScreen(1920, 1080)])
        self.assertGreaterEqual(len(where), 2)
        self.assertFalse(any(where))


class SecondBest(WithFakeEncoder):
    """The graphics card is away for a moment, and the processor has to encode."""

    def setUp(self):
        super().setUp()
        case, self.away, self.tries = self, False, 0

        class Card(FakeEncoder):
            def __init__(self, w, h, mbps, fps=60, above=None):
                case.tries += 1
                if above and case.away:
                    raise RuntimeError("no H.264 encoder")
                super().__init__(w, h, mbps, fps)
                self.name = "libx264" if case.away else "h264_nvenc"
        p = mock.patch.object(S, "H264", Card)
        p.start()
        self.addCleanup(p.stop)

    async def lose_the_card(self, c, p):
        await until(lambda: c.enc)
        self.away, FakeEncoder.fail = True, 1
        await until(lambda: c.enc and c.enc.name == "libx264")

    def test_it_goes_back_to_the_card(self):
        async def script(c, p):
            await self.lose_the_card(c, p)
            await asyncio.sleep(0.5)
            self.assertEqual(c.enc.name, "libx264")
            tries, self.away = self.tries, False
            await until(lambda: c.enc.name == "h264_nvenc")
            self.assertLess(tries, 8)  # not at every picture
            n = len(p.frames)
            await until(lambda: len(p.frames) > n + 5)
        with mock.patch.object(S.Client, "BETTER_IN", 0.2):
            self.check_decodable(play(script))

    def test_the_next_phone_gets_the_card(self):
        async def script(c, p):
            await self.lose_the_card(c, p)
            self.away = False

        async def again(c, p):
            await until(lambda: c.enc)
            self.assertEqual(c.enc.name, "h264_nvenc")
        play(script)
        self.assertEqual(S.SHELF.spares, [])
        play(again)

    def test_the_first_encoder_may_have_been_the_second_best(self):
        self.away = True
        S.SHELF.give(S.SHELF.open((320, 180, 4, 60)))
        self.away = False
        S.SHELF.give(S.SHELF.open((320, 180, 8, 60)))
        self.assertEqual((S.SHELF.best, [e.name for e in S.SHELF.spares]), ("h264_nvenc", ["h264_nvenc"]))


class Failures(WithFakeEncoder):
    def test_one_error_doesnt_end_h264(self):  # 14
        async def script(c, p):
            await until(lambda: len(p.frames) > 5)
            FakeEncoder.fail = 1
            await until(lambda: any(d[0] == S.JPEG_FRAME for _, d in p.frames[2:]))
            n = len(p.frames)
            await until(lambda: any(d[0] == S.H264_KEY for _, d in p.frames[n:]))
        phone = play(script)
        self.check_decodable(phone)
        self.assertEqual({m["codec"] for m in phone.told("meta")}, {"h264"})

    def test_h264_that_never_works_becomes_jpeg(self):  # 14
        FakeEncoder.fail = 10 ** 6

        async def script(c, p):
            await until(lambda: p.told("meta")[-1:] and p.told("meta")[-1]["codec"] == "jpeg")
            n = len(p.frames)
            await until(lambda: len(p.frames) > n + 5)
        phone = play(script)
        self.assertEqual({d[0] for _, d in phone.frames}, {S.JPEG_FRAME})

    def test_a_locked_screen_is_said_once_and_so_is_its_end(self):  # 18
        screen = FakeScreen()

        async def script(c, p):
            screen.broken = S.ScreenLocked("locked")
            await until(lambda: p.told("capture"))
            await asyncio.sleep(1.3)
            screen.broken = None
            await until(lambda: len(p.told("capture")) > 1)
            n = len(p.frames)
            await until(lambda: len(p.frames) > n)
        phone = play(script, screens=[screen])
        self.assertEqual(phone.told("capture"), [{"t": "capture", "ok": False, "why": "locked"}, {"t": "capture", "ok": True}])

    def test_any_other_failure_is_an_error(self):
        screen = FakeScreen()
        screen.broken = OSError("no")

        async def script(c, p):
            await until(lambda: p.told("capture"))
        self.assertEqual(play(script, screens=[screen]).told("capture"), [{"t": "capture", "ok": False, "why": "error"}])


class What_goes_out(WithFakeEncoder):
    def test_the_first_picture_is_a_small_jpeg(self):  # 118
        async def script(c, p):
            await until(lambda: len(p.frames) > 3)
        phone = play(script, screens=[FakeScreen(1920, 1080)], quality="high")
        first = phone.frames[0][1]
        self.assertEqual(first[0], S.JPEG_FRAME)
        self.assertEqual(cv2.imdecode(np.frombuffer(first[9:], np.uint8), 1).shape[1], 960)
        self.assertEqual(phone.frames[1][1][0], S.H264_KEY)

    def test_nothing_goes_out_before_the_phone_chose(self):  # 118
        async def go():
            S.SCREENS[:] = [FakeScreen(1920, 1080)]
            p = Phone()
            c = p.c = S.Client(time.monotonic() + 1000)
            task = asyncio.create_task(S.stream(p, c))
            await asyncio.sleep(0.1)
            early = len(p.frames)
            for m in ({"t": "codec", "v": "h264"}, {"t": "quality", "v": "low"}, {"t": "fps", "v": 30}):
                c.handle(m)
            await until(lambda: p.told("meta"))
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            c.close()
            return early, p.told("meta")[0]
        early, meta = asyncio.run(go())
        self.assertEqual(early, 0)
        self.assertEqual((meta["q"], meta["fps"], meta["codec"]), ("low", 30, "h264"))

    def test_the_picture_sharpens_after_it_stopped(self):  # 106
        async def script(c, p):
            await asyncio.sleep(4)
        phone = play(script, screens=[FakeScreen(until=0.5)])
        end = phone.frames[0][0] + 0.6
        after = [t for t, _ in phone.frames if t > end]
        self.assertGreater(len(after), 20)
        self.assertLess(len(after), 45)
        self.assertLess(after[-1], phone.frames[0][0] + 3.5)  # and then it's quiet

    def test_jpeg_isnt_repeated(self):  # 106: each one is as sharp as the last
        async def script(c, p):
            await asyncio.sleep(1.2)
        phone = play(script, screens=[FakeScreen(until=0.3)], codec="jpeg")
        self.assertEqual([t for t, _ in phone.frames if t > phone.frames[0][0] + 0.6], [])

    def test_meta_has_every_screens_shape(self):  # contract: meta.mons
        async def script(c, p):
            await until(lambda: p.told("meta"))
            S.SCREENS.append(FakeScreen(480, 640, left=640))
            await until(lambda: p.told("meta")[-1]["count"] == 2)
        phone = play(script)
        self.assertEqual(phone.told("meta")[0]["mons"], [{"w": 640, "h": 360}])
        self.assertEqual(phone.told("meta")[-1]["mons"], [{"w": 640, "h": 360}, {"w": 480, "h": 640}])

    def test_pause(self):  # contract: pause
        async def script(c, p):
            await until(lambda: len(p.frames) > 5)
            c.handle({"t": "pause", "on": True})
            await asyncio.sleep(0.1)
            n = len(p.frames)
            await asyncio.sleep(0.4)
            self.assertEqual(len(p.frames), n)
            self.assertIsNone(c.enc)  # handed over, so it can be freed
            self.assertEqual(AWAKE_CALLS[-1], 0x80000000)
            c.handle({"t": "pause", "on": False})
            self.assertEqual(AWAKE_CALLS[-1], 0x80000003)
            await until(lambda: len(p.frames) > n + 3)
            self.assertEqual(p.frames[n][1][0], S.H264_KEY)
        self.check_decodable(play(script))

    def test_paused_means_no_pointer_either(self):
        async def go():
            S.SCREENS[:] = [FakeScreen()]
            p, c = Phone(), S.Client(time.monotonic() + 1000)
            xs = iter(range(10 ** 6))
            with mock.patch.object(S, "cursor_state", lambda: (next(xs), 1, "arrow")):
                task = asyncio.create_task(S.cursor_feed(p, c))
                await asyncio.sleep(0.2)
                c.pause(True)
                await asyncio.sleep(0.05)
                n = len(p.json)
                await asyncio.sleep(0.2)
                self.assertGreater(n, 2)
                self.assertEqual(len(p.json), n)
                c.pause(False)
                await until(lambda: len(p.json) > n)
            task.cancel()
            c.close()
        asyncio.run(go())

    def test_the_pc_stays_awake_only_while_watched(self):  # 17
        async def go():
            S.SCREENS[:] = [FakeScreen()]
            del AWAKE_CALLS[:]
            a, b = S.Client(0), S.Client(0)
            for step in (lambda: S.CLIENTS.add(a), lambda: S.CLIENTS.add(b), lambda: S.CLIENTS.discard(a),
                         lambda: S.CLIENTS.discard(b)):
                step()
                S.keep_awake()
            a.close(), b.close()
        asyncio.run(go())
        self.assertEqual(AWAKE_CALLS, [0x80000003, 0x80000000])


class Dup:
    accumulated_frames = 1


class Cam:
    def __init__(self, frames):
        self.frames, self._duplicator, self.released = list(frames), Dup(), False

    def grab(self):
        f = self.frames.pop(0) if self.frames else None
        if isinstance(f, Exception):
            raise f
        return f

    def release(self):
        self.released = True


class Capture(unittest.TestCase):
    RECT = {"left": 0, "top": 0, "width": 64, "height": 32}

    def setUp(self):
        self.gdi, self.t = [], Clock()
        for p in (mock.patch.object(S, "monitors", lambda: {"A": dict(self.RECT)}),
                  mock.patch.object(S, "clock", self.t),
                  mock.patch.object(S, "_mss_grab", self.grab)):
            p.start()
            self.addCleanup(p.stop)
        self.value = 0

    def grab(self, rect):
        self.gdi.append(self.t.now)
        return np.full((rect["height"], rect["width"], 4), self.value, np.uint8)

    def picture(self, v):
        return np.full((32, 64, 4), v, np.uint8)

    def test_slow_capture_of_a_still_screen_rests(self):  # 119
        s = S.Screen("A", dict(self.RECT))
        s.retry_at = 1e9
        for _ in range(100):  # a second
            s.latest()
            self.t.now += 0.01
        self.assertLess(len(self.gdi), 12)
        self.value = 9
        s.next_gdi = 0.0  # what a tap does
        self.assertEqual(s.latest()[0][0, 0, 0], 9)

    def test_an_old_checksum_doesnt_hide_a_picture(self):  # 20
        s = S.Screen("A", dict(self.RECT))
        s.retry_at = 1e9
        s.latest()                                   # GDI: 0
        s.cam = Cam([self.picture(5)])
        self.assertEqual(s.latest()[0][0, 0, 0], 5)  # fast capture: 5
        s.cam, self.t.now = None, self.t.now + 1
        self.assertEqual(s.latest()[0][0, 0, 0], 0)  # GDI: 0 again

    def test_the_first_picture_of_a_new_duplication_counts(self):  # 19
        s = S.Screen("A", dict(self.RECT))
        s.cam = Cam([self.picture(1), self.picture(2), self.picture(3)])
        with mock.patch.object(S, "POINTER_SKIPPED", False):
            s.latest()
            s.cam._duplicator = Dup()
            s.cam._duplicator.accumulated_frames = 0
            self.assertEqual(s.latest()[0][0, 0, 0], 2)
            self.assertEqual(s.latest()[0][0, 0, 0], 2)  # the next one like it is only the pointer

    def test_a_locked_pc_says_so(self):  # 18
        s = S.Screen("A", dict(self.RECT))
        s.retry_at = 1e9
        with mock.patch.object(S, "desktop_locked", lambda: True):
            self.assertRaises(S.ScreenLocked, s.latest)
        self.assertEqual(self.gdi, [])
        s.latest()

    def test_it_dies_and_comes_back(self):  # 15
        s, cams = S.Screen("A", dict(self.RECT)), []

        def create(**k):
            cams.append(Cam([self.picture(7)] if S.DX_BUILT > 1000 else [OSError("device removed")]))
            if S.DX_BUILT <= 1000:
                raise OSError("device removed")
            return cams[-1]
        built = []

        def rebuild():
            built.append(1)
            S.DX_BUILT = self.t.now
        with mock.patch.object(S, "dxcam", mock.Mock(create=create)), mock.patch.object(S, "_dx_rebuild", rebuild), \
                mock.patch.object(S, "_dx_find", lambda d: (0, 0)), mock.patch.object(S, "DX_FAILS", 0), \
                mock.patch.object(S, "DX_GOOD", 0.0), mock.patch.object(S, "DX_BUILT", 0.0):
            for _ in range(400):
                s.latest()
                self.t.now += 0.1
                if s.cam:
                    break
            self.assertEqual(built, [1])
            self.assertIsNotNone(s.cam)
            self.assertEqual(s.latest()[0][0, 0, 0], 7)

    def test_pointer_moves_are_skipped_before_the_copy(self):  # 23, 108
        self.assertTrue(S.POINTER_SKIPPED)


class Screens(unittest.TestCase):
    def setUp(self):
        self.found = {"A": {"left": 0, "top": 0, "width": 64, "height": 32}, "B": {"left": 64, "top": 0, "width": 32, "height": 32}}
        for p in (mock.patch.object(S, "monitors", lambda: {k: dict(v) for k, v in self.found.items()}),
                  mock.patch.object(S, "SCREEN_ORDER", [])):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(S.SCREENS.clear)

    def test_one_screen_that_fails_leaves_the_others_fast(self):  # 16
        def open_camera(screen):
            if screen.device == "A":
                raise OSError("no")
            screen.cam = "camera"
        with mock.patch.object(S.Screen, "open_camera", open_camera), mock.patch.object(S, "dxcam", mock.Mock()), \
                mock.patch.object(S, "_dx_factory", lambda: mock.Mock(outputs=[])), redirect_stdout(io.StringIO()):
            screens = S.find_screens()
        self.assertEqual([(s.device, s.cam) for s in screens], [("A", None), ("B", "camera")])

    def test_a_monitor_comes_and_goes(self):  # 22, 35
        async def go():
            S.SCREEN_ORDER[:] = ["A", "B"]
            S.SCREENS[:] = [S.Screen(d, r) for d, r in self.found.items()]
            a, b = S.SCREENS
            c = S.Client(0)
            c.ws = Phone()
            S.CLIENTS.add(c)
            c.watch(1)
            ups = []
            with mock.patch.object(S, "button", lambda b, down: ups.append((b, down))), redirect_stdout(io.StringIO()):
                c.held.add("left")
                self.assertFalse(S.check_screens())
                gone = self.found.pop("B")
                self.found["C"] = {"left": 0, "top": 32, "width": 20, "height": 20}
                self.assertTrue(S.check_screens())
                await asyncio.sleep(0)
            self.assertEqual([s.device for s in S.SCREENS], ["A", "C"])
            self.assertIs(S.SCREENS[0], a)
            self.assertIs(c.screen, a)
            self.assertEqual(c.rect["width"], 64)
            self.assertEqual(ups, [("left", False)])
            self.assertEqual(c.ws.told("released"), [{"t": "released"}])
            self.assertTrue(c.astray)  # its next touch brings the pointer along
            with redirect_stdout(io.StringIO()):
                self.found["B"] = gone
                S.check_screens()
                self.assertEqual([s.device for s in S.SCREENS], ["A", "B", "C"])  # its old number
                self.assertIs(c.screen, a)
                self.found.clear()  # all asleep: Windows lists none
                self.assertFalse(S.check_screens())
            self.assertEqual(len(S.SCREENS), 3)
            S.CLIENTS.discard(c)
            c.close()
        asyncio.run(go())

    def client(self):
        S.SCREENS[:] = [S.Screen(d, r) for d, r in self.found.items()]
        return S.Client(0)

    def test_a_number_outside_the_list_is_ignored(self):  # contract
        async def go():
            c = self.client()
            c.handle({"t": "monitor", "i": 1})
            for i in (2, -1, 99):
                c.handle({"t": "monitor", "i": i})
                self.assertEqual(c.monitor, 1)
            c.close()
        asyncio.run(go())

    def test_no_tap_lands_beside_the_monitors_but_letting_go_counts(self):  # 35
        async def go():
            c, did = self.client(), []
            with mock.patch.object(S, "VIEW_ONLY", False), mock.patch.object(S, "on_a_monitor", lambda x, y: False), \
                    mock.patch.object(S, "button", lambda b, down: did.append((b, down))):
                for t in ("move", "down"):
                    self.assertRaises(ValueError, c.handle, {"t": t, "x": 0.5, "y": 0.5, "b": "left"})
                self.assertEqual(did, [])
                c.held.add("left")
                c.handle({"t": "up", "x": 0.5, "y": 0.5, "b": "left"})
                self.assertEqual(did, [("left", False)])
            c.close()
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
