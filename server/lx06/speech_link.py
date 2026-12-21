"""Agent Plan duplex TTS, MP3 for the LX06. Serialize sessions and never replay audio."""

import asyncio
import json
import struct
import uuid

URL = "wss://openspeech.bytedance.com/api/v3/plan/tts/bidirection"


def field(data):
    return struct.pack(">I", len(data)) + data


def encode(event, sid="", params=None):
    b = json.dumps(
        {"event": event, "req_params": params} if params else {}, ensure_ascii=False
    ).encode()
    return (
        struct.pack(">II", 0x11141000, event)
        + (field(sid.encode()) if sid else b"")
        + field(b)
    )


def decode(b):
    if len(b) < 16 or b[0] != 17 or b[1] >> 4 not in (9, 11) or not b[1] & 4:
        raise ValueError("TTS frame")
    event, size = struct.unpack_from(">II", b, 4)
    end = 12 + size
    if end + 4 > len(b) or struct.unpack_from(">I", b, end)[0] != len(b) - end - 4:
        raise ValueError("TTS payload")
    return event, b[12:end].decode(), b[end + 4 :]


class SpeechLink:
    def __init__(self, session, key, voice, style):
        self.session, self.key, self.voice, self.style = session, key, voice, style
        self.ws = self.idle = self.warming = None
        self.lock = asyncio.Lock()
        self.connections = 0

    async def _close(self):
        if self.idle:
            self.idle.cancel()
            self.idle = None
        ws, self.ws = self.ws, None
        if ws is not None:
            try:
                async with asyncio.timeout(0.5):
                    await ws.close()
            except Exception:
                pass

    async def close(self):
        if self.warming and not self.warming.done():
            self.warming.cancel()
            await asyncio.gather(self.warming, return_exceptions=True)
        async with self.lock:
            await self._close()

    def warm(self):
        if not self.warming or self.warming.done():
            self.warming = asyncio.create_task(self._warm())

    async def _warm(self):
        async with self.lock:
            try:
                await self._connect()
                self._schedule()
            except BaseException as exc:
                await self._close()
                if not isinstance(exc, Exception):
                    raise

    def _schedule(self):
        if self.idle:
            self.idle.cancel()
        self.idle = asyncio.get_running_loop().call_later(
            65, lambda: asyncio.create_task(self._expire(self.idle))
        )

    async def _expire(self, handle):
        async with self.lock:
            if handle is self.idle:
                await self._close()

    async def _connect(self):
        if self.idle:
            self.idle.cancel()
            self.idle = None
        if self.ws is not None and not self.ws.closed:
            return self.ws
        async with asyncio.timeout(4):
            self.ws = await self.session.ws_connect(
                URL,
                headers={
                    "X-Api-Key": self.key,
                    "X-Api-Resource-Id": "seed-tts-2.0",
                    "X-Api-Connect-Id": str(uuid.uuid4()),
                },
                max_msg_size=2097152,
            )
            await self.ws.send_bytes(encode(1))
            if decode(await self.ws.receive_bytes())[0] != 50:
                raise ValueError("TTS auth")
            self.connections += 1
            return self.ws

    async def render(self, text):
        async with self.lock:
            for attempt in range(2):
                try:
                    async with asyncio.timeout(14):
                        ws = await self._connect()
                        sid = str(uuid.uuid4())
                        params = {
                            "speaker": self.voice,
                            "audio_params": {"format": "mp3", "sample_rate": 24000},
                            "additions": json.dumps(
                                {"context_texts": [self.style]}, ensure_ascii=False
                            ),
                        }
                        await ws.send_bytes(encode(100, sid, params))
                        if decode(await ws.receive_bytes())[:2] != (150, sid):
                            raise ValueError("TTS start")
                        for start in range(0, len(text), 40):
                            await ws.send_bytes(
                                encode(
                                    200,
                                    sid,
                                    dict(params, text=text[start : start + 40]),
                                )
                            )
                        await ws.send_bytes(encode(102, sid))
                        data = bytearray()
                        while True:
                            ev, session, body = decode(await ws.receive_bytes())
                            if session != sid or ev in (151, 153):
                                raise ValueError("TTS session")
                            if ev == 152:
                                break
                            if ev == 352:
                                data.extend(body)
                            if len(data) > 2000000:
                                raise ValueError("TTS size")
                        if len(data) < 256 or not (
                            data.startswith(b"ID3") or data[0] == 255
                        ):
                            raise ValueError("MP3")
                        self._schedule()
                        return bytes(data)
                except BaseException as e:
                    await self._close()
                    if (
                        attempt
                        or not isinstance(e, Exception)
                        or isinstance(e, (ValueError, TimeoutError))
                    ):
                        raise
