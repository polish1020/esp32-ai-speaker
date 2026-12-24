"""Temporary BOX management transport. Run as speaker-ops, never as root."""

import hashlib
import hmac
import importlib.util
import json
import os
import secrets
import socket
import ssl
import struct
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("box_ops", HERE / "ops.py")
ops = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ops)
KEYS = ops.CONFIG
ops.CONFIG = HERE / "release"
ops.DATA = Path("/var/lib/box-visit")
PORT = 38443
VOICE_PORT = 38444


def exact(conn, n):
    data = bytearray()
    while len(data) < n:
        part = conn.recv(n - len(data))
        if not part:
            raise EOFError()
        data.extend(part)
    return bytes(data)


def selectable(row):
    return (row["state"] == "Idle" and row["afe"] and not row["pending"]
            and ops.version(row["version"]) >= (0, 4, 20))


def queue_selection(target):
    rows = ops.latest(1)
    now = int(time.time())
    if target not in ("agent", "local") or not rows or not 0 <= now - rows[-1][1] <= 45:
        raise ValueError("Need a supported target and recent report")
    _, _, row = rows[-1]
    if not selectable(row) or "diag" not in row or row["provider"] == target:
        raise ValueError("Need a confirmed idle BOX on another provider")
    epoch = row["diag"]["epoch"]
    expires = now + 60
    text = f"box-select-v1 {row['boot']} {epoch} {target} {expires}"
    sig = ops.openssl("dgst", "-sha256", "-sign", KEYS / "sign.pem", data=text.encode())
    cmd = dict(select=target, boot=row["boot"], epoch=epoch, expires=expires, sig=sig.hex())
    ops.atomic(ops.CONFIG / "select.json", json.dumps(cmd).encode())


def defer_image(answer, accepted):
    """Optionally wait for a faster authenticated report before offering a large OTA."""
    # No effect on trial confirmation, voice control, or image requests in progress.
    if accepted is None or not answer.get("sha"):
        return False
    try:
        pref = json.loads((ops.CONFIG / "prefer_fast.json").read_bytes())
        if pref["sha"] != answer["sha"] or not 0 < pref["until"] - time.time() <= 900:
            return False
    except (OSError, KeyError, ValueError, TypeError):
        return False
    elapsed = time.monotonic() - accepted
    # Includes TLS setup and the authenticated report. Only a heuristic:
    # fast setup cannot guarantee good throughput through the full download.
    print(f"OTA report_ms={int(elapsed * 1000)}", flush=True)
    return elapsed > 1.2


def transfer(conn, token, accepted=None):
    # Authenticate this TLS session without transmitting the provisioning token.
    nonce = secrets.token_bytes(32)
    conn.sendall(nonce)
    proof = exact(conn, 32)
    if not hmac.compare_digest(proof, hmac.digest(token, nonce, "sha256")):
        return
    kind, length = struct.unpack("!cI", exact(conn, 5))
    if kind == b"R" and 0 < length <= 2048:
        row = json.loads(exact(conn, length))
        if type(row) is not dict:
            raise ValueError("Invalid report")
        diag = row.pop("diag", None)
        answer = ops.record(row, diagnostics=diag)
        if defer_image(answer, accepted):
            answer = {}
        if not answer and not row["pending"]:
            cmd = ops.CONFIG / "stop.json"
            if cmd.exists():
                stop = json.loads(cmd.read_bytes())
                if (stop["boot"] == row["boot"] and time.time() < stop["expires"]
                        and row["state"] != "Idle"
                        and stop.get("epoch") == (diag or {}).get("epoch")):
                    answer = stop
        if not answer and diag and selectable(row):
            path = ops.CONFIG / "select.json"
            if path.exists():
                cmd = json.loads(path.read_bytes())
                if (cmd["boot"] == row["boot"] and cmd["epoch"] == diag["epoch"]
                        and cmd["select"] != row["provider"] and time.time() < cmd["expires"]):
                    answer = cmd
        data = json.dumps(answer).encode()
    elif kind == b"I" and length in (64, 68):
        digest = exact(conn, 64).decode("ascii")
        # Older clients still send exactly 64 bytes for a full download.
        start = struct.unpack("!I", exact(conn, 4))[0] if length == 68 else 0
        m = ops.release()
        if not m or m["expires"] <= time.time() or digest != m["sha"]:
            return
        data = (ops.CONFIG / "app.bin").read_bytes()
        if start >= len(data) or hashlib.sha256(data).hexdigest() != digest:
            return
        data = memoryview(data)[start:]
    else:
        return
    # Keep reports on the short timeout. Limit image writes to one MSS
    # including TLS overhead on the BOX (TCP MSS 1440, old window 5760).
    conn.sendall(struct.pack("!I", len(data)))
    if kind == b"R":
        conn.sendall(data)
        return
    deadline = time.monotonic() + 180
    chunk = 1376
    for offset in range(0, len(data), chunk):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError()
        conn.settimeout(min(18, remaining))
        try:
            conn.sendall(data[offset:offset + chunk])
        except OSError:
            # Queued bytes are an upper bound, not proof of flash writes.
            print(f"OTA interrupted start={start} queued={offset}", flush=True)
            raise


