"""Exercise the actual device HTTP endpoints with temporary signing and pairing keys."""

import json
import subprocess
import tempfile
import threading
import unittest
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from server.ops import ops
from tools import speaker


def sample():
    return {
        "version": "0.2.0",
        "slot": "ota_0",
        "boot": "0123456789abcdef",
        "pending": False,
        "afe": True,
        "state": "Idle",
        "provider": "agent",
        "attempt": "",
        "uptime": 50,
        "heap": 100000,
        "mic": 3,
        "ref": 0,
        "dropped": 0,
        "interrupts": 1,
        "lost": 0,
        "reset": 1,
        "events": [[500, "boot"], [1500, "online"]],
    }


class TestOps(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        d = Path(td.name)
        paths = patch.multiple(ops, CONFIG=d, DATA=d)
        paths.start()
        self.addCleanup(paths.stop)
        ops.init()
        self.image = Path("build/ai_speaker.bin")
        self.token = (d / "device").read_text()

    def test_pairing(self):
        pub = ops.openssl(
            "pkey", "-in", ops.CONFIG / "sign.pem", "-pubout", "-outform", "DER"
        ).hex()
        with (
            patch("builtins.input", return_value=pub),
            patch.object(speaker.getpass, "getpass", return_value=self.token),
            patch.object(speaker, "provision") as p,
        ):
            speaker.pair("port", "example.com", False, ops=True)
            self.assertEqual(
                json.loads(p.call_args.args[1]),
                {"opshost": "example.com", "opskey": self.token, "opspub": pub},
            )
            speaker.pair("port", "", True, ops=True)
            self.assertEqual(
                json.loads(p.call_args.args[1]),
                {"opshost": "", "opskey": "", "opspub": ""},
            )

    def test_private_identity_not_baked_in(self):
        image = self.image.read_bytes()
        with (
            patch("builtins.input", return_value="test"),
            patch.object(speaker.getpass, "getpass", side_effect=["wifi-password", ""]),
            patch.object(speaker, "provision") as p,
        ):
            speaker.setup("port")
            payload = p.call_args.args[1]
            self.assertLess(len(payload), 2304)
            self.assertLess(len(json.loads(payload)["private"].encode()), 384)
            self.assertLess(len(json.loads(payload)["cert"].encode()), 896)
            for field in ("private", "token", "cert"):
                self.assertFalse(json.loads(payload)[field].encode() in image)

    def test_network_rollout(self):
        with ops.HTTPServer(("127.0.0.1", 0), ops.Handler) as srv:
            threading.Thread(
                target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
            ).start()

            def request(path, body=None, key=self.token, status=200):
                with closing(
                    HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
                ) as conn:
                    conn.request(
                        "GET" if body is None else "POST",
                        ops.PREFIX + path,
                        None if body is None else json.dumps(body),
                        {"Authorization": "Bearer " + key},
                    )
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, status)
                    return resp.read()

            try:
                r = sample()
                request("report", r, "bad", 401)
                request("report", dict(r, transcript="private"), status=400)
                request("report", dict(r, events=[[0, "private"]]), status=400)
                self.assertFalse(ops.latest(1))
                self.assertEqual(request("report", r), b"{}")
                modern = dict(r, version="0.4.34", epoch=5)
                request("report", dict(modern, epoch=True), status=400)
                self.assertEqual(request("report", modern), b"{}")
                ops.queue_reboot(ops.CONFIG)
                request("report", modern, "bad", 401)
                cmd = json.loads(request("report", modern))
                self.assertEqual((cmd["reboot"], cmd["epoch"]), (r["boot"], 5))
                self.assertEqual(request("report", dict(modern, epoch=6)), b"{}")
                self.assertEqual(request("report", r), b"{}")
                sha = ops.admin("publish", self.image)
                self.assertEqual(request("report", dict(r, state="Speaking")), b"{}")
                m = json.loads(request("report", r))
                self.assertEqual(m["sha"], sha)
                self.assertEqual(ops.action(r, m, m["expires"]), {})
                request("image/" + sha, key="", status=401)
                request("image/" + "0" * 64, status=404)
                image = request("image/" + sha)
                self.assertEqual(sha256(image).hexdigest(), sha)
                self.assertEqual(len(image), m["size"])
                pub = ops.CONFIG / "sign.pub"
                sig = ops.CONFIG / "signature"
                pub.write_bytes(
                    ops.openssl("pkey", "-in", ops.CONFIG / "sign.pem", "-pubout")
                )
                sig.write_bytes(bytes.fromhex(m["sig"]))
                args = [
                    "openssl",
                    "dgst",
                    "-sha256",
                    "-verify",
                    str(pub),
                    "-signature",
                    str(sig),
                ]
                for text, expected in [
                    (ops.canonical(m), 0),
                    (ops.canonical(dict(m, size=1000)), 1),
                ]:
                    self.assertEqual(
                        subprocess.run(
                            args, input=text, capture_output=True, check=False
                        ).returncode,
                        expected,
                    )
                trial = dict(
                    r,
                    slot="ota_1",
                    boot="a" * 16,
                    version=m["version"],
                    pending=True,
                    attempt=sha,
                )
                for state in [dict(trial, uptime=15), dict(trial, afe=False)]:
                    request("report", state)
                    with self.assertRaises(ValueError):
                        ops.admin("confirm", trial["boot"])
                request("report", trial)
                with self.assertRaises(ValueError):
                    ops.admin("confirm", "f" * 16)
                ops.admin("confirm", trial["boot"])
                self.assertEqual(
                    json.loads(request("report", trial)), {"confirm": trial["boot"]}
                )
                self.assertEqual(request("report", dict(trial, boot="b" * 16)), b"{}")
                self.assertEqual(request("report", dict(trial, pending=False)), b"{}")
                # Unconfirmed boot rolled back. Never offer the same digest again.
                self.assertEqual(
                    request("report", dict(r, attempt=sha, events=[[1, "rollback"]])),
                    b"{}",
                )
                with self.assertRaises(ValueError):
                    ops.admin("publish", self.image)
                ops.admin("withdraw")
                request("image/" + sha, status=404)
                self.assertEqual(request("report", r), b"{}")
            finally:
                srv.shutdown()

    def test_reject_incompatible_or_corrupt(self):
        image = bytearray(self.image.read_bytes())
        image[1000] ^= 1
        with self.assertRaises(ValueError):
            ops.package(image)
        for i in (0, 12, 32, 80, image.index(b"BOX-V2-OPS-1")):
            wrong = image.copy()
            wrong[i] ^= 1
            wrong[-32:] = sha256(wrong[:-32]).digest()
            with self.assertRaises(ValueError):
                ops.package(wrong)
        with self.assertRaises(ValueError):
            ops.admin("publish", self.image)

    def test_log_retention(self):
        r = sample()
        with patch.object(ops.time, "time", return_value=1):
            ops.record(r)
        ops.record(r)
        self.assertEqual(len(ops.latest(10)), 1)
        with closing(ops.db()) as c, c:
            c.execute("UPDATE sqlite_sequence SET seq=5000 WHERE name='logs'")
        ops.record(r)
        self.assertEqual(len(ops.latest(10)), 1)


