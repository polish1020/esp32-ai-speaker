from datetime import date
from pathlib import Path
import sqlite3
import unittest
import tempfile
from memory import notes


class TestNotes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "notes.sqlite3"
        self.note = dict(op="put", who="全家", topic="示例", value="蓝色")

    def call(self, day=1, **req):
        db = sqlite3.connect(self.path)
        try:
            return notes(db, req, date(2026, 5, day))
        finally:
            db.close()

    def test_across_sessions(self):
        self.assertTrue(self.call(**self.note)["saved"])
        self.assertEqual(self.call(op="list", q="蓝")["records"][0]["value"], "蓝色")

    def test_correct_delete(self):
        i = self.call(**self.note)["id"]
        r = self.call(**dict(self.note, value="绿色"))
        self.assertTrue(r["replaced"])
        self.assertEqual(self.call(op="forget", id=i)["deleted"], 0)
        self.assertEqual(self.call(op="forget", id=r["id"])["deleted"], 1)
        self.assertFalse(self.call(op="list")["records"])

    def test_limit(self):
        self.call(**self.note, until="2026-05-02")
        self.assertTrue(self.call(2, op="list")["records"])
        self.assertFalse(self.call(3, op="list")["records"])

    def test_reject(self):
        self.assertIn("error", self.call(**dict(self.note, topic="验证码")))
        self.assertFalse(self.call(op="list")["records"])

    def test_people(self):
        for who in ("甲", "乙"):
            self.call(**dict(self.note, who=who))
        self.assertEqual(len(self.call(op="list")["records"]), 2)
        self.assertEqual(len(self.call(op="list", q="甲")["records"]), 1)
