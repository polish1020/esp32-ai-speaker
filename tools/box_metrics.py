"""Summarize private BOX telemetry from stdin without printing device IDs or messages."""

import argparse
import datetime
import statistics
import json
import sys


def summarize(lines, now):
    prev = {}
    last_final = None
    pending_wake = last_joined = None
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
        if not same or row["provider"] != prev["provider"]:
            pending_wake = last_joined = None
        stats = {"utc": ts, "age_s": int((now - stamp).total_seconds()),
                 "version": row["version"], "mode": row["provider"], "state": row["state"]}
        for k in ("cpu0", "cpu1", "ui_ms", "flush_ms", "backlog", "internal", "sd", "cached", "channel", "scans", "moves",
                  "ota_bytes", "ota_connect_ms", "ota_read_ms", "ota_write_ms",
                  "guard", "tool_online", "voice_probe", "send_max_ms", "idle_peak", "idle_floor"):
            if k in diag and not (k.startswith("cpu") and diag[k] == 101):
                stats[k] = diag[k]
        if diag.get("rssi_loss"):
            stats["rssi_dbm"] = -diag["rssi_loss"]
        if same and diag.get("node") and before.get("node") and diag["node"] != before["node"]:
            stats["node_changed"] = True
        if same:
            elapsed = row["uptime"] - prev["uptime"]
            for k in ("polls", "press", "touch_errors", "vad", "candidates", "wake", "speech",
                      "tts", "gaps", "dac_errors", "exits", "dropped", "lost",
                      "mn_limited", "mn_rejected", "weak_windows", "rx_overruns", "clip_frames", "guard_late_ms", "guard_quiet_ms",
                      "wake_audio_ms", "wake_compute_ms", "keyword_breaks", "queued_frames",
                      "sent_frames", "read_errors", "send_errors", "guarded_samples"):
                a, b = (prev, row) if k in ("dropped", "lost") else (before, diag)
                if k not in a or k not in b or b[k] < a[k]:
                    continue
                delta = b[k] - a[k]
                if k == "polls" and elapsed:
                    stats["poll_hz"] = round(delta / elapsed, 1)
                elif delta:
                    stats["new_" + k] = delta
            if stats.get("new_candidates") and "wake_score" in diag:
                stats["last_phrase"] = diag["wake_phrase"]
                stats["last_score"] = diag["wake_score"] / 1000
                if "mn_gate" in diag:
                    stats["last_gate"] = diag["mn_gate"] / 1000
                    stats["last_candidate_ms"] = diag["mn_at_ms"]
        # A wake event is posted by the UI for either a keyword or a tap.
        # Session.created may arrive in the next report. Never pair a fresh
        # wake with an older retained timestamp or a different boot/provider.
        if row["provider"] == "agent":
            for ms, event in row.get("events", ()):
                if event == "wake":
                    pending_wake = ms
            joined = diag.get("joined_ms", 0)
            if pending_wake is not None and joined and joined != last_joined and joined >= pending_wake:
                if joined - pending_wake <= 30000:
                    stats["wake_to_joined_ms"] = joined - pending_wake
                pending_wake = None
                last_joined = joined
            if row["state"] == "Idle":
                pending_wake = None
        final, text, pcm = [diag.get(k, 0) for k in ("final_ms", "text_ms", "pcm_ms")]
        if (row["provider"] == "agent" and diag.get("joined_ms", 0) > 0
                and diag["joined_ms"] <= final <= text <= pcm and last_final != final):
            stats.update(final_to_text_ms=text-final, text_to_pcm_ms=pcm-text)
            last_final = final
        prev = row
        yield stats


def idle_samples(lines, *, with_vad=False):
    """Compare normal idle intervals, selecting either quiet or VAD-active samples."""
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
        if "vad" not in before or d.get("vad", -1) < before["vad"]:
            continue
        if (d["vad"] > before["vad"]) != with_vad:
            continue
        if any(k not in d or d[k] != before.get(k) for k in
               ("epoch", "press", "wake", "tts", "touch_errors", "dac_errors")):
            continue
        if any(d.get(k, 101) > 100 for k in ("cpu0", "cpu1")) or not d.get("ui_ms"):
            continue
        if "polls" not in before or d.get("polls", -1) < before["polls"]:
            continue
        groups.setdefault((row["version"], row["provider"]), []).append(
            (d["cpu0"], d["cpu1"], d["ui_ms"], d["polls"] - before["polls"], elapsed))
    for (version, mode), intervals in groups.items():
        c0, c1, ui, polls, seconds = zip(*intervals)
        yield dict(version=version, mode=mode, with_vad=with_vad, intervals=len(ui), seconds=sum(seconds),
                   ui_above_100ms=sum(peak > 100 for peak in ui),
                   cpu0_median=statistics.median(c0), cpu1_median=statistics.median(c1),
                   ui_peak_median_ms=statistics.median(ui), ui_peak_max_ms=max(ui),
                   poll_hz=round(sum(polls) / sum(seconds), 1))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--idle", action="store_true", help="Compare quiet idle windows only")
    group.add_argument("--idle-vad", action="store_true", help="Compare idle windows with new VAD activity")
    args = parser.parse_args()
    try:
        entries = (idle_samples(sys.stdin, with_vad=args.idle_vad) if args.idle or args.idle_vad else
                   summarize(sys.stdin, datetime.datetime.now(datetime.timezone.utc)))
        for entry in entries:
            print(json.dumps(entry, ensure_ascii=False))
    except (ValueError, KeyError, TypeError):
        raise SystemExit("Expected timestamped BOX logs from cloud_ops logs") from None
