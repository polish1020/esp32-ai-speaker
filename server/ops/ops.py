"""Single BOX V2. Only the device endpoints listen on loopback. Admin uses SSH."""

import argparse
import json
import os
import re
import secrets
import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

CONFIG = Path("/etc/speaker-ops")
DATA = Path("/var/lib/speaker-ops")
PREFIX = "/speaker/ops/v1/"
BOARD = "box-v2-16m-v1"
VERSION = r"(?:0|[1-9][0-9]{0,3})(?:\.(?:0|[1-9][0-9]{0,3})){2}"
DIGEST = r"[a-f0-9]{64}"
EVENTS = (
    "boot",
    "online",
    "offline",
    "wake",
    "stop",
    "error",
    "audio_ready",
    "listening",
    "speaking",
    "idle",
    "working",
    "download",
    "rejected",
    "download_failed",
    "installed",
    "trial",
    "confirmed",
    "rollback",
    "busy",
    "verify_failed",
    "flash_failed",
    "timeout",
)
LIMIT = 5 * 1024 * 1024


def version(value):
    if not isinstance(value, str) or not re.fullmatch(VERSION, value):
        raise ValueError("Expected numeric x.y.z")
    return tuple(map(int, value.split(".")))


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
        os.fchmod(f.fileno(), 0o640)
    os.replace(f.name, path)


def openssl(*args, data=b""):
    return subprocess.run(
        ["openssl", *args], input=data, stdout=subprocess.PIPE, check=True
    ).stdout


def init():
    if not (CONFIG / "sign.pem").exists():
        subprocess.run(
            [
                "openssl",
                "genpkey",
                "-algorithm",
                "EC",
                "-pkeyopt",
                "ec_paramgen_curve:P-256",
                "-pkeyopt",
                "ec_param_enc:named_curve",
                "-out",
                CONFIG / "sign.pem",
            ],
            check=True,
        )
        (CONFIG / "sign.pem").chmod(0o600)
    if not (CONFIG / "device").exists():
        atomic(CONFIG / "device", secrets.token_hex(32).encode())


def canonical(m):
    return f"{BOARD} {m['version']} {m['size']} {m['sha']} {m['expires']}".encode()


def package(image):
    if not (
        1024 <= len(image) <= LIMIT
        and image[0] == 0xE9
        and image[12:14] == b"\x09\x00"
        and image[32:36] == bytes.fromhex("3254cdab")
        and image[80:112].split(b"\0")[0] == b"ai_speaker"
        and b"BOX-V2-OPS-1" in image
        and not re.search(
            rb"-----BEGIN [ A-Z]*PRIVATE KEY-----\s+[A-Za-z0-9+/]{16}", image
        )
        and image[23] == 1
        and sha256(image[:-32]).digest() == image[-32:]
    ):
        raise ValueError(
            "Expected a complete credential-free BOX V2 app with appended SHA256"
        )
    v = image[48:80].split(b"\0")[0].decode("ascii")
    version(v)
    m = {
        "version": v,
        "size": len(image),
        "sha": sha256(image).hexdigest(),
        "expires": int(time.time()) + 86400,
    }
    m["sig"] = openssl(
        "dgst", "-sha256", "-sign", CONFIG / "sign.pem", data=canonical(m)
    ).hex()
    return m


def release():
    try:
        return json.loads((CONFIG / "release.json").read_bytes())
    except FileNotFoundError:
        return {}


def validate(r):
    # Strictly bounded metrics and event names. Never persist free-form device input.
    if type(r) is not dict or set(r) - {"epoch"} != {
        "version",
        "slot",
        "boot",
        "pending",
        "afe",
        "state",
        "provider",
        "attempt",
        "uptime",
        "heap",
        "mic",
        "ref",
        "dropped",
        "interrupts",
        "lost",
        "reset",
        "events",
    }:
        raise ValueError()
    version(r["version"])
    if "epoch" in r and (type(r["epoch"]) is not int or not 0 <= r["epoch"] <= 0xFFFFFFFF):
        raise ValueError("Invalid conversation generation")
    if (
        r["slot"] not in ("ota_0", "ota_1")
        or r["state"] not in ("Idle", "Listening", "Speaking")
        or r["provider"] not in ("agent", "doubao", "local")
        or type(r["pending"]) != bool
        or type(r["afe"]) != bool
        or not re.fullmatch("[a-f0-9]{16}", r["boot"])
        or (r["attempt"] != "" and not re.fullmatch(DIGEST, r["attempt"]))
    ):
        raise ValueError()
    for name in (
        "uptime",
        "heap",
        "mic",
        "ref",
        "dropped",
        "interrupts",
        "lost",
        "reset",
    ):
        if type(r[name]) != int or not 0 <= r[name] <= 0xFFFFFFFF:
            raise ValueError()
    if type(r["events"]) != list or len(r["events"]) > 24:
        raise ValueError()
    for e in r["events"]:
        if (
            type(e) != list
            or len(e) != 2
            or type(e[0]) != int
            or not 0 <= e[0] <= 0xFFFFFFFF
            or e[1] not in EVENTS
        ):
            raise ValueError()


