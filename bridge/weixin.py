"""Personal ClawBot text adapter. Only direct messages from the QR owner enter DSH."""
import base64
import getpass
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import time
from urllib.parse import urlencode, urlparse
from urllib.request import build_opener, HTTPRedirectHandler, Request

ORIGIN = "https://ilinkai.weixin.qq.com"
STATE = Path("account.json")
QR = Path("login-url")
CODE = Path("/run/speaker-wx-pair/code")
AGENT = "/run/speaker-wx-agent.sock"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def origin(url):
    u = urlparse(url)
    if (u.scheme != "https" or not (u.hostname or "").endswith(".weixin.qq.com")
            or u.username or u.password or u.port not in (None, 443)):
        raise ValueError("Untrusted iLink URL")
    return "https://" + u.hostname


def api(base, endpoint, *, body=None, token=None, params=None):
    # iLink channel headers and wire format used by Tencent openclaw-weixin 2.4.10.
    url = origin(base) + "/ilink/bot/" + endpoint
    if params:
        url += "?" + urlencode(params)
    headers = {"iLink-App-Id": "bot", "iLink-App-ClientVersion": str(0x02040A)}
    data = None
    if body is not None:
        headers.update({"Content-Type": "application/json", "AuthorizationType": "ilink_bot_token",
                        "X-WECHAT-UIN": base64.b64encode(str(secrets.randbits(32)).encode()).decode()})
        if token:
            headers["Authorization"] = "Bearer " + token
            body["base_info"] = {"channel_version": "2.4.10", "bot_agent": "DSH-Speaker/1.0"}
        data = json.dumps(body, ensure_ascii=False).encode()
    req = Request(url, data=data, headers=headers)
    with build_opener(NoRedirect()).open(req, timeout=42) as r:
        obj = json.loads(r.read(2**21))
    if obj.get("errcode") == -14 or obj.get("ret") == -14:
        raise SystemExit("ClawBot session expired. Re-pair required.")
    if obj.get("ret") or obj.get("errcode"):
        raise ValueError("iLink request failed")
    return obj


def save(account):
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(account))
    os.replace(temp, STATE)


def login():
    if STATE.exists():
        raise SystemExit("Already paired. Refusing to overwrite.")
    start = api(ORIGIN, "get_bot_qrcode", params={"bot_type": "3"}, body={"local_token_list": []})
    QR.write_text(start["qrcode_img_content"])
    print("QR ready", flush=True)
    base, code = ORIGIN, None
    until = time.monotonic() + 450
    try:
        while time.monotonic() < until:
            params = {"qrcode": start["qrcode"]}
            if code:
                params["verify_code"] = code
            try:
                r = api(base, "get_qrcode_status", params=params)
            except OSError:
                time.sleep(2)
                continue
            status = r.get("status")
            if status == "confirmed":
                if not all(r.get(k) for k in ("ilink_user_id", "ilink_bot_id", "bot_token")):
                    raise ValueError("Missing owner or bot identity")
                save(dict(owner=r["ilink_user_id"], token=r["bot_token"], bot=r["ilink_bot_id"],
                          base=origin(r.get("baseurl") or base), paired=int(time.time()*1000),
                          cursor="", seen=[], session=None))
                print("Paired", flush=True)
                return
            if status == "scaned_but_redirect":
                base = origin("https://" + r["redirect_host"])
            elif status == "need_verifycode":
                print("Phone confirmation code required", flush=True)
                if sys.stdin.isatty():
                    code = getpass.getpass("Code shown in Weixin: ")
                else:
                    while not CODE.exists() and time.monotonic() < until:
                        time.sleep(1)
                    code = CODE.read_text().strip()
                    CODE.unlink()
                if not code.isascii() or not code.isdigit() or len(code) > 12:
                    raise ValueError("Invalid code")
                continue
            elif status not in ("wait", "scaned"):
                raise SystemExit("QR expired, blocked or already linked. Restart pairing.")
            time.sleep(1)
        raise SystemExit("Pairing timed out.")
    finally:
        QR.unlink(missing_ok=True)


def agent(text, session):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(170)
        conn.connect(AGENT)
        conn.sendall(json.dumps({"text": text, "session": session}, ensure_ascii=False).encode() + b"\n")
        conn.shutdown(socket.SHUT_WR)
        reply = json.loads(conn.makefile("rb").readline(2**20))
        if not reply.get("answer"):
            raise ValueError("Harness unavailable")
        return reply["session"], reply["answer"]


def accepted(a, msg):
    if (msg.get("from_user_id") != a["owner"] or msg.get("group_id")
            or msg.get("message_type") != 1 or not msg.get("context_token")
            or not msg.get("message_id") or str(msg["message_id"]) in a["seen"]
            or msg.get("message_state", 2) != 2):
        return None
    created = msg.get("create_time_ms", 0)
    if created < a["paired"] or abs(time.time()*1000 - created) > 180000:
        return None
    texts = [item.get("text_item", {}).get("text", "") for item in msg.get("item_list", [])
             if item.get("type") == 1]
    text = "\n".join(texts).strip()
    return text if 1 <= len(text) <= 4000 else None


def handle(a, msg):
    text = accepted(a, msg)
    if not text:
        return
    # Save before execution. A repeated delivery must not repeat a physical action.
    a["seen"] = (a["seen"] + [str(msg["message_id"])])[-256:]
    save(a)
    if text == "/new":
        a["session"], answer = None, "已开始新对话。"
    else:
        try:
            a["session"], answer = agent(text, a["session"])
        except (OSError, ValueError, KeyError):
            answer = "助手未能返回结果。操作状态未知，请先核实结果。可发送 /new 开始新对话。"
    save(a)
    response = dict(from_user_id="", to_user_id=a["owner"], client_id="dsh-" + secrets.token_hex(16),
                    message_type=2, message_state=2, context_token=msg["context_token"],
                    item_list=[{"type": 1, "text_item": {"text": answer[:1600]}}])
    if msg.get("run_id"):
        response["run_id"] = msg["run_id"]
    api(a["base"], "sendmessage", token=a["token"], body={"msg": response})
    print("Owner message answered", flush=True)


def poll():
    a = json.loads(STATE.read_text())
    delay = 2
    while True:
        try:
            packet = api(a["base"], "getupdates", token=a["token"], body={"get_updates_buf": a["cursor"]})
            for msg in packet.get("msgs") or []:
                handle(a, msg)
            cursor = packet.get("get_updates_buf")
            if cursor and cursor != a["cursor"]:
                a["cursor"] = cursor
                save(a)
            delay = 2
            time.sleep(0.5)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print("iLink error:", type(exc).__name__, flush=True)
            time.sleep(delay)
            delay = min(60, delay * 2)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        if sys.argv[1:] == ["login"]:
            login()
        elif not sys.argv[1:]:
            poll()
        else:
            raise SystemExit("Use login to pair or no arguments to poll")
    except Exception as exc:
        raise SystemExit("Channel failed: " + type(exc).__name__) from None
