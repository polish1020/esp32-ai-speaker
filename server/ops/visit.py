"""Short-lived Workbench-only mailbox for one home speaker. No network listener."""

import argparse
import base64
import fcntl
import json
import os
import re
import secrets
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
ACTIONS = ("probe", "stop")
FIELDS = {
    "version", "slot", "provider", "state", "uptime", "pending", "afe", "working",
    "volume", "brightness", "heap", "largest_internal", "dropped", "asr_starts",
    "echo_skipped", "wake_counts", "tts", "audio_timing", "local_counts", "mic_peak",
    "ref_peak", "touch", "settings", "flush_ms", "dsh_http", "ack", "result",
}
LABELS = {
    "slot": {"ota_0", "ota_1"}, "state": {"Idle", "Listening", "Speaking"},
    "provider": {"agent", "local", "doubao"}, "result": {"none", "ok", "error", "busy"},
}
LENGTHS = {"wake_counts": 3, "tts": 3, "audio_timing": 4, "local_counts": 4, "touch": 4}


def validate(a):
    if type(a) is not dict or set(a) != FIELDS:
        raise ValueError("Unexpected fields")
    for name, value in a.items():
        if name in LABELS:
            ok = value in LABELS[name]
        elif name == "version":
            ok = bool(re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", value))
        elif name == "ack":
            ok = value == "" or bool(re.fullmatch("[a-f0-9]{16}", value))
        elif name in LENGTHS:
            ok = (type(value) is list and len(value) == LENGTHS[name] and
                  all(type(n) is int and 0 <= n < 2**32 for n in value))
        elif name in ("pending", "afe", "working", "settings"):
            ok = type(value) is bool
        else:
            ok = type(value) is int and 0 <= value < 2**32
        if not ok:
            raise ValueError(name)


def exchange(cmd, arg, now):
    path = BASE / "status.json"
    data = json.loads(path.read_bytes()) if path.exists() else {"samples": []}
    rows = data["samples"]
    if cmd == "report":
        if not arg or len(arg) > 4096:
            raise ValueError("Invalid size")
        row = json.loads(base64.b64decode(arg, validate=True))
        validate(row)
        rows.append(dict(row, at=now))
        data["samples"] = [r for r in rows[-720:] if now - r["at"] <= 86400]
        action = data.pop("request", None)
        result = action if action and now < action["expires"] else {}
    elif cmd in ACTIONS:
        if not rows or now - rows[-1]["at"] > 125:
            raise ValueError("Stale device")
        if data.get("request", {}).get("expires", 0) > now:
            raise ValueError("Request pending")
        result = data["request"] = dict(id=secrets.token_hex(8), action=cmd, expires=now+110)
    elif not rows:
        return {"online": False}
    else:
        age = now - rows[-1]["at"]
        return dict(online=0 <= age <= 125, age=age, samples=rows[-(10 if cmd == "logs" else 1):])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")))
    tmp.replace(path)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=("status", "logs", "report", *ACTIONS))
    p.add_argument("payload", nargs="?")
    args = p.parse_args()
    os.umask(0o077)
    with (BASE / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        print(json.dumps(exchange(args.command, args.payload, int(time.time()))))
