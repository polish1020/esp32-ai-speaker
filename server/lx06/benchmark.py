"""Opt-in Agent Plan A/B. Sends three questions to DSH. Never commands the speaker."""

import asyncio
import json
import os
import time
from pathlib import Path

import speaker
from tuanzi import SpeechLink, STYLE, VOICE, synth

questions = [
    "为什么雨后会有彩虹？请用两句话解释。",
    "月亮为什么有时候是弯的？用三句话给孩子讲讲。",
    "讲一个小兔子在森林里找星星的故事，八十字左右。",
]


async def run():
    key = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "speech").read_text().strip()
    async with speaker.ClientSession(read_bufsize=1024 * 1024) as http:
        link = SpeechLink(http, key, VOICE, STYLE)
        try:
            for question in questions:
                start = time.monotonic()
                times = {}

                def elapsed():
                    return round((time.monotonic() - start) * 1000)

                link.warm()
                task = None
                prefix = ""

                async def capture(text):
                    data = await link.render(speaker.spoken(text))
                    times.update(new=elapsed(), mp3_bytes=len(data))

                async def handle(event):
                    nonlocal task, prefix
                    if event.get("ask") or event.get("reset"):
                        raise RuntimeError(
                            "Only simple, single-attempt questions supported"
                        )
                    if event.get("delta") and not task:
                        times.update(phrase=elapsed())
                        prefix = event["delta"]
                        task = asyncio.create_task(capture(prefix))

                handle.stream = True
                try:
                    answer = await speaker.harness(question, [], handle)
                    times.update(final=elapsed(), length=len(answer))
                    if not answer.startswith(prefix):
                        raise RuntimeError("prefix changed")
                    if not task:
                        task = asyncio.create_task(capture(answer))
                    old = speaker.speech_chunks(speaker.spoken(answer))[0]
                    if len(old) > 54:
                        cut = next(
                            (
                                i + 1
                                for i, c in enumerate(old[:54])
                                if i >= 14 and c in "。！？；，.?!,"
                            ),
                            54,
                        )
                        old = old[:cut]
                    await synth(http, key, old)
                    times.update(old=elapsed())
                    await task
                    print(json.dumps(dict(**times, connections=link.connections)))
                finally:
                    if task:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
        finally:
            await link.close()


if __name__ == "__main__":
    if os.environ.get("DSH_LIVE_TEST") != "1":
        raise SystemExit("Set DSH_LIVE_TEST=1 for live quota-consuming test")
    asyncio.run(run())
