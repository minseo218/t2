#!/usr/bin/env bash
# 커널 링버퍼에 줄을 직접 적습니다. **노드에서 root 로 돕니다.**
#
#   sudo ./kmsg.sh xid48    GPU 정정 불가 ECC (Xid 48)
#   sudo ./kmsg.sh xid79    GPU 가 버스에서 떨어짐 (Xid 79)
#   sudo ./kmsg.sh oom      메모리가 모자라 커널이 프로세스를 죽임
#   sudo ./kmsg.sh noise    아무 레코드에도 안 걸리는 줄
#   sudo ./kmsg.sh unknown  레코드에는 안 걸리는데 오류인 줄 → 감지 화면의 미분류
#   sudo ./kmsg.sh all      넷 다
#
# 골든 5건(evaluations/cases/golden-linux-gpu.yaml, docs/demo/) — 하나씩 돌립니다.
#   sudo ./kmsg.sh conntrack   연결 추적 표가 가득 참              → LNX-0006
#   sudo ./kmsg.sh nvme        NVMe 시간 초과 세 번 뒤 컨트롤러 리셋 → LNX-0035, LNX-0036
#   sudo ./kmsg.sh xid119      GSP 시간 초과 세 번 뒤 Xid 154       → GPU-XID-119, GPU-XID-154
#   sudo ./kmsg.sh xid31       앱이 잘못된 주소를 읽음(MMU 오류)     → GPU-XID-031
#   sudo ./kmsg.sh aer79       PCIe 치명 오류 뒤 GPU 떨어짐          → LNX-0027, GPU-XID-079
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

conntrack() {
  echo "[conntrack] 연결 추적 표 가득 참"
  for _ in 1 2 3; do put 'nf_conntrack: nf_conntrack: table full, dropping packet'; done
  put 'net_ratelimit: 1932 callbacks suppressed'
  put 'nf_conntrack: nf_conntrack: table full, dropping packet'
}

nvme() {
  echo "[nvme] NVMe 시간 초과 → 컨트롤러 리셋"
  put 'nvme nvme0: I/O 412 QID 7 timeout, aborting'
  put 'nvme nvme0: I/O 413 QID 7 timeout, aborting'
  put 'nvme nvme0: I/O 414 QID 7 timeout, aborting'
  sleep 2
  put 'nvme nvme0: I/O 412 QID 7 timeout, reset controller'
  put 'nvme nvme0: 63/0/0 default/read/poll queues'
}

xid119() {
  echo "[xid119] GSP RPC 시간 초과 → 리셋 필요"
  for _ in 1 2 3; do
    put 'NVRM: Xid (PCI:0000:9d:00): 119, pid=2283, name=python3, Timeout after 6s of waiting for RPC response from GPU0 GSP! Expected function 76 (GSP_RM_CONTROL) (0x20801702 0x4).'
    sleep 1
  done
  put 'NVRM: Xid (PCI:0000:9d:00): 154, GPU recovery action changed from 0x0 (None) to 0x1 (GPU Reset Required)'
}

xid31() {
  echo "[xid31] 앱의 잘못된 메모리 접근"
  put 'NVRM: Xid (PCI:0000:07:00): 31, pid=88412, name=python, Ch 00000008, intr 00000000. MMU Fault: ENGINE GRAPHICS GPCCLIENT_T1_3 faulted @ 0x7f2a_1c000000. Fault is of type FAULT_PDE ACCESS_TYPE_VIRT_READ'
}

aer79() {
  echo "[aer79] PCIe 치명 오류 → GPU 떨어짐 (5.15 커널 표기)"
  put 'pcieport 0000:b0:01.0: AER: Uncorrected (Fatal) error received: 0000:b1:00.0'
  put 'nvidia 0000:b1:00.0: PCIe Bus Error: severity=Uncorrected (Fatal), type=Inaccessible, (Unregistered Agent ID)'
  put 'pcieport 0000:b0:01.0: AER: Root Port link has been reset'
  sleep 1
  put "NVRM: Xid (PCI:0000:b1:00): 79, pid='<unknown>', name=<unknown>, GPU has fallen off the bus."
  put 'NVRM: GPU 0000:b1:00.0: GPU has fallen off the bus.'
}

unknown() {
  echo "[unknown] 레코드에는 안 걸리는데 오류인 줄 — 미분류 칸에 남는지 보려고"
  # 팩에 없는 Xid 번호. 등급과 상관없이 "레코드 없는 번호" 로 남습니다.
  put 'NVRM: Xid (PCI:0000:3b:00.0): 999, pid=0, name=<unknown>, Unrecognized error'
  # 앞의 <3> 은 커널 등급 err 입니다. /dev/kmsg 가 머리를 떼고 등급으로 적습니다.
  # 수집기가 등급을 실어 보내야 남습니다(otel 은 severity, vector 는 level).
  put "<3>i8042: Can't read CTR while initializing i8042"
  # 같은 글을 기본 등급(warning)으로. 오류 신호가 없어 지나갑니다.
  put "i8042: Can't read CTR while initializing i8042"
}

case "${1:-all}" in
  xid48) xid48 ;;
  xid79) xid79 ;;
  oom)   oom ;;
  noise) noise ;;
  unknown) unknown ;;
  all)   xid48; echo; sleep 3; xid79; echo; sleep 3; oom; echo; sleep 3; noise ;;
  conntrack) conntrack ;;
  nvme)      nvme ;;
  xid119)    xid119 ;;
  xid31)     xid31 ;;
  aer79)     aer79 ;;
  *)     echo "xid48 | xid79 | oom | noise | unknown | all | conntrack | nvme | xid119 | xid31 | aer79"; exit 2 ;;
esac

echo
echo "들어갔는지:  journalctl -k -n 10"
echo "판정 결과 :  http://121.78.39.217:8420/"
