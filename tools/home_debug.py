"""Home Mac to private Workbench mailbox. Uses the existing pinned BOX identity."""

import argparse
import base64
import http.client
import json
import os
import re
import subprocess
import time

from tools.cloud_ops import run
from tools.speaker import Speaker, LOCAL

from server.ops.visit import FIELDS, validate

REMOTE = "python3 -I /root/.xiaodou-visit/visit.py "
METRICS = FIELDS - {"ack", "result", "dsh_http"}


def check_dsh(host):
    c = http.client.HTTPSConnection(host, timeout=7)
    try:
        c.request("POST", "/speaker/ops/v1/report", b"{}")
        return c.getresponse().status
    except (OSError, http.client.HTTPException):
        return 0
    finally:
        c.close()


def cycle(args, speaker, ack, result, code):
    s = json.loads(speaker.request("status"))
    if s.get("board") != "1.85C-BOX-V2":
        raise ValueError("Wrong board")
    report = {k: s[k] for k in METRICS}
    report.update(ack=ack, result=result, dsh_http=code)
    validate(report)
    body = base64.b64encode(json.dumps(report).encode()).decode()
    cmd = json.loads(run(args, REMOTE+"report "+body))
    if not cmd:
        return ack, result, code
    if not isinstance(cmd, dict) or set(cmd) != {"id", "expires", "action"} or not (
        re.fullmatch("[0-9a-f]{16}", cmd["id"]) and type(cmd["expires"]) is int
        and time.time() < cmd["expires"] <= time.time()+120
        and cmd["action"] in ("stop", "probe")
    ):
        raise ValueError("Invalid request")
    if cmd["id"] == ack:
        return ack, result, code
    if cmd["action"] == "probe":
        code = check_dsh(args.host)
        return cmd["id"], "ok" if code == 401 else "error", code
    try:
        speaker.request("control", b"stop")
        time.sleep(1)
        ok = json.loads(speaker.request("status"))["state"] == "Idle"
    except (OSError, ValueError, http.client.HTTPException):
        ok = False
    return cmd["id"], "ok" if ok else "error", code


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["serve", "status", "logs", "probe", "stop"])
    p.add_argument("--instance", default=os.environ.get("BOX_INSTANCE"))
    p.add_argument("--region", default="cn-shanghai")
    p.add_argument("--host")
    p.add_argument("--until", type=int)
    args = p.parse_args()
    if not args.instance:
        p.error("Set BOX_INSTANCE or --instance")
    if args.action != "serve":
        print(run(args, REMOTE+args.action))
        return
    if not args.until or not time.time() < args.until <= time.time()+48*3600:
        p.error("Set --until to a Unix timestamp within 48 hours")
    if not args.host or not re.fullmatch(r"[A-Za-z0-9.-]{1,120}", args.host):
        p.error("Set --host to the paired DSH domain")
    speaker = Speaker((LOCAL/"lan-ip").read_text().strip())
    ack, result, code = "", "none", 0
    delay = 60
    while time.time() < args.until:
        try:
            previous = ack
            ack, result, code = cycle(args, speaker, ack, result, code)
            delay = 2 if previous != ack else 60
        except (OSError, ValueError, KeyError, http.client.HTTPException, RuntimeError,
                subprocess.TimeoutExpired) as err:
            print(time.strftime("%FT%T"), type(err).__name__, getattr(err, 'errno', None), flush=True)
            delay = min(180, max(delay * 2, 15))
        time.sleep(min(delay, max(0, args.until - time.time())))


if __name__ == "__main__":
    main()
