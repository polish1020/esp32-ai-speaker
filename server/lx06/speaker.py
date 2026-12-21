"""LX06 service. Optional loopback-only media listener. One dedicated session in the existing DSH host."""

import asyncio
import getpass
import json
import logging
import os
import re
import socket
import sys
import time
from collections import deque
from contextlib import suppress
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout
from miservice import MiIOService, MiNAService

import tuanzi
from account import BoundAccount, MiAccount

STATE = Path("/var/lib/lx06/binding.json")
ASK = "https://userprofile.mina.mi.com/device_profile/v2/conversation"
IDLE = 45
OPEN = ("呼叫小豆", "小豆你好", "打开豆包", "开始持续对话", "打开助手", "开始聊天")
CLOSE = (
    "小豆再见",
    "退出豆包",
    "关闭豆包",
    "退出聊天",
    "结束持续对话",
    "结束对话",
    "停止对话",
)
PUNCT = " ，,。！？?!、：:"
SOUND = "你好，这是小爱音箱的远程播报测试。"


class WakeRestricted(Exception):
    pass


class Problem(Exception):
    pass


def verify(ok, message):
    if not ok:
        raise Problem(message)


def now_ms():
    return int(time.time() * 1000)


async def harness(question, history, on_event=None):
    async with asyncio.timeout(320 if on_event else 49):
        reader, writer = await asyncio.open_unix_connection(
            "/run/lx06-ai.sock", limit=16 * 1024 * 1024
        )
        try:

            async def send(obj):
                writer.write(json.dumps(obj, ensure_ascii=False).encode() + b"\n")
                await writer.drain()

            await send(
                dict(
                    question=question,
                    voice=bool(on_event),
                    stream=bool(getattr(on_event, "stream", False)),
                )
            )
            while True:
                reply = json.loads(await reader.readline())
                if on_event and any(
                    k in reply for k in ("progress", "ask", "delta", "reset")
                ):
                    speech = await on_event(reply)
                    if "ask" in reply:
                        await send(dict(id=reply["id"], speech=speech))
                    continue
                verify(reply.get("answer"), "DSH 暂时无法应答")
                return reply["answer"]
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()


def select_devices(devices):
    return [
        d for d in devices or [] if d.get("hardware") == "LX06" and d.get("deviceID")
    ]


async def login(session):
    verify(sys.stdin.isatty() and sys.stderr.isatty(), "请在私人交互终端执行 login")
    username = getpass.getpass("小米账号（隐藏输入）：").strip()
    password = getpass.getpass("小米账号密码（不会保存）：")
    verify(username and password, "账号和密码不能为空")

    async def otp(method):
        return getpass.getpass("小米验证码（隐藏输入）：").strip()

    acct = MiAccount(session, username, password, None, otp_callback=otp)
    verify(await acct.login("micoapi"), "小米登录失败，请确认账号、验证码或异地验证")
    devices = select_devices(await MiNAService(acct).device_list())
    verify(devices, "未找到绑定的小爱音箱 Pro LX06")
    for i, d in enumerate(devices, 1):
        print(
            i,
            json.dumps(str(d.get("name", "LX06")), ensure_ascii=False),
            "…" + str(d["deviceID"])[-4:],
        )
    choice = input("输入要绑定的编号，直接回车取消：").strip()
    verify(choice.isdigit() and 1 <= int(choice) <= len(devices), "未绑定")
    d = devices[int(choice) - 1]
    token = {k: acct.token[k] for k in ("deviceId", "userId", "micoapi")}
    did = str(d.get("miotDID") or "")
    if input("是否授权米家接口用于回答后再次唤醒？[y/N] ").lower() == "y":
        if await acct.login("xiaomiio"):
            token["xiaomiio"] = acct.token["xiaomiio"]
            if not did:
                matches = [
                    x
                    for x in await MiIOService(acct).device_list("full")
                    if x.get("model", "").lower().endswith(".lx06")
                ]
                if len(matches) == 1 and len(devices) == 1:
                    did = str(matches[0]["did"])
        if "xiaomiio" not in token or not did:
            print("暂未获得再次唤醒权限，保留单轮对话。")
    binding = dict(token=token, device=d["deviceID"], did=did)
    path = STATE.with_suffix(".new")
    path.write_text(json.dumps(binding))
    path.chmod(0o600)
    path.replace(STATE)
    print("已绑定 LX06。尚未唤醒或播报。请执行 lx06 check。")


