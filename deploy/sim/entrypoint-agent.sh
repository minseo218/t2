#!/usr/bin/env bash
# 볼 쪽. 상주하는 건 줄을 흘려보내는 것 하나뿐입니다.
set -euo pipefail

SERVER="${T2_SERVER:-http://t2-server:8420}"
HOST="${T2_HOST:-gpu-07}"
KERNLOG=/var/log/fake-kern.log

echo "판정 서버를 기다립니다 — $SERVER"
for _ in $(seq 60); do
  curl -sf "$SERVER/health" >/dev/null 2>&1 && break
  sleep 1
done
curl -sf "$SERVER/health" || { echo "서버가 안 떴습니다"; exit 1; }
echo

/src/deploy/install.sh agent --server "$SERVER" --prefix /opt/t2 --no-systemd

# ── 상시 사실 — 평소에 미리 올려 두는 것 ─────────────────
# 버전 축은 여기서 옵니다. 장애 때 뜨는 게 아니라 멀쩡할 때 올라가 있어야 합니다.
echo
echo "── 상시 사실 올리기 ────────────────────────"
/opt/t2/venv/bin/t2 collect --packs /opt/t2/packs --standing --out /tmp/standing.yaml || true
curl -sfT /tmp/standing.yaml "$SERVER/standing/$HOST" && echo "  올렸습니다 — $HOST"

# ── 줄 흘려보내기 ───────────────────────────────────────
# 진짜 서버에서는 journalctl -k -f 입니다. 여기서는 가짜 커널 로그를 tail 합니다.
: > "$KERNLOG"
echo
echo "── 줄 전송 시작 (scenario.sh 로 줄을 넣으세요) ──"
exec tail -n0 -F "$KERNLOG" \
  | /opt/t2/venv/bin/t2 send --server "$SERVER" --host "$HOST" --source journal
