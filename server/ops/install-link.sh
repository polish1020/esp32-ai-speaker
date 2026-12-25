#!/bin/sh
# One-time install on the existing paired ECS. Does not touch the temporary
# services, security groups or shared relays. Do not regenerate pinned keys!
set -eu
umask 027
cd "$(dirname "$0")"
base=/opt/box-link
ws=/opt/box-link-voice
test "$(id -u)" = 0
test ! -e "$base" && test ! -e "$ws" || exit 1
test ! -e /etc/systemd/system/box-link.service
test ! -e /etc/systemd/system/box-link-voice.service
test -s /etc/speaker-ops/sign.pem
test -s /etc/speaker-ops/device
ip=$(python3 - <<'PY'
import ssl, ipaddress
def address(name):
    cert = ssl._ssl._test_decode_cert('/opt/'+name+'/server.crt')
    ip, = [str(ipaddress.IPv4Address(v)) for k,v in cert['subjectAltName'] if k=='IP Address']
    return ip
ip = address('box-visit')
if ip != address('box-voice-visit'):
    raise SystemExit('Different paired endpoints')
print(ip)
PY
)
install -d -m 750 -g speaker-ops "$base"
install -d -m 2750 -g speaker-ops "$base/release"
ln -s /etc/speaker-ops/sign.pem "$base/release/sign.pem"
install -g speaker-ops -m 640 private_ops.py ops.py watch_trial.py "$base/"
install -d -m 755 "$ws"
install -m 644 box-link-voice.conf "$ws/voice.conf"
date -u -d '2036-12-01 00:00:00 UTC' +%s > "$base/until"
for file in "$base/server" "$ws/voice"; do
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
        -subj '/CN=BOX Link' -addext "subjectAltName=IP:$ip" \
        -addext 'basicConstraints=critical,CA:TRUE' -days 3800 -sha256 \
        -out "$file.crt" -keyout "$file.key" 2>/dev/null
done
chmod 600 "$ws/voice.key"
chmod 644 "$ws/voice.crt"
install -g speaker-ops -m 640 "$ws/voice.crt" "$base/voice.crt"
chgrp speaker-ops "$base"/server.* "$base/until"
chmod 640 "$base"/server.* "$base/until"
python3 -I "$base/private_ops.py" enrollment "$ip" >/dev/null
install -m 644 box-link.service box-link-voice.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now box-link.service box-link-voice.service