def serve():
    if os.geteuid() == 0:
        raise RuntimeError("Use the restricted service account")
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(HERE / "server.crt", HERE / "server.key")
    token = (KEYS / "device").read_bytes()
    if len(token) != 64:
        raise ValueError("Invalid pairing")
    expires = int((HERE / "until").read_text())
    with socket.create_server(("0.0.0.0", PORT), backlog=4) as server:
        server.settimeout(1)
        while time.time() < expires:
            try:
                sock, _ = server.accept()
                accepted = time.monotonic()
            except TimeoutError:
                continue
            try:
                with sock:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 32768)
                    sock.settimeout(7)
                    with tls.wrap_socket(sock, server_side=True) as conn:
                        transfer(conn, token, accepted)
            except (EOFError, OSError, ValueError, TypeError, RecursionError) as exc:
                print(type(exc).__name__, flush=True)


def profile(voice=False):
    import ipaddress
    ip = str(ipaddress.IPv4Address(sys.argv[2]))
    expiry = int((HERE / "until").read_text())
    cert = (HERE / "server.crt").read_text()
    if not time.time() < expiry <= time.time() + 48 * 3600:
        raise ValueError("Invalid profile lifetime")
    purpose, port = ("box-voice-visit-v1", VOICE_PORT) if voice else ("box-visit-v1", PORT)
    text = f"{purpose} {ip} {port} {expiry}\n{cert}"
    sig = ops.openssl("dgst", "-sha256", "-sign", KEYS / "sign.pem", data=text.encode())
    payload = dict(visit=ip, until=expiry, cert=cert, sig=sig.hex())
    if voice:
        payload["voice_visit"] = True
    print(json.dumps(payload))


def main():
    if sys.argv[1:] == ["serve"]:
        serve()
    elif len(sys.argv) == 3 and sys.argv[1] == "select":
        queue_selection(sys.argv[2])
        print("Queued for 60 seconds. Verify provider and epoch in the next reports.")
    elif sys.argv[1:] == ["stop"]:
        _, ts, row = ops.latest(1)[-1]
        if time.time() - ts > 45 or row["pending"] or row["state"] == "Idle":
            raise ValueError("Need a recent active session")
        stop = {"stop": int(time.time()), "boot": row["boot"], "expires": int(time.time()) + 20}
        if "diag" in row:
            stop["epoch"] = row["diag"]["epoch"]
        ops.atomic(ops.CONFIG / "stop.json", json.dumps(stop).encode())
        print("Queued for this boot")
    elif len(sys.argv) == 3 and sys.argv[1] in ("profile", "voice-profile"):
        profile(voice=sys.argv[1] == "voice-profile")
    elif sys.argv[1:2] in (["logs"], ["status"], ["publish"], ["confirm"], ["withdraw"]):
        ops.main()
    else:
        raise SystemExit("Use status, logs, publish, confirm, withdraw, select or stop")


if __name__ == "__main__":
    main()
