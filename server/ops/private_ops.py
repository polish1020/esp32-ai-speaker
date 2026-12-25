"""Paired BOX management transport. Run as speaker-ops, never as root."""

import hashlib
import hmac
import importlib.util
import ipaddress
import json
import os
import secrets
import select
import socket
import ssl
import struct
import subprocess
import sys
import time
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("box_ops", HERE / "ops.py")
ops = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ops)
KEYS = ops.CONFIG
ops.CONFIG = HERE / "release"
# A separate installation with its own database, pins and release.
LINK = HERE.name == "box-link"
ops.DATA = Path("/var/lib/box-link" if LINK else "/var/lib/box-visit")
PORT = 38445 if LINK else 38443
VOICE_PORT = 38446 if LINK else 38444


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


# Single migration from the specific installed V2 build. Both firmware hashes
# are also pinned in the bridge. Never mark a bridge as a healthy speaker.
FROM_SHA = "9e29ba2109896ec90c4ced99bc24970d277cfdabf4321f563a7a362bb7725663"
TO_SHA = "f2475921e0b66718515d4a05720b4d9dad4bd1092b11adaf724877af034e9a39"


# A rolled back unit retains the last attempted digest in NVS. Permit
# only the known first bridge after an observed return to ota_0.
FIRST_BRIDGE = "a77dbe6b8e91f8f2473f94e951438d3c5d71f609613bc3523a22bde6bf1b3b53"


def arm_rescue(path, expected):
    rows = ops.latest(1)
    if ops.release() or not rows or not 0 <= time.time() - rows[-1][1] < 45:
        raise ValueError("Need a fresh report and no other release")
    row = rows[-1][2]
    source = row["attempt"]
    if source == FIRST_BRIDGE and (expected == source or not any(
        item["boot"] == row["boot"] and any(e[1] == "rollback" for e in item["events"])
        for _, _, item in ops.latest(128)
    )):
        raise ValueError("Missing matching rollback evidence")
    if (not selectable(row) or row["version"] != "0.4.22" or row["slot"] != "ota_0"
            or source not in (FROM_SHA, FIRST_BRIDGE) or row["lost"] or row["dropped"]):
        raise ValueError("Unexpected source or unhealthy BOX")
    data = Path(path).read_bytes()
    m = ops.package(data)
    full = ops.package((ops.CONFIG / "app.bin").read_bytes())
    if (m["sha"] != expected or m["version"] != "0.4.24" or b"BOX-V2-OPS-1 rescue " not in data
            or full["sha"] != TO_SHA or full["version"] != "0.4.25"
            or bytes(TO_SHA, "ascii") not in data or bytes(FROM_SHA, "ascii") not in data):
        raise ValueError("Wrong rescue pair")
    # Keep the known LAN image in place. The first stage is granted only to
    # this particular boot, even if restoration returns to the old version.
    m.update(origin=row["boot"], source=source, target=full, window=int(time.time()) + 3000)
    ops.atomic(ops.CONFIG / "rescue.bin", data)
    ops.atomic(ops.CONFIG / "release.json", json.dumps(m).encode())
    return m["sha"]


def rescue_grant(payload):
    m = ops.release()
    if not m or not m.get("target") or time.time() >= min(m["expires"], m["window"]):
        return {}
    target = m["target"]
    parts = payload.split()
    if (len(parts) == 4 and parts[:3] == ["BOX-V2-OPS-1", "rescue", m["sha"]]
            and parts[3].startswith("-") and parts[3][1:].isdigit() and 0 < -int(parts[3]) < 67000):
        print(f"BOX rescue status={-int(parts[3])}", flush=True)
        return {}
    if (len(parts) != 4 or parts[:3] != ["BOX-V2-OPS-1", "rescue", m["sha"]]
            or not parts[3].isdigit() or not 0 <= int(parts[3]) <= target["size"]
            or target["sha"] != TO_SHA or time.time() >= target["expires"]):
        return {}
    print(f"BOX rescue bytes={int(parts[3])}", flush=True)
    return {"expires": target["expires"], "sig": target["sig"]}


