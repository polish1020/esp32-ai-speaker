"""One explicitly selected BOX release. No publishing, reboots or new network listeners."""
import argparse
import importlib.util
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


class DownloadProgress:
    """Rebuild diagnostics from stored reports. Never replay a control decision."""

    def __init__(self, release, source):
        # ops.package signs regular images for exactly 24 hours.
        self.start = release["expires"] - 86400
        self.size = release["size"]
        self.source = source
        self.boot = None
        self.failures = set()
        self.cached = None

    def observe(self, rows):
        delta = None
        received = False
        for _, stamp, row in rows:
            if stamp < self.start or row["attempt"] != self.source or row["pending"]:
                continue
            if self.boot != row["boot"]:
                self.boot = row["boot"]
                self.failures.clear()
                self.cached = None
            for ms, name in row.get("events", []):
                # An old batch may arrive late or be sent more than once.
                if name == "download_failed" and stamp - row["uptime"] + ms/1000 >= self.start:
                    self.failures.add(ms)
            cached = row.get("diag", {}).get("cached")
            if cached is None:
                continue
            delta = None if self.cached is None else cached - self.cached
            self.cached = cached
            received = True
        if received:
            pct = round(100 * self.cached / self.size, 2)
            print("cached", self.cached, "failures", len(self.failures),
                  "percent", pct, "delta", delta, flush=True)


def watch(visit, source, target, slot, version, restore_agent):
    ops = visit.ops
    release = ops.release()
    if (release.get("sha") != target or release.get("version") != version or target == source
            or release.get("rescue") or release.get("confirm")
            or sha256((ops.CONFIG / "app.bin").read_bytes()).hexdigest() != target):
        raise ValueError("Expected an unconfirmed regular release matching the image")
    until = min(release["expires"], int((visit.HERE / "until").read_text()))
    approved = None
    progress = DownloadProgress(release, source)
    last = 0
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
        # Replay only diagnostics after restart. Only the newest live report
        # can approve a trial or withdraw the release.
        rows = ops.latest(4096, last)
        if rows and rows[-1][0] != last:
            progress.observe(rows)
            last, stamp, row = rows[-1]
            action = decide(row, now-stamp, source, target, slot, version, approved)
            if action == "source":
                for _, name in row.get("events", []):
                    if name in ("rollback", "verify_failed", "flash_failed", "rejected"):
                        action = "mismatch"
            if action == "mismatch":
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