def latest(data, device):
    verify(str(data.get("code", 0)) == "0" and "data" in data, "小米对话记录不可用")
    obj = data["data"]
    if isinstance(obj, str):
        obj = json.loads(obj)
    verify(
        isinstance(obj, dict) and isinstance(obj.get("records"), list),
        "无法识别对话记录格式",
    )
    valid = []
    for r in obj["records"]:
        if r.get("deviceId") and str(r["deviceId"]) != str(device):
            continue
        if not r.get("time") or not isinstance(r.get("query"), str):
            continue
        stamp = int(r["time"])
        valid.append((stamp * 1000 if stamp < 10**11 else stamp, r["query"]))
    return max(valid, default=(0, ""))


class ListeningVolume:
    """Temporarily duck the LX06 speaker, never the microphone."""

    MIN = 6

    def __init__(self, speaker, path=Path("/var/lib/lx06/volume/saved.json")):
        self.s = speaker
        self.path = path
        self.until = 0

    async def current(self):
        status = await self.s.mina.player_get_status(self.s.device)
        value = status.get("volume")
        verify(type(value) is int and self.MIN <= value <= 100, "无法读取音量")
        return value

    async def set(self, value):
        await self.s.command(
            "player_set_volume", "mediaplayer", {"volume": value, "media": "app_ios"}
        )

    async def lower(self):
        if self.path.exists():
            return
        async with asyncio.timeout(2):
            old = await self.current()
            if old == self.MIN:
                return
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"device": self.s.device, "volume": old}))
            tmp.replace(self.path)
            self.until = time.monotonic() + 12
            await self.set(self.MIN)

    async def restore(self):
        if not self.path.exists():
            return
        saved = json.loads(self.path.read_text())
        old = saved["volume"]
        if (
            self.s.device == saved["device"]
            and type(old) is int
            and self.MIN < old <= 100
        ):
            async with asyncio.timeout(3):
                # Leave front-panel and app adjustments alone.
                if await self.current() == self.MIN:
                    await self.set(old)
        self.path.unlink(missing_ok=True)
        self.until = 0

    async def recover(self):
        for _ in range(2):
            try:
                await self.restore()
                return
            except Exception as exc:
                print("音量恢复待重试", type(exc).__name__, flush=True)
                await asyncio.sleep(0.3)
        self.until = time.monotonic() + 5


