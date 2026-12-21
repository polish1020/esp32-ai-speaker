import json
import time
import unittest
from unittest.mock import AsyncMock

from speaker import Dialog, Problem, Simulation, Speaker, latest, now_ms


class Test(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.s = Simulation()
        self.ask = AsyncMock(return_value="好")
        self.d = Dialog(self.s, self.ask)
        self.i = self.d.since

    async def send(self, q):
        self.i += 1
        await self.d.handle(self.i, q)

    async def test_ignore(self):
        await self.send("播放音乐")
        await self.d.handle(self.d.since - 10, "打开豆包")
        await self.d.handle(now_ms() + 60000, "打开豆包")
        self.assertFalse(self.s.out)
        self.ask.assert_not_called()

    async def test_one(self):
        await self.send("小爱同学，问豆包，为什么下雨？")
        await self.d.handle(self.i, "问豆包重复问题")
        self.assertEqual(self.s.out, ["好"])
        self.assertEqual(self.ask.await_args.args[0], "为什么下雨")
        self.assertEqual(len(self.d.history), 0)

    async def test_multi(self):
        await self.send("打开助手")
        await self.send("小爱同学")
        for i in range(6):
            await self.send(str(i))
        self.assertEqual(len(self.d.history), 4)
        self.assertEqual(self.s.out.count("[模拟重新唤醒]"), 7)
        await self.send("结束对话")
        await self.send("再来一遍")
        self.assertEqual(self.ask.await_count, 6)
        self.assertFalse(self.d.history)
        self.assertFalse(self.d.deadline)

    async def test_timeout(self):
        await self.send("打开豆包")
        self.d.deadline = time.monotonic() - 1
        await self.send("这是别的命令")
        self.ask.assert_not_called()

    async def test_single_only(self):
        self.s.can_wake = False
        await self.send("打开助手")
        await self.send("天气")
        self.assertEqual(self.ask.await_count, 0)
        await self.send("问豆包一加一")
        self.assertEqual(self.ask.await_count, 1)

    async def test_error(self):
        self.ask.side_effect = TimeoutError()
        await self.send("打开助手")
        await self.send("你好")
        self.assertFalse(self.d.deadline)
        self.assertIn("稍后再试", self.s.out[-1])

    async def test_record(self):
        d = dict(
            data=json.dumps(
                dict(
                    records=[
                        dict(query="来自其他设备", deviceId="other", time=2000000000),
                        dict(query="问豆包", time=1800000000),
                    ]
                )
            )
        )
        self.assertEqual(latest(d, "one"), (1800000000000, "问豆包"))
        with self.assertRaises(Problem):
            latest({"code": 601}, "one")

    async def test_remote(self):
        s = Speaker(
            None, dict(device="a", did="123", token={"xiaomiio": ["stub", "stub"]})
        )
        s.mina._ubus_request = AsyncMock(return_value={"code": 0, "data": {"code": 0}})
        s.miio.miot_action = AsyncMock(return_value=0)
        await s.say("你好")
        s.mina._ubus_request.assert_awaited_once_with(
            "a", "text_to_speech", "mibrain", {"text": "你好"}
        )
        await s.wake()
        s.miio.miot_action.assert_awaited_once_with("123", (5, 3), [])
        s.mina._ubus_request.return_value = {"code": 0, "data": {"code": -127}}
        with self.assertRaises(Problem):
            await s.pause()

    async def test_manual_followup(self):
        from speaker import WakeRestricted

        self.s.wake = AsyncMock(side_effect=WakeRestricted())
        await self.send("打开助手")
        await self.send("小爱同学，记住我的名字")
        await self.send("小爱同学，我叫什么")
        self.assertEqual(len(self.d.history), 2)
        self.s.wake.assert_awaited_once()
        self.assertTrue(self.d.manual)
        await self.send("结束对话")
        self.assertFalse(self.d.manual)
        self.assertFalse(self.d.history)

    async def test_xiaodou(self):
        await self.send("小爱同学，呼叫 小豆！")
        self.assertEqual(self.s.out, ["小豆在，请说。", "[模拟重新唤醒]"])
        await self.send("你叫什么名字")
        self.ask.assert_awaited_once()
        await self.send("小豆，再见。")
        self.assertFalse(self.d.deadline)
        self.assertFalse(self.d.history)

    async def test_xiaodou_single(self):
        await self.send("小爱同学，问小豆，为什么海水是咸的？")
        self.assertEqual(self.ask.await_args.args[0], "为什么海水是咸的")
        self.assertFalse(self.d.deadline)

    async def test_xiaodou_no_incidental_trigger(self):
        for q in ("小豆怎么煮", "播放呼叫小豆这首歌", "问小豆", "小豆"):
            await self.send(q)
        self.assertFalse(self.s.out)
        self.ask.assert_not_called()
        await self.send("呼叫小豆")
        self.assertTrue(self.d.deadline)

    async def test_question_on_open(self):
        await self.send("小爱同学，呼叫小豆，三加五等于几？")
        self.assertEqual(self.ask.await_args.args[0], "三加五等于几")
        self.assertEqual(self.s.out, ["好", "[模拟重新唤醒]"])
        self.assertEqual(len(self.d.history), 1)

    async def test_listener_interrupt_and_deduplicate(self):
        import asyncio

        from speaker import listen

        commands = asyncio.Queue()
        ready = asyncio.Event()
        stopped = asyncio.Event()

        async def wait_end(_):
            ready.set()
            await asyncio.sleep(20)

        async def say(text):
            self.s.out.append(text)
            if "已结束" in text:
                stopped.set()

        self.s.wait_end = wait_end
        self.s.say = say
        self.s.latest = commands.get
        base = now_ms() + 500
        commands.put_nowait((base, "呼叫小豆"))
        commands.put_nowait((base, "呼叫小豆"))
        commands.put_nowait((base + 1, "呼叫小豆"))
        task = asyncio.create_task(listen(self.s, 0.01))
        try:
            await asyncio.wait_for(ready.wait(), 1)
            commands.put_nowait((base + 2, "小爱同学"))
            commands.put_nowait((base + 3, "小豆再见"))
            await asyncio.wait_for(stopped.wait(), 1)
            self.assertEqual(self.s.out, ["小豆在，请说。", "好的，已结束对话。"])
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

    async def test_interruption_while_thinking(self):
        import asyncio

        self.d.deadline = time.monotonic() + 45
        started = asyncio.Event()

        async def ask(q, h):
            started.set()
            await asyncio.sleep(20)

        self.d.ask = ask
        task = asyncio.create_task(self.send("记住代号"))
        await asyncio.wait_for(started.wait(), 1)
        self.assertIsNone(self.d.receive(self.i + 1, "嗯嗯"))
        self.assertEqual(self.d.receive(self.i + 2, "小豆再见"), ("close", ""))
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(self.d.thinking)
        self.assertFalse(self.s.out)

    async def test_rom_timeout(self):
        from unittest.mock import patch

        s = Speaker(None, dict(device="a", did="123", token={}))
        s.mina.player_get_status = AsyncMock(return_value={"status": 0})
        with patch("speaker.asyncio.sleep", new_callable=AsyncMock):
            s.command = AsyncMock(side_effect=[Exception('{"code":3012}'), None])
            await s.say("你好")
            self.assertEqual(s.command.await_count, 2)
            s.mina.player_get_status.return_value = {"status": 1}
            s.command = AsyncMock(side_effect=Exception('{"code":3012}'))
            await s.say("你好")
            self.assertEqual(s.command.await_count, 1)
            s.command = AsyncMock(side_effect=TimeoutError())
            with self.assertRaises(TimeoutError):
                await s.say("你好")
            self.assertEqual(s.command.await_count, 1)

    async def test_nickname_in_active_session(self):
        await self.send("小豆小豆")
        self.assertFalse(self.s.out)
        await self.send("呼叫小豆")
        await self.send("小豆，小豆")
        self.ask.assert_not_called()
        self.assertEqual(self.s.out.count("小豆在，请说。"), 2)

    async def test_pause_during_generation_only(self):
        import asyncio

        paused = asyncio.Event()

        async def ask(q, history):
            await asyncio.wait_for(paused.wait(), 1)
            return "回答"

        self.d.ask = ask
        self.s.pause = AsyncMock(side_effect=paused.set)
        await self.send("问小豆加法")
        self.assertEqual(self.s.out, ["回答"])
        n = self.s.pause.await_count
        await asyncio.sleep(0.35)
        self.assertEqual(n, self.s.pause.await_count)
        self.assertGreaterEqual(n, 2)


class VolumeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path

        from speaker import ListeningVolume

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s = Simulation()
        self.s.device = "fake"
        self.value = 51
        self.trace = []
        self.s.mina = AsyncMock()
        self.s.mina.player_get_status.side_effect = lambda _: {"volume": self.value}

        async def command(method, target, data):
            self.assertEqual(method, "player_set_volume")
            self.value = data["volume"]
            self.trace.append(self.value)

        self.s.command = command
        self.v = self.s.volume = ListeningVolume(self.s, Path(tmp.name) / "saved.json")
        self.d = Dialog(self.s, AsyncMock(return_value="回答"))

    async def test_turn_and_close(self):
        await self.d.respond("open", "")
        self.assertEqual(self.value, 6)
        await self.d.respond("follow", "提问")
        await self.d.respond("close", "")
        self.assertEqual(self.trace, [6, 51, 6, 51])
        self.assertFalse(self.v.path.exists())

    async def test_user_override(self):
        await self.v.lower()
        self.value = 37
        await self.v.recover()
        self.assertEqual(self.value, 37)
        self.assertFalse(self.v.path.exists())

    async def test_crash_recovery(self):
        from speaker import ListeningVolume

        await self.v.lower()
        await ListeningVolume(self.s, self.v.path).recover()
        self.assertEqual(self.value, 51)
        self.assertFalse(self.v.path.exists())

    async def test_expire(self):
        import asyncio

        from speaker import listen

        start = now_ms() + 1000
        self.s.latest = AsyncMock(side_effect=lambda: (start, "呼叫小豆"))

        async def wake():
            self.v.until = time.monotonic() - 1

        self.s.wake = wake
        task = asyncio.create_task(listen(self.s, 0.01))
        try:
            await asyncio.sleep(0.015)
            self.s.latest.side_effect = lambda: (start + 1, "呼叫小豆")
            await asyncio.sleep(0.10)
            self.assertEqual(self.trace, [6, 51])
            self.assertEqual(self.value, 51)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

    async def test_no_duck_on_single_and_failure_recovery(self):
        await self.d.respond("direct", "问题")
        self.assertEqual(self.trace, [])
        self.s.wake = AsyncMock(side_effect=TimeoutError())
        await self.d.respond("open", "")
        self.assertEqual(self.trace, [6, 51])
        await self.v.lower()
        self.d.ask.side_effect = TimeoutError()
        await self.d.respond("follow", "问题")
        self.assertEqual(self.value, 51)


class LongResponse(unittest.IsolatedAsyncioTestCase):
    async def test_multiple_frames_no_truncation(self):
        fake = Simulation()
        reply = "我在。" * 192
        ask = AsyncMock(return_value=reply)
        d = Dialog(fake, ask)
        await d.respond("open", "测试")
        self.assertEqual("".join(fake.out[:-1]), reply)
        self.assertLessEqual(max(map(len, fake.out)), 160)
        self.assertEqual(fake.out[-1], "[模拟重新唤醒]")


class VoiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_answer_scoped_to_prompt(self):
        import asyncio

        s = Simulation()
        d = Dialog(s)
        d.thinking = True
        task = asyncio.create_task(d.play_event({"ask": "选一还是二？"}))
        await asyncio.sleep(0)
        stamp = max(now_ms(), d.since) + 100
        self.assertIsNone(d.receive(stamp, "选第二个"))
        self.assertEqual(await asyncio.wait_for(task, 1), "选第二个")
        self.assertIsNone(d.choice)
        self.assertIsNone(d.receive(stamp + 1, "选第三个"))
        self.assertEqual(d.receive(stamp + 2, "小豆再见"), ("close", ""))

    async def test_serial_progress(self):
        s = Simulation()
        s.wait_end = AsyncMock()
        d = Dialog(s)
        await d.play_event({"progress": "正在查天气。"})
        s.wait_end.assert_awaited_once_with("正在查天气。")
        self.assertEqual(s.out, ["正在查天气。"])

    async def test_cancel_voice(self):
        import asyncio

        d = Dialog(Simulation())
        t = asyncio.create_task(d.play_event({"ask": "选哪个？"}))
        await asyncio.sleep(0)
        self.assertIsNotNone(d.choice)
        t.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await t
        self.assertIsNone(d.choice)
