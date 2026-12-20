# 데모 흐름 — 골든 5건 (linux · gpu)

장애 발생 → T2 인지 → 웹 UI 알림(사용자 인지) → 장애 원인 분석 → 장애 조치 → 현재 상태.
다섯 건 모두 같은 순서로 보여 줍니다. 판정 정답은 `evaluations/cases/golden-linux-gpu.yaml` 이 고정합니다.

| # | 장애 | 호스트(예) | T2 가 잡는 레코드 | 문서 |
|---|---|---|---|---|
| 1 | conntrack 표 가득 참 | t2-k8s-node | LNX-0006 | [01-conntrack.md](01-conntrack.md) |
| 2 | NVMe 시간 초과 → 컨트롤러 리셋 | t2-server | LNX-0035, LNX-0036 | [02-nvme.md](02-nvme.md) |
| 3 | GSP 시간 초과(Xid 119) → 리셋 필요(Xid 154) | gpu 노드 | GPU-XID-119, GPU-XID-154 | [03-xid119.md](03-xid119.md) |
| 4 | 앱의 잘못된 메모리 접근(Xid 31) | gpu 노드 | GPU-XID-031 (+ XPA 규칙 3 User-App) | [04-xid31.md](04-xid31.md) |
| 5 | PCIe 치명 오류(AER) → GPU 떨어짐(Xid 79) | gpu 노드 | LNX-0027, GPU-XID-079 | [05-aer-xid79.md](05-aer-xid79.md) |

## 공통 준비

- 화면: `http://121.78.39.217:8420/second/detect` (자동 새로고침 켜기, 알림음 켜기)
- 장애 넣는 법 둘 중 하나
  - 노드에서: `sudo ./deploy/node/kmsg.sh <이름>` — 진짜 커널 로그로 들어가 otel 수집기를 그대로 탑니다
  - 어디서든: `curl -X POST http://121.78.39.217:8420/lines -H 'Content-Type: application/json' -d '{"host":"t2-k8s-node","source":"dmesg","lines":[{"line":"..."}]}'`
- 처리 기록(확인·조치·영향·종료) 칸과 목록의 `확인 전` 표시는 `minseo/golden-demo` 가 배포된 뒤 보입니다

## 단계마다 화면에서 보는 곳

| 단계 | 화면 |
|---|---|
| 장애 발생 | 노드에서 kmsg.sh 실행 |
| T2 인지 | 수집 → 판정. `/second/collect` 의 마지막 수신 시각이 갱신 |
| 웹 UI 알림 | `/second/detect` 상단 건수 증가 · 탭 제목 깜빡임 · 알림음 · 목록 줄에 `확인 전` |
| 사용자 인지 | 줄을 눌러 창을 열고 처리 기록에서 `확인` 기록 → 목록 표시가 `확인 · 이름` 으로 바뀜 |
| 장애 원인 분석 | 창의 판정(Known) · 들어온 줄 · 조치 · 발생 시각 그래프 · 같은 레코드의 다른 호스트 |
| 장애 조치 | 레코드의 조치를 따라 하고 처리 기록에 `조치` 한 줄 |
| 현재 상태 | 창의 `현재` 줄(진행중 / 마지막 발생 N분 전) · `종료` 기록 · 종료 뒤 다시 나면 `재발` · `/second/report.json` |

T2 는 조용해진 것을 해소로 적지 않습니다. 끝났다는 판단은 사람이 `종료` 로 적고, 보고서 원문에는
"사람이 적은 것" 으로 따로 나갑니다.
종료를 적은 뒤에 같은 장치에서 다시 나면 그 종료는 지난 일로 보고 목록에 `재발` 을 붙입니다.

## 보고서 원천 데이터

- `GET /second/report.json?days=1` — 장애마다 원인 · 영향도 · 조치 방법 · 조치한 시각 · 사람이 적은 것
- `GET /second/report.md` — 같은 재료의 초안
- `POST /second/note` — 다른 도구가 조치를 넣는 길
  ```bash
  curl -X POST http://121.78.39.217:8420/second/note -H 'Content-Type: application/json' \
    -d '{"key":"t2-k8s-node|LNX-0006|","kind":"action","text":"nf_conntrack_max 2배","who":"민서"}'
  ```
  `key` 는 report.json 의 `key` 그대로, `kind` 는 ack · action · impact · closed.
- `GET /second/notes.json` — 적힌 것 전부

이번에 고친 판정 오류와 화면 오류는 [found-2026-12-20.md](found-2026-12-20.md) 에 있습니다.
