"""Short-lived in-memory media for MiNA. Never accept text or a destination URL over HTTP."""

import asyncio
from speech_link import SpeechLink
import base64
import json
import os
import re
import secrets
import time
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout, web

VOICE = "zh_female_tuanzi_uranus_bigtts"
API = "https://openspeech.bytedance.com/api/v3/plan/tts/unidirectional"
STYLE = "请像在家里和好朋友聊天一样，声音温暖，带一点笑意，语气活泼自然，有轻重和停顿。"
TTL = 35


async def synth(session, key, text):
    headers = {"X-Api-Key": key, "X-Api-Resource-Id": "seed-tts-2.0"}
    body = {
        "req_params": {
            "text": text,
            "speaker": VOICE,
            "audio_params": {"format": "mp3", "sample_rate": 24000},
            "additions": json.dumps({"context_texts": [STYLE]}, ensure_ascii=False),
        }
    }
    data = bytearray()
    async with session.post(
        API, headers=headers, json=body, allow_redirects=False
    ) as r:
        if r.status != 200:
            raise ValueError("TTS status")
        async for line in r.content:
            if not line.strip():
                continue
            m = json.loads(line)
            if m.get("code") == 20000000:
                if len(data) < 256 or not (data.startswith(b"ID3") or data[0] == 255):
                    raise ValueError("MP3 format")
                return bytes(data)
            if m.get("code"):
                raise ValueError("TTS error")
            if m.get("data"):
                data.extend(base64.b64decode(m["data"], validate=True))
                if len(data) > 2_000_000:
                    raise ValueError("MP3 limit")
    raise ValueError("incomplete TTS")


class Tuanzi:
    def __init__(self, base, key):
        self.base = base.rstrip("/")
        self.key = key
        self.entries = {}

    async def __aenter__(self):
        app = web.Application()
        app.router.add_get("/lx-audio/{name}", self.get)
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", 3084).start()
        self.session = ClientSession(
            timeout=ClientTimeout(total=12), trust_env=False, read_bufsize=1024 * 1024
        )
        self.link = SpeechLink(self.session, self.key, VOICE, STYLE)
        return self

    async def __aexit__(self, *args):
        self.entries.clear()
        await self.link.close()
        await self.runner.cleanup()
        await self.session.close()

    def discard(self, name):
        self.entries.pop(name, None)

    def publish(self, data):
        name = secrets.token_hex(24) + ".mp3"
        seen = asyncio.Event()
        if len(self.entries) >= 12:
            self.discard(next(iter(self.entries)))
        self.entries[name] = (data, seen, time.monotonic() + TTL)
        asyncio.get_running_loop().call_later(TTL, self.discard, name)
        return name, seen

    async def get(self, req):
        entry = self.entries.get(req.match_info["name"])
        if not entry or time.monotonic() >= entry[2]:
            raise web.HTTPNotFound()
        data, seen, _ = entry
        n = len(data)
        headers = {"Cache-Control": "private, no-store", "Accept-Ranges": "bytes"}
        status = 200
        if "Range" in req.headers:
            try:
                r = req.http_range
                start, end, _ = r.indices(n)
                if start >= end:
                    raise ValueError()
            except (ValueError, OverflowError):
                raise web.HTTPRequestRangeNotSatisfiable(
                    headers={"Content-Range": f"bytes */{n}"}
                )
            headers["Content-Range"] = f"bytes {start}-{end - 1}/{n}"
            status = 206
            data = data[start:end]
        if req.method == "GET" and len(data) >= min(n, 256) and not seen.is_set():
            seen.set()
            print("团子音频被请求", status, len(data), n, flush=True)
        return web.Response(
            body=data, content_type="audio/mpeg", status=status, headers=headers
        )

    async def render(self, text):
        start = time.monotonic()
        try:
            data = await self.link.render(text)
        except Exception as exc:
            print("双流合成失败，切回套餐 HTTP", type(exc).__name__, flush=True)
            data = await synth(self.session, self.key, text)
        print("团子合成完成", round(time.monotonic() - start, 2), len(data), flush=True)
        return data

    async def play(self, speaker, data):
        name, seen = self.publish(data)
        url = self.base + "/lx-audio/" + name
        try:
            try:
                async with asyncio.timeout(5):
                    await speaker.command(
                        "player_play_url",
                        "mediaplayer",
                        {"url": url, "type": 2, "media": "app_ios"},
                    )
            except Exception:
                # A timed-out MiNA command can still result in a successful fetch.
                if not seen.is_set():
                    await asyncio.wait_for(seen.wait(), 1)
            await asyncio.wait_for(seen.wait(), 4)
        except BaseException:
            self.discard(name)
            raise
        return name


def configured():
    base = os.getenv("LX06_MEDIA_BASE")
    if not base:
        return None
    if not re.fullmatch(r"https?://[a-z0-9.-]+", base):
        raise ValueError("invalid audio origin")
    key = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "speech").read_text().strip()
    if not key:
        raise ValueError("missing speech credential")
    return Tuanzi(base, key)


def duration(data):
    # Agent Plan MP3 at 24 kHz: MPEG-2 Layer III, 576 samples per frame.
    pos = 0
    if data.startswith(b"ID3") and len(data) >= 10:
        pos = 10 + sum((b & 127) << (7 * (3 - i)) for i, b in enumerate(data[6:10]))
    frames = 0
    while pos + 4 <= len(data):
        head = int.from_bytes(data[pos : pos + 4], "big")
        if head >> 21 != 2047 or (head >> 17) & 15 != 9 or (head >> 10) & 3 != 1:
            break
        kbps = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0)[
            (head >> 12) & 15
        ]
        if not kbps:
            break
        pos += 3 * kbps + ((head >> 9) & 1)
        frames += 1
    if frames and pos >= len(data) - 128:
        return frames * 576 / 24000
    # Current fixed-rate output is 64 kbps. Bound any malformed response.
    return min(120, len(data) / 8000)
