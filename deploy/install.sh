#!/usr/bin/env bash
#
# T2 설치. 역할이 둘이라 **무엇을 까는지 먼저 고릅니다.**
#
#   server   판정하는 쪽. 상주하고 포트를 엽니다. 장애가 안 나는 서버에 둡니다
#   agent    볼 쪽. 상시 사실을 하루 한 번 올리고 줄을 흘려보냅니다. 상주 안 합니다
#
# 엔진과 팩을 따로 깝니다. 휠에 팩이 없는 건 레코드가 매일 바뀌기 때문입니다 —
# 넣으면 판 올릴 때마다 지식이 굳습니다.
#
# 하는 일을 **먼저 찍고 나서** 합니다. 모르는 채로 /opt 와 systemd 를 건드리면
# 나중에 무엇을 지워야 하는지 아무도 모릅니다.

set -euo pipefail

ROLE=""
SERVER=""
SCRAPE=""
OTEL=""
PREFIX="/opt/t2"
STATE="/var/lib/t2"
PORT="8420"
BIND="127.0.0.1"
SERVICE_USER="t2"
WHEEL=""
USE_SYSTEMD=1
DRY=0

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"

# ── 말하기 ────────────────────────────────────────────────

if [ -t 1 ]; then B=$'\033[1m'; D=$'\033[2m'; Y=$'\033[33m'; R=$'\033[31m'; N=$'\033[0m'
else B=""; D=""; Y=""; R=""; N=""; fi

say()  { printf '%s\n' "$*"; }
step() { printf '\n%s%s%s\n' "$B" "$*" "$N"; }
note() { printf '  %s%s%s\n' "$D" "$*" "$N"; }
warn() { printf '  %s%s%s\n' "$Y" "$*" "$N" >&2; }
die()  { printf '\n%s%s%s\n' "$R" "$*" "$N" >&2; exit 1; }
run()  { if [ "$DRY" = 1 ]; then note "(안 함) $*"; else "$@"; fi; }

usage() {
  cat <<'EOF'
T2 설치

  install.sh server [옵션]
  install.sh agent --server http://t2:8420 [옵션]

옵션
  --server URL      판정 서버 주소 (agent 에 필요)
  --prefix 경로     엔진과 팩을 깔 곳 (기본 /opt/t2)
  --state 경로      발생 기록을 둘 곳 (기본 /var/lib/t2, server 만)
  --port 번호       서버 포트 (기본 8420)
  --bind 주소       서버가 들을 주소 (기본 127.0.0.1)
  --scrape 파일     exporter 의 /metrics 를 주기적으로 읽습니다 (server 만)
  --otel URL        판정을 OTLP/HTTP(JSON)로 내보낼 곳 (server 만, 기본 안 보냄)
  --wheel 파일      미리 만든 휠로 깝니다 (없으면 소스에서 빌드)
  --user 이름       서비스를 돌릴 계정 (기본 t2)
  --no-systemd      유닛을 안 만듭니다. 명령만 알려줍니다
  --dry-run         무엇을 할지만 찍고 아무것도 안 합니다

예
  sudo ./install.sh server --bind 0.0.0.0
  sudo ./install.sh agent --server http://t2:8420
  ./install.sh server --prefix ~/t2 --state ~/t2/var --no-systemd
EOF
}

# ── 인자 ──────────────────────────────────────────────────

[ $# -gt 0 ] || { usage; exit 2; }
case "$1" in
  server|agent) ROLE="$1"; shift ;;
  -h|--help)    usage; exit 0 ;;
  *)            usage; die "역할을 고르세요: server 또는 agent" ;;
esac

while [ $# -gt 0 ]; do
  case "$1" in
    --server)     SERVER="${2:?--server 에 주소가 없습니다}"; shift 2 ;;
    --prefix)     PREFIX="${2:?}"; shift 2 ;;
    --state)      STATE="${2:?}"; shift 2 ;;
    --port)       PORT="${2:?}"; shift 2 ;;
    --bind)       BIND="${2:?}"; shift 2 ;;
    --scrape)     SCRAPE="${2:?--scrape 에 파일이 없습니다}"; shift 2 ;;
    --otel)       OTEL="${2:?--otel 에 주소가 없습니다}"; shift 2 ;;
    --wheel)      WHEEL="${2:?}"; shift 2 ;;
    --user)       SERVICE_USER="${2:?}"; shift 2 ;;
    --no-systemd) USE_SYSTEMD=0; shift ;;
    --dry-run)    DRY=1; shift ;;
    -h|--help)    usage; exit 0 ;;
    *)            usage; die "모르는 옵션입니다: $1" ;;
  esac