def db(read=False):
    file = DATA / "events.db"
    if read:
        return sqlite3.connect(file.as_uri() + "?mode=ro", uri=True)
    con = sqlite3.connect(file)
    con.execute(
        "CREATE TABLE IF NOT EXISTS logs(id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, body TEXT)"
    )
    return con


def record(r, *, diagnostics=None):
    validate(r)
    if diagnostics is not None:
        base = {
            "epoch", "wake", "echo_skipped", "tts", "gaps", "dac_ms", "dac_errors",
            "touch_errors", "asr", "models", "tools", "spoken",
        }
        trace = {"vad", "candidates", "speech", "joined_ms", "start_ms",
                 "final_ms", "text_ms", "pcm_ms", "farewell_ms", "exits"}
        performance = {"cpu0", "cpu1", "ui_ms", "flush_ms", "polls", "press", "rssi_loss", "backlog", "internal"}
        counters = base | trace | performance
        storage = counters | {"sd", "cached"}
        mesh = storage | {"node", "channel", "scans", "moves"}
        ota = mesh | {"ota_bytes", "ota_connect_ms", "ota_read_ms", "ota_write_ms"}
        link = ota | {
            "guard", "tool_online", "voice_probe", "rx_overruns",
            "clip_frames", "guard_late_ms", "guard_quiet_ms", "wake_audio_ms",
            "wake_compute_ms", "keyword_breaks", "queued_frames", "sent_frames",
            "read_errors", "send_errors", "send_max_ms", "guarded_samples",
        }
        wake = link | {"idle_peak", "idle_floor", "weak_windows", "wake_phrase", "wake_score"}
        decision = wake | {"mn_limited", "mn_rejected", "mn_gate", "mn_at_ms"}
        if (type(diagnostics) is not dict
                or set(diagnostics) not in (base, base | trace, counters, storage, mesh, ota, link, wake, decision)
                or ("channel" in diagnostics and diagnostics["channel"] not in range(15))
                or any(type(v) is not int or not 0 <= v <= 0xFFFFFFFF for v in diagnostics.values())):
            raise ValueError("Invalid device counters")
        r = dict(r, diag=diagnostics)
    now = int(time.time())
    with closing(db()) as c, c:
        idx = c.execute(
            "INSERT INTO logs(ts,body) VALUES(?,?)", (now, json.dumps(r))
        ).lastrowid
        c.execute(
            "DELETE FROM logs WHERE id <= ? OR ts < ?", (idx - 4096, now - 7 * 86400)
        )
    # Only report between SD passes. Never override an OTA trial confirmation.
    if rebootable(r):
        cmd = read_reboot()
        if (cmd and cmd["reboot"] == r["boot"] and cmd["epoch"] == generation(r)
                and now < cmd["expires"] <= now + 60):
            return cmd
    return action(r, release(), now)


def generation(r):
    return r.get("diag", r).get("epoch")


def rebootable(r):
    return (version(r["version"]) >= (0, 4, 34) and generation(r) is not None
            and not r["pending"] and r["state"] == "Idle")


def read_reboot():
    try:
        return json.loads((CONFIG / "reboot.json").read_bytes())
    except FileNotFoundError:
        return {}


def queue_reboot(keys):
    now = int(time.time())
    rows = latest(1)
    if not rows or not 0 <= now - rows[-1][1] <= 45:
        raise ValueError("No recent BOX report on this transport")
    r = rows[-1][2]
    if not rebootable(r):
        raise ValueError("Need idle, confirmed BOX firmware 0.4.34 or newer")
    epoch, expires = generation(r), now + 60
    text = f"box-reboot-v1 {r['boot']} {epoch} {expires}"
    sig = openssl("dgst", "-sha256", "-sign", keys / "sign.pem", data=text.encode())
    cmd = dict(reboot=r["boot"], epoch=epoch, expires=expires, sig=sig.hex())
    atomic(CONFIG / "reboot.json", json.dumps(cmd).encode())
    return "Queued for 60 seconds. Run reboot-status to verify a new boot."


def reboot_status():
    cmd = read_reboot()
    if not cmd:
        return "No reboot requested on this transport"
    rows = latest(1)
    now = int(time.time())
    if rows and rows[-1][1] >= cmd["expires"] - 60:
        _, stamp, row = rows[-1]
        if row["boot"] != cmd["reboot"]:
            return (f"Boot changed. Report age {now-stamp}s, reset={row['reset']}, "
                    f"version={row['version']}, pending={row['pending']}, "
                    f"state={row['state']}, provider={row['provider']}")
        if generation(row) != cmd["epoch"]:
            return "Conversation changed. Command no longer valid."
    return "Waiting for new boot" if now < cmd["expires"] else "Expired. No new boot observed."