def rescue_confirm(boot):
    m = ops.release()
    rows = ops.latest(1)
    if not m.get("target") or not rows or not 0 <= time.time() - rows[-1][1] < 20:
        raise ValueError("Need active rescue and fresh trial")
    r = rows[-1][2]
    diag = r.get("diag", {})
    if (r["boot"] != boot or boot == m["origin"] or r["slot"] != "ota_0" or not r["pending"]
            or not r["afe"] or r["state"] != "Idle" or r["lost"] or r["dropped"]
            or not 20 <= r["uptime"] < 165 or diag.get("dac_errors") != 0
            or diag.get("touch_errors") != 0 or (r["version"], r["attempt"]) not in
            (("0.4.25", TO_SHA), ("0.4.22", FROM_SHA))):
        raise ValueError("Need healthy full image or restored original")
    m["recovery_ack"] = {"boot": boot, "version": r["version"], "sha": r["attempt"]}
    ops.atomic(ops.CONFIG / "release.json", json.dumps(m).encode())
    return r["attempt"]


def rescue_action(m, row, answer):
    if not m.get("target"):
        return answer
    if row["pending"]:
        ack = m.get("recovery_ack")
        if ack and row["slot"] == "ota_0" and row["boot"] != m["origin"]:
            return ops.action(row, dict(ack, confirm=ack["boot"], expires=m["expires"]), time.time())
        return {}
    return answer if (row["boot"] == m["origin"] and row["attempt"] == m["source"]
                      and time.time() < m["window"]) else {}


def transfer(conn, token, accepted=None, listener=None):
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
        answer = rescue_action(ops.release(), row, answer)
        # Link speed and cache progress are diagnostic only. A lost reply
        # must never prevent the next idle report from receiving the manifest.
        if accepted is not None and answer.get("sha"):
            ms = int((time.monotonic() - accepted) * 1000)
            print(f"OTA report_ms={ms} offer cached={(diag or {}).get('cached')}", flush=True)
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
    elif kind == b"B" and 0 < length <= 160:
        data = json.dumps(rescue_grant(exact(conn, length).decode("ascii"))).encode()
    elif kind == b"I" and length in (64, 68):
        digest = exact(conn, 64).decode("ascii")
        # Older clients still send exactly 64 bytes for a full download.
        start = struct.unpack("!I", exact(conn, 4))[0] if length == 68 else 0
        m = ops.release()
        filename = "app.bin"
        if m.get("target"):
            if time.time() >= m["window"]:
                return
            if digest == m["sha"]:
                filename = "rescue.bin"
            else:
                m = m["target"]
        if not m or m["expires"] <= time.time() or digest != m["sha"]:
            return
        data = (ops.CONFIG / filename).read_bytes()
        if start >= len(data) or hashlib.sha256(data).hexdigest() != digest:
            return
        data = memoryview(data)[start:]
    else:
        return
    # Keep reports on the short timeout. Limit image writes to one MSS
    # including TLS overhead on the BOX (TCP MSS 1440, old window 5760).
    header = struct.pack("!I", len(data))
    if kind in (b"R", b"B"):
        # One small TLS record so a lost second packet cannot strand the length.
        conn.sendall(header + data)
        if kind == b"R" and listener is not None and answer.get("sha"):
            await_manifest_ack(conn, listener)
        return
    # Older BOX receivers exhaust their retry budget on a zero-byte pass.
    # Their TLS reader consumes exactly four bytes, then drains this record.
    # Give them a small checkpoint even if the next segment is lost.
    first = min(len(data), 384)
    conn.sendall(header + bytes(data[:first]))
    print(f"OTA requested start={start} remaining={len(data)} first={first}", flush=True)
    deadline = time.monotonic() + 180
    chunk = 1376
    pauses = 0
    for offset in range(first, len(data), chunk):
        pauses += drain_backlog(conn, deadline)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError()
        conn.settimeout(min(18, remaining))
        try:
            conn.sendall(data[offset:offset + chunk])
        except OSError:
            # Queued bytes are an upper bound, not proof of flash writes.
            print(f"OTA interrupted start={start} queued={offset} polls={pauses}", flush=True)
            raise


