import json
import tempfile
import time
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

from server.ops import watch_trial as trial


class BoxTrial(unittest.TestCase):
    def setUp(self):
        self.image = b"fixture"
        self.target = sha256(self.image).hexdigest()
        self.row = dict(version="0.4.30", slot="ota_0", boot="test", attempt=self.target,
                        uptime=24, pending=True, lost=0, dropped=0, afe=True, state="Idle",
                        provider="local", diag=dict(sd=1, touch_errors=0, dac_errors=0, cpu0=50, epoch=0))
        self.args = ("old", self.target, "ota_0", "0.4.30")

    def test_recover_progress_after_monitor_restart(self):
        release = dict(size=1000, expires=86400+100)
        old = dict(self.row, attempt="old", pending=False, uptime=50, diag=dict(cached=100))
        def report(t, ms, **changes):
            return (t, t, dict(old, events=[[ms, "download_failed"]], **changes))
        rows = [report(98, 49000), report(105, 1000), report(120, 45000),
                report(121, 45000), report(125, 48000, diag=dict(cached=300))]
        resumed = trial.DownloadProgress(release, "old")
        resumed.observe(rows)
        self.assertEqual(resumed.failures, {45000, 48000})
        self.assertEqual(resumed.cached, 300)
        resumed.observe([report(130, 49000, attempt="other")])
        self.assertEqual(resumed.failures, {45000, 48000})
        resumed.observe([report(140, 40000, boot="next")])
        self.assertEqual(resumed.failures, {40000})

    def test_conditions(self):
        def decision(age=1, approved=None, **updates):
            return trial.decide(dict(self.row, **updates), age, *self.args, approved)
        self.assertEqual(decision(), "confirm")
        for changes in (dict(uptime=19), dict(uptime=155), dict(lost=1), dict(dropped=1),
                        dict(state="Speaking"), dict(diag={}), dict(afe=False), dict(age=15)):
            self.assertEqual(decision(**changes), "wait")
        for changes in (dict(attempt="other"), dict(slot="ota_1"), dict(version="0.4.31"),
                        dict(approved="other"), dict(pending=False)):
            self.assertEqual(decision(**changes), "mismatch")
        self.assertEqual(decision(approved="test", pending=False), "installed")

    def run_trial(self, rows):
        with tempfile.TemporaryDirectory() as d, patch.object(trial.time, "sleep"):
            v = Mock()
            v.HERE = v.ops.CONFIG = Path(d)
            (Path(d) / "app.bin").write_bytes(self.image)
            (Path(d) / "until").write_text(str(int(time.time())+3600))
            release = dict(sha=self.target, size=len(self.image), version="0.4.30", expires=time.time()+3600)
            v.ops.release.side_effect = lambda: release.copy()
            v.ops.atomic.side_effect = lambda p,data: p.write_bytes(data)

            def admin(action, boot=None):
                if action == "confirm":
                    release["confirm"] = boot
                else:
                    release.clear()
            v.ops.admin.side_effect = admin
            v.ops.latest.side_effect = [[(i,time.time()-1,r)] for i,r in enumerate(rows,1)]
            trial.watch(v, *self.args, restore_agent=True)
            self.assertFalse((Path(d) / "prefer_fast.json").exists())
            return v

    def test_installed_and_restore(self):
        idle = dict(self.row, pending=False)
        v = self.run_trial([self.row, idle, idle, dict(idle, provider="agent")])
        self.assertEqual(v.ops.admin.call_count, 2)
        v.queue_selection.assert_called_once_with("agent")

    def test_respect_local_change(self):
        idle = dict(self.row, pending=False)
        v = self.run_trial([self.row, idle, dict(idle, diag=dict(epoch=2))])
        v.queue_selection.assert_not_called()

    def test_download_failures_never_gate_or_withdraw_a_valid_release(self):
        old = dict(self.row, slot="ota_1", pending=False, attempt="old")
        failures = [dict(old, events=[[ms, "download_failed"]]) for ms in (1, 1, 2, 3, 4, 5)]
        installed = dict(self.row, pending=False, provider="agent")
        v = self.run_trial(failures + [self.row, installed, installed])
        v.ops.atomic.assert_not_called()
        self.assertEqual(v.ops.admin.call_args_list[0].args, ("confirm", "test"))
        self.assertEqual(v.ops.admin.call_args_list[1].args, ("withdraw",))

    def test_integrity_and_rollback_errors_still_stop_rollout(self):
        for error in ("rollback", "verify_failed", "flash_failed", "rejected"):
            old = dict(self.row, slot="ota_1", pending=False, attempt="old", events=[[1, error]])
            v = self.run_trial([old])
            v.ops.admin.assert_called_once_with("withdraw")
            v.queue_selection.assert_not_called()

    def test_real_database_and_confirmation_command(self):
        from server.ops import private_ops as visit
        from test_ops import sample
        with tempfile.TemporaryDirectory() as tmp, patch.object(visit, "HERE", Path(tmp)), \
                patch.multiple(visit.ops, CONFIG=Path(tmp), DATA=Path(tmp)):
            ops = visit.ops
            expires = int(time.time()) + 3600
            (Path(tmp) / "until").write_text(str(expires))
            (Path(tmp) / "app.bin").write_bytes(self.image)
            ops.atomic(Path(tmp) / "release.json", json.dumps(dict(
                version="0.4.30", size=len(self.image), sha=self.target, expires=expires)).encode())
            diag = dict.fromkeys(("epoch wake echo_skipped tts gaps dac_ms dac_errors "
                "touch_errors asr models tools spoken vad candidates speech joined_ms start_ms "
                "final_ms text_ms pcm_ms farewell_ms exits cpu0 cpu1 ui_ms flush_ms polls press "
                "rssi_loss backlog internal sd cached").split(), 0)
            diag["sd"] = 1
            row = dict(sample(), version="0.4.30", pending=True, attempt=self.target)
            self.assertEqual(ops.record(row, diagnostics=diag), {})

            def acknowledge(_):
                self.assertEqual(ops.record(row, diagnostics=diag), {"confirm": row["boot"]})
                ops.record(dict(row, pending=False), diagnostics=diag)
            with patch.object(trial.time, "sleep", side_effect=acknowledge) as delay:
                trial.watch(visit, *self.args, restore_agent=False)
                delay.assert_called_once()
            self.assertEqual(ops.release(), {})
            self.assertFalse((Path(tmp) / "prefer_fast.json").exists())
