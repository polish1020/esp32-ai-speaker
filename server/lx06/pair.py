"""Interactive Xiaomi QR authorization. Never start playback or a listener."""

import asyncio, time, json, os, logging
from urllib.parse import urlsplit
import aiohttp
from miservice.miaccount import UA_LOGIN, parse_resp, get_random
from miservice import MiNAService, MiIOService
from account import BoundAccount
from speaker import STATE, select_devices, Speaker

PUBLIC = STATE.with_name("pair.json")
BASE = "https://account.xiaomi.com"


def allowed(url, suffix):
    p = urlsplit(url)
    if p.scheme != "https" or not (
        p.hostname == suffix or p.hostname.endswith("." + suffix)
    ):
        raise ValueError("host")
    return url


async def save(session, data, dev):
    stage = "ticket"
    try:
        account = BoundAccount(session, "", "", None)
        account.token = {"deviceId": dev, "userId": str(data["userId"])}

        async def ticket(sid, item):
            url = allowed(item["location"], "mi.com")
            if "nonce" in item:
                value = await account._securityTokenService(
                    url, item["nonce"], item["ssecurity"]
                )
            else:
                async with session.get(url) as r:
                    value = r.cookies["serviceToken"].value
            account.token[sid] = [item["ssecurity"], value]

        await ticket("micoapi", data)
        stage = "devices"
        found = select_devices(await MiNAService(account).device_list())
        if len(found) != 1:
            print("matched LX06 count", len(found))
            return
        d = found[0]
        did = str(d.get("miotDID") or "")
        stage = "optional-wakeup"
        if data.get("passToken"):
            account.token["passToken"] = data["passToken"]
            try:
                info = await account._serviceLogin(
                    "serviceLogin?sid=xiaomiio&_json=true"
                )
                if info.get("code") == 0:
                    await ticket("xiaomiio", info)
                    if not did:
                        matches = [
                            x
                            for x in await MiIOService(account).device_list("full")
                            if x.get("model", "").lower().endswith(".lx06")
                        ]
                        if len(matches) == 1:
                            did = str(matches[0]["did"])
            except Exception as exc:
                print("wakeup authorization skipped", type(exc).__name__)
            finally:
                account.token.pop("passToken", None)
        stage = "binding"
        binding = dict(token=account.token, device=d["deviceID"], did=did)
        temp = STATE.with_suffix(".tmp")
        temp.write_text(json.dumps(binding))
        temp.chmod(0o600)
        temp.replace(STATE)
        s = Speaker(session, binding)
        print("LX06 bound; wake token:", s.can_wake)
        stage = "history-check"
        await s.latest()
        print("conversation endpoint ok")
    except Exception as exc:
        print(stage, "failed", type(exc).__name__)


async def main():
    if STATE.exists():
        print("already bound")
        return
    dev = get_random(16).upper()
    async with aiohttp.ClientSession(
        headers={"User-Agent": UA_LOGIN}, timeout=aiohttp.ClientTimeout(total=20)
    ) as s:
        async with s.get(
            BASE + "/pass/serviceLogin",
            params={"sid": "micoapi", "_json": "true"},
            cookies={"deviceId": dev, "sdkVersion": "3.9"},
        ) as r:
            base = parse_resp(await r.read())
        params = dict(
            sid="micoapi",
            _qrsize="420",
            qs=base["qs"],
            callback=base["callback"],
            _hasLogo="false",
            serviceParam=base.get("serviceParam") or "",
            _locale="zh_CN",
            _dc=str(int(time.time() * 1000)),
        )
        async with s.get(BASE + "/longPolling/loginUrl", params=params) as r:
            q = parse_resp(await r.read())
        public = {k: allowed(q[k], "account.xiaomi.com") for k in ("loginUrl", "qr")}
        lp = allowed(q["lp"], "account.xiaomi.com")
        async with s.get(public["qr"]) as r:
            if not r.content_type.startswith("image/"):
                raise ValueError("qr")
            await r.read()
        end = time.monotonic() + min(int(q["timeout"]), 300)
        PUBLIC.write_text(json.dumps(public))
        print("waiting for scan")
        while time.monotonic() < end:
            try:
                async with s.get(lp, timeout=aiohttp.ClientTimeout(total=32)) as r:
                    if r.status != 200:
                        print("login http", r.status)
                        return
                    data = parse_resp(await r.read())
            except (TimeoutError, aiohttp.ClientConnectionError):
                await asyncio.sleep(1)
                continue
            if "userId" in data and "location" in data:
                PUBLIC.unlink(missing_ok=True)
                print("scan confirmed")
                await save(s, data, dev)
                return
            print("login incomplete", str(data.get("code", ""))[:6])
            return
        print("expired")


if __name__ == "__main__":
    os.umask(0o077)
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(main())
    except Exception as exc:
        print("QR unavailable", type(exc).__name__)
    finally:
        PUBLIC.unlink(missing_ok=True)