def await_manifest_ack(conn, listener):
    """Give a lost offer a chance to retry before FIN, yielding to new clients."""
    if not (sys.platform.startswith("linux") and hasattr(socket, "TCP_INFO")):
        return
    # Linux thin-stream retries apply in ESTABLISHED. Closing immediately
    # can leave an unacknowledged manifest in FIN_WAIT1 on exponential RTO.
    # The BOX waits up to 7 s for a reply and never owes an application ACK.
    deadline = time.monotonic() + 5
    try:
        while True:
            info = conn.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, 148)
            if len(info) < 148 or info[0] != 1:
                return
            if not (struct.unpack_from("=I", info, 24)[0] or struct.unpack_from("=I", info, 144)[0]):
                return
            left = deadline - time.monotonic()
            if left <= 0 or select.select([listener, conn], [], [], min(0.05, left))[0]:
                return
    except (OSError, ValueError):
        return


def drain_backlog(conn, deadline):
    """Keep slow non-SACK links from accumulating a whole window behind a gap."""
    if not (sys.platform.startswith("linux") and hasattr(socket, "TCP_INFO")
            and hasattr(conn, "getsockopt")):
        return 0
    # Linux struct tcp_info. Only slow, established image streams participate.
    # Resume immediately on ACKs. Fall back to TCP itself after one second
    # without relief, or whenever counters are unavailable.
    polls = 0
    while polls < 50:
        try:
            info = conn.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, 148)
        except OSError:
            break
        if len(info) < 148 or info[0] != 1 or info[5] & 2:
            break
        rtt_us, = struct.unpack_from("=I", info, 68)
        unacked, = struct.unpack_from("=I", info, 24)
        notsent, = struct.unpack_from("=I", info, 144)
        if rtt_us < 300000 or (unacked < 3 and notsent == 0):
            break
        left = deadline - time.monotonic()
        if left <= 0:
            break
        time.sleep(min(0.02, left))
        polls += 1
    return polls


def limit_segment(server, setting):
    """Optional Linux diagnostic on this listener only, before the peer's SYN."""
    try:
        value = setting.read_text().strip()
    except FileNotFoundError:
        return
    if value not in ("536", "720", "1024", "1200"):
        raise ValueError("Invalid BOX TCP segment size")
    server.setsockopt(socket.IPPROTO_TCP, socket.TCP_MAXSEG, int(value))


def tune_link(sock):
    # Only this management connection, never system-wide. When fewer than
    # four segments are in flight, Linux can retry early losses without
    # exponentially backing off past the BOX's short read timeout.
    option = getattr(socket, "TCP_THIN_LINEAR_TIMEOUTS", None)
    if sys.platform.startswith("linux") and option is not None:
        try:
            sock.setsockopt(socket.IPPROTO_TCP, option, 1)
            return True
        except OSError:
            pass
    return False


