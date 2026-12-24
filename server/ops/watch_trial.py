"""One explicitly selected BOX release. No publishing, reboots or new network listeners."""
import argparse
import importlib.util
import json
import re
import time
from hashlib import sha256
from pathlib import Path


def decide(row, age, source, target, slot, version, approved):
    if not 0 <= age < 15:
        return "wait"
    if row["attempt"] == source and not row["pending"] and row["slot"] != slot:
        return "source"
    if (row["attempt"] != target or row["slot"] != slot or row["version"] != version
            or (approved and approved != row["boot"])):
        return "mismatch"
    if not row["pending"]:
        return "installed" if approved else "mismatch"
    diag = row.get("diag", {})
    if (not approved and 20 <= row["uptime"] < 155 and row["afe"] and row["state"] == "Idle"
            and not row["lost"] and not row["dropped"] and diag.get("sd") == 1
            and diag.get("touch_errors") == diag.get("dac_errors") == 0
            and "cpu0" in diag):
        return "confirm"
    return "wait"


def watch(visit, source, target, slot, version, restore_agent):
    ops = visit.ops
    release = ops.release()
    if (release.get("sha") != target or release.get("version") != version or target == source
            or release.get("rescue") or release.get("confirm")
            or sha256((ops.CONFIG / "app.bin").read_bytes()).hexdigest() != target):
        raise ValueError("Expected an unconfirmed regular release matching the image")
    until = min(release["expires"], int((visit.HERE / "until").read_text()))
    pref = ops.CONFIG / "prefer_fast.json"
    approved = None
    failures = set()
    last, refresh = 0, 0
    installed = False
    print("watching", version, flush=True)
    while True:
        now = time.time()
        current = ops.release()
        if current != release:
            print("release changed, stopping", flush=True)
            return
        if now >= until - 240 and not approved:
            break
        if now >= until:
            break
        # Refresh only the matching quality gate, never the signed release expiry.
        if now >= refresh and not approved:
            if pref.exists() and json.loads(pref.read_bytes()).get("sha") != target:
                raise ValueError("Another transfer policy is configured")
            ops.atomic(pref, json.dumps(dict(sha=target, until=int(now)+780)).encode())
            refresh = now + 540
        rows = ops.latest(1)
        if rows and rows[-1][0] != last:
            last, stamp, row = rows[-1]
            action = decide(row, now-stamp, source, target, slot, version, approved)
            if action == "source":
                for ms, name in row.get("events", []):
                    if name == "download_failed":
                        failures.add((row["boot"], ms))
                    if name in ("rollback", "verify_failed", "flash_failed", "rejected"):
                        action = "mismatch"
                print("cached", row.get("diag", {}).get("cached"), "failures", len(failures), flush=True)
            if action == "mismatch" or len(failures) >= 3:
                break
            if action == "confirm":
                if ops.release() != release:
                    return
                ops.admin("confirm", row["boot"])
                approved = row["boot"]
                release = dict(release, confirm=approved)
                print("healthy trial, confirmation queued", flush=True)
            if action == "installed":
                installed = True
                break
        time.sleep(2)
    if ops.release() != release:
        return
    ops.admin("withdraw")
    if pref.exists() and json.loads(pref.read_bytes()).get("sha") == target:
        pref.unlink()
    print("withdrawn", "confirmed" if installed else "not confirmed", flush=True)
    if not installed or not restore_agent:
        return
    # Restore only the boot default, never undo a manual choice or an active turn.
    for _ in range(3):
        _, stamp, row = ops.latest(1)[-1]
        if (time.time() + 65 >= until or ops.release() or row["boot"] != approved
                or row["provider"] != "local" or row.get("diag", {}).get("epoch") != 0
                or not visit.selectable(row)):
            break
        if 0 <= time.time()-stamp <= 40:
            visit.queue_selection("agent")
            print("agent selection queued", flush=True)
        time.sleep(65)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source")
    parser.add_argument("target")
    parser.add_argument("slot", choices=("ota_0", "ota_1"))
    parser.add_argument("version")
    parser.add_argument("--restore-agent", action="store_true")
    args = parser.parse_args()
    if not all(re.fullmatch("[0-9a-f]{64}", s) for s in (args.source, args.target)):
        parser.error("Expected two application digests")
    spec = importlib.util.spec_from_file_location("visit", Path(__file__).with_name("private_ops.py"))
    visit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(visit)
    watch(visit, args.source, args.target, args.slot, args.version, args.restore_agent)