done

[ "$ROLE" = agent ] && [ -z "$SERVER" ] && die "agent 는 --server 가 있어야 합니다. 줄을 어디로 보낼지 모릅니다."
[ -n "$SCRAPE" ] && [ "$ROLE" != server ] && die "--scrape 는 server 만 씁니다. 긁는 건 판정하는 쪽입니다."
# **없는 파일로 유닛을 쓰면 서버가 안 뜹니다.** 깔고 나서 아는 것보다 지금 아는 게 낫습니다.
[ -n "$SCRAPE" ] && [ ! -f "$SCRAPE" ] && die "$SCRAPE 가 없습니다."
# **절대 경로로 바꿉니다.** 유닛은 어디서 도는지 모릅니다 — 상대 경로를
# 그대로 적으면 깔 때는 멀쩡하고 재부팅 뒤에 못 찾습니다.
[ -n "$SCRAPE" ] && SCRAPE="$(cd "$(dirname "$SCRAPE")" && pwd)/$(basename "$SCRAPE")"
[ -n "$SCRAPE" ] && SCRAPE_OPT=" --scrape $SCRAPE" || SCRAPE_OPT=""
[ -n "$OTEL" ] && [ "$ROLE" != server ] && die "--otel 은 server 만 씁니다. 내보내는 건 판정하는 쪽입니다."
# **기본은 안 보냅니다.** 폐쇄망에서 기본이 바깥으로 나가면 안 됩니다.
OTEL="${OTEL%/}"
[ -n "$OTEL" ] && OTEL_OPT=" --otel $OTEL" || OTEL_OPT=""
SERVER="${SERVER%/}"

VENV="$PREFIX/venv"
PACKS="$PREFIX/packs"
T2="$VENV/bin/t2"

# ── 파이썬 ────────────────────────────────────────────────

step "1. 파이썬"

# 3.11 미만이면 엔진이 안 돕니다(pyproject 의 requires-python). 배포판 기본이
# 3.9·3.10 인 곳이 많아서 **여기가 제일 흔한 걸림돌**입니다.
PY=""
for cand in python3.13 python3.12 python3.11 python3; do
  command -v "$cand" >/dev/null 2>&1 || continue
  if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)' 2>/dev/null; then
    PY="$cand"; break
  fi
done
[ -n "$PY" ] || die "파이썬 3.11 이상이 필요합니다.
  지금: $(python3 --version 2>&1 || echo '없음')
  RHEL/Rocky 9  : sudo dnf install -y python3.11
  Ubuntu 22.04  : 따로 받아야 합니다 (24.04 는 기본이 3.12)"
note "$($PY --version) — $(command -v "$PY")"

# ── 하는 일 ───────────────────────────────────────────────

step "2. 할 일"
note "역할      $ROLE"
note "엔진      $VENV"
note "팩        $PACKS"
[ "$ROLE" = server ] && note "발생 기록 $STATE/server.db"
[ "$ROLE" = server ] && note "들을 곳   $BIND:$PORT"
[ -n "$SCRAPE" ] && note "긁을 곳   $SCRAPE"
[ -n "$OTEL" ] && note "내보낼 곳 $OTEL  (OTLP/HTTP JSON, 판정만)"
[ "$ROLE" = agent ]  && note "보낼 곳   $SERVER"
if [ "$USE_SYSTEMD" = 1 ] && command -v systemctl >/dev/null 2>&1; then
  note "유닛      /etc/systemd/system/"
else
  USE_SYSTEMD=0
  note "유닛      안 만듭니다 (명령을 알려드립니다)"
fi

[ -d "$SRC/packs" ] || die "팩을 못 찾았습니다 — $SRC/packs
  이 스크립트는 저장소 안의 deploy/ 에서 돌아야 합니다."