def log_link(conn):
    # Read-only Linux TCP_INFO counters for this connection, including TLS.
    # Do not log addresses, identifiers or content. Support older kernels.
    if not sys.platform.startswith("linux") or not hasattr(socket, "TCP_INFO"):
        return
    try:
        info = conn.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, 216)
    except OSError:
        return
    if len(info) < 216:
        return
    acked, = struct.unpack_from("=Q", info, 120)
    busy, rwnd, sndbuf = struct.unpack_from("=QQQ", info, 168)
    sent, resent = struct.unpack_from("=QQ", info, 200)
    if sent > 4096:
        print(f"OTA tcp sent={sent} retrans_bytes={resent} acked={acked} "
              f"busy_ms={busy//1000} rwnd_ms={rwnd//1000} sndbuf_ms={sndbuf//1000} "
              f"sack={int(bool(info[5] & 2))}", flush=True)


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
    # A stalled TLS client must not hold up the paired speaker. Keep memory
    # bounded even before proof of possession. No dependency on WAN source IP.
    slots = threading.BoundedSemaphore(8)

    def handle(sock, accepted):
        phase = "tls"
        try:
            with sock:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 32768)
                tune_link(sock)
                sock.settimeout(7)
                with tls.wrap_socket(sock, server_side=True) as conn:
                    phase = "transfer"
                    transfer(conn, token, accepted, server)
                    log_link(conn)
        except (EOFError, OSError, ValueError, TypeError, RecursionError) as exc:
            print(type(exc).__name__, phase, flush=True)
        finally:
            slots.release()

    with socket.create_server(("0.0.0.0", PORT), backlog=12) as server:
        limit_segment(server, HERE / "visit-mss")
        server.settimeout(1)
        while time.time() < expires:
            try:
                sock, _ = server.accept()
            except TimeoutError:
                continue
            if not slots.acquire(blocking=False):
                sock.close()
                continue
            if LINK:
                threading.Thread(target=handle, args=(sock, time.monotonic()), daemon=True).start()
            else:
                handle(sock, time.monotonic())


def enrollment(ip, expiry, directory, keys):
    """Signed public pins only. Two distinct signatures prevent role substitution."""
    ip = str(ipaddress.IPv4Address(ip))
    if not time.time() < expiry <= 2147483647:
        raise ValueError("Invalid link lifetime")
    result = {}
    for role, port in (("ops", 38445), ("voice", 38446)):
        crt = directory / ("server.crt" if role == "ops" else "voice.crt")
        cert = crt.read_text()
        if len(cert) >= 896 or "PRIVATE" in cert or not cert.startswith("-----BEGIN CERTIFICATE-----"):
            raise ValueError("Invalid public certificate")
        check = ["openssl", "x509", "-in", crt, "-noout"]
        subprocess.run([*check, "-checkend", str(expiry - int(time.time()))],
                       check=True, capture_output=True)
        checked = subprocess.run([*check, "-checkip", ip], check=True, capture_output=True)
        if b"does match certificate" not in checked.stdout:
            raise ValueError("Certificate must match endpoint")
        text = f"box-link-{role}-v1 {ip} {port} {expiry}\n{cert}"
        sig = ops.openssl("dgst", "-sha256", "-sign", keys / "sign.pem", data=text.encode())
        result[role] = dict(visit=ip, until=expiry, cert=cert, sig=sig.hex())
    return result


def profile(voice=False):
    if LINK:
        raise ValueError("Use enrollment on the dedicated link")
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
    elif LINK and len(sys.argv) == 3 and sys.argv[1] == "enrollment":
        pair = enrollment(sys.argv[2], int((HERE / "until").read_text()), HERE, KEYS)
        print(json.dumps(pair, separators=(",", ":")))
    elif len(sys.argv) == 4 and sys.argv[1] == "arm-rescue":
        print(arm_rescue(sys.argv[2], sys.argv[3]))
    elif len(sys.argv) == 3 and sys.argv[1] == "rescue-confirm":
        print(rescue_confirm(sys.argv[2]))
    elif len(sys.argv) == 3 and sys.argv[1] == "select":
        queue_selection(sys.argv[2])
        print("Queued for 60 seconds. Verify provider and epoch in the next reports.")
    elif sys.argv[1:] in (["reboot"], ["reboot-status"]):
        try:
            ops.main(keys=KEYS)
        except ValueError as exc:
            raise SystemExit(str(exc))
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
        raise SystemExit("Use status, logs, publish, confirm, withdraw, select, stop, reboot or reboot-status")


if __name__ == "__main__":
    main()
