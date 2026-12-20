"""One request on a systemd socket. No network listener or caller-selected arguments."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
DSH = "/opt/dsh-speaker/stable/node_modules/.bin/dsh"


def run(text, session=None):
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 4000:
        raise ValueError("invalid input")
    cmd = [DSH, "--profile", "headless", "--patch", str(HERE / "deploy/weixin.yml"),
           "--json", "--approval-policy", "never"]
    if session:
        if not re.fullmatch(r"session-[0-9a-f-]{36}", session):
            raise ValueError("invalid session")
        cmd += ["--session-id", session]
    p = subprocess.run(cmd + ["-"], input=text, text=True, stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, timeout=150,
                       env={**os.environ, "DSH_TELEMETRY_DISABLED": "1"})
    p.check_returncode()
    for line in p.stdout.splitlines():
        event = json.loads(line)
        if event.get("type") == "final" and event.get("text"):
            session_id = event["sessionId"]
            if not re.fullmatch(r"session-[0-9a-f-]{36}", session_id):
                raise ValueError("invalid session")
            if os.getenv("WX_REGISTER") == "1":
                marker = Path.home() / ".dsh/weixin-session"
                marker.with_suffix(".new").write_text(session_id)
                marker.with_suffix(".new").replace(marker)
            return {"session": session_id, "answer": event["text"]}
    raise ValueError("no reply")


if __name__ == "__main__":
    try:
        req = json.loads(sys.stdin.buffer.readline(32768))
        print(json.dumps(run(req["text"], req.get("session")), ensure_ascii=False))
    except Exception:
        print('{"error":"agent_unavailable"}')
