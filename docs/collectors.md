# 붙는 수집기

T2 는 수집기를 만들지 않습니다. **이미 도는 것을 읽습니다.** 그래서 노드에
T2 것을 깔 필요가 없습니다.

여기 적힌 것만 되는 게 아닙니다. 아래 **계약** 두 줄을 지키면 무엇이든 붙습니다.

## 계약

### 지표 — 프로메테우스 텍스트를 내놓으면 됩니다

```
GET http://노드:포트/metrics
→ text/plain 또는 application/openmetrics-text
```

T2 가 주기적으로 읽습니다(`t2 serve --scrape`). 보내 주는 쪽을 따로 두지
않아도 됩니다. 이미 미는 파이프라인이 있으면 그쪽으로 보내도 됩니다.

```
POST http://t2:8420/metrics?host=노드&source=dcgm
(본문: 긁은 글 그대로)
```

### 로그 — JSON 배열을 보내면 됩니다

```
POST http://t2:8420/lines?host=노드&source=dmesg
[{"MESSAGE": "...", "date": 1767225600.0}, ...]
```

줄은 `line` `message` `MESSAGE` `msg` `log` 중 먼저 나오는 이름으로 찾고,
시각은 `at` `date` `time` `timestamp` `@timestamp` `__REALTIME_TIMESTAMP`
입니다. 숫자로 오면 자릿수로 단위를 가립니다 — 초, 밀리초, 마이크로초.

**이름을 맞추라고 하지 않는 이유**가 있습니다. 맞추라고 하면 수집기마다 변환
규칙을 하나씩 더 쓰게 되고, 그 규칙이 틀리면 줄이 조용히 버려집니다. 오탐은
시끄러워서 금방 들키는데 놓침은 조용합니다.

## 지표

| | 만든 곳 | T2 가 보는 것 | 확인 |
|---|---|---|---|
| **dcgm-exporter** | NVIDIA | GPU 레코드 4건 | 4.5.3-4.8.2 로 확인 |
| **node-exporter** | Prometheus | **아직 없음** | 설치만 확인 |
| 그 밖의 exporter | — | 팩이 선언한 이름 | — |

**dcgm-exporter 는 기본 설정으로는 거의 안 걸립니다.** T2 가 보는 다섯 이름을
counters 에서 꺼 두기 때문입니다. 켜는 법은 두 갈래입니다.

- gpu-operator 가 있으면 [`deploy/k8s/gpu-operator-counters.yaml`](../deploy/k8s/gpu-operator-counters.yaml)
- 아무것도 없으면 [`deploy/k8s/exporters.yaml`](../deploy/k8s/exporters.yaml)

**이름이 판마다 갈립니다.** 4.5.3 은 `ROW_REMAP_FAILURE`, 최신은
`ROW_REMAP_FAILED` 입니다. `GPU_TEMP_MARGIN_CELSIUS` 는 4.5.3 이 아예 모릅니다.
자세한 건 [`packs/nvidia-gpu/components.yaml`](../packs/nvidia-gpu/components.yaml)
주석에 적어 두었습니다.

**node-exporter 는 지금 아무것도 안 걸립니다.** 팩이 선언한 지표가 전부
`source: dcgm` 이라 `node_*` 는 어떤 레코드와도 안 맞습니다. 사람이 보는
용도로는 쓸모가 있어서 목록에 둡니다.

## 로그

| | 만든 곳 | 보내는 모양 | 확인 |
|---|---|---|---|
| **Vector** | Datadog | `[{"timestamp": "…", "message": "…"}]` | 0.61.0 실물 확인 |
| **Fluent Bit** | CNCF | `[{"date": 1767…, "MESSAGE": "…"}]` | 전송 모양 테스트 |
| **Fluentd** | CNCF | `[{"time": 1767…, "message": "…"}]` | 전송 모양 테스트 |
| `t2 send` | 우리 것 | 껍데기까지 | 실물 확인 |

