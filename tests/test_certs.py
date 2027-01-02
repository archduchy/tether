"""One certificate authority for good (server.py, "HTTPS"): where it lives, how the one of earlier versions gets there,
and what never happens to it. Everything in temp folders, with an authority of another name; the real folders are never
opened. The last class runs the real program on port 8799 (--view-only) and checks its certificate as a phone does.

Run from staging/:  ../.venv/Scripts/python.exe -m unittest tests.test_certs
"""
import asyncio
import hashlib
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

STAGING = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STAGING))
import server as S  # noqa: E402
from tests import test_life  # noqa: E402
from tests.test_life import icacls  # noqa: E402

PORT = 8799
IPS = ["192.168.1.5"]


def finger(folder):
    return hashlib.sha256(S.cert_der((folder / "ca.crt").read_bytes())).hexdigest()


def files(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir()} if folder.is_dir() else None


class Folders(test_life.Case):
    """An old and a new place in a temp folder, and a start that Windows doesn't redirect unless a test says so."""

    def setUp(self):
        super().setUp()
        self.top = Path(tempfile.mkdtemp(prefix="phoneremote-certs-"))
        self.addCleanup(shutil.rmtree, self.top)
        self.old, self.new = self.top / "Local" / "PhoneRemote" / "certs", self.top / "home" / ".phoneremote" / "certs"
        (self.top / "Local").mkdir()
        for name, value in (("CERT_DIR", self.new), ("OLD_CERT_DIR", self.old), ("CA_NAME", "PhoneRemote TEST CA"),
                            ("CA_DER", b"")):
            self.patch(name, value)

    def patch(self, name, value):
        p = mock.patch.object(S, name, value)
        p.start()
        self.addCleanup(p.stop)

    def make(self, folder):
        """An authority and a certificate in this folder, as an earlier version left them."""
        with mock.patch.object(S, "CERT_DIR", folder), mock.patch.object(S, "OLD_CERT_DIR", None), \
                mock.patch.object(S, "CA_DER", b""):
            S.ensure_certs(IPS)
        return files(folder)

    def problem(self):
        with self.assertRaises(S.CertProblem) as e:
            S.ensure_certs(IPS)
        return e.exception.why


