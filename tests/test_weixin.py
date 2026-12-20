"""Simulate iLink locally without sending any messages."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from bridge import weixin, wx_agent
from tools import speaker


class ChannelTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.account = dict(owner="me", token="test", base=weixin.ORIGIN,
                            paired=1, seen=[], session=None)
        self.msg = dict(from_user_id="me", message_type=1, message_id=42,
                        context_token="ctx", create_time_ms=int(time.time()*1000),
                        item_list=[{"type": 1, "text_item": {"text": "hello"}}])
        for name, value in (("STATE", Path(tmp.name)/"state.json"), ("api", None), ("agent", None)):
            p = patch.object(weixin, name, value) if value else patch.object(weixin, name)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)

    def test_only_owner_and_recent_direct_text(self):
        for change in (dict(from_user_id="other"), dict(group_id="group"),
                       dict(create_time_ms=10), dict(message_state=1), dict(message_type=2),
                       dict(item_list=[]), dict(context_token=None)):
            weixin.handle(self.account, self.msg | change)
        self.agent.assert_not_called()
        self.api.assert_not_called()

    def test_resume_dedup_and_reset(self):
        self.agent.return_value = ("session-first", "reply")
        weixin.handle(self.account, self.msg)
        account = json.loads(self.STATE.read_text())
        weixin.handle(account, self.msg)
        self.agent.assert_called_once_with("hello", None)
        self.assertEqual(self.api.call_count, 1)
        self.assertEqual(self.api.call_args.kwargs["body"]["msg"]["to_user_id"], "me")
        weixin.handle(account, self.msg | dict(message_id=43))
        self.agent.assert_called_with("hello", "session-first")
        weixin.handle(account, self.msg | dict(message_id=44, item_list=[
            {"type": 1, "text_item": {"text": "/new"}}]))
        self.assertIsNone(json.loads(self.STATE.read_text())["session"])
        self.assertEqual(self.agent.call_count, 2)

    def test_failure_does_not_repeat_work(self):
        self.agent.side_effect = TimeoutError
        weixin.handle(self.account, self.msg)
        weixin.handle(json.loads(self.STATE.read_text()), self.msg)
        self.assertEqual(self.agent.call_count, 1)
        self.assertNotIn("音箱", str(self.api.call_args))

    def test_invalid_session_and_host(self):
        with self.assertRaises(ValueError):
            wx_agent.run("hello", "--profile")
        for host in ("https://weixin.qq.com.invalid", "http://ilinkai.weixin.qq.com"):
            with self.assertRaises(ValueError):
                weixin.origin(host)


class PairTests(unittest.TestCase):
    @patch.object(speaker, "provision")
    @patch.object(speaker.getpass, "getpass", return_value="a"*64)
    def test_pair_and_remove(self, prompt, send):
        with self.assertRaises(ValueError):
            speaker.pair("COM1", "", False)
        speaker.pair("COM1", "Desk.Example.org", False)
        self.assertEqual(json.loads(send.call_args.args[1]),
                         {"toolhost": "desk.example.org", "toolkey": "a"*64})
        speaker.pair("COM1", "", True)
        self.assertEqual(json.loads(send.call_args.args[1]), {"toolhost": "", "toolkey": ""})
        prompt.assert_called_once()
