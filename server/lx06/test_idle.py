"""Exercise the production listener with simulated MiNA records, never a real device."""
import asyncio
import os
import time
import unittest
from unittest.mock import AsyncMock, patch

import speaker


class IdleTests(unittest.IsolatedAsyncioTestCase):
    async def test_story_interruption(self):
        # Use real elapsed time when requested, otherwise advance just the service clock.
        delay = float(os.getenv("LX06_STORY_SECONDS", "0"))
        started = asyncio.Event()
        interrupted = asyncio.Event()
        done = asyncio.Event()
        closed = asyncio.Event()
        queue = asyncio.Queue()
        fake = speaker.Simulation()
        previous = None

        async def latest():
            nonlocal previous
            if not queue.empty():
                previous = queue.get_nowait()
            return previous

        fake.latest = latest
        story = "森林里住着一只小熊。" * 60
        questions = []
        offset = 0
        clock = time.monotonic

        async def ask(q, history):
            questions.append(q)
            return story if q == "讲个故事" else "好，换一个。"

        async def wait_end(chunk):
            if chunk.startswith("森林"):
                if not started.is_set():
                    started.set()
                try:
                    if delay:
                        await asyncio.sleep(30)
                    else:
                        await asyncio.Event().wait()
                except asyncio.CancelledError:
                    interrupted.set()
                    raise

        async def wake():
            if questions:
                done.set()
            else:
                opened.set()

        async def say(text):
            fake.out.append(text)
            if "已结束" in text:
                closed.set()

        fake.wait_end = wait_end
        fake.wake = wake
        fake.say = say
        opened = asyncio.Event()
        base = speaker.now_ms() + 100
        queue.put_nowait((base, "旧消息"))
        queue.put_nowait((base + 1, "小爱同学，呼叫小豆"))
        dialog = speaker.Dialog(fake, ask)
        with patch("speaker.Dialog", return_value=dialog), patch("speaker.time", wraps=time) as t:
            t.monotonic.side_effect = lambda: clock() + offset
            task = asyncio.create_task(speaker.listen(fake, 0.1 if delay else 0.01))
            try:
                await asyncio.wait_for(opened.wait(), 2)
                queue.put_nowait((base + 2, "讲个故事"))
                await asyncio.wait_for(started.wait(), 2)
                begin = clock()
                if delay:
                    await asyncio.sleep(delay)
                else:
                    offset += 75
                stamp = max(base + 3, speaker.now_ms())
                queue.put_nowait((stamp, "小爱同学"))
                queue.put_nowait((stamp + 1, "小爱同学，换一个故事"))
                await asyncio.wait_for(done.wait(), 2)
                self.assertTrue(interrupted.is_set())
                self.assertEqual(questions, ["讲个故事", "换一个故事"])
                chunks = speaker.speech_chunks(story)
                expected = chunks[:int(delay // 30) + 1]
                self.assertEqual(fake.out, ["小豆在，请说。", *expected, "好，换一个。"])
                self.assertGreater(dialog.deadline, t.monotonic() + 44)
                print(f"打断并接续成功，实际经过 {clock() - begin:.2f} 秒，模拟时钟额外推进 {offset} 秒")
                queue.put_nowait((stamp + 2, "小豆再见"))
                await asyncio.wait_for(closed.wait(), 2)
                self.assertFalse(dialog.deadline)
            finally:
                await speaker.cancel_reply(task)

    async def test_idle_only_after_last_chunk(self):
        for manual in (False, True):
            with self.subTest(manual=manual), patch("speaker.time", wraps=time) as t:
                t.monotonic.return_value = 100
                fake = speaker.Simulation()
                reply = "小熊过河。" * 110
                dialog = speaker.Dialog(fake)
                await dialog.respond("open", "")
                dialog.manual = manual
                stamp = dialog.since
                frames = []

                async def ask(q, history):
                    t.monotonic.return_value += 70
                    return reply

                async def wait_end(chunk):
                    frames.append(chunk)
                    t.monotonic.return_value += 30
                    self.assertGreater(dialog.deadline, t.monotonic())

                dialog.ask = ask
                fake.wait_end = wait_end
                await dialog.handle(stamp + 1, "讲故事")
                self.assertEqual("".join(frames), reply)
                self.assertGreaterEqual(len(frames), 4)
                self.assertEqual(dialog.deadline, t.monotonic() + 45)
                t.monotonic.return_value += 44.9
                self.assertEqual(dialog.receive(stamp + 2, "继续"), ("follow", "继续"))
                t.monotonic.return_value += 0.2
                self.assertIsNone(dialog.receive(stamp + 3, "继续"))
                self.assertFalse(dialog.deadline)

    async def check_playback(self, statuses, *, failure=False):
        device = speaker.Speaker(None, dict(device="fake", did="123", token={}))
        readings = []
        text = "这是一个故事。" * 8
        estimate = 0.6 + len(text) / 4.5
        with patch("speaker.time", wraps=time) as t:
            t.monotonic.return_value = 100

            async def advance(seconds):
                t.monotonic.return_value += seconds

            async def status(_):
                value = statuses[min(len(readings), len(statuses) - 1)]
                readings.append(t.monotonic() - 100)
                if value == "error":
                    raise TimeoutError()
                return {} if value is None else {"status": value}

            device.mina.player_get_status = status
            with patch("speaker.asyncio.sleep", advance):
                if failure:
                    with self.assertRaises(speaker.Problem):
                        await device.wait_end(text)
                else:
                    await device.wait_end(text)
                    self.assertEqual(len(readings), len(statuses))
                    self.assertGreaterEqual(readings[-1] - readings[-2], 0.5)
            self.assertGreaterEqual(readings[0], estimate - 0.001)

    async def test_brief_player_activity_does_not_end_long_tts(self):
        await self.check_playback([1, 0, 1, 1, 0, 0])

    async def test_stable_quiet_required(self):
        await self.check_playback([0, 0])
        await self.check_playback([2, 2])
        for unknown in (None, "error", 3, False):
            await self.check_playback([0, unknown, 0, 0])
            await self.check_playback([unknown], failure=True)
        await self.check_playback([1], failure=True)

    async def test_unconfirmed_playback_never_wakes(self):
        fake = speaker.Simulation()
        fake.wake = AsyncMock()
        fake.wait_end = AsyncMock(side_effect=speaker.Problem("无状态"))
        dialog = speaker.Dialog(fake)
        await dialog.respond("open", "")
        self.assertTrue(dialog.manual)
        with self.assertRaises(speaker.Problem):
            await dialog.play_event({"ask": "选哪个？"})
        fake.wake.assert_not_called()

    async def test_no_input_filter_and_no_spoken_wake_phrase(self):
        fake = speaker.Simulation()
        reply = "请叫小爱同学。"
        ask = AsyncMock(return_value=reply)
        dialog = speaker.Dialog(fake, ask)
        await dialog.respond("open", "")
        for q in ("给我解一道数学题吗", "数学题吗", "数学题吗"):
            await dialog.handle(dialog.since + 1, q)
        self.assertEqual(ask.await_count, 3)
        self.assertEqual(dialog.history[-1][1], reply)
        self.assertNotIn("小爱同学", "".join(fake.out))

    async def test_goodbye_mid_story(self):
        fake = speaker.Simulation()
        dialog = speaker.Dialog(fake, AsyncMock(return_value="很长的故事"))
        await dialog.respond("open", "")
        started = asyncio.Event()

        async def wait_end(chunk):
            started.set()
            await asyncio.Event().wait()

        fake.wait_end = wait_end
        with patch("speaker.time", wraps=time) as t:
            t.monotonic.return_value = time.monotonic()
            task = asyncio.create_task(dialog.respond("follow", "讲个故事"))
            try:
                await asyncio.wait_for(started.wait(), 1)
                t.monotonic.return_value += 65
                turn = dialog.receive(dialog.since + 1, "小爱同学，小豆再见")
                self.assertEqual(turn, ("close", ""))
            finally:
                await speaker.cancel_reply(task)
            await dialog.respond(*turn)
            self.assertFalse(dialog.deadline)
