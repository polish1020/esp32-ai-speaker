"""Local line-oriented bridge. Exposes voice turns and matching replies only."""

import json
import os
import select
import socket
import sys

SOCK = os.path.join(os.environ.get("DSH_BRIDGE_HOME", os.path.expanduser("~/.lx06-host")), "voice.sock")


def bridge(peer):
    pending = None
    started = False
    buffers = {0: bytearray(), peer: bytearray()}
    while True:
        ready, _, _ = select.select([0, peer], [], [], 315)
        if not ready:
            return
        for src in ready:
            part = os.read(0, 8192) if src == 0 else peer.recv(8192)
            if not part:
                return
            buf = buffers[src]
            buf.extend(part)
            if len(buf) > (65536 if src == 0 else 16 * 1024 * 1024):
                return
            while b"\n" in buf:
                line, _, rest = buf.partition(b"\n")
                buf[:] = rest
                obj = json.loads(line)
                if src == 0:
                    if not started:
                        q = obj["question"]
                        if not isinstance(q, str) or not q.strip():
                            return
                        payload = {"question": q, "voice": obj.get("voice") is True, "stream": obj.get("stream") is True}
                        started = True
                    elif (
                        pending
                        and obj.get("id") == pending
                        and isinstance(obj.get("speech"), str)
                    ):
                        payload = {"id": pending, "speech": obj["speech"]}
                        pending = None
                    else:
                        return
                    peer.sendall(
                        json.dumps(payload, ensure_ascii=False).encode() + b"\n"
                    )
                else:
                    if "ask" in obj:
                        pending = obj["id"]
                    sys.stdout.buffer.write(line + b"\n")
                    sys.stdout.buffer.flush()
                    if "answer" in obj or "error" in obj:
                        return


if __name__ == "__main__":
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
            peer.settimeout(3)
            peer.connect(SOCK)
            bridge(peer)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
