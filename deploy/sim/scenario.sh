#!/usr/bin/env bash
# 가짜 커널 로그에 줄을 넣습니다. agent 컨테이너가 tail 하고 있어서
# 넣는 즉시 판정 서버로 흘러갑니다.
#
#   ./scenario.sh oom      메모리가 모자라 커널이 프로세스를 죽입니다
#   ./scenario.sh xid48    GPU 에서 정정 불가 ECC 오류가 납니다
#   ./scenario.sh noise    아무 레코드에도 안 걸리는 줄 (안 남는 걸 보려고)
#   ./scenario.sh all      셋 다 순서대로
set -euo pipefail

C="${T2_SIM_AGENT:-t2-gpu-07}"
HOST="${T2_SIM_HOST:-gpu-07}"
LOG=/var/log/fake-kern.log

put() {  # 줄 하나 넣기
  # 따옴표가 섞인 커널 줄이 그대로 들어가야 해서 셸을 거치지 않고 표준입력으로 넣습니다.
  local line="$1"
  local ts; ts="$(date '+%Y-%m-%dT%H:%M:%S%z')"
  printf '%s %s kernel: %s\n' "$ts" "$HOST" "$line" \
    | docker exec -i "$C" tee -a "$LOG" >/dev/null
  printf '  → %s\n' "$line"
}

oom() {
  echo "[oom] 메모리 부족"
  put 'python invoked oom-killer: gfp_mask=0x140dca(GFP_HIGHUSER_MOVABLE|__GFP_COMP|__GFP_ZERO), order=0, oom_score_adj=0'
  put 'Out of memory: Killed process 31847 (python) total-vm:68492112kB, anon-rss:64221884kB, file-rss:0kB'
}

xid48() {
  echo "[xid48] GPU 정정 불가 ECC"
  put 'NVRM: Xid (PCI:0000:3b:00.0): 48, pid=31847, name=python, An uncorrectable double bit error (DBE) has been detected on GPU in the framebuffer at partition 3, subpartition 0.'
  sleep 2
  put 'NVRM: Xid (PCI:0000:3b:00.0): 48, pid=31847, name=python, An uncorrectable double bit error (DBE) has been detected on GPU in the framebuffer at partition 3, subpartition 0.'
}

noise() {
  echo "[noise] 아무 레코드에도 안 걸리는 줄"
  put 'eth0: Link is Up - 10Gbps/Full - flow control rx/tx'
  put 'audit: type=1400 audit(1763000000.123:456): apparmor="STATUS" operation="profile_load"'
}

case "${1:-all}" in
  oom)   oom ;;
  xid48) xid48 ;;
  noise) noise ;;
  all)   oom; echo; sleep 3; xid48; echo; sleep 3; noise ;;
  *)     echo "oom | xid48 | noise | all"; exit 2 ;;
esac

echo
echo "판정 결과 보기:"
echo "  화면   http://localhost:8420/"
echo "  JSON   curl -s http://localhost:8420/episodes | python3 -m json.tool"
