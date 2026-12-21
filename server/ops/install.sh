#!/bin/sh
# Install the standalone loopback service. Add the nginx include separately on HTTPS only.
set -eu
cd "$(dirname "$0")"
if ! id speaker-ops >/dev/null 2>&1; then
    useradd --system --user-group --home-dir /var/lib/speaker-ops --shell /usr/sbin/nologin speaker-ops
fi
install -d -m 0755 /opt/speaker-ops
install -d -m 2750 -g speaker-ops /etc/speaker-ops
install -m 0644 ops.py /opt/speaker-ops/ops.py
install -m 0644 speaker-ops.service /etc/systemd/system/
install -m 0644 speaker-ops.conf /etc/nginx/snippets/
python3 -I /opt/speaker-ops/ops.py init
systemctl daemon-reload
systemctl enable speaker-ops
systemctl restart speaker-ops
systemctl is-active speaker-ops
