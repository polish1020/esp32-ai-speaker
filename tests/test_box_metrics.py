import datetime
import json
import unittest

from tools.box_metrics import summarize


class Timeline(unittest.TestCase):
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