class Speaker:
    def __init__(self, session, binding):
        self.session = session
        self.device = binding["device"]
        self.volume = ListeningVolume(self)
        self.did = binding["did"]
        self.account = BoundAccount(session, "", "", None)
        self.account.token = binding["token"]
        self.mina = MiNAService(self.account)
        self.tts = None
        self.media = None
        # A Mi Home login failure must never invalidate the separate MiNA session.
        miot_account = BoundAccount(session, "", "", None)
        miot_account.token = dict(binding["token"])
        self.miio = MiIOService(miot_account)
        self.can_wake = bool(self.did and "xiaomiio" in self.account.token)

    async def validate(self):
        devices = select_devices(await self.mina.device_list())
        verify(
            any(
                d["deviceID"] == self.device
                and (
                    not d.get("miotDID")
                    or not self.did
                    or str(d["miotDID"]) == self.did
                )
                for d in devices
            ),
            "LX06 绑定不匹配，请重新登录",
        )

        return next(d for d in devices if d["deviceID"] == self.device)

    async def latest(self):
        token = self.account.token
        verify(token, "请重新登录小米")
        cookies = {
            "deviceId": self.device,
            "userId": str(token["userId"]),
            "serviceToken": token["micoapi"][1],
        }
        params = dict(
            source="dialogu", hardware="LX06", timestamp=str(now_ms()), limit="2"
        )
        async with self.session.get(
            ASK, params=params, cookies=cookies, allow_redirects=False
        ) as resp:
            verify(resp.status == 200, "小米记录接口 HTTP " + str(resp.status))
            return latest(await resp.json(content_type=None), self.device)

    async def command(self, method, path, msg):
        response = await self.mina._ubus_request(self.device, method, path, msg)
        data = response.get("data") or {}
        verify(
            response.get("code") == 0
            and isinstance(data, dict)
            and data.get("code", 0) == 0,
            "设备指令失败，请检查在线状态和授权",
        )

    async def say(self, text, prepared=None):
        if self.tts:
            self.retire_media()
            try:
                data = await (
                    prepared if prepared is not None else self.tts.render(text)
                )
                seconds = tuanzi.duration(data)
                name = await self.tts.play(self, data)
                self.media = (name, time.monotonic() + seconds)
                return
            except Exception as exc:
                print("团子未送达，使用系统音色", type(exc).__name__, flush=True)
        await self.native_say(text)

    def retire_media(self):
        if self.media:
            self.tts.discard(self.media[0])
            self.media = None

    async def native_say(self, text):
        try:
            await self.command("text_to_speech", "mibrain", {"text": text})
        except Exception as exc:
            # MiNA 101/3012 means the speaker ROM didn't acknowledge the command.
            # Don't replay on an ambiguous connection failure or while already playing.
            if not re.search(r"code[\x22\x27: ]+3012\b", str(exc)):
                raise
            await asyncio.sleep(1.5)
            status = await self.mina.player_get_status(self.device)
            if not status or status.get("status") not in (0, 1, 2):
                raise
            if status.get("status") == 1:
                return
            print("音箱未应答，重试一次播报", flush=True)
            await self.command("text_to_speech", "mibrain", {"text": text})

    async def pause(self):
        self.retire_media()
        await self.command(
            "player_play_operation",
            "mediaplayer",
            {"action": "pause", "media": "app_ios"},
        )

    async def wake(self):
        verify(self.can_wake, "请先授权米家再次唤醒")
        try:
            code = await self.miio.miot_action(self.did, (5, 3), [])
        except Exception as e:
            if "client withdraw" in str(e) and "-127" in str(e):
                raise WakeRestricted() from None
            raise
        if code == -127:
            raise WakeRestricted()
        verify(code == 0, "重新唤醒失败")

    async def wait_end(self, text, *, continuing=False):
        if self.media:
            name, end = self.media
            try:
                if continuing:
                    # The next URL request adds its own delay. Keep the longer end
                    # guard for final playback and before opening the microphone.
                    await asyncio.sleep(max(0, end - time.monotonic()) + 0.25)
                    return
                await asyncio.sleep(max(0, end - time.monotonic()) + 0.45)
                # The LX06 can keep reporting 1 even after pause. Never wait forever.
                try:
                    async with asyncio.timeout(1.0):
                        state = await self.mina.player_get_status(self.device)
                        if not state or state.get("status") == 1:
                            await asyncio.sleep(0.35)
                except Exception:
                    pass
            finally:
                if self.media and self.media[0] == name:
                    self.retire_media()
            return
        # The player status is not specific to TTS. A short play/stop pulse
        # can belong to the native assistant, so it cannot shorten this wait.
        start = time.monotonic()
        estimate = min(45, 0.6 + len(text) / 4.5)
        await asyncio.sleep(estimate)
        quiet = False
        while time.monotonic() - start < 55:
            try:
                data = await self.mina.player_get_status(self.device)
                status = data.get("status") if isinstance(data, dict) else None
            except Exception:
                status = None
            if type(status) is not int or status not in (0, 1, 2):
                quiet = False
                if time.monotonic() - start >= estimate + 4:
                    raise Problem("无法确认播报结束")
            elif status == 1:
                quiet = False
            elif quiet:
                return
            else:
                quiet = True
            # Keep listening for user interruptions during this guard interval.
            await asyncio.sleep(0.5 if quiet else 0.8)
        raise Problem("播报超时")


