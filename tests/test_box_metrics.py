import datetime
import json
import unittest

from tools.box_metrics import idle_samples, summarize


class Timeline(unittest.TestCase):
    def test_weak_activity_and_new_candidate_only(self):
        now = datetime.datetime.now(datetime.timezone.utc)

        def row(boot, count):
            return now.isoformat() + " " + json.dumps(dict(
                version="0.4.68", provider="agent", state="Idle", boot=boot, uptime=100,
                diag=dict(weak_windows=count, candidates=count, wake_phrase=1,
                          wake_score=144, idle_peak=35, idle_floor=2, mn_gate=110,
                          mn_at_ms=40000, mn_rejected=0, mn_limited=count)))

        stats = list(summarize([row("a", 0), row("a", 1), row("a", 1), row("b", 2)], now))
        self.assertEqual([r.get("last_score") for r in stats], [None, 0.144, None, None])
        self.assertEqual(stats[1]["new_weak_windows"], 1)
        self.assertEqual(stats[1]["idle_peak"], 35)
        self.assertEqual(stats[1]["idle_floor"], 2)
        self.assertEqual(stats[1]["last_gate"], 0.11)
        self.assertEqual(stats[1]["new_mn_limited"], 1)
        self.assertEqual(stats[1]["last_candidate_ms"], 40000)
        self.assertNotIn("last_gate", stats[2])

    def test_show_ota_times_without_link_identifiers(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        timing = dict(ota_bytes=25600, ota_connect_ms=800, ota_read_ms=7400, ota_write_ms=10)
        raw = now.isoformat() + " " + json.dumps(dict(
            version="0.4.33", provider="agent", state="Idle", boot="x", uptime=18,
            diag=dict(timing, node=314159)))
        report, = summarize([raw], now)
        self.assertEqual({k: report[k] for k in timing}, timing)
        self.assertNotIn("node", report)

    def test_node_changes_without_exporting_identifiers(self):
        now = datetime.datetime.now(datetime.timezone.utc)

        def row(node, boot="a"):
            return now.isoformat() + " " + json.dumps(dict(
                version="0.4.31", provider="agent", state="Idle", boot=boot, uptime=100,
                diag=dict(node=node, channel=6, scans=1, moves=1)))

        stats = list(summarize([row(55313), row(55313), row(12345), row(0), row(44332,"b")], now))
        self.assertEqual([i for i,r in enumerate(stats) if r.get("node_changed")], [2])
        self.assertNotIn("55313", str(stats))
        self.assertEqual(stats[1]["channel"], 6)

    def test_wake_to_ready_across_reports(self):
        now = datetime.datetime.now(datetime.timezone.utc)

        def row(joined, wake=None, boot="a", mode="agent"):
            return now.isoformat() + " " + json.dumps(dict(
                version="0.4.29", provider=mode, state="Listening", boot=boot, uptime=60,
                events=[[wake, "wake"]] if wake else [], diag=dict(joined_ms=joined)))

        rows = list(summarize([
            row(900, 1000), row(1511), row(1511, 1000), row(2000, 1800),
            row(2000, 2100), row(2900, boot="b"), row(3500, 3300, mode="local"),
            row(3900), row(50000, 10000)
        ], now))
        self.assertEqual([r.get("wake_to_joined_ms") for r in rows],
                         [None, 511, None, 200, None, None, None, None, None])

    def test_restart_missing_samples_and_held_timing(self):
        def line(boot, sec, polls, cpu):
            d = dict(cpu0=cpu, polls=polls, joined_ms=400, final_ms=1000,
                     text_ms=1400, pcm_ms=2000, rssi_loss=55)
            row = dict(version="0.4.23", provider="agent", state="Idle",
                       boot=boot, uptime=sec, diag=d, attempt="private")
            return "2026-12-24T04:00:00Z " + json.dumps(row)
        now = datetime.datetime.fromisoformat("2026-12-24T04:00:15+00:00")
        rows = list(summarize([line("boot1", 10, 50, 101), line("boot1", 20, 650, 25),
                               line("boot2", 30, 800, 101)], now))
        self.assertNotIn("cpu0", rows[0])
        self.assertEqual(rows[0]["text_to_pcm_ms"], 600)
        self.assertNotIn("text_to_pcm_ms", rows[1])
        self.assertEqual(rows[1]["poll_hz"], 60)
        self.assertNotIn("poll_hz", rows[2])
        self.assertEqual(rows[2]["age_s"], 15)
        self.assertEqual(rows[2]["rssi_dbm"], -55)
        self.assertNotIn("private", str(rows))
        self.assertNotIn("boot1", str(rows))

    def test_idle_cadence_filters_startup_noise_touch_and_ota(self):
        def line(sec, boot="secret", vad=1, presses=0, cached=0, cpu=80, peak=70):
            d = dict(epoch=1, vad=vad, press=presses, wake=0, tts=0, touch_errors=0,
                     dac_errors=0, cached=cached, cpu0=cpu, cpu1=4, ui_ms=peak, polls=sec*60)
            row = dict(version="0.4.26", provider="agent", state="Idle", pending=False,
                       afe=True, uptime=sec, boot=boot, events=[], diag=d)
            return "2026-12-24T04:00:00Z " + json.dumps(row)
        rows = list(idle_samples([line(1), line(7), line(38), line(68, peak=64),
                                  line(100, vad=2), line(131, vad=2, presses=1),
                                  line(162, boot="other"), line(193, cached=1500),
                                  line(224), line(255, cpu=101), line(375)]))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["intervals"], 2)
        self.assertEqual(rows[0]["ui_peak_median_ms"], 67)
        self.assertEqual(rows[0]["poll_hz"], 60)
        self.assertNotIn("secret", str(rows))
        vad = list(idle_samples([line(7), line(38, vad=3, peak=410),
                                line(69, vad=3), line(100, vad=1),
                                line(131, vad=2, presses=1), line(162, vad=3, presses=1, cached=5),
                                line(193, boot="other", vad=6)], with_vad=True))
        self.assertEqual(len(vad), 1)
        self.assertEqual(vad[0]["intervals"], 1)
        self.assertEqual(vad[0]["ui_above_100ms"], 1)
        self.assertEqual(vad[0]["ui_peak_median_ms"], 410)
        self.assertTrue(vad[0]["with_vad"])
