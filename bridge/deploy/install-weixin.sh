#!/bin/sh
set -eu
cd /opt/speaker-bridge
chmod 644 *.py *.mjs; chmod -R a+rX deploy
id speaker-weixin >/dev/null 2>&1 || useradd --system -U --no-create-home --shell /usr/sbin/nologin speaker-weixin
install -d -o speaker-weixin -g speaker-weixin -m700 /var/lib/speaker-weixin
install -d -o dsh-speaker -g dsh-speaker -m700 /var/lib/dsh-speaker/weixin-workspace
install -m644 deploy/speaker-w*.service deploy/speaker-wx-agent.socket /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now speaker-wx-agent.socket
runuser -u dsh-speaker -- python3 -I deploy/register.py --workspace
