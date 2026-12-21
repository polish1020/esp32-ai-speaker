import asyncio
import unittest
from unittest.mock import AsyncMock, patch
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import speaker, tuanzi


class Voice(unittest.IsolatedAsyncioTestCase):
    async def test_url(self):
        t = tuanzi.Tuanzi("http://audio.invalid", "fake")
        app = web.Application()
        app.router.add_get("/lx-audio/{name}", t.get)
        data = b"X" * 1000
        async with TestClient(TestServer(app)) as client:
            name, seen = t.publish(data)
            url = "/lx-audio/" + name
            self.assertEqual((await client.head(url)).status, 200)
            self.assertFalse(seen.is_set())
            r = await client.get(url, headers={"Range": "bytes=0-"})
            self.assertEqual(r.status, 206)
            self.assertEqual(await r.read(), data)
            self.assertTrue(seen.is_set())
            self.assertEqual(
                (await client.get(url, headers={"Range": "bytes=1500-"})).status, 416
            )
            self.assertEqual((await client.post(url)).status, 405)
            with patch("tuanzi.time.monotonic", return_value=10**12):
                with self.assertRaises(web.HTTPNotFound):
                    await t.get(type("Request", (), dict(match_info={"name": name})))
            t.discard(name)
            self.assertEqual((await client.get(url)).status, 404)

    async def test_delivery(self):
        device = speaker.Speaker(None, dict(device="fake", did="123", token={}))
        device.tts = tuanzi.Tuanzi("http://audio.invalid", "fake")
        device.tts.render = AsyncMock(return_value=b"fake" * 1200)
        device.native_say = AsyncMock()

        async def command(method, path, msg):
            name = msg["url"].split("/")[-1]
            device.tts.entries[name][1].set()
            raise TimeoutError()

        device.command = command
        await device.say("one")
        device.native_say.assert_not_awaited()
        device.mina.player_get_status = AsyncMock(return_value={"status": 1})
        with patch("speaker.asyncio.sleep", AsyncMock()):
            await device.wait_end("one")
        self.assertFalse(device.media)
        self.assertFalse(device.tts.entries)
        device.tts.render.side_effect = ValueError()
        await device.say("two")
        device.native_say.assert_awaited_once_with("two")
        device.tts.render.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await device.say("three")
        self.assertEqual(device.native_say.await_count, 1)

    def test_mp3(self):
        frame = bytes.fromhex("fff38400") + bytes(188)
        self.assertAlmostEqual(tuanzi.duration(b"ID3" + bytes(7) + frame * 1800), 43.2)