if [ "$ROLE" = server ] && [ "$BIND" != "127.0.0.1" ] && [ "$BIND" != "localhost" ]; then
  warn "$BIND 로 엽니다. 인증이 없습니다 — 방화벽이나 앞단을 꼭 두세요."
fi

# ── 깔기 ──────────────────────────────────────────────────

step "3. 엔진"
run mkdir -p "$PREFIX"
[ "$ROLE" = server ] && run mkdir -p "$STATE"

if [ ! -d "$VENV" ]; then
  # python3-venv 가 없는 데비안 계열이 흔합니다. 터지면 이유를 말해 줍니다.
  run "$PY" -m venv "$VENV" || die "venv 를 못 만들었습니다.
  Debian/Ubuntu : sudo apt-get install -y python3-venv"
  [ "$DRY" = 1 ] || note "새로 만들었습니다"
else
  note "이미 있습니다 — 그대로 씁니다"
fi

if [ -n "$WHEEL" ]; then
  [ -f "$WHEEL" ] || die "휠이 없습니다 — $WHEEL"
  run "$VENV/bin/pip" install -q --disable-pip-version-check --upgrade "$WHEEL"
  [ "$DRY" = 1 ] || note "휠에서 깔았습니다 — $(basename "$WHEEL")"
else
  # 소스가 읽기 전용으로 붙어 있을 수 있습니다(-v ...:ro). 빌드가 거기에
  # 쓰려다 터지므로 복사해 두고 깝니다.
  BUILD="$SRC"
  if [ ! -w "$SRC" ]; then
    BUILD="$(mktemp -d)/t2"
    run cp -r "$SRC" "$BUILD"
    [ "$DRY" = 1 ] || note "소스가 읽기 전용이라 복사했습니다"
  fi
  run "$VENV/bin/pip" install -q --disable-pip-version-check --upgrade "$BUILD"
  [ "$DRY" = 1 ] || note "소스에서 깔았습니다"
fi
[ "$DRY" = 1 ] || note "$("$T2" --version)"

step "4. 팩"
run rm -rf "$PACKS"
run cp -r "$SRC/packs" "$PACKS"
if [ "$DRY" = 0 ]; then
  COUNT=$(find "$PACKS" -name '*.yaml' -path '*/issues/*' | wc -l | tr -d ' ')
  note "레코드 $COUNT 건"
  "$T2" verify --packs "$PACKS" >/dev/null 2>&1 \
    && note "검증 통과" \
    || warn "t2 verify 가 할 말이 있습니다 — 나중에 '$T2 verify --packs $PACKS' 로 보세요"
fi

# ── 유닛 ──────────────────────────────────────────────────

unit() { # 이름, 내용
  if [ "$DRY" = 1 ]; then note "(안 함) /etc/systemd/system/$1 쓰기"; return; fi
  printf '%s' "$2" > "/etc/systemd/system/$1"
  note "/etc/systemd/system/$1"
}

if [ "$ROLE" = server ]; then
  step "5. 서비스"
  if [ "$USE_SYSTEMD" = 1 ]; then
    id -u "$SERVICE_USER" >/dev/null 2>&1 || run useradd -r -s /usr/sbin/nologin "$SERVICE_USER"
    run chown -R "$SERVICE_USER:$SERVICE_USER" "$STATE" "$PREFIX"
    unit t2.service "[Unit]
Description=T2 — Known Issue 판정
After=network.target

[Service]
ExecStart=$T2 serve --packs $PACKS --db $STATE/server.db --bind $BIND --port $PORT$SCRAPE_OPT$OTEL_OPT
Restart=always
RestartSec=5
User=$SERVICE_USER
Group=$SERVICE_USER
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
ReadWritePaths=$STATE

[Install]
WantedBy=multi-user.target
"
    run systemctl daemon-reload
    # `enable --now` 는 **이미 돌고 있으면 아무것도 안 합니다.** 그래서 깔기만
    # 하고 예전 프로세스가 그대로 남습니다 — 설치는 멀쩡히 끝나고 health 도
    # 답하는데 레코드는 지난달 것입니다. 12/9 에 데모 서버에서 그렇게 됐습니다.
    # 올린 것을 쓰게 하려면 다시 띄워야 합니다. `restart` 는 꺼져 있으면 켜고,
    # 돌고 있으면 새로 띄웁니다.
    run systemctl enable t2.service
    run systemctl restart t2.service
  else
    note "직접 띄우세요:"
    say  "    $T2 serve --packs $PACKS --db $STATE/server.db --bind $BIND --port $PORT$SCRAPE_OPT$OTEL_OPT"
  fi
