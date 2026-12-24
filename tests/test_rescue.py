"""Exercise the one-device migration without any real credentials or hardware."""
import json
import secrets
import struct
import tempfile
import unittest
from pathlib import Path
from hashlib import sha256
from unittest.mock import patch

from server.ops import private_ops as v
from test_private_ops import Peer
from test_ops import sample


def image(version, marker):
    buf = bytearray(1500)
    buf[0], buf[12], buf[23] = 233, 9, 1
    buf[32:36] = bytes.fromhex("3254cdab")
    buf[48:54] = version
    buf[80:90] = b"ai_speaker"
    buf[128:128+len(marker)] = marker
    return bytes(buf) + sha256(buf).digest()


class Rescue(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        paths = patch.multiple(v.ops, CONFIG=self.path, DATA=self.path)
        paths.start()
        self.addCleanup(paths.stop)
        v.ops.init()
        self.full = image(b"0.4.25", b"BOX-V2-OPS-1 full")
        pins = patch.object(v, "TO_SHA", sha256(self.full).hexdigest())
        pins.start()
        self.addCleanup(pins.stop)
        self.bridge = image(b"0.4.24", ("BOX-V2-OPS-1 rescue " + v.FROM_SHA + v.TO_SHA).encode())
        self.stage = sha256(self.bridge).hexdigest()
        self.key = secrets.token_bytes(64)
        self.original = dict(sample(), version="0.4.22", attempt=v.FROM_SHA)
        (self.path / "app.bin").write_bytes(self.full)
        self.app = self.path / "bridge"
        self.app.write_bytes(self.bridge)
        self.assertEqual(self.report(self.original), {})

    def call(self, kind, data):
        peer = Peer(self.key, kind, data)
        v.transfer(peer, self.key)
        return peer.output

    def report(self, row):
        return json.loads(self.call(b"R", json.dumps(row).encode()))

    def test_arm_pins_and_source(self):
        with self.assertRaises(ValueError):
            v.arm_rescue(self.app, "0"*64)
        self.report(dict(self.original, slot="ota_1"))
        with self.assertRaises(ValueError):
            v.arm_rescue(self.app, self.stage)
        self.assertEqual(v.ops.release(), {})

    def test_recovery_from_first_trial_requires_this_boot_rollback(self):
        row = dict(self.original, attempt=v.FIRST_BRIDGE)
        self.report(row)
        with self.assertRaises(ValueError):
            v.arm_rescue(self.app, self.stage)
        self.report(dict(row, events=[[1000, "rollback"]]))
        self.report(row)
        with self.assertRaises(ValueError):
            v.arm_rescue(self.app, v.FIRST_BRIDGE)
        v.arm_rescue(self.app, self.stage)
        self.assertEqual(self.report(row)["sha"], self.stage)
        status = f"BOX-V2-OPS-1 rescue {self.stage} -5".encode()
        self.assertEqual(json.loads(self.call(b"B", status)), {})

    def test_pair_transfer_and_withdraw(self):
        v.arm_rescue(self.app, self.stage)
        self.assertEqual(self.report(self.original)["sha"], self.stage)
        self.assertEqual(self.report(dict(self.original, boot="b"*16)), {})
        self.assertEqual(self.call(b"I", self.stage.encode()), self.bridge)
        request = f"BOX-V2-OPS-1 rescue {self.stage} ".encode()
        self.assertEqual(json.loads(self.call(b"B", request+b"90000")), {})
        self.assertEqual(json.loads(self.call(b"B", request+b"0"))["sig"], v.ops.release()["target"]["sig"])
        self.assertEqual(self.call(b"I", v.TO_SHA.encode()+struct.pack("!I", 444)), self.full[444:])
        self.assertEqual((self.path / "app.bin").read_bytes(), self.full)
        v.ops.admin("withdraw")
        self.assertEqual(json.loads(self.call(b"B", request+b"312")), {})
        self.assertIsNone(self.call(b"I", v.TO_SHA.encode()))

    def test_expired_rescue_and_wrong_device_proof(self):
        v.arm_rescue(self.app, self.stage)
        request = f"BOX-V2-OPS-1 rescue {self.stage} 50".encode()
        invalid = Peer(secrets.token_bytes(64), b"B", request)
        v.transfer(invalid, self.key)
        self.assertIsNone(invalid.output)
        m = v.ops.release()
        m["window"] = 1
        v.ops.atomic(self.path / "release.json", json.dumps(m).encode())
        self.assertEqual(self.report(self.original), {})
        self.assertIsNone(self.call(b"I", self.stage.encode()))
        self.assertIsNone(self.call(b"I", v.TO_SHA.encode()))
        self.assertEqual(json.loads(self.call(b"B", request)), {})

    def test_no_rescue_grant_during_ordinary_release(self):
        v.ops.admin("publish", self.path / "app.bin")
        self.assertEqual(self.report(self.original)["sha"], v.TO_SHA)
        request = f"BOX-V2-OPS-1 rescue {self.stage} 0".encode()
        self.assertEqual(json.loads(self.call(b"B", request)), {})
        self.assertIsNone(self.call(b"I", self.stage.encode()))
        with self.assertRaises(ValueError):
            v.arm_rescue(self.app, self.stage)

    def test_ack_only_healthy_trial_or_recovery(self):
        v.arm_rescue(self.app, self.stage)
        for version, digest in [("0.4.25", v.TO_SHA), ("0.4.22", v.FROM_SHA)]:
            row = dict(self.original, version=version, attempt=digest, boot=secrets.token_hex(8),
                       pending=True, diag=dict.fromkeys(
                           "epoch wake echo_skipped tts gaps dac_ms dac_errors touch_errors asr models tools spoken".split(), 0))
            self.report(dict(row, afe=False))
            with self.assertRaises(ValueError):
                v.rescue_confirm(row["boot"])
            self.assertEqual(self.report(row), {})
            self.assertEqual(v.rescue_confirm(row["boot"]), digest)
            self.assertEqual(self.report(row), {"confirm": row["boot"]})
            self.assertEqual(self.report(dict(row, pending=False)), {})
            self.assertEqual(self.report(dict(row, boot="c"*16)), {})