class CarryOver(Folders):
    def test_the_real_places(self):
        """Not under AppData, and nothing here may ever open them."""
        code = "import server as S; print(S.CERT_DIR); print(S.OLD_CERT_DIR); print(S.CA_NAME)"
        env = {k: v for k, v in os.environ.items() if k != "PHONEREMOTE_TEST_CERTS"}
        for more, want in (({}, [str(Path.home() / ".phoneremote" / "certs"),
                                 str(Path(os.environ["LOCALAPPDATA"]) / "PhoneRemote" / "certs"), "PhoneRemote local CA"]),
                           ({"PHONEREMOTE_TEST_CERTS": str(self.top)}, [str(self.top), "None", "PhoneRemote TEST CA"])):
            out = subprocess.run([sys.executable, "-B", "-c", code], cwd=STAGING, env={**env, **more}, capture_output=True,
                                 text=True, check=True, **test_life.HIDDEN).stdout.split("\n")
            self.assertEqual(out[:3], want)
        out = subprocess.run([sys.executable, "-B", "-c", "import server"], cwd=STAGING, capture_output=True, text=True,
                             env={**env, "PHONEREMOTE_TEST_CERTS": str(Path.home() / ".phoneremote" / "certs")},
                             **test_life.HIDDEN)
        self.assertEqual(out.returncode, 1)
        self.assertIn("real certificate folder", out.stderr)
        self.assertNotIn("appdata", str(Path.home() / ".phoneremote").lower())

    def test_the_first_normal_start_copies_it(self):
        was = self.make(self.old)
        ca, pem = S.ensure_certs(IPS)
        self.assertEqual(files(self.old), was)  # rebuild/ still reads it there
        self.assertEqual((self.new / "ca.crt").read_bytes(), was["ca.crt"])
        self.assertEqual((self.new / "ca.key.dpapi").read_bytes(), was["ca.key.dpapi"])
        self.assertEqual(pem, self.new / "server.pem")
        self.assertNotEqual(pem.read_bytes(), was["server.pem"])
        self.assertNotIn(b"PRIVATE", (self.new / "ca.key.dpapi").read_bytes())
        self.assertFalse(S.ca_is_new())
        self.assertIn("phones notice nothing", self.out.getvalue())
        again = files(self.new)
        S.ensure_certs(IPS)  # and that was that
        self.assertEqual(files(self.new), again)
        self.assertEqual(sorted(again), ["ca.crt", "ca.key.dpapi", "server.pem"])

    def test_the_new_folder_is_private(self):
        self.make(self.old)
        (self.top / "home").mkdir()
        icacls(self.top / "home", "/grant", "*S-1-1-0:(OI)(CI)RX")
        S.ensure_certs(IPS)
        for p in (self.new, *self.new.iterdir()):
            self.assertEqual(S.who_may_open(p), {S.user_sid(), S.SYSTEM_SID}, p)

    def test_already_in_the_new_place(self):
        """Then nobody looks at the old one, whatever is there and whoever starts it."""
        was = self.make(self.new)
        other = self.make(self.old)
        self.assertNotEqual(was["ca.crt"], other["ca.crt"])
        for inside in (False, True):
            self.patch("redirected", mock.Mock(return_value=inside))
            S.ensure_certs(IPS)
            self.assertEqual((files(self.new), files(self.old)), (was, other))
            S.redirected.assert_not_called()

    def test_started_from_an_app_package(self):
        """What it sees in the old place is that app's private copy: never taken, and nothing made instead."""
        was = self.make(self.old)
        self.patch("redirected", lambda folder: True)
        self.assertEqual(self.problem(), "cert_place")
        self.assertEqual(files(self.old), was)
        self.assertFalse((self.top / "home").exists())
        shutil.rmtree(self.old)
        self.assertEqual(self.problem(), "cert_place")
        self.assertFalse((self.top / "home").exists())
        self.assertFalse(self.old.exists())

    def test_a_damaged_new_one_isnt_replaced_from_an_app_package(self):
        self.make(self.new)
        (self.new / "ca.crt").write_bytes(b"nonsense")
        was = files(self.new)
        self.patch("redirected", lambda folder: True)
        self.assertEqual(self.problem(), "cert_place")
        self.assertEqual(files(self.new), was)

    def test_how_it_notices(self):
        folder = self.top / "Local"
        self.assertFalse(S.redirected(folder))
        real = os.path.realpath
        moved = str(self.top / "Packages" / "Claude_x" / "LocalCache" / "Local")
        with mock.patch.object(os.path, "realpath", lambda p, **k: os.path.join(moved, os.path.basename(p))
                               if str(p).endswith(".tmp") else real(p, **k)):
            self.assertTrue(S.redirected(folder))
        with mock.patch.object(os.path, "realpath", lambda p, **k: os.path.join(  # the folder itself moved along
                r"C:\Users\x\AppData\Local\Packages\Claude_x\LocalCache\Local",
                os.path.basename(p) if str(p).endswith(".tmp") else "").rstrip("\\")):
            self.assertTrue(S.redirected(folder))
        self.assertEqual(list(folder.iterdir()), [])  # nothing stays behind
        with mock.patch.object(os, "unlink", side_effect=PermissionError("in use")):
            self.assertFalse(S.redirected(folder))

    def test_first_start_ever(self):
        S.ensure_certs(IPS)
        self.assertFalse(S.ca_is_new())  # no phone knows another one
        self.assertFalse(self.old.exists())
        self.assertNotIn("replaced", self.out.getvalue())