"전송 모양 테스트" 는 **그 수집기가 실제로 내보내는 본문을 그대로 먹여 본
것**입니다([`tests/test_server.py`](../tests/test_server.py)). T2 쪽이 받는 건
밝혀졌고, 설정 파일이 맞는지는 아직 안 밝혀졌습니다.

표본 설정: [`deploy/node/vector.toml`](../deploy/node/vector.toml),
[`deploy/node/fluent-bit.conf`](../deploy/node/fluent-bit.conf). **둘 중 하나만**
띄우세요.

Vector 만 본문 바깥에 껍데기를 씌울 수 있습니다(`payload_prefix`). **이제 안
씁니다.** 0.61 이 그 안의 `${...}` 를 안 펴서 호스트 이름이 글자 그대로
찍혔고, 주소에서 받게 되면서 껍데기도 변환(`remap`)도 같이 사라졌습니다.
설정이 셋에서 둘로 줄었습니다 — 소스와 싱크뿐입니다.

`t2 send` 는 우리 것이라 노드에 T2 를 깔아야 합니다. 이미 도는 수집기가 있으면
쓸 이유가 없습니다.

## 저장소가 아닙니다

| | 하는 일 |
|---|---|
| 수집기 | 읽어서 보냄 (Fluent Bit, Vector …) |
| 저장소 | 쌓고 찾음 (Elasticsearch, Loki …) |
| **T2** | **아는 장애와 대조하고 걸린 것만 남김** |

**T2 는 로그를 쌓지 않습니다.** 레코드에 안 걸린 줄은 버립니다. 그래서
Elasticsearch 나 Loki 와 경쟁하는 게 아니라 그 옆에 붙습니다. 사내에 이미
파이프라인이 있으면 **출력 하나를 더 꽂는 것**이 맞습니다.

## 아직 안 되는 것

**remote_write** 를 못 읽습니다. Prometheus agent, vmagent, Grafana Alloy 가
지표를 보낼 때 쓰는 방식인데, protobuf 를 snappy 로 압축해서 보냅니다. T2 는
표준 라이브러리만 쓰기로 해서(폐쇄망에 `pip install t2kb` 하나로 들어가야
합니다) 아직 안 풉니다.

그 셋을 쓰고 있으면 **T2 가 exporter 를 직접 읽게 하세요.** 수집기를 거치지
않아도 됩니다.

**로그를 당겨오지는 못합니다.** journald 에 HTTP 문을 열어 두는
`systemd-journal-gatewayd`(포트 19531)가 있어서 길은 있는데, T2 쪽에 읽는
코드가 아직 없습니다.

**Promtail 과 Grafana Alloy 는 안 붙습니다.** 둘 다 Loki 모양으로 보냅니다.

```json
{"streams": [{"stream": {…}, "values": [["1767225600000000000", "…"]]}]}
```

배열이 아니라 스트림 묶음이고, 줄과 시각이 두 칸짜리 배열에 들어 있습니다.
받으려면 T2 가 이 모양을 따로 알아야 합니다. 지금은 **400 으로 거절합니다** —
못 읽는 것보다 조용히 200 을 돌려주는 게 나쁘기 때문입니다. 보내는 쪽은 잘
가고 있다고 믿는데 화면에는 아무것도 안 뜨니까요.

**Filebeat 도 안 붙습니다.** 기본 출력에 평범한 HTTP 가 없습니다 —
Elasticsearch, Logstash, Kafka, Redis, 파일, 콘솔뿐입니다. Logstash 를 중간에
두면 거기서 `http` 출력으로 보낼 수는 있습니다.

## 어디서 막히는지 보는 법

화면의 **수집 상태** 칸과 `/metrics` 응답의 `missing` 입니다.

```json
{"stored": 0, "matched": [], "missing": ["DCGM_FI_DEV_ECC_MODE"]}
```

`missing` 에 이름이 떠 있으면 **그 레코드는 영영 안 걸립니다.** 화면은 멀쩡해
보이는데 절반만 보고 있는 겁니다. exporter 설정에서 고쳐야 합니다.
