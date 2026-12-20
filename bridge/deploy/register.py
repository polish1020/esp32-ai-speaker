"""Merge into the two existing profile patches as the Harness user."""
import fcntl
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

import yaml

root = Path.home() / ".dsh/profiles"
workspace = "--workspace" in sys.argv
entry = Path(__file__).with_name("workspace.yml" if workspace else "harness.yml").read_text()
os.umask(0o077)
with (root / ".plan-sync.lock").open("a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    for name in (["web"] if workspace else ["headless", "web"]):
        path = root / name / "cordis.patch.yml"
        text = path.read_text()
        existing = yaml.safe_load(text)
        target = yaml.safe_load(entry)[0]["insert"][0]
        rows = [item for row in existing for item in row.get("insert", [row])]
        if target in rows:
            continue
        if any(row.get("id") == target["id"] or
               (not workspace and (row.get("config") or {}).get("serverName") == "speaker")
               for row in rows):
            raise ValueError("Conflicting profile entry")
        updated = text.rstrip() + "\n" + entry
        if yaml.safe_load(updated) != existing + yaml.safe_load(entry):
            raise ValueError("Unexpected profile change")
        with NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
            f.write(updated)
        try:
            if path.read_text() != text:
                raise ValueError("Concurrent edit")
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)
