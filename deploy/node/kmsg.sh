#!/usr/bin/env bash
# 커널 링버퍼에 줄을 직접 적습니다. **노드에서 root 로 돕니다.**
#
#   sudo ./kmsg.sh xid48    GPU 정정 불가 ECC (Xid 48)
#   sudo ./kmsg.sh xid79    GPU 가 버스에서 떨어짐 (Xid 79)
#   sudo ./kmsg.sh oom      메모리가 모자라 커널이 프로세스를 죽임
#   sudo ./kmsg.sh noise    아무 레코드에도 안 걸리는 줄
#   sudo ./kmsg.sh all      넷 다
#
# /dev/kmsg 에 쓰면 **진짜 커널 로그가 됩니다** — journald 가 _TRANSPORT=kernel
# 로 받고, dmesg 에도 보입니다. 그래서 Vector 가 평소와 똑같이 집어 갑니다.
# 가짜 파일을 tail 하는 것과 달리 수집 경로를 하나도 안 건너뜁니다.
#
# 적은 줄은 **지워지지 않습니다.** 링버퍼라 밀려날 뿐입니다. 재부팅하면
# 사라집니다. 검증용 장비에서만 쓰세요.
set -euo pipefail

if [ ! -w /dev/kmsg ]; then
  echo "/dev/kmsg 에 못 씁니다. sudo 로 돌리세요." >&2
  exit 1
fi

put() {
  printf '%s\n' "$1" > /dev/kmsg
  printf '  → %s\n' "$1"
}

xid48() {
  echo "[xid48] GPU 정정 불가 ECC"
  put 'NVRM: Xid (PCI:0000:3b:00.0): 48, pid=31847, name=python, An uncorrectable double bit error (DBE) has been detected on GPU in the framebuffer at partition 3, subpartition 0.'
  sleep 2
  put 'NVRM: Xid (PCI:0000:3b:00.0): 48, pid=31847, name=python, An uncorrectable double bit error (DBE) has been detected on GPU in the framebuffer at partition 3, subpartition 0.'
}

xid79() {
  echo "[xid79] GPU 가 버스에서 떨어짐"
  put 'NVRM: Xid (PCI:0000:3b:00.0): 79, pid=0, name=<unknown>, GPU has fallen off the bus.'
  put 'NVRM: GPU 0000:3b:00.0: GPU has fallen off the bus.'
}

oom() {
  echo "[oom] 메모리 부족"
  put 'python invoked oom-killer: gfp_mask=0x140dca(GFP_HIGHUSER_MOVABLE|__GFP_COMP|__GFP_ZERO), order=0, oom_score_adj=0'
  put 'Out of memory: Killed process 31847 (python) total-vm:68492112kB, anon-rss:64221884kB, file-rss:0kB'
}

noise() {
  echo "[noise] 아무 레코드에도 안 걸리는 줄 — 안 남는 걸 보려고"
  put 'eth0: Link is Up - 10Gbps/Full - flow control rx/tx'
  put 'audit: type=1400 audit(1763000000.123:456): apparmor="STATUS" operation="profile_load"'
}

case "${1:-all}" in
  xid48) xid48 ;;
  xid79) xid79 ;;
  oom)   oom ;;
  noise) noise ;;
  all)   xid48; echo; sleep 3; xid79; echo; sleep 3; oom; echo; sleep 3; noise ;;
  *)     echo "xid48 | xid79 | oom | noise | all"; exit 2 ;;
esac

echo
echo "들어갔는지:  journalctl -k -n 10"
echo "판정 결과 :  http://121.78.39.217:8420/"