else
  step "5. 상시 사실 — 하루 한 번"
  # 로그를 뺀 열 줄짜리입니다. 장애 중에 안 바뀌니 멀쩡할 때 미리 뜹니다.
  CRON="/etc/cron.d/t2-standing"
  LINE="17 7 * * * root $T2 collect --packs $PACKS --standing --out /tmp/t2-standing.yaml && curl -sfT /tmp/t2-standing.yaml $SERVER/standing/\$(hostname)"
  if [ -d /etc/cron.d ] && [ "$DRY" = 0 ]; then
    printf '%s\n' "$LINE" > "$CRON"; note "$CRON"
  else
    note "cron 에 넣으세요:"; say "    $LINE"
  fi
  warn "커널이나 드라이버를 올렸으면 그 자리에서 한 번 더 돌리세요. 안 그러면"
  warn "업그레이드 직후 — 제일 위험한 때 — 버전 축이 어제 기준으로 답합니다."

  step "6. 줄 보내기"
  if [ "$USE_SYSTEMD" = 1 ]; then
    # --lines=0 이 없으면 재시작할 때마다 과거 로그를 다시 보냅니다.
    unit t2-send.service "[Unit]
Description=T2 — 커널 로그를 판정 서버로
After=network.target systemd-journald.service

[Service]
ExecStart=/bin/sh -c '/usr/bin/journalctl -k -f -o short-iso --lines=0 | $T2 send --server $SERVER --host %H --source dmesg'
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
"
    run systemctl daemon-reload
    run systemctl enable t2-send.service
    run systemctl restart t2-send.service
  else
    note "직접 띄우세요:"
    say  "    journalctl -k -f -o short-iso --lines=0 | $T2 send --server $SERVER --host \$(hostname) --source dmesg"
  fi
fi

# ── 확인 ──────────────────────────────────────────────────

step "끝났습니다"
if [ "$DRY" = 1 ]; then note "아무것도 안 했습니다 (--dry-run)"; exit 0; fi

if [ "$ROLE" = server ]; then
  WHERE="$BIND"; [ "$WHERE" = "0.0.0.0" ] && WHERE="127.0.0.1"
  # 유닛을 안 만들었으면 **아무도 안 띄웠습니다.** 그걸 두드려 보고 "응답이
  # 없다"고 말하면 설치가 실패한 것처럼 읽힙니다.
  if [ "$USE_SYSTEMD" = 1 ] && command -v curl >/dev/null 2>&1; then
    # 다시 띄우는 동안은 응답이 없습니다. 레코드를 다 읽고 나야 답하는데,
    # 레코드는 계속 늘어나니 넉넉히 기다립니다(30초).
    for _ in $(seq 60); do
      ANSWER="$(curl -sf "http://$WHERE:$PORT/health" 2>/dev/null || true)"
      [ -n "$ANSWER" ] && break
      sleep 0.5
    done
    if [ -n "${ANSWER:-}" ]; then
      note "살아 있습니다 — $ANSWER"
    else
      warn "아직 응답이 없습니다. systemctl status t2 로 보세요."
    fi
  fi
  say ""
  say "  화면   http://$WHERE:$PORT/"
  say "  확인   curl -s http://$WHERE:$PORT/health"
  say ""
  say "  이 서버에는 볼 서버들이 줄을 보냅니다. 그쪽에서:"
  say "    sudo ./install.sh agent --server http://<이 서버>:$PORT"
else
  say ""
  say "  지금 바로 한 줄 넣어 보려면:"
  say "    curl -sXPOST $SERVER/lines -H 'Content-Type: application/json' \\"
  say "      -d '{\"host\":\"'\"\$(hostname)\"'\",\"source\":\"journal\",\"line\":\"kernel: Out of memory: Killed process 1 (x) total-vm:1kB\"}'"
  say ""
  say "  보내는 중인지:  systemctl status t2-send"
fi
