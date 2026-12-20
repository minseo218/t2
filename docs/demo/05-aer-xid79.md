# Demo 05 · PCIe 치명 오류(AER) → GPU 떨어짐 Xid 79 (linux + gpu)

골든: `golden-gpu-xid79-pcie-aer` · 넣기: `sudo ./kmsg.sh aer79`

### 장애 발생
GPU 슬롯의 PCIe 링크가 치명 오류로 끊기고 GPU 가 버스에서 떨어짐. Ubuntu 22.04(5.15 커널) 표기.
```
pcieport 0000:b0:01.0: AER: Uncorrected (Fatal) error received: 0000:b1:00.0
nvidia 0000:b1:00.0: PCIe Bus Error: severity=Uncorrected (Fatal), type=Inaccessible, ...
NVRM: Xid (PCI:0000:b1:00): 79, ... GPU has fallen off the bus.
```

### 사용자 인지
목록 맨 위 심각 `LNX-0027`, 그 아래 높음 `GPU-XID-079` · `GPU-XPA-46`. 같은 호스트 · 같은 장치(b1:00).

### 장애 분석
- 판정: Known · LNX-0027 "PCIe 정정 불가 오류" (심각) + Xid 79 "GPU has fallen off the bus"
- 순서가 원인: 링크 오류가 먼저, Xid 79 가 결과. 둘이 같이 나와야 "GPU 교체" 가 아니라 "슬롯·라이저부터"
- 이번에 고친 것: 예전 LNX-0027 은 6.5 이후 표기(`Uncorrectable`)만 걸어서 이 줄을 놓쳤음 → Xid 79 만 보였음

### 장애 조치
```bash
lspci -s b1:00.0 -vv | grep -i -A3 'LnkSta\|UESta'
```
작업 내리고 노드 재부팅으로 복구 확인 → 반복되면 재장착 · 슬롯 변경 · 교체 순. 펌웨어도 확인.
처리 기록 `조치`: "노드 드레인 · 재부팅 · 재장착 예약"

### 현재 상태
재부팅 뒤 AER·Xid 79 가 안 오면 `마지막 발생 N분 전`. 같은 장치에서 다시 나면 같은 건으로 쌓여 반복이 보임.
종료를 적은 뒤라면 목록 `재발 · 확인 전` · 창 현재 줄 `종료 뒤 재발` · report.json `영향도.종료_뒤_다시_남: true`. 재장착 뒤 재발이면 슬롯 변경 · 교체 단계로.