def parse_turn(raw):
    q = re.sub(r"^小爱同学[，, ]*", "", raw.strip()).strip(PUNCT)
    if not q:
        return "ignore", ""
    command = re.sub(r"[，,。！？?!、：:\s]+", "", q)
    if command in CLOSE:
        return "close", ""
    if command in OPEN:
        return "open", ""
    call = re.match(r"^呼叫[，, ]*小\s*豆", q)
    if call:
        return "open", q[call.end() :].strip(PUNCT)
    direct = re.match(r"^问[，, ]*(?:小\s*豆|豆包)", q)
    if direct:
        body = q[direct.end() :].strip(PUNCT)
        return ("direct", body) if body else ("ignore", "")
    return "follow", q


def speech_chunks(text):
    result = []
    while len(text) > 160:
        cut = max(text.rfind(c, 80, 160) for c in "。！？；，.?!, ") + 1 or 160
        result.append(text[:cut])
        text = text[cut:]
    result.append(text)
    return result


class VoiceTimeout(Exception):
    pass


def spoken(text):
    return " ".join(re.sub(r"[#*_~" + chr(96) + r"]", "", text).split()).replace(
        "小爱同学", "小爱助手"
    )


class Playback:
    """Consume only the new suffix. Keep at most one MP3 in preparation."""

    def __init__(self, dialog):
        self.dialog = dialog
        self.queue = asyncio.Queue(maxsize=128)
        self.prefix = ""
        self.task = None

    async def cancel(self):
        self.queue = asyncio.Queue(maxsize=128)
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
            await self.dialog.quiet()
        self.prefix = ""

    def push(self, delta):
        self.prefix += delta
        if len(self.prefix) > 12000:
            raise Problem("回答过长")
        for piece in speech_chunks(spoken(delta)):
            if piece:
                self.queue.put_nowait(piece)
        if self.task is None and not self.queue.empty():
            self.task = asyncio.create_task(self.play())

    async def finish(self, text):
        if not text.startswith(self.prefix):
            await self.cancel()
            self.queue = asyncio.Queue(maxsize=128)
        self.push(text[len(self.prefix) :])
        if not self.task:
            raise Problem("空回复")
        self.queue.put_nowait(None)
        last = await self.task
        self.task = None
        return last

    async def play(self):
        last = None
        d = self.dialog
        while (piece := await self.queue.get()) is not None:
            prepared = asyncio.create_task(d.s.tts.render(piece))
            try:
                if last:
                    await d.s.wait_end(last, continuing=True)
                else:
                    await d.quiet()
                    if d.volume:
                        await d.volume.recover()
                await d.s.say(piece, prepared)
                d.thinking = False
                last = piece
            finally:
                prepared.cancel()
                await asyncio.gather(prepared, return_exceptions=True)
        return last


