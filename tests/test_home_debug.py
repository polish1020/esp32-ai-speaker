import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from server.ops import visit
from tools import home_debug as home


def metrics():
    row = dict.fromkeys(home.METRICS, 0)
    row.update(version="0.4.13", state="Idle", slot="ota_1", provider="local", afe=True,
               settings=False, pending=False, working=False)
    for name, length in visit.LENGTHS.items():
        row[name] = [0] * length
    return row


class VisitTests(unittest.TestCase):
    def test_only_metrics_and_no_arbitrary_control(self):
        unit = Mock()
        unit.request.return_value = json.dumps(dict(metrics(), board="1.85C-BOX-V2",
                                                    token="secret", ip="10.0.0.10"))
        with patch.object(home, "run", return_value='{}') as send:
            home.cycle(None, unit, "", "none", 0)
            payload = send.call_args.args[1].split()[-1]
            self.assertEqual(set(json.loads(base64.b64decode(payload))), visit.FIELDS)
            send.return_value = json.dumps(dict(id="a"*16, action="confirm", expires=180))
            with patch.object(home.time, "time", return_value=100), self.assertRaises(ValueError):
                home.cycle(None, unit, "", "none", 0)
        self.assertEqual([c.args for c in unit.request.call_args_list], [("status",), ("status",)])

    def test_inbox(self):
        row = dict(metrics(), ack="", result="none", dsh_http=0)
        def report(at):
            return visit.exchange("report", base64.b64encode(json.dumps(row).encode()), at)
        with tempfile.TemporaryDirectory() as d, patch.object(visit, "BASE", Path(d)):
            self.assertEqual(report(0), {})
            with self.assertRaises(ValueError):
                visit.exchange("stop", None, 140)
            report(141)
            cmd = visit.exchange("probe", None, 142)
            self.assertEqual(report(160), cmd)
            self.assertEqual(report(173), {})
            visit.exchange("stop", None, 180)
            self.assertEqual(report(300), {})
            self.assertFalse(visit.exchange("status", None, 460)["online"])
            row["token"] = "forbidden"
            with self.assertRaises(ValueError):
                report(500)
