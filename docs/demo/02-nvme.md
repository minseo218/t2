# Demo 02 · NVMe 시간 초과 → 컨트롤러 리셋 (linux)

골든: `golden-linux-nvme-timeout-reset` · 넣기: `sudo ./kmsg.sh nvme`

### 장애 발생
NVMe 가 명령에 답을 안 해 커널이 세 번 중단하고 끝내 컨트롤러를 리셋. 그동안 그 디스크 I/O 정지.
```
nvme nvme0: I/O 412 QID 7 timeout, aborting   (×3)
nvme nvme0: I/O 412 QID 7 timeout, reset controller
nvme nvme0: 63/0/0 default/read/poll queues
```

### 사용자 인지
목록에 두 줄: `LNX-0036` 높음(리셋) · `LNX-0035` 보통(반복 시간 초과). 둘 다 Known · `확인 전`.

### 장애 분석
- 판정: Known · LNX-0035 "NVMe 명령이 반복해서 시간 초과됩니다" · LNX-0036 "NVMe 컨트롤러를 리셋했습니다"
- LNX-0035 는 같은 줄이 3번 이상일 때만 걸림(times: 3). 한두 번은 안 울림
- 리셋 뒤 큐가 다시 잡힌 줄은 정상이라 안 걸림
- CSTS 가 0xffffffff 면 PCIe 에서 떨어진 것 → AER(LNX-0027)과 같이 봄

### 장애 조치
```bash
sudo nvme smart-log /dev/nvme0     # 오류 수 · 온도
```
반복되면 `nvme_core.default_ps_max_latency_us=0` 으로 APST 끄기, 펌웨어 확인, 교체 계획.
처리 기록 `조치`: "smart-log 확인 · APST 끔"

### 현재 상태
리셋 뒤 줄이 안 오면 `마지막 발생 N분 전`. 다시 시간 초과가 오면 같은 건의 건수가 늘어남.
종료를 적은 뒤라면 목록 `재발 · 확인 전` · 창 현재 줄 `종료 뒤 재발` · report.json `영향도.종료_뒤_다시_남: true`. 리셋 뒤 재발이면 펌웨어 · 교체 쪽으로.
