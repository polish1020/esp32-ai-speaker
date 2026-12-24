"""USB provisioning and pinned HTTPS client. Requires Python 3.10 or newer."""

import argparse
import getpass
import hashlib
import hmac
import http.client
import ipaddress
import json
import re
import secrets
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"


def setup(port):
    ssid = input("2.4 GHz Wi-Fi SSID: ")
    password = getpass.getpass("Wi-Fi password: ")
    key = getpass.getpass(
        "Volcengine X-Api-Key (blank disables direct Seeduplex): "
    ).strip()
    if not (
        1 <= len(ssid.encode()) <= 32
        and 8 <= len(password.encode()) <= 63
        and len(key.encode()) < 192
    ):
        raise ValueError("Check the SSID, password and API key lengths.")
    cert = (LOCAL / "device.crt").read_text()
    private = (LOCAL / "device.key").read_text()
    if len(cert.encode()) >= 896 or len(private.encode()) >= 384:
        raise ValueError("LAN identity exceeds the device PEM limits. Use named-curve P-256.")
    token = (LOCAL / "token").read_text().strip()
    ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(
        LOCAL / "device.crt", LOCAL / "device.key"
    )
    line = json.dumps(
        {
            "ssid": ssid,
            "password": password,
            "key": key,
            "cert": cert,
            "private": private,
            "token": token,
        },
        ensure_ascii=False,
    ).encode()
    provision(port, line)


def pair(port, host, clear, voice=False, ops=False):
    host = "" if clear else host.strip().lower()
    if not clear and not re.fullmatch(r"[a-z0-9.-]{1,119}", host):
        raise ValueError("Pass --host with the server hostname only.")
    if ops:
        public = "" if clear else input("OTA signing public key (DER hex): ").strip()
        if not clear and not re.fullmatch(
            r"3059301306072a8648ce3d020106082a8648ce3d03010703420004[0-9a-f]{128}",
            public,
        ):
            raise ValueError("Expected a P-256 signing public key")
    key = (
        ""
        if clear
        else getpass.getpass(
            "Ops token (64 hex): "
            if ops
            else "Voice token (64 hex): "
            if voice
            else "Device token (64 hex): "
        ).strip()
    )
    if not clear and not re.fullmatch(r"[0-9a-f]{64}", key):
        raise ValueError("Expected a hostname and 64 lowercase hex digits.")
    fields = (
        {"voicehost": host, "voicekey": key}
        if voice
        else {"toolhost": host, "toolkey": key}
    )
    if ops:
        fields = {"opshost": host, "opskey": key, "opspub": public}
    provision(port, json.dumps(fields).encode())


def setup_local(port, clear, volatile):
    model = key = ""
    if not clear:
        if not volatile:
            print("设备 NVS 未加密，请使用专用限额密钥。")
        model = input("Agent Plan 模型名 [deepseek-v4.1-flash]: ").strip() or "deepseek-v4.1-flash"
        key = getpass.getpass("Agent Plan API Key: ").strip()
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,95}", model) or not re.fullmatch(
            r"[A-Za-z0-9._-]{16,191}", key
        ):
            raise ValueError("Check model and Agent Plan key.")
    provision(port, json.dumps(dict(local_model=model, local_plan=key, volatile=volatile)).encode())


def provision(port, line):
    import serial

    with serial.Serial(port, 115200, timeout=0.3, write_timeout=3) as dev:
        time.sleep(1)
        dev.reset_input_buffer()
        dev.write(b"\n" + line + b"\n")
        dev.flush()
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            message = dev.readline()
            if b"LOCAL_READY" in message:
                print("Ready for this boot only.")
                return
            if b"SETUP_OK" in message:
                print("Saved. Check the router or USB network log for the IP address after reboot.")
                return
            if b"SETUP_ERROR" in message:
                raise ValueError("Device rejected settings.")
    raise TimeoutError(
        "No USB reply. Check the port and close any serial monitor first."
    )


def valid_command(command):
    if command in ("stop", "doubao", "agent", "local", "tone", "confirm"):
        return True
    if re.fullmatch(r"voice=[0-8]|face=[0-3]|guard=[01]|diagnostics=[01]", command):
        return True
    match = re.fullmatch(r"(brightness|volume)=([0-9]{1,3})", command)
    return bool(
        match and (5 if match[1] == "brightness" else 0) <= int(match[2]) <= 100
    )


def check_image(data):
    if not (
        1024 <= len(data) <= 5 * 1024 * 1024
        and data[0] == 0xE9
        and data[12:14] == b"\x09\x00"
        and data[32:36] == b"\x32\x54\xcd\xab"
        and data[80:112].split(b"\0")[0] == b"ai_speaker"
    ):
        raise ValueError(
            "Expected an ESP32-S3 ai_speaker application image, not a merged image."
        )


class Speaker:
    def __init__(self, host):
        self.host = str(ipaddress.IPv4Address(host))
        self.cert = ssl.PEM_cert_to_DER_cert((LOCAL / "device.crt").read_text())
        self.token = (LOCAL / "token").read_text().strip()
        self.lock = threading.Lock()

    def request(self, path, data=None):
        # Pin the exact per-device certificate before sending any token or data.
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with self.lock:
            conn = http.client.HTTPSConnection(
                self.host, context=ctx, timeout=90 if path == "ota" else 8
            )
            try:
                conn.connect()
                conn.auto_open = False
                if not hmac.compare_digest(
                    self.cert, conn.sock.getpeercert(binary_form=True)
                ):
                    raise ValueError(
                        "Wrong device certificate. Verify IP and .local identity."
                    )
                headers = {
                    "Authorization": "Bearer " + self.token,
                    "Connection": "close",
                }
                if path == "ota":
                    check_image(data)
                    headers["X-SHA256"] = hashlib.sha256(data).hexdigest()
                conn.request(
                    "GET" if data is None else "POST", "/api/" + path, data, headers
                )
                resp = conn.getresponse()
                limit = 16384 if path == "diagnostics" else 8192
                raw = resp.read(limit + 1)
                if len(raw) > limit:
                    raise ValueError("Oversized response")
                text = raw.decode()
                if resp.status != 200:
                    raise ValueError(f"{resp.status}: {text}")
                return text
            finally:
                conn.close()


