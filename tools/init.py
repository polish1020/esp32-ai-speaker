"""Prepare local development identity. Never ship the private build directory."""
from pathlib import Path
import os
import secrets
import subprocess

root = Path(__file__).resolve().parents[1] / ".local"
root.mkdir(mode=0o700, exist_ok=True)
if os.name == "posix":
    os.umask(0o077)
key, cert = root / "device.key", root / "device.crt"
if key.exists() != cert.exists():
    raise SystemExit("Incomplete identity. Restore your .local backup before proceeding.")
if not key.exists():
    # LibreSSL defaults to explicit parameters, exceeding the firmware's PEM buffers.
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec",
                    "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-pkeyopt", "ec_param_enc:named_curve", "-nodes",
                    "-days", "3650", "-subj", "/CN=ai-speaker.local",
                    "-keyout", str(key), "-out", str(cert)], check=True)
token = root / "token"
if not token.exists():
    token.write_text(secrets.token_hex(32), encoding="ascii")
print("Local identity ready. Keep .local private and backed up.")