class CloudUploader(unittest.TestCase):
    def test_chunk_retry_and_cleanup(self):
        import base64
        import gzip

        from tools import cloud_ops

        data = Path("build/ai_speaker.bin").read_bytes()
        digest = sha256(data).hexdigest()
        chunks = []
        commands = []

        def remote(_, cmd):
            commands.append(cmd)
            if cmd.startswith("echo "):
                if len(commands) == 2:
                    raise RuntimeError("transient")
                chunks.append(base64.b64decode(cmd.split()[1]))
            if "publish app.bin" in cmd:
                self.assertEqual(gzip.decompress(b"".join(chunks)), data)
                self.assertIn(digest, cmd)
                return digest

        self.assertEqual(cloud_ops.upload(None, data, remote), digest)
        self.assertEqual(commands[1], commands[2])
        self.assertIn("rmdir", commands[-1])

    def test_never_retry_publish(self):
        from tools import cloud_ops

        commands = []

        def remote(_, cmd):
            commands.append(cmd)
            if "publish app.bin" in cmd:
                raise RuntimeError("lost reply")

        with self.assertRaises(RuntimeError):
            cloud_ops.upload(None, b"test", remote)
        self.assertEqual(sum("publish app.bin" in cmd for cmd in commands), 1)
        self.assertIn("rmdir", commands[-1])
