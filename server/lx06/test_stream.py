import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from speaker import Playback
from speech_link import decode, encode


class Streaming(unittest.IsolatedAsyncioTestCase):
    def dialog(self):
        self.said = []

        async def say(text, prepared):
            await prepared
            self.said.append(text)

        self.speaker = SimpleNamespace(
            say=say,
            wait_end=AsyncMock(),
            tts=SimpleNamespace(render=AsyncMock(return_value=b"sound")),
        )
        return SimpleNamespace(
            s=self.speaker, quiet=AsyncMock(), volume=None, thinking=True
        )

    async def test_early_then_suffix(self):
        d = self.dialog()
        p = Playback(d)
        p.push("第一句。")
        for _ in range(6):
            await asyncio.sleep(0)
        self.assertEqual(self.said, ["第一句。"])
        self.assertFalse(d.thinking)
        self.assertEqual(await p.finish("第一句。第二句。"), "第二句。")
        self.assertEqual(self.said, ["第一句。", "第二句。"])
        self.speaker.wait_end.assert_awaited_once_with("第一句。", continuing=True)

    async def test_supersede(self):
        d = self.dialog()
        p = Playback(d)
        p.push("不应播放")
        await p.cancel()
        await p.finish("新回答")
        self.assertEqual(self.said, ["新回答"])

    def test_wire(self):
        b = bytearray(encode(150, "id"))
        b[1] = 0x94
        self.assertEqual(decode(b), (150, "id", b"{}"))
        with self.assertRaises(ValueError):
            decode(b[:-1])