def action(r, m, now):
    if not m or m["expires"] <= now:
        return {}
    if r["pending"]:
        if (
            m.get("confirm") == r["boot"]
            and r["afe"]
            and r["uptime"] >= 20
            and r["attempt"] == m["sha"]
            and r["version"] == m["version"]
        ):
            return {"confirm": r["boot"]}
        return {}
    if (
        r["state"] == "Idle"
        and r["afe"]
        and r["attempt"] != m["sha"]
        and version(r["version"]) < version(m["version"])
    ):
        return {k: m[k] for k in ("version", "size", "sha", "expires", "sig")}
    return {}


def latest(n, after=0):
    if not (DATA / "events.db").exists():
        return []
    with closing(db(True)) as c:
        rows = c.execute(
            "SELECT * FROM logs WHERE id>? ORDER BY id DESC LIMIT ?", (after, n)
        ).fetchall()
    return [(i, ts, json.loads(body)) for i, ts, body in reversed(rows)]


def admin(cmd, arg=None):
    if cmd == "withdraw":
        (CONFIG / "release.json").unlink(missing_ok=True)
        return
    rows = latest(1)
    if not rows or time.time() - rows[-1][1] > 120:
        raise ValueError("No recent device report")
    _, _, r = rows[-1]
    if cmd == "publish":
        image = Path(arg).read_bytes()
        m = package(image)
        if (
            r["pending"]
            or version(r["version"]) >= version(m["version"])
            or r["attempt"] == m["sha"]
        ):
            raise ValueError("Need a newer app, no pending trial and no failed digest")
        atomic(CONFIG / "app.bin", image)
    elif cmd == "confirm":
        m = release()
        if (
            not r["pending"]
            or arg != r["boot"]
            or not action(r, dict(m, confirm=arg), time.time())
        ):
            raise ValueError("Trial not healthy, expired or mismatched")
        m["confirm"] = arg
    else:
        raise ValueError("Unknown command")
    atomic(CONFIG / "release.json", json.dumps(m).encode())
    return m["sha"]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, data=b""):
        self.send_response(code)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def authenticated(self):
        return secrets.compare_digest(
            self.headers.get("Authorization", "").encode("latin1"),
            b"Bearer " + (CONFIG / "device").read_bytes(),
        )

    def do_POST(self):
        if not self.authenticated():
            return self.reply(401)
        if self.path != PREFIX + "report":
            return self.reply(404)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 1 <= size <= 2048:
                return self.reply(413)
            result = record(json.loads(self.rfile.read(size)))
        except (ValueError, TypeError, RecursionError):
            return self.reply(400)
        self.reply(200, json.dumps(result).encode())

    def do_GET(self):
        if not self.authenticated():
            return self.reply(401)
        m = release()
        if (
            not m
            or self.path != PREFIX + "image/" + m["sha"]
            or m["expires"] <= time.time()
        ):
            return self.reply(404)
        data = (CONFIG / "app.bin").read_bytes()
        if sha256(data).hexdigest() != m["sha"]:
            return self.reply(409)
        self.reply(200, data)


def main(keys=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    for cmd in ("init", "serve", "status", "withdraw", "pair", "reboot", "reboot-status"):
        sub.add_parser(cmd)
    logs = sub.add_parser("logs")
    logs.add_argument("-n", type=int, default=10)
    logs.add_argument("-f", "--follow", action="store_true")
    sub.add_parser("publish").add_argument("arg", metavar="APP_BIN")
    sub.add_parser("confirm").add_argument("arg", metavar="BOOT_ID")
    a = parser.parse_args()
    if a.cmd == "init":
        init()
    elif a.cmd == "reboot":
        print(queue_reboot(keys or CONFIG))
    elif a.cmd == "reboot-status":
        print(reboot_status())
    elif a.cmd == "serve":
        HTTPServer(("127.0.0.1", 18743), Handler).serve_forever()
    elif a.cmd == "pair":
        if not os.isatty(1):
            raise ValueError("Use a private terminal")
        print(
            "Public key:",
            openssl(
                "pkey", "-in", CONFIG / "sign.pem", "-pubout", "-outform", "DER"
            ).hex(),
        )
        print("Device token:", (CONFIG / "device").read_text())
    elif a.cmd in ("logs", "status"):
        last = 0
        if a.cmd == "status":
            print(
                "Release:",
                json.dumps({k: v for k, v in release().items() if k != "sig"}),
            )
        while True:
            for i, ts, r in latest(min(4096, max(1, getattr(a, "n", 1))), last):
                last = i
                print(
                    time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts)),
                    json.dumps(r),
                    flush=True,
                )
            if not getattr(a, "follow", False):
                break
            time.sleep(1)
    else:
        print(admin(a.cmd, getattr(a, "arg", None)) or "Withdrawn")


if __name__ == "__main__":
    try:
        main()
    except ValueError as e:
        raise SystemExit(str(e))
