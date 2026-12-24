"""Summarize private BOX telemetry from stdin without printing device IDs or messages."""

import argparse
import datetime
import statistics
import json
import sys


def summarize(lines, now):
    prev = {}
    last_final = None
    for line in lines:
        if not line.strip():
            continue
        ts, raw = line.split(" ", 1)
        stamp = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        row = json.loads(raw)
        diag = row.get("diag", {})
        before = prev.get("diag", {})
        same = prev and row["boot"] == prev["boot"] and row["uptime"] >= prev["uptime"]
        if not same:
            last_final = None
        stats = {"utc": ts, "age_s": int((now - stamp).total_seconds()),
                 "version": row["version"], "mode": row["provider"], "state": row["state"]}
        for k in ("cpu0", "cpu1", "ui_ms", "flush_ms", "backlog", "internal", "sd", "cached"):
            if k in diag and not (k.startswith("cpu") and diag[k] == 101):
                stats[k] = diag[k]
        if diag.get("rssi_loss"):
            stats["rssi_dbm"] = -diag["rssi_loss"]
        if same:
            elapsed = row["uptime"] - prev["uptime"]
            for k in ("polls", "press", "touch_errors", "vad", "candidates", "wake", "speech",
                      "tts", "gaps", "dac_errors", "exits", "dropped", "lost"):
                a, b = (prev, row) if k in ("dropped", "lost") else (before, diag)
                if k not in a or k not in b or b[k] < a[k]:
                    continue
                delta = b[k] - a[k]
                if k == "polls" and elapsed:
                    stats["poll_hz"] = round(delta / elapsed, 1)
                elif delta:
                    stats["new_" + k] = delta
        final, text, pcm = [diag.get(k, 0) for k in ("final_ms", "text_ms", "pcm_ms")]
        if (row["provider"] == "agent" and diag.get("joined_ms", 0) > 0
                and diag["joined_ms"] <= final <= text <= pcm and last_final != final):
            stats.update(final_to_text_ms=text-final, text_to_pcm_ms=pcm-text)
            last_final = final
        prev = row
        yield stats


def idle_samples(lines):
    """Compare undisturbed, normal cadence heartbeat intervals by firmware and mode."""
    groups = {}
    prev = None
    for line in lines:
        if not line.strip():
            continue
        row = json.loads(line.split(" ", 1)[1])
        d = row.get("diag", {})
        prior, prev = prev, row
        if not prior or any(row[k] != prior[k] for k in ("version", "boot", "provider")):
            continue
        elapsed = row["uptime"] - prior["uptime"]
        if not 28 <= elapsed <= 35 or row.get("events"):
            continue
        if any(r["pending"] or not r["afe"] or r["state"] != "Idle"
               or r.get("diag", {}).get("cached") for r in (prior, row)):
            continue
        before = prior.get("diag", {})
        if any(k not in d or d[k] != before.get(k) for k in
               ("epoch", "vad", "press", "wake", "tts", "touch_errors", "dac_errors")):
            continue
        if any(d.get(k, 101) > 100 for k in ("cpu0", "cpu1")) or not d.get("ui_ms"):
            continue
        if "polls" not in before or d.get("polls", -1) < before["polls"]:
            continue
        groups.setdefault((row["version"], row["provider"]), []).append(
            (d["cpu0"], d["cpu1"], d["ui_ms"], d["polls"] - before["polls"], elapsed))
    for (version, mode), intervals in groups.items():
        c0, c1, ui, polls, seconds = zip(*intervals)
        yield dict(version=version, mode=mode, intervals=len(ui), seconds=sum(seconds),
                   cpu0_median=statistics.median(c0), cpu1_median=statistics.median(c1),
                   ui_peak_median_ms=statistics.median(ui), ui_peak_max_ms=max(ui),
                   poll_hz=round(sum(polls) / sum(seconds), 1))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--idle", action="store_true", help="Compare quiet idle windows only")
    try:
        entries = (idle_samples(sys.stdin) if parser.parse_args().idle else
                   summarize(sys.stdin, datetime.datetime.now(datetime.timezone.utc)))
        for entry in entries:
            print(json.dumps(entry, ensure_ascii=False))
    except (ValueError, KeyError, TypeError):
        raise SystemExit("Expected timestamped BOX logs from cloud_ops logs") from None
