#!/bin/sh
# Run as root on the Harness host. Keeps enrollment and target across upgrades.
set -eu
cd /opt/speaker-bridge
chmod 644 *.mjs package*.json
domain=${1:?Pass the HTTPS hostname}
case "$domain" in *[!a-z0-9.-]*) exit 2;; esac
id speaker-bridge >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin speaker-bridge
install -d -m 700 /etc/speaker-bridge
(
    umask 077
    cd /etc/speaker-bridge
    for name in simulator device; do
        if [ ! -e "$name.key" ]; then openssl rand -hex 32 >"$name.key"; fi
    done
    if [ ! -e target ]; then echo 'SPEAKER_TARGET=simulator' >target; fi
    echo "SPEAKER_URL=wss://$domain/speaker/v1" >simulator
)
install -m 644 deploy/speaker-bridge.service deploy/speaker-simulator.service /etc/systemd/system/
install -m 644 deploy/device.nginx /etc/nginx/snippets/speaker-device.conf
site=/etc/nginx/sites-available/dsh-speaker
grep -Fq "server_name $domain;" "$site"
if ! grep -q 'include /etc/nginx/snippets/speaker-device.conf;' "$site"; then
    grep -q 'listen 443 ssl;$' "$site"
    sed -i '/listen 443 ssl;$/a\    include /etc/nginx/snippets/speaker-device.conf;' "$site"
fi
nginx -t
systemctl daemon-reload
systemctl enable speaker-bridge.service
systemctl restart speaker-bridge.service
systemctl reload nginx
if grep -qx SPEAKER_TARGET=simulator /etc/speaker-bridge/target; then
    systemctl enable speaker-simulator.service
    systemctl restart speaker-simulator.service
fi
