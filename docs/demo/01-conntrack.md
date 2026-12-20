# Demo 01 · conntrack 표 가득 참 (linux)

골든: `golden-linux-conntrack-full` · 넣기: `sudo ./kmsg.sh conntrack` (t2-k8s-node)

### 장애 발생
연결이 몰려 커널 연결 추적 표가 한계에 닿음. 새 연결을 버려서 증상은 "간헐적으로 연결이 안 됨".
```
nf_conntrack: nf_conntrack: table full, dropping packet   (×4)
net_ratelimit: 1932 callbacks suppressed
```

### 사용자 인지
감지 화면 건수 증가 · 알림음 · 목록에 `LNX-0006` 높음 · Known · `확인 전`.
창을 열고 처리 기록에 `확인` → 목록 표시가 `확인 · 이름`.

### 장애 분석
- 판정: Known · LNX-0006 "conntrack 테이블이 꽉 차 패킷을 버리고 있습니다" (높음)
- 근거: dmesg 의 `table full, dropping packet` 4줄이 한 건으로 묶임(건수 4)
- 걸리면 안 되는 것: expectation 표 가득 참(LNX-0032)은 안 걸림
- 볼 것: 연결이 왜 많은지. 대개 앱이 연결을 안 닫음

### 장애 조치
레코드 조치: `net.netfilter.nf_conntrack_max` 를 올리고 타임아웃을 줄임. 그 전에 연결 수 원인 확인.
```bash
sysctl net.netfilter.nf_conntrack_count net.netfilter.nf_conntrack_max
sudo sysctl -w net.netfilter.nf_conntrack_max=524288
```
처리 기록 `조치`: "nf_conntrack_max 262144 → 524288"

### 현재 상태
줄이 더 안 오면 `마지막 발생 N분 전`. 사람이 `종료` 를 적으면 report.json 의 `사람이_적은_것.종료` 에 남음.
종료 뒤 conntrack 줄이 다시 오면 목록 `재발 · 확인 전` · 창 현재 줄 `종료 뒤 재발` · report.json `영향도.종료_뒤_다시_남: true`. 처리 기록은 확인부터 다시.
