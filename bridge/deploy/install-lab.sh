#!/bin/sh
# Run after the BOX gateway has been installed. The lab and BOX share one slot.
set -eu
cd /opt/speaker-bridge
host=${1:?Pass the HTTPS hostname of the owner DSH site}
case "$host" in *[!a-zA-Z0-9.-]*) exit 1;; esac
site=/etc/nginx/sites-available/dsh-speaker
grep -Fq "server_name $host;" "$site"
grep -Fq 'include /etc/nginx/snippets/speaker-voice.conf;' "$site"
test -f lab/index.html
chmod 755 lab
chmod 644 lab/* voice*.mjs
install -d /etc/systemd/system/speaker-voice.service.d
printf '[Service]\nEnvironment=SPEAKER_LAB_ORIGIN=https://%s\n' "$host" >/etc/systemd/system/speaker-voice.service.d/browser.conf
install -m644 deploy/lab.nginx /etc/nginx/snippets/speaker-lab.conf
if ! grep -qF 'include /etc/nginx/snippets/speaker-lab.conf;' "$site"; then
    sed -i '/include .*speaker-voice.conf;/a\    include /etc/nginx/snippets/speaker-lab.conf;' "$site"
fi
nginx -t
systemctl daemon-reload
systemctl restart speaker-voice
systemctl reload nginx