class Dialog:
    def __init__(self, speaker, ask=harness):
        self.s = speaker
        self.ask = ask
        self.volume = getattr(speaker, "volume", None)
        self.history = deque(maxlen=4)
        self.deadline = 0
        self.manual = False
        self.thinking = False
        self.since = now_ms()
        self.choice = None
        self.after_prompt = 0

    def stop(self):
        self.deadline = 0
        self.history.clear()
        self.manual = False

    def receive(self, stamp, raw):
        if stamp <= self.since or not -3000 <= now_ms() - stamp <= 20000:
            return None
        self.since = stamp
        kind, q = parse_turn(raw)
        if self.choice is not None and kind == "follow":
            if not self.choice.done() and stamp >= self.after_prompt:
                self.choice.set_result(q)
            return None
        if self.thinking and kind == "close":
            return kind, q
        if time.monotonic() >= self.deadline and not self.thinking:
            self.stop()
        if kind == "follow" and self.thinking:
            # Only an explicit assistant command may replace a pending answer.
            return None
        if kind == "ignore" or (not self.deadline and kind in ("follow", "close")):
            return None
        if kind == "follow" and re.fullmatch(r"(小豆[，,。 ]*){1,2}", q):
            return "open", ""
        return kind, q

    async def handle(self, stamp, raw):
        turn = self.receive(stamp, raw)
        if turn:
            await self.respond(*turn)

    async def quiet(self):
        with suppress(Exception):
            async with asyncio.timeout(0.9):
                await self.s.pause()

    async def intercept(self):
        # The native assistant may start speaking *after* the cloud record arrives.
        for delay in (0, 0.28, 0.55):
            await asyncio.sleep(delay)
            await self.quiet()

    async def speak(self, text):
        await self.quiet()
        if self.volume:
            await self.volume.recover()
        # The speaker takes short TTS frames. Keep the entire answer.
        # Do not speak the device wake phrase verbatim. Leave all inputs alone.
        chunks = speech_chunks(text.replace("小爱同学", "小爱助手"))
        if getattr(self.s, "tts", None) and len(chunks[0]) > 54:
            first = chunks[0]
            cut = next(
                (
                    i + 1
                    for i, ch in enumerate(first[:54])
                    if i >= 14 and ch in "。！？；，.?!,"
                ),
                54,
            )
            chunks = [first[:cut]] + speech_chunks(first[cut:] + "".join(chunks[1:]))
        if getattr(self.s, "tts", None) and len(chunks) > 1:
            # Hold at most one future chunk. Cancellation never starts another URL.
            await self.s.say(chunks[0])
            for previous, chunk in zip(chunks, chunks[1:]):
                prepared = asyncio.create_task(self.s.tts.render(chunk))
                try:
                    await self.s.wait_end(previous, continuing=True)
                    await self.s.say(chunk, prepared)
                finally:
                    prepared.cancel()
                    await asyncio.gather(prepared, return_exceptions=True)
            return chunks[-1]
        for chunk in chunks[:-1]:
            await self.s.say(chunk)
            await self.s.wait_end(chunk)
        await self.s.say(chunks[-1])
        return chunks[-1]

    async def play_event(self, event):
        if "progress" in event:
            try:
                async with asyncio.timeout(10):
                    last = await self.speak(event["progress"])
                    await self.s.wait_end(last)
                    print("进度已播报", flush=True)
            except Exception as exc:
                print("进度播报失败", type(exc).__name__, flush=True)
            return
        last = await self.speak(event["ask"])
        await self.s.wait_end(last)
        self.after_prompt = now_ms()
        self.choice = asyncio.get_running_loop().create_future()
        try:
            if self.s.can_wake and not self.manual:
                try:
                    if self.volume:
                        await self.volume.lower()
                    await self.s.wake()
                except Exception:
                    if self.volume:
                        await self.volume.recover()
                    await self.s.say("请先唤醒音箱，再说你的选择。")
            try:
                speech = await asyncio.wait_for(self.choice, 30)
            except TimeoutError:
                raise VoiceTimeout() from None
            await self.quiet()
            return speech
        finally:
            self.choice = None
            if self.volume:
                await self.volume.recover()

    async def respond(self, kind, q):
        if kind == "close":
            self.stop()
            await self.speak("好的，已结束对话。")
            return
        if kind == "open":
            self.stop()
        if self.deadline or (kind == "open" and self.s.can_wake):
            # 0 = inactive, infinity = active without an idle timer. Keep this
            # true through generation, every TTS chunk and the wake request.
            self.deadline = float("inf")
        try:
            await self.reply(kind, q)
        finally:
            if self.deadline:
                self.deadline = time.monotonic() + IDLE

    async def reply(self, kind, q):
        last_chunk = None
        if getattr(self.s, "tts", None) and getattr(self.s.tts, "link", None):
            self.s.tts.link.warm()
        if kind == "open" and not q:
            text = (
                "小豆在，请说。"
                if self.deadline
                else "我是小豆，请说问小豆，再加上你的问题。"
            )
        else:
            try:
                started = time.monotonic()
                self.thinking = True
                intercept = asyncio.create_task(self.intercept())
                try:
                    if self.ask is harness and not isinstance(self.s, Simulation):
                        live = Playback(self) if getattr(self.s, "tts", None) else None

                        async def event(reply):
                            await cancel_reply(intercept)
                            if live:
                                if reply.get("reset"):
                                    await live.cancel()
                                    self.thinking = True
                                    return
                                if "delta" in reply:
                                    live.push(reply["delta"])
                                    return
                                if reply.get("progress") and live.task:
                                    return
                                if "ask" in reply:
                                    await live.cancel()
                            return await self.play_event(reply)

                        event.stream = bool(live)
                        try:
                            text = await self.ask(q, self.history, event)
                            await cancel_reply(intercept)
                            if live:
                                print(
                                    "模型应答耗时",
                                    round(time.monotonic() - started, 2),
                                    flush=True,
                                )
                                last_chunk = await live.finish(text)
                        finally:
                            if live and live.task:
                                await live.cancel()
                    else:
                        text = await self.ask(q, self.history)
                finally:
                    self.thinking = False
                    await cancel_reply(intercept)
                if not last_chunk:
                    print(
                        "模型应答耗时", round(time.monotonic() - started, 1), flush=True
                    )
                text = " ".join(re.sub(r"[#*_~" + chr(96) + r"]", "", text).split())
                verify(text, "空回复")
            except VoiceTimeout:
                self.stop()
                await self.speak("没有听到你的选择，本次先取消了。")
                return
            except Exception as exc:
                self.stop()
                print("模型不可用", type(exc).__name__, flush=True)
                await self.speak("刚才没有连接上，请稍后再试。")
                return
        if not last_chunk:
            last_chunk = await self.speak(text)
        if self.deadline and q:
            self.history.append([q, text])
        print("播报已下发", kind, flush=True)
        if self.deadline:
            try:
                await self.s.wait_end(last_chunk)
                if self.manual:
                    return
                if self.volume:
                    try:
                        await self.volume.lower()
                    except Exception:
                        await self.volume.recover()
                await self.s.wake()
                print("已请求下一轮唤醒", flush=True)
            except WakeRestricted:
                if self.volume:
                    await self.volume.recover()
                self.manual = True
                print("米家返回 -127，本轮改为手动唤醒", flush=True)
                hint = "自动唤醒暂时不可用，请先唤醒音箱再提问。"
                await self.s.say(hint)
                await self.s.wait_end(hint)
            except Exception as exc:
                if self.volume:
                    await self.volume.recover()
                self.manual = True
                print("改为手动唤醒", type(exc).__name__, flush=True)


