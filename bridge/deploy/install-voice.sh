#!/bin/sh
# Run on the existing LX06 + DSH host after staging the voice files.
set -eu
cd /opt/speaker-bridge
test -x /opt/dsh-speaker/node/bin/node
test -f /etc/systemd/system/lx06-ai@.service
test -f /opt/lx06-service/model.py
test -r /etc/speaker-bridge/voice-speech.key
test -d node_modules/ws
test -f lab/catalog.js
chmod 755 lab
chmod 644 lab/catalog.js
site=/etc/nginx/sites-available/dsh-speaker
grep -qF 'include /etc/nginx/snippets/speaker-device.conf;' "$site"
id speaker-voice >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin speaker-voice
umask 077
test -e /etc/speaker-bridge/voice.key || openssl rand -hex 32 > /etc/speaker-bridge/voice.key
chmod 600 /etc/speaker-bridge/voice.key /etc/speaker-bridge/voice-speech.key
chmod 644 voice*.mjs
install -m644 deploy/speaker-voice.service deploy/box-voice.socket /etc/systemd/system/
# A separate socket with the identical relay entry point, not a new Harness.
sed 's/RuntimeDirectory=lx06-ai-/RuntimeDirectory=box-voice-/' /etc/systemd/system/lx06-ai@.service > /etc/systemd/system/box-voice@.service
chmod 644 /etc/systemd/system/box-voice@.service
install -m644 deploy/voice.nginx /etc/nginx/snippets/speaker-voice.conf
if ! grep -qF 'include /etc/nginx/snippets/speaker-voice.conf;' "$site"; then
    sed -i '/include .*speaker-device.conf;/a\    include /etc/nginx/snippets/speaker-voice.conf;' "$site"
fi
nginx -t
systemctl daemon-reload
systemctl enable --now box-voice.socket
systemctl enable speaker-voice.service
systemctl restart speaker-voice.service
systemctl reload nginx