def panel(device, port):
    html = (ROOT / "tools" / "panel.html").read_bytes()
    base = "/" + secrets.token_urlsafe(24) + "/"
    origin = f"http://127.0.0.1:{port}"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, body, mime):
            self.send_response(200)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; connect-src 'self'; "
                "style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Host") != origin[7:]:
                return self.send_error(403)
            if self.path == base:
                return self.send(html, "text/html")
            if self.path in (base + "status", base + "diagnostics"):
                try:
                    return self.send(
                        device.request(self.path[len(base):]).encode(), "application/json"
                    )
                except (OSError, ValueError, http.client.HTTPException):
                    return self.send_error(502)
            self.send_error(404)

        def do_POST(self):
            if (
                self.headers.get("Host") != origin[7:]
                or self.headers.get("Origin") != origin
                or self.path != base + "control"
            ):
                return self.send_error(403)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 64:
                    return self.send_error(400)
                cmd = self.rfile.read(length).decode("ascii")
                if not valid_command(cmd):
                    return self.send_error(400)
                self.send(
                    device.request("control", cmd.encode()).encode(), "text/plain"
                )
            except (OSError, ValueError, http.client.HTTPException):
                self.send_error(502)

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as srv:
        print(origin + base, flush=True)
        srv.serve_forever()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("setup").add_argument("port")
    local = sub.add_parser("setup-local")
    local.add_argument("port")
    flags = local.add_mutually_exclusive_group()
    flags.add_argument("--clear", action="store_true")
    flags.add_argument("--volatile", action="store_true")
    pairing = sub.add_parser("pair")
    mode = pairing.add_mutually_exclusive_group()
    mode.add_argument("--ops", action="store_true", help="Pair remote logs and OTA")
    mode.add_argument(
        "--voice", action="store_true", help="Pair the separate DSH voice endpoint"
    )
    pairing.add_argument("port")
    pairing.add_argument("--host", default="")
    pairing.add_argument("--clear", action="store_true")
    for cmd in ("status", "diagnostics", "control", "ota", "panel"):
        subpar = sub.add_parser(cmd)
        subpar.add_argument("ip")
        if cmd == "control":
            subpar.add_argument("command")
        if cmd == "ota":
            subpar.add_argument("--image", type=Path, help="Prebuilt BOX application file")
            subpar.add_argument("--sha256", help="Expected digest of the prebuilt file")
        if cmd == "panel":
            subpar.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if args.action == "setup":
        return setup(args.port)
    if args.action == "setup-local":
        return setup_local(args.port, args.clear, args.volatile)
    if args.action == "pair":
        return pair(args.port, args.host, args.clear, args.voice, args.ops)
    dev = Speaker(args.ip)
    if args.action == "panel":
        return panel(dev, args.port)
    if args.action == "diagnostics":
        print(json.dumps(json.loads(dev.request("diagnostics"))))
        return
    status = json.loads(dev.request("status"))
    if args.action == "status":
        print(json.dumps(status, indent=2))
    elif args.action == "control":
        if not valid_command(args.command):
            parser.error(
                "Expected tone, stop, doubao, agent, local, confirm, face=0..3, guard=0..1, "
                "voice=0..8, volume=0..100 or brightness=5..100"
            )
        print(dev.request("control", args.command.encode()))
    elif args.action == "ota":
        if status["state"] != "Idle" or status["pending"]:
            parser.error("Stop voice and confirm the previous firmware first.")
        if args.image is not None:
            if status.get("board") != "1.85C-BOX-V2":
                parser.error("Unexpected target board")
            if not re.fullmatch(r"[0-9a-f]{64}", args.sha256 or ""):
                parser.error("Provide the SHA-256 from the trusted build record")
            data = args.image.read_bytes()
            if hashlib.sha256(data).hexdigest() != args.sha256:
                parser.error("Wrong prebuilt image digest")
            new = data[48:80].split(b"\0")[0].decode("ascii")
            old = status.get("version", "")
            if not all(re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4}){2}", v) for v in (old, new)):
                parser.error("Invalid firmware version")
            if tuple(map(int, new.split("."))) <= tuple(map(int, old.split("."))):
                parser.error("The prebuilt version must be newer than the running firmware")
        else:
            if args.sha256 is not None:
                parser.error("Use --sha256 together with --image")
            data = (ROOT / "build" / "ai_speaker.bin").read_bytes()
        check_image(data)
        if b"BOX-V2-OPS-1" not in data or re.search(
            rb"-----BEGIN [ A-Z]*PRIVATE KEY-----\s+[A-Za-z0-9+/]{16}", data
        ):
            parser.error("Expected a V2 app with USB-provisioned credentials.")
        print(dev.request("ota", data))
        print("Check the new slot, sound and mic. Confirm within 180 seconds with:")
        print(f"python tools/speaker.py control {dev.host} confirm")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise SystemExit(str(exc)) from None
