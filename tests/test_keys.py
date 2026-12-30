"""Key presses, with SendInput and the keyboard layout stubbed: nothing reaches the real PC."""
import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server  # noqa: E402

LAYOUT = {"-": 0xBD, "+": 0x1BB, "@": 0x632, "é": -1}


class Combo(unittest.TestCase):
    def press(self, *names):
        sent = []
        fake = mock.Mock()
        fake.VkKeyScanW.side_effect = lambda ch: LAYOUT[ch]
        with mock.patch.object(server, "user32", fake), \
                mock.patch.object(server, "_send", side_effect=lambda *e: sent.extend(e)):
            server.combo(list(names))
        return [(e.u.ki.wVk, bool(e.u.ki.dwFlags & server.KEY_UP)) for e in sent]

    def test_a_sign_is_found_in_the_layout(self):
        self.assertEqual(self.press("ctrl", "-"), [(0x11, False), (0xBD, False), (0xBD, True), (0x11, True)])

    def test_a_shifted_sign_adds_shift_once(self):
        self.assertEqual([k for k, up in self.press("ctrl", "+") if not up], [0x11, 0x10, 0xBB])
        self.assertEqual([k for k, up in self.press("ctrl", "shift", "+") if not up], [0x11, 0x10, 0xBB])

    def test_what_cannot_be_pressed_sends_nothing(self):
        for keys in (("win", "é"), ("ctrl", "@"), ("win", "nosuchkey"), ("alt", "😀")):
            self.assertEqual(self.press(*keys), [], keys)

    def test_an_unknown_key_is_said_once(self):
        out = io.StringIO()
        with mock.patch.object(server, "SAID", set()), redirect_stdout(out):
            for _ in range(3):
                self.assertEqual(self.press("win", "nosuchkey"), [])
        self.assertEqual(len(out.getvalue().splitlines()), 1, out.getvalue())
        self.assertNotIn("nosuchkey", out.getvalue())

    def test_track_keys(self):
        self.assertEqual([k for k, up in self.press("nexttrack") if not up], [0xB0])
        self.assertEqual([k for k, up in self.press("prevtrack") if not up], [0xB1])


if __name__ == "__main__":
    unittest.main()