def notify(message):
    name = os.getenv("NOTIFY_SOCKET")
    if name:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.settimeout(1)
            sock.sendto(
                message.encode(),
                name.replace("@", chr(0), 1) if name.startswith("@") else name,
            )


async def deliver(dialog, turn):
    try:
        await dialog.respond(*turn)
    except Exception as exc:
        dialog.stop()
        print("设备执行失败", type(exc).__name__, flush=True)


async def cancel_reply(task):
    if task is not None:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


async def listen(s, interval=1.5):
    dialog = Dialog(s)
    if dialog.volume:
        await dialog.volume.recover()
    dialog.since = max((await s.latest())[0], now_ms())
    failures = 0
    pending = None
    notify("READY=1\nSTATUS=已连接小米云，等待小豆口令")
    print("LX06 监听已开启", flush=True)
    try:
        while True:
            await asyncio.sleep(
                min(interval, 0.32)
                if dialog.deadline or dialog.choice is not None
                else interval
            )
            if pending is None or pending.done():
                if (
                    dialog.volume
                    and dialog.volume.path.exists()
                    and (time.monotonic() >= dialog.volume.until or not dialog.deadline)
                ):
                    await dialog.volume.recover()
            if (
                (pending is None or pending.done())
                and dialog.deadline
                and time.monotonic() >= dialog.deadline
            ):
                dialog.stop()
            try:
                record = await s.latest()
            except Exception as exc:
                failures += 1
                print("接口读取异常", type(exc).__name__, failures, flush=True)
                notify("WATCHDOG=1\nSTATUS=小米云读取失败，等待重连")
                if failures >= 5:
                    raise Problem("连续读取失败，等待服务自动重启")
                await asyncio.sleep(2**failures)
                continue
            failures = 0
            notify("WATCHDOG=1\nSTATUS=最近成功轮询 " + time.strftime("%H:%M:%S"))
            turn = dialog.receive(*record)
            if turn:
                # A new user turn supersedes unfinished speech. Never queue old answers.
                await cancel_reply(pending)
                print("收到口令", turn[0], flush=True)
                pending = asyncio.create_task(deliver(dialog, turn))
    finally:
        await cancel_reply(pending)
        if dialog.volume:
            await dialog.volume.recover()


