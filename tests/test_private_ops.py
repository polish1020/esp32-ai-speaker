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

    def test_signed_reboot_only_for_current_idle_boot_and_generation(self):
        ops = visit.ops
        r = dict(sample(), version="0.4.34", diag=dict(self.diag, epoch=0))
        keys = self.root / "private"
        keys.mkdir()
        with patch.object(ops, "CONFIG", keys):
            ops.init()
        self.assertFalse((self.root / "sign.pem").exists())
        for fields in (dict(version="0.4.28"), dict(pending=True), dict(state="Speaking")):
            self.report(dict(r, **fields))
            with self.assertRaises(ValueError):
                ops.queue_reboot(keys)
        with patch("time.time", return_value=2000000000):
            self.report(r)
            self.assertIn("Queued", ops.queue_reboot(keys))
            cmd = self.report(r)
            self.assertEqual(cmd["reboot"], r["boot"])
            self.assertEqual(cmd["expires"], 2000000060)
            self.assertEqual(cmd["epoch"], 0)
            sig = keys / "verify.sig"
            sig.write_bytes(bytes.fromhex(cmd["sig"]))
            pub = keys / "public.pem"
            pub.write_bytes(ops.openssl("pkey", "-in", keys / "sign.pem", "-pubout"))
            self.assertIn(b"Verified OK", ops.openssl(
                "dgst", "-sha256", "-verify", pub, "-signature", sig,
                data=b"box-reboot-v1 0123456789abcdef 0 2000000060"))
            for fields in (dict(pending=True), dict(state="Listening"), dict(version="0.4.28"),
                           dict(diag=dict(self.diag, epoch=1))):
                self.assertEqual(self.report(dict(r, **fields)), {})
            self.assertIn("no longer valid", ops.reboot_status())
            self.assertEqual(self.report(dict(r, boot="a"*16, reset=3)), {})
            self.assertIn("Boot changed", ops.reboot_status())
        with patch("time.time", return_value=2000000060):
            with self.assertRaises(ValueError):
                ops.queue_reboot(keys)
            self.assertEqual(self.report(r), {})
            self.assertIn("Expired", ops.reboot_status())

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
        ota = dict(mesh, ota_bytes=8192, ota_connect_ms=100, ota_read_ms=500, ota_write_ms=10)
        link = dict(ota, **dict.fromkeys((
            "guard tool_online voice_probe rx_overruns clip_frames guard_late_ms guard_quiet_ms "
            "wake_audio_ms wake_compute_ms keyword_breaks queued_frames sent_frames "
            "read_errors send_errors send_max_ms guarded_samples").split(), 1))
        wake = dict(link, idle_peak=43, idle_floor=2, weak_windows=1, wake_phrase=1, wake_score=202)
        decision = dict(wake, mn_limited=32, mn_rejected=2, mn_gate=110, mn_at_ms=87654)
        for diag in (self.diag, extended, {**extended, **perf}, storage, mesh, ota, link, wake, decision):
            self.assertEqual(self.report(dict(sample(), diag=diag)), {})
            self.assertEqual(visit.ops.latest(1)[0][2]["diag"], diag)
        for bad in (dict(decision, mn_gate=-1), dict(decision, mn_rejected="name"),
                    dict(wake, audio="no"), dict(wake, idle_peak=-1), dict(link, ssid="home"), dict(link, guard=True),
                    dict(ota, channel=15), dict(ota, ota_bytes=-1), dict(mesh, ota_bytes=1),
                    dict(mesh, channel=15), dict(mesh, node="MAC"), dict(mesh, ssid="hidden"),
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

    def test_first_record_contains_resumable_bytes(self):
        image = bytes(range(256)) * 8
        digest = sha256(image).hexdigest()
        entry = dict(sha=digest, expires=int(time.time()) + 60)
        (self.root / "release.json").write_text(json.dumps(entry))
        (self.root / "app.bin").write_bytes(image)

        class FirstOnly(Peer):
            def sendall(self, data):
                if self.output is not None:
                    raise BrokenPipeError()
                super().sendall(data)

        peer = FirstOnly(self.key, b"I", digest.encode() + struct.pack("!I", 13))
        with self.assertRaises(BrokenPipeError):
            visit.transfer(peer, self.key)
        self.assertEqual(peer.size, len(image)-13)
        self.assertEqual(peer.output, image[13:13+384])
        follow = Peer(self.key, b"I", digest.encode() + struct.pack("!I", 13+384))
        visit.transfer(follow, self.key)
        self.assertEqual(peer.output + follow.output, image[13:])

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

    def test_every_eligible_report_receives_manifest_even_with_old_preferences(self):
        entry = dict(sha="a"*64, size=500, version="0.4.31", sig="test", expires=int(time.time())+600)
        (self.root / "release.json").write_text(json.dumps(entry))
        (self.root / "prefer_fast.json").write_text(json.dumps(dict(sha=entry["sha"], until=entry["expires"])))
        for delay in (0.1, 4, 9, 45, 600):
            client = Peer(self.key, b"R", json.dumps(sample()).encode())
            visit.transfer(client, self.key, time.monotonic()-delay)
            self.assertEqual(json.loads(client.output), entry)
        for changes in (dict(state="Speaking"), dict(pending=True), dict(afe=False),
                        dict(attempt=entry["sha"]), dict(version="0.4.31")):
            self.assertEqual(self.report(dict(sample(), **changes)), {})
        self.assertIsNone(self.report(sample(), key=b"unpaired"))
        with patch("time.time", return_value=entry["expires"]):
            self.assertEqual(self.report(sample()), {})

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

        def offer(elapsed):
            row = dict(sample(), diag=dict(diag, sd=1, cached=len(cache)))
            client = Peer(self.key, b"R", json.dumps(row).encode())
            visit.transfer(client, self.key, time.monotonic()-elapsed)
            return json.loads(client.output)

        class InterruptedPeer(Peer):
            def sendall(self, data):
                if self.output is not None and len(self.output) >= 8192:
                    raise BrokenPipeError()
                super().sendall(data)

        while len(cache) < len(image):
            self.assertEqual(offer(7), entry)
            self.assertEqual(offer(5), entry)
            self.assertEqual(offer(4), entry)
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
    def test_manifest_wait_yields_on_ack_new_client_or_deadline(self):
        from unittest.mock import Mock
        peer, listener = Mock(), Mock()
        pending = bytearray(148)
        pending[0] = pending[24] = 1
        done = bytearray(148)
        done[0] = 1
        with patch.object(visit.sys, "platform", "linux"), \
                patch.object(socket, "TCP_INFO", 11, create=True), \
                patch.object(visit.select, "select", return_value=([], [], [])) as wait, \
                patch("time.monotonic", return_value=10) as clock:
            peer.getsockopt.side_effect = [pending, done]
            visit.await_manifest_ack(peer, listener)
            wait.assert_called_once_with([listener, peer], [], [], 0.05)
            peer.getsockopt.side_effect = None
            peer.getsockopt.return_value = pending
            wait.return_value = ([listener], [], [])
            visit.await_manifest_ack(peer, listener)
            self.assertEqual(wait.call_count, 2)
            clock.side_effect = [10, 15.1]
            visit.await_manifest_ack(peer, listener)
            self.assertEqual(wait.call_count, 2)
            peer.recv.assert_not_called()

    def test_only_pace_slow_unacknowledged_non_sack_backlogs(self):
        from unittest.mock import Mock
        def snapshot(rtt=8102940, unacked=9, notsent=0, sack=False):
            info = bytearray(148)
            info[0], info[5] = 1, 2 if sack else 0
            for offset, value in ((68, rtt), (24, unacked), (144, notsent)):
                struct.pack_into("=I", info, offset, value)
            return info
        with patch.object(visit.sys, "platform", "linux"), \
                patch.object(socket, "TCP_INFO", 11, create=True), \
                patch("time.sleep") as sleep, patch("time.monotonic", return_value=10):
            sock = Mock()
            for info in (snapshot(19000), snapshot(sack=True), snapshot(unacked=2), b""):
                sock.getsockopt.return_value = info
                self.assertEqual(visit.drain_backlog(sock, 30), 0)
            sleep.assert_not_called()
            sock.getsockopt.return_value = snapshot()
            self.assertEqual(visit.drain_backlog(sock, 30), 50)
            self.assertEqual(visit.drain_backlog(sock, 10), 0)
            sock.getsockopt.side_effect = [snapshot(), snapshot(unacked=1, notsent=50), snapshot(unacked=1)]
            self.assertEqual(visit.drain_backlog(sock, 30), 2)
            sock.getsockopt.side_effect = OSError()
            self.assertEqual(visit.drain_backlog(sock, 30), 0)


    def test_link_tuning_and_counters_are_optional(self):
        from unittest.mock import Mock
        sock = Mock()
        with patch.object(visit.sys, "platform", "linux"), \
                patch.object(socket, "TCP_THIN_LINEAR_TIMEOUTS", 16, create=True), \
                patch.object(socket, "TCP_INFO", 11, create=True), patch("builtins.print") as out:
            self.assertTrue(visit.tune_link(sock))
            sock.setsockopt.assert_called_once_with(socket.IPPROTO_TCP, 16, 1)
            sock.setsockopt.side_effect = OSError()
            self.assertFalse(visit.tune_link(sock))
            sock.getsockopt.return_value = bytes(104)
            visit.log_link(sock)
            out.assert_not_called()
            buf = bytearray(216)
            buf[5] = 2
            struct.pack_into("=Q", buf, 120, 9000)
            struct.pack_into("=QQQ", buf, 168, 700000, 10000, 30000)
            struct.pack_into("=QQ", buf, 200, 12000, 2000)
            sock.getsockopt.return_value = buf
            visit.log_link(sock)
            out.assert_called_once_with("OTA tcp sent=12000 retrans_bytes=2000 acked=9000 "
                                        "busy_ms=700 rwnd_ms=10 sndbuf_ms=30 sack=1", flush=True)
            sock.getsockopt.side_effect = OSError()
            visit.log_link(sock)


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
