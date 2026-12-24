"""Summarize private BOX telemetry from stdin without printing device IDs or messages."""

import datetime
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


if __name__ == "__main__":
    try:
        for entry in summarize(sys.stdin, datetime.datetime.now(datetime.timezone.utc)):
            print(json.dumps(entry, ensure_ascii=False))
    except (ValueError, KeyError, TypeError):
        raise SystemExit("Expected timestamped BOX logs from cloud_ops logs") from None