class Simulation:
    can_wake = True

    def __init__(self):
        self.out = []

    async def pause(self):
        pass

    async def wait_end(self, text):
        pass

    async def say(self, text):
        self.out.append(text)

    async def wake(self):
        self.out.append("[模拟重新唤醒]")


async def simulate():
    fake = Simulation()
    d = Dialog(fake)
    for q in [
        "小爱同学，呼叫小豆。",
        "请记住我的测试代号是蓝莓七号，只重复代号。",
        "刚才的代号是什么？",
        "小豆再见",
    ]:
        stamp = max(now_ms(), d.since + 1)
        t = time.monotonic()
        n = len(fake.out)
        await d.handle(stamp, q)
        events = fake.out[n:]
        print(q, events, round(time.monotonic() - t, 2), flush=True)
        verify(events and not any("没有连接上" in x for x in events), "模拟失败")


async def main(cmd):
    if cmd == "simulate":
        return await simulate()
    if cmd == "status":
        print("已绑定 LX06" if STATE.exists() else "尚未授权小米")
        return
    async with ClientSession(
        timeout=ClientTimeout(total=12), trust_env=False
    ) as session:
        if cmd == "login":
            return await login(session)
        verify(STATE.exists(), "尚未绑定，请在私人终端执行 lx06 login")
        s = Speaker(session, json.loads(STATE.read_text()))
        if cmd == "restore":
            return await s.volume.recover()
        device = await s.validate()
        if cmd == "check":
            await s.latest()
            print(
                "LX06",
                device.get("romVersion", "未知版本"),
                device.get("presence", "未知状态"),
                "记录接口正常。已绑定米家唤醒服务"
                if s.can_wake
                else "记录接口正常。无唤醒凭据",
            )
        elif cmd == "listen":
            media = tuanzi.configured()
            if media:
                async with media:
                    s.tts = media
                    print("小豆音色已加载", tuanzi.VOICE, flush=True)
                    await listen(s)
            else:
                await listen(s)
        elif cmd == "test":
            await s.say(SOUND)
        elif cmd == "pause":
            await s.pause()
        elif cmd == "wake":
            await s.wake()
        else:
            raise Problem("未知操作")


if __name__ == "__main__":
    os.umask(0o077)
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(main(sys.argv[1]))
    except WakeRestricted:
        sys.exit("米家暂时拒绝唤醒（-127），请手动唤醒。")
    except Problem as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit(
            "操作未完成，错误类型 " + type(exc).__name__ + "。请检查网络或重新授权。"
        )
