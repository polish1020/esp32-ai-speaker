"""Exercise the BOX TLS payload protocol locally, including fragmented reads."""

import hmac
import json
import secrets
import socket
import sys
import struct
import subprocess
import tempfile
import time
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from server.ops import private_ops as visit
from test_ops import sample
from tools import cloud_ops


class Peer:
    def __init__(self, key, kind, data):
        self.key = key
        self.body = struct.pack("!cI", kind, len(data)) + data
        self.input = None
        self.output = None
        self.timeout = None

    def settimeout(self, seconds):
        self.timeout = seconds

    def sendall(self, data):
        if self.input is None:
            self.input = hmac.digest(self.key, data, "sha256") + self.body
        elif self.output is None:
            self.size, = struct.unpack("!I", data[:4])
            self.output = bytes(data[4:])
            if self.body[:1] != b"I":
                assert self.timeout is None and len(self.output) == self.size
        else:
            if self.body[:1] == b"I":
                assert len(data) <= 1376 and 0 < self.timeout <= 18
            else:
                assert self.timeout is None
            self.output += data
            assert len(self.output) <= self.size

    def recv(self, n):
        n = min(n, 5)
        part, self.input = self.input[:n], self.input[n:]
        return part


class PrivateOpsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        paths = patch.multiple(visit.ops, CONFIG=self.root, DATA=self.root)
        paths.start()
        self.addCleanup(paths.stop)
        self.key = secrets.token_hex(32).encode()
        self.diag = dict.fromkeys(
            "epoch wake echo_skipped tts gaps dac_ms dac_errors touch_errors asr models tools spoken".split(), 1
        )

    def report(self, row, key=None):
        client = Peer(key or self.key, b"R", json.dumps(row).encode())
        visit.transfer(client, self.key)
        return json.loads(client.output) if client.output else None

    def test_voice_destination_requires_separate_signature(self):
        visit.ops.init()
        pub = visit.ops.openssl("pkey", "-in", self.root / "sign.pem", "-pubout")
        (self.root / "public.pem").write_bytes(pub)
        cert = "test certificate\n"
        expiry = int(time.time()) + 1800
        (self.root / "server.crt").write_text(cert)
        (self.root / "until").write_text(str(expiry))

        def issue(command):
            with patch.multiple(visit, HERE=self.root, KEYS=self.root), \
                    patch("sys.argv", ["private_ops.py", command, "127.0.0.1"]), \
                    patch("builtins.print") as output:
                visit.main()
                return json.loads(output.call_args.args[0])

        def verifies(row, purpose, port):
            sig = self.root / "test.sig"
            sig.write_bytes(bytes.fromhex(row["sig"]))
            packet = f"{purpose} {row['visit']} {port} {row['until']}\n{row['cert']}"
            result = subprocess.run(
                ["openssl", "dgst", "-sha256", "-verify", self.root / "public.pem",
                 "-signature", sig], input=packet.encode(), capture_output=True
            )
            return result.returncode == 0

        voice = issue("voice-profile")
        mgmt = issue("profile")
        self.assertTrue(voice["voice_visit"])
        self.assertNotIn("voice_visit", mgmt)
        self.assertTrue(verifies(voice, "box-voice-visit-v1", 38444))
        self.assertTrue(verifies(mgmt, "box-visit-v1", 38443))
        self.assertFalse(verifies(voice, "box-voice-visit-v1", 38443))
        self.assertFalse(verifies(mgmt, "box-voice-visit-v1", 38444))
        self.assertFalse(verifies(voice, "box-visit-v1", 38443))
        self.assertFalse(verifies(dict(voice, until=expiry + 1), "box-voice-visit-v1", 38444))
        for until in (0, int(time.time()) + 49 * 3600):
            (self.root / "until").write_text(str(until))
            with self.assertRaises(ValueError):
                issue("voice-profile")

    def test_auth_and_redaction(self):
        self.assertIsNone(self.report(sample(), b"invalid"))
        self.assertFalse((self.root / "events.db").exists())
        for diag in (dict(self.diag, text="no"), dict(self.diag, gaps=True),
                     dict(self.diag, asr=-1), {}, "text"):
            with self.assertRaises(ValueError):
                self.report(dict(sample(), diag=diag))
        self.assertFalse((self.root / "events.db").exists())
        self.assertEqual(self.report(sample()), {})

    def test_voice_trace_is_numeric_and_backward_compatible(self):
        trace = dict.fromkeys("vad candidates speech joined_ms start_ms final_ms text_ms pcm_ms farewell_ms exits".split(), 20)
        extended = {**self.diag, **trace}
        perf = dict.fromkeys("cpu0 cpu1 ui_ms flush_ms polls press rssi_loss backlog internal".split(), 5)
        storage = {**extended, **perf, "sd": 1, "cached": 41034}
        mesh = dict(storage, node=4294967295, channel=11, scans=4, moves=1)
        for diag in (self.diag, extended, {**extended, **perf}, storage, mesh):
            self.assertEqual(self.report(dict(sample(), diag=diag)), {})
            self.assertEqual(visit.ops.latest(1)[0][2]["diag"], diag)
        for bad in (dict(mesh, channel=15), dict(mesh, node="MAC"), dict(mesh, ssid="hidden"),
                    dict(storage, scans=2), dict(self.diag, vad=2), dict(extended, text_ms="no"),
                    dict(extended, transcript=1), dict(extended, speech=-1)):
            with self.assertRaises(ValueError):
                self.report(dict(sample(), diag=bad))

    def test_stop_scoped_to_conversation(self):
        row = dict(sample(), state="Listening", diag=self.diag)
        self.assertEqual(self.report(row), {})
        with patch("sys.argv", ["private_ops.py", "stop"]):
            visit.main()
        answer = self.report(row)
        self.assertEqual(answer["boot"], row["boot"])
        self.assertEqual(answer["epoch"], 1)
        self.assertEqual(self.report(dict(row, pending=True)), {})
        self.assertEqual(self.report(dict(row, state="Idle")), {})
        self.assertEqual(self.report(dict(row, boot="a" * 16)), {})
        self.assertEqual(self.report(dict(row, diag=dict(self.diag, epoch=2))), {})
        with patch("time.time", return_value=answer["expires"]):
            self.assertEqual(self.report(row), {})

    def test_switch_is_signed_for_one_idle_epoch(self):
        visit.ops.init()
        row = dict(sample(), version="0.4.20", provider="local", diag=dict(self.diag, epoch=0))
        self.assertEqual(self.report(row), {})
        with patch.object(visit, "KEYS", self.root), patch("sys.argv", ["private_ops.py", "select", "agent"]):
            visit.main()
        cmd = self.report(row)
        self.assertEqual(cmd["select"], "agent")
        self.assertEqual(self.report(row), cmd)
        pub = visit.ops.openssl("pkey", "-in", self.root / "sign.pem", "-pubout")
        (self.root / "pub.pem").write_bytes(pub)
        (self.root / "sig").write_bytes(bytes.fromhex(cmd["sig"]))
        for provider in ("agent", "local"):
            payload = f"box-select-v1 {row['boot']} 0 {provider} {cmd['expires']}"
            check = subprocess.run(["openssl", "dgst", "-sha256", "-verify", self.root / "pub.pem",
                                    "-signature", self.root / "sig"], input=payload.encode(), capture_output=True)
            self.assertEqual(check.returncode == 0, provider == "agent")
        for change in (dict(boot="f"*16), dict(afe=False), dict(state="Listening"), dict(pending=True),
                       dict(version="0.4.19"), dict(provider="agent"), dict(diag=self.diag)):
            self.assertEqual(self.report(dict(row, **change)), {})
        with patch("time.time", return_value=cmd["expires"]):
            self.assertEqual(self.report(row), {})

    def test_switch_rejects_unsafe_requests(self):
        row = dict(sample(), version="0.4.20", provider="agent", diag=self.diag)
        for change in (dict(state="Speaking"), dict(pending=True), dict(afe=False),
                       dict(provider="local"), dict(version="0.4.19"), dict(diag=None)):
            self.report(dict(row, **change))
            with self.assertRaises(ValueError):
                visit.queue_selection("local")
        self.report(row)
        with self.assertRaises(ValueError):
            visit.queue_selection("wake")
        with patch("time.time", return_value=time.time()+46), self.assertRaises(ValueError):
            visit.queue_selection("local")
        with patch("sys.argv", ["cloud_ops", "--instance", "test", "--private-ip", "select", "local"]), \
                patch.object(cloud_ops, "run", return_value="ok") as run:
            cloud_ops.main()
        self.assertEqual(run.call_args.args[1], "python3 -I /opt/box-visit/private_ops.py select local")

    def test_image_bound_to_live_release(self):
        image = b"fake firmware" * 5000
        digest = sha256(image).hexdigest()
        entry = dict(sha=digest, expires=int(time.time()) + 30)
        (self.root / "release.json").write_text(json.dumps(entry))
        path = self.root / "app.bin"
        path.write_bytes(image)

        def fetch(request):
            client = Peer(self.key, b"I", request.encode())
            visit.transfer(client, self.key)
            return client.output

        self.assertIsNone(fetch("a" * 64))
        self.assertEqual(fetch(digest), image)
        with patch("time.monotonic", side_effect=[0, 1, 179, 180]), self.assertRaises(TimeoutError):
            fetch(digest)
        with patch("time.time", return_value=entry["expires"]):
            self.assertIsNone(fetch(digest))
        path.write_bytes(b"modified")
        self.assertIsNone(fetch(digest))

    def test_resume_image_after_partial_record(self):
        image = bytes(range(256)) * 200
        digest = sha256(image).hexdigest()
        entry = dict(sha=digest, expires=int(time.time()) + 30)
        (self.root / "release.json").write_text(json.dumps(entry))
        (self.root / "app.bin").write_bytes(image)

        def resume(offset, key=self.key, name=digest):
            client = Peer(key, b"I", name.encode() + struct.pack("!I", offset))
            visit.transfer(client, self.key)
            return client.output

        for offset in (0, 1, 1376, 8195, len(image)-1):
            self.assertEqual(image[:offset] + resume(offset), image)
        for offset in (len(image), 0xffffffff):
            self.assertIsNone(resume(offset))
        self.assertIsNone(resume(1, b"wrong"))
        self.assertIsNone(resume(1, name="0"*64))
        with patch("time.time", return_value=entry["expires"]):
            self.assertIsNone(resume(1))
        (self.root / "app.bin").write_bytes(b"x" + image[1:])
        self.assertIsNone(resume(1))

    def test_prefer_quick_link_is_optional_and_bounded(self):
        pref = self.root / "prefer_fast.json"
        answer = {"sha": "a" * 64}
        now = int(time.time())
        with patch("time.monotonic", return_value=10):
            self.assertFalse(visit.defer_image(answer, 5))
            pref.write_text("invalid")
            self.assertFalse(visit.defer_image(answer, 5))
            for until in (now-1, now+1000):
                pref.write_text(json.dumps(dict(answer, until=until)))
                self.assertFalse(visit.defer_image(answer, 5))
            pref.write_text(json.dumps(dict(answer, until=now+60)))
            self.assertTrue(visit.defer_image(answer, 5))
            self.assertFalse(visit.defer_image(answer, 9.5))
            self.assertFalse(visit.defer_image({"sha": "b" * 64}, 5))
            self.assertFalse(visit.defer_image({"confirm": "boot"}, 5))

    def test_resume_window_only_relaxes_for_new_sd_progress(self):
        progress = {}
        answer = {"sha": "c" * 64, "size": 500}
        pref = self.root / "prefer_fast.json"
        pref.write_text(json.dumps(dict(sha=answer["sha"], until=int(time.time())+300)))

        def deferred(offset, elapsed=4, sd=1):
            return visit.defer_image(answer, 10 - elapsed, dict(sd=sd, cached=offset), progress)

        with patch("time.monotonic", return_value=10):
            self.assertTrue(deferred(0))
            self.assertTrue(deferred(30, sd=0))
            self.assertTrue(deferred(30, 6.01))
            self.assertFalse(deferred(30, 6))
            self.assertTrue(deferred(30))
            self.assertTrue(deferred(20))
            self.assertFalse(deferred(30, 1))
            self.assertFalse(deferred(400, 1))
            self.assertTrue(deferred(400))
            self.assertTrue(deferred(501))
            self.assertFalse(deferred(500, 8))
            self.assertFalse(deferred(500, 8))
            answer["sha"] = "d" * 64
            pref.write_text(json.dumps(dict(sha=answer["sha"], until=int(time.time())+300)))
            self.assertFalse(deferred(5))

    def test_lost_manifest_is_reoffered_without_offset_change(self):
        pref = self.root / "prefer_fast.json"
        answer = dict(sha="a" * 64, size=1000)
        pref.write_text(json.dumps(dict(sha=answer["sha"], until=int(time.time()) + 600)))
        progress = {}

        def deferred(now, delay, offset=100, sd=1):
            with patch("time.monotonic", return_value=now):
                return visit.defer_image(answer, now-delay, dict(sd=sd, cached=offset), progress)

        self.assertFalse(deferred(10, 4))
        self.assertTrue(deferred(129, 4))
        self.assertFalse(deferred(130, 4))
        self.assertTrue(deferred(250, 8))
        self.assertTrue(deferred(429, 8))
        self.assertTrue(deferred(430, 8, sd=0))
        self.assertTrue(deferred(430, 8, offset=1001))
        self.assertFalse(deferred(430, 8))
        self.assertTrue(deferred(431, 2))
        self.assertFalse(deferred(432, 4, offset=200))
        self.assertFalse(deferred(433, 1, offset=200))
        self.assertFalse(deferred(434, 8, offset=1000))
        progress.clear()
        self.assertTrue(deferred(500, 4, offset=0))
        self.assertFalse(deferred(620, 4, offset=0))

    def test_authenticated_resume_across_interrupted_downloads(self):
        image = bytes(range(256)) * 300
        digest = sha256(image).hexdigest()
        entry = dict(sha=digest, size=len(image), version="0.4.31", sig="test",
                     expires=int(time.time()) + 600)
        (self.root / "release.json").write_text(json.dumps(entry))
        (self.root / "app.bin").write_bytes(image)
        (self.root / "prefer_fast.json").write_text(json.dumps(dict(sha=digest, until=entry["expires"])))
        diag = dict.fromkeys(("vad candidates speech joined_ms start_ms final_ms text_ms pcm_ms "
                              "farewell_ms exits cpu0 cpu1 ui_ms flush_ms polls press rssi_loss "
                              "backlog internal").split(), 0)
        diag.update(self.diag)
        cache = bytearray(image[:4096])
        progress = {}

        def offer(elapsed):
            row = dict(sample(), diag=dict(diag, sd=1, cached=len(cache)))
            client = Peer(self.key, b"R", json.dumps(row).encode())
            visit.transfer(client, self.key, time.monotonic()-elapsed, progress)
            return json.loads(client.output)

        class InterruptedPeer(Peer):
            def sendall(self, data):
                if self.output is not None and len(self.output) >= 8192:
                    raise BrokenPipeError()
                super().sendall(data)

        while len(cache) < len(image):
            self.assertEqual(offer(7), {})
            self.assertEqual(offer(5), entry)
            self.assertEqual(offer(4), {})
            client = InterruptedPeer(self.key, b"I", digest.encode() + struct.pack("!I", len(cache)))
            try:
                visit.transfer(client, self.key)
            except BrokenPipeError:
                pass
            self.assertTrue(client.output)
            cache.extend(client.output)
        self.assertEqual(offer(8), entry)
        self.assertEqual(cache, image)

    def test_existing_admin_is_default(self):
        self.assertEqual(cloud_ops.admin(None), cloud_ops.ADMIN)
        with patch("sys.argv", ["cloud_ops", "--instance", "test", "--private-ip", "stop"]), \
                patch.object(cloud_ops, "run", return_value="ok") as run:
            cloud_ops.main()
        self.assertEqual(run.call_args.args[1], "python3 -I /opt/box-visit/private_ops.py stop")


class SegmentTests(unittest.TestCase):
    def test_only_limit_box_listener_when_configured(self):
        with tempfile.TemporaryDirectory() as tmp, socket.create_server(("127.0.0.1", 0)) as server:
            config = Path(tmp) / "visit-mss"
            visit.limit_segment(server, config)
            config.write_text("2")
            with self.assertRaises(ValueError):
                visit.limit_segment(server, config)
            if not hasattr(socket, "TCP_MAXSEG") or not sys.platform.startswith("linux"):
                self.skipTest("Linux socket option")
            config.write_text("720\n")
            visit.limit_segment(server, config)
            with socket.create_connection(server.getsockname(), 2) as peer, server.accept()[0] as conn:
                for sock in (conn, peer):
                    self.assertTrue(0 < sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_MAXSEG) <= 720)
                peer.sendall(b"ok")
                self.assertEqual(conn.recv(2), b"ok")
