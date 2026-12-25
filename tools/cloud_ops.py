"""Manage the existing single BOX through authenticated Alibaba Cloud Workbench."""

import argparse
import base64
import gzip
import hashlib
import os
import re
import secrets
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADMIN = "python3 -I /opt/speaker-ops/ops.py"


def admin(args):
    if getattr(args, "link", False):
        return "python3 -I /opt/box-link/private_ops.py"
    if getattr(args, "private_ip", False):
        return "python3 -I /opt/box-visit/private_ops.py"
    return ADMIN


def run(args, command):
    result = subprocess.run(
        [
            "workbench",
            "exec",
            "--region",
            args.region,
            "--instance-id",
            args.instance,
            "--timeout",
            "18",
            "--command",
            command,
        ],
        text=True,
        capture_output=True,
        timeout=35,
        check=False,
    )
    if result.returncode:
        # Never print the workbench command (which may contain a binary chunk).
        raise RuntimeError("Workbench command failed. Check access and service status.")
    return result.stdout.strip()


def retry(execute, args, cmd):
    # Only retry idempotent staging commands. Never repeat a publish or confirmation.
    for attempt in range(3):
        try:
            return execute(args, cmd)
        except (RuntimeError, subprocess.TimeoutExpired):
            if attempt == 2:
                raise


def upload(args, image, execute):
    digest = hashlib.sha256(image).hexdigest()
    dest = "/root/box-release-" + secrets.token_hex(8)
    execute(args, "umask 077 && mkdir " + dest)
    try:
        data = gzip.compress(image)
        # Workbench exec avoids a dependency on the OSS upload endpoint.
        size = 36000
        for start in range(0, len(data), size):
            encoded = base64.b64encode(data[start : start + size]).decode()
            retry(
                execute,
                args,
                f"echo {encoded} | base64 -d > {dest}/z{start // size:04d}",
            )
        result = execute(
            args,
            f"set -e; cd {dest}; cat z???? | gzip -dc > app.bin; "
            f"echo '{digest}  app.bin' | sha256sum -c - >/dev/null; {admin(args)} publish app.bin",
        )
        if result != digest:
            raise RuntimeError("Uncertain release status. Read status before retrying.")
        return result
    finally:
        retry(
            execute,
            args,
            f"if test -d {dest}; then cd {dest} && rm -f z???? app.bin && rmdir {dest}; fi",
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region", default=os.getenv("BOX_REGION", "cn-shanghai"))
    parser.add_argument("--instance", default=os.getenv("BOX_INSTANCE"))
    transport = parser.add_mutually_exclusive_group()
    transport.add_argument("--link", action="store_true", help="Use the paired long-term BOX service")
    transport.add_argument("--private-ip", action="store_true", help="Use the temporary BOX service")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("reboot", help="Request one idle reboot on BOX 0.4.34+")
    sub.add_parser("reboot-status", help="Compare the latest boot with the reboot request")
    sub.add_parser("stop")
    sub.add_parser("select").add_argument("provider", choices=("agent", "local"))
    sub.add_parser("status")
    sub.add_parser("withdraw")
    sub.add_parser("logs").add_argument("-n", type=int, default=10)
    sub.add_parser("confirm").add_argument("boot")
    sub.add_parser("publish").add_argument("version")
    a = parser.parse_args()
    if not a.instance:
        parser.error("Set BOX_INSTANCE or pass --instance")
    if a.action == "publish":
        v = (ROOT / "version.txt").read_text().strip()
        image = (ROOT / "build/ai_speaker.bin").read_bytes()
        if (
            a.version != v
            or image[48:80].split(b"\0")[0].decode() != v
            or not 1024 <= len(image) <= 5242880
            or b"BOX-V2-OPS-1" not in image
            or hashlib.sha256(image[:-32]).digest() != image[-32:]
            or re.search(
                rb"-----BEGIN [ A-Z]*PRIVATE KEY-----\s+[A-Za-z0-9+/]{16}", image
            )
        ):
            parser.error("Rebuild the expected version before publishing")
        print(upload(a, image, run))
        return
    if a.action in ("stop", "select") and not (a.private_ip or a.link):
        parser.error(f"{a.action} requires --link or --private-ip")
    cmd = admin(a) + " " + a.action
    if a.action == "select":
        cmd += " " + a.provider
    if a.action == "confirm":
        if not re.fullmatch("[0-9a-f]{16}", a.boot):
            parser.error("Use the current trial boot ID")
        cmd += " " + a.boot
    if a.action == "logs":
        if not 1 <= a.n <= 20:
            parser.error("Choose 1 to 20 reports")
        cmd += f" -n {a.n}"
    print(run(a, cmd))


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(
            "Workbench timed out. Check status."
            if isinstance(exc, subprocess.TimeoutExpired)
            else str(exc)
        ) from None
