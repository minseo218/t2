#!/usr/bin/env bash
# 판정하는 쪽. install.sh 로 깔고 그 자리에서 띄웁니다.
# 컨테이너에는 systemd 가 없으니 --no-systemd 로 깔고 serve 를 직접 돕니다.
set -euo pipefail

/src/deploy/install.sh server \
  --prefix /opt/t2 --state /var/lib/t2 \
  --bind 0.0.0.0 --port 8420 \
  --no-systemd

echo
echo "── serve 시작 ──────────────────────────────"
exec /opt/t2/venv/bin/t2 serve \
  --packs /opt/t2/packs --db /var/lib/t2/server.db \
  --bind 0.0.0.0 --port 8420