class Damage(Folders):
    def test_the_new_one_is_damaged_and_the_old_one_is_fine(self):
        was = self.make(self.old)
        for name, data in (("ca.crt", b"nonsense"), ("ca.key.dpapi", b"nonsense"), ("ca.key.dpapi", b""), ("ca.crt", None)):
            with self.subTest(name=name, data=data):
                S.ensure_certs(IPS)
                (self.new / name).unlink() if data is None else (self.new / name).write_bytes(data)
                S.ensure_certs(IPS)
                self.assertEqual((self.new / "ca.crt").read_bytes(), was["ca.crt"])
                self.assertFalse(S.ca_is_new())
                self.assertEqual(files(self.old), was)
        self.assertTrue(list(self.new.glob("*.damaged-*")))

    def test_both_are_damaged(self):
        """Only then a new authority, and it is said."""
        self.make(self.old)
        for name in ("ca.crt", "ca.key.dpapi"):
            with self.subTest(name=name):
                shutil.rmtree(self.new, True)
                broken = files(self.old)
                (self.old / name).write_bytes(b"nonsense")
                S.ensure_certs(IPS)
                self.assertTrue(S.ca_is_new())
                self.assertIn("had to be replaced", self.out.getvalue())
                self.assertEqual((self.old / name).read_bytes(), b"nonsense")  # left as it is
                self.assertNotEqual((self.new / "ca.crt").read_bytes(), broken["ca.crt"])
                (self.old / name).write_bytes(broken[name])
        S.ensure_certs(IPS)
        self.assertTrue(S.ca_is_new())  # also at the next starts
        os.utime(self.new / S.REPLACED, (time.time() - 8 * 86400,) * 2)
        self.assertFalse(S.ca_is_new())

    def test_another_one_takes_its_place(self):
        """The phones know the one in the new place; the old place has a different one."""
        for name, data in (("ca.key.dpapi", b"nonsense"), ("ca.crt", b"nonsense"), ("ca.crt", None)):
            with self.subTest(name=name, data=data):
                self.make(self.new)
                self.make(self.old)
                (self.new / name).unlink() if data is None else (self.new / name).write_bytes(data)
                S.ensure_certs(IPS)
                self.assertEqual(finger(self.new), finger(self.old))
                self.assertTrue(S.ca_is_new())
                self.assertNotIn("notice nothing", self.out.getvalue())
                shutil.rmtree(self.new)
                shutil.rmtree(self.old)

    def test_only_the_pcs_own_certificate_is_left(self):
        self.make(self.old)
        for name in S.CA_FILES:
            (self.old / name).unlink()
        S.ensure_certs(IPS)
        self.assertTrue(S.ca_is_new())

    def test_a_key_of_another_windows_user(self):
        self.make(self.old)
        for code, damaged in ((13, True), (-2146893813, True), (1753, False), (2, False)):  # 0x8009000B; no answer from Windows
            with self.subTest(code=code), mock.patch.object(S, "dpapi", side_effect=OSError(None, "x", None, code)):
                with self.assertRaises(S.Damaged if damaged else OSError):
                    S.load_ca(self.old)

    def test_short_of_memory_is_no_damage(self):
        was = self.make(self.old)
        with mock.patch("cryptography.x509.load_pem_x509_certificate", side_effect=MemoryError), \
                self.assertRaises(MemoryError):
            S.ensure_certs(IPS)
        self.assertEqual(files(self.old), was)
        self.assertFalse((self.top / "home").exists())

    def test_no_rights(self):
        """Not being allowed to look says nothing about the certificate: nothing is replaced."""
        for folder in (self.old, self.new):
            with self.subTest(folder=folder.parent.name):
                was = self.make(folder)
                key = folder / "ca.key.dpapi"
                icacls(key, "/deny", f"*{S.user_sid()}:(R)")
                try:
                    self.assertEqual(self.problem(), "cert_read")
                finally:
                    icacls(key, "/remove:d", f"*{S.user_sid()}")
                self.assertEqual(files(folder), was)
                self.assertFalse(S.ca_is_new())
                shutil.rmtree(folder)

    def test_a_folder_that_cant_be_made(self):
        (self.top / "home").write_text("a file")
        was = self.make(self.old)
        self.assertEqual(self.problem(), "cert_read")
        self.assertEqual(files(self.old), was)

    def test_never_another_one_while_it_runs(self):
        """The network changes, and meanwhile something happened to the files."""
        ca, _ = S.ensure_certs(IPS)
        self.patch("CA_DER", S.cert_der((self.new / "ca.crt").read_bytes()))
        S.ensure_certs(["192.168.1.77"])
        self.make(self.old)
        shutil.copy(self.old / "ca.crt", self.new)
        shutil.copy(self.old / "ca.key.dpapi", self.new)
        self.assertEqual(self.problem(), "cert_read")
        (self.new / "ca.crt").write_bytes(b"nonsense")
        was = files(self.new)
        self.assertEqual(self.problem(), "cert_read")
        self.assertEqual(files(self.new), was)

    def test_another_copy_is_busy(self):
        with mock.patch.object(S, "one_at_a_time", side_effect=TimeoutError):
            self.assertEqual(self.problem(), "certificate")
        S.ensure_certs(IPS)
        with mock.patch.object(S, "write_whole", side_effect=PermissionError("in use")), self.assertRaises(S.CertProblem):
            S.ensure_certs(["192.168.1.77"])

    async def test_the_network_changes_and_the_files_are_shut(self):
        """The window still gets the new address, the log one line, and it goes on trying."""
        tries, window, tls = [], mock.Mock(), mock.Mock()

        def certs(ips):
            tries.append(ips)
            if len(tries) < 3:
                raise S.CertProblem("cert_read", "shut")
            return None, "pem"
        with mock.patch.object(S, "NETWORK_EVERY", 0.02), mock.patch.object(S, "WINDOW", window), \
                mock.patch.object(S, "other_ips", lambda ip: ["192.168.1.77"]), \
                mock.patch.object(S, "find_ip", lambda fixed: ("192.168.1.77", None)), mock.patch.object(S, "ensure_certs", certs):
            task = asyncio.create_task(S.watch_network(["192.168.1.5"], "192.168.1.5", None, tls, 8799))
            await self.until(lambda: tls.load_cert_chain.called)
            task.cancel()
        window.network.assert_called_with("192.168.1.77", None)
        self.assertEqual(self.out.getvalue().count("doesn't fit the PC's address 192.168.1.77"), 1)

    async def test_back_to_the_old_address_while_the_files_are_shut(self):
        now, shut, window, tls = ["192.168.1.77"], [True], mock.Mock(), mock.Mock()

        def certs(ips):
            if shut[0]:
                raise S.CertProblem("cert_read", "shut")
            return None, "pem"
        with mock.patch.object(S, "NETWORK_EVERY", 0.02), mock.patch.object(S, "WINDOW", window), \
                mock.patch.object(S, "other_ips", lambda ip: list(now)), \
                mock.patch.object(S, "find_ip", lambda fixed: (now[0], None)), mock.patch.object(S, "ensure_certs", certs):
            task = asyncio.create_task(S.watch_network(["192.168.1.5"], "192.168.1.5", None, tls, 8799))
            await self.until(lambda: window.network.called)
            window.network.assert_called_with("192.168.1.77", None)
            now[0], shut[0] = "192.168.1.5", False
            await self.until(lambda: tls.load_cert_chain.called)
            await asyncio.sleep(0.1)
            task.cancel()
        window.network.assert_called_with("192.168.1.5", None)
        self.assertEqual(tls.load_cert_chain.call_count, 1)  # and then it is quiet again

    def test_two_starts_at_once(self):
        found = []
        ts = [threading.Thread(target=lambda: found.append(finger_of(S.ensure_certs(IPS)[0]))) for _ in range(6)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual((len(found), len(set(found))), (6, 1))


def finger_of(ca):
    from cryptography.hazmat.primitives import hashes
    return ca.fingerprint(hashes.SHA256())


class Real(unittest.TestCase):
    """The program itself, asked the way a phone asks: only the installed authority is trusted, and the address in the
    certificate has to fit."""

    def setUp(self):
        self.top = Path(tempfile.mkdtemp(prefix="phoneremote-certs-"))
        self.addCleanup(shutil.rmtree, self.top)
        self.ip = S.find_ip()[0]
        if not S.on_home_net(self.ip) or self.ip.startswith("127."):
            self.fail("no home network: the HTTPS check was not run")

    def answers(self):
        with socket.socket() as s:
            s.settimeout(0.5)
            return s.connect_ex((self.ip, PORT)) == 0

    def start(self, env, first=False):
        env = {**{k: v for k, v in os.environ.items() if k != "PHONEREMOTE_TEST_CERTS"}, "PYTHONIOENCODING": "utf-8", **env}
        until = time.monotonic() + 30
        while self.answers():  # the one of the test before: Windows needs a moment to clear an ended process away
            self.assertLess(time.monotonic(), until, "port 8799 stays taken")
            time.sleep(0.2)
        log = open(self.top / "log.txt", "wb")
        self.addCleanup(log.close)
        # Not through the .venv's python.exe: that one only starts the real one, and end() would wait for the wrong process
        env["__PYVENV_LAUNCHER__"] = sys.executable
        p = subprocess.Popen([sys._base_executable, "-B", str(STAGING / "server.py"), "--view-only", "--port", str(PORT)],
                             cwd=self.top, env=env, stdout=log, stderr=log, stdin=subprocess.PIPE,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        if first:  # no certificate yet: it asks before the first time
            p.stdin.write(b"yes\n")
        p.stdin.close()

        def end():
            p.kill()
            p.wait()
        self.addCleanup(end)
        until = time.monotonic() + 60
        while time.monotonic() < until and p.poll() is None:
            if self.answers():
                return p
            time.sleep(0.2)
        self.fail((self.top / "log.txt").read_text("utf-8"))

    def ask(self, path, tls, host=None):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=tls))
        with opener.open(f"https://{host or self.ip}:{PORT}/{path}", timeout=10) as r:
            return r.headers, r.read()

    def check(self, folder):
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)  # hostname and certificate checks are on, and nothing is trusted
        self.assertTrue(tls.check_hostname)
        with self.assertRaises(OSError) as e:
            self.ask("api/check", tls)
        self.assertIn("CERTIFICATE_VERIFY_FAILED", str(e.exception))
        tls.load_verify_locations(folder / "ca.crt")
        self.assertEqual(len(tls.get_ca_certs()), 1)
        said = json.loads(self.ask("api/check", tls)[1])
        head, der = self.ask("phoneremote-ca.cer", tls)
        self.assertEqual(hashlib.sha256(der).hexdigest().upper(), said["finger"])
        self.assertEqual(said["finger"].lower(), finger(folder))
        self.assertEqual(head["Content-Type"], "application/x-x509-ca-cert")
        self.ask("api/check", tls, "127.0.0.1")
        with socket.create_connection((self.ip, PORT), 10) as s, self.assertRaises(ssl.SSLCertVerificationError):
            tls.wrap_socket(s, server_hostname="192.168.250.250")  # another address: refused

    def test_with_a_test_folder(self):
        self.start({"PHONEREMOTE_TEST_CERTS": str(self.top / "certs")}, first=True)
        self.check(self.top / "certs")
        self.assertIn("PhoneRemote TEST CA", str(S.load_ca(self.top / "certs")[0].subject))

    def test_the_first_start_after_the_move(self):
        """The whole program with a home of its own, where an earlier version left its certificate."""
        old, new = self.top / "Local" / "PhoneRemote" / "certs", self.top / "home" / ".phoneremote" / "certs"
        (self.top / "home").mkdir()
        with mock.patch.object(S, "CERT_DIR", old), mock.patch.object(S, "OLD_CERT_DIR", None), \
                mock.patch.object(S, "CA_NAME", "PhoneRemote TEST CA"):
            S.ensure_certs(["10.1.1.1"])
        was = files(old)
        self.start({"USERPROFILE": str(self.top / "home"), "LOCALAPPDATA": str(self.top / "Local")})
        self.check(old)  # a phone that has the old one installed notices nothing
        self.assertEqual(finger(new), finger(old))
        self.assertEqual(files(old), was)
        said = (self.top / "log.txt").read_text("utf-8")
        self.assertIn("phones notice nothing", said)
        self.assertNotIn(S.consent.YES, said)  # whoever used it before isn't asked


if __name__ == "__main__":
    unittest.main()
