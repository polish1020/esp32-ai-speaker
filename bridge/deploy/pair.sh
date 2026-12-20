#!/bin/sh
set -eu
cd /var/lib/speaker-weixin
test ! -e account.json || { echo "Account already configured"; exit 1; }
install -d -m 2730 -o speaker-weixin -g dsh-speaker /run/speaker-wx-pair
trap 'rm -f /run/speaker-wx-pair/code; rmdir /run/speaker-wx-pair || true' EXIT
runuser -u speaker-weixin -- python3 -I /opt/speaker-bridge/weixin.py login
systemctl enable --now speaker-weixin.service
