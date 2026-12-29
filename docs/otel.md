# OpenTelemetry 연동

이미 도는 수집기에 **내보낼 곳 한 줄**만 더 적으면 T2 가 붙습니다.
장비마다 뭘 더 깔지 않고, T2 전용 수집기도 안 만듭니다.

```
      노드                     수집기                     T2
  ┌──────────┐           ┌──────────────┐          ┌──────────┐
  │ dmesg    │──filelog─▶│              │          │          │
  │ exporter │─scrape───▶│ otelcol      │──OTLP───▶│ 대조·판정 │
  └──────────┘           │              │◀──OTLP───│          │
                         └──────┬───────┘          └──────────┘
                                ▼
                     Grafana · Datadog · 와탭 …
```

받는 쪽(`/v1/logs` · `/v1/metrics`)이 본론입니다. 내보내는 쪽은 판정이 난
것을 바깥 도구로 흘려 보내서, 거기서 알림을 걸게 하는 자리입니다.

## 왜 JSON 만 받나

**protobuf 를 받으려면 의존성이 하나 더 붙습니다.** `pip install t2kb` 로
들어온 것이 폐쇄망에서 그대로 떠야 하고, 지금 붙어 있는 건 pyyaml 과
packaging 뿐입니다. JSON 은 OTLP 규격에 있는 인코딩이고 수집기 쪽은
`encoding: json` 한 줄입니다.

대신 **보내는 쪽이 JSON 을 할 줄 알아야 합니다.** 규격은 서버가 JSON 을
받는 것을 의무가 아니라 권고로 둡니다("Server implementations SHOULD
accept..."), 그래서 도구마다 다릅니다.

| | JSON | 비고 |
|---|---|---|
| OpenTelemetry Collector | 받고 보냅니다 | `encoding: json` |
| Vector `opentelemetry` 소스 | **안 받습니다** | `application/x-protobuf` 만 |

Vector 로 보낼 곳이 필요하면 지금은 `t2 send` 나 수집기를 씁니다.

압축은 **켜 두셔도 됩니다.** 수집기는 기본으로 gzip 을 켜는데, T2 가
풉니다(gzip·deflate). 안 풀면 보내는 쪽은 아무것도 안 바꿨는데 "JSON 을
못 읽었습니다" 만 돌아와서 원인이 안 보입니다.

## 받기

```yaml
exporters:
  otlphttp/t2:
    endpoint: http://t2:8420
    encoding: json
    tls:
      insecure: true
```

T2 는 `POST /v1/logs` 와 `POST /v1/metrics` 를 받습니다.

### 노드의 커널 로그를 수집기로 보내기

`deploy/node/otel-collector.yaml` 이 그 설정입니다. journald 에서 커널 줄만
읽어 T2 로 보냅니다. **journald 수집기는 contrib 배포판에만** 있습니다.

```yaml
receivers:
  journald:
    dmesg: true                            # journalctl -k 와 같습니다
    convert_to_semantic_conventions: true  # 본문을 MESSAGE 글자 하나로
    start_at: end
```

`convert_to_semantic_conventions` 가 본론입니다. 안 켜면 journal 레코드가
통째로 본문에 들어가는데, T2 는 글이 아닌 본문을 버립니다. 켜면 MESSAGE 가
본문으로, `_HOSTNAME` 이 `host.name` 으로 같이 옮겨 옵니다.

PRIORITY 는 severity 로 옮겨 옵니다. 판정에는 안 쓰고, 어느 레코드에도 안 걸린 줄을
미분류로 남길지 가르는 데만 씁니다([judging.md](judging.md) §6-3). T2 는
`severityNumber` → `severityText` → `PRIORITY` 속성 순서로 읽습니다.

소스 이름은 `t2.source: dmesg` 로 적어 줘야 합니다. 안 적으면 T2 가
`kernel` 로 보는데, 그 이름으로 걸리는 레코드는 없습니다.

수집기 계정이 journal 을 읽을 수 있어야 합니다.

```bash
sudo usermod -aG systemd-journal otelcol-contrib
```

로그를 보내는 길은 셋입니다 — `t2 send`(제일 가볍습니다), vector, 이 수집기.
하는 일은 같고, 그 노드에 이미 뭐가 돌고 있느냐로 고릅니다.

### 호스트와 소스는 수집기가 적습니다

T2 는 추측하지 않습니다. 못 읽은 건은 **지어내지 않고 버립니다.**

| 무엇 | 어디서 찾나 | 순서 |
|---|---|---|
| 호스트 | `host.name` · `host.id` · `k8s.node.name` | 로그 레코드 → 자원 → 주소의 `?host=` |
| 소스 | `t2.source` | 로그 레코드 → 자원 → 주소의 `?source=` → `kernel` |

**글에 적힌 것이 주소보다 먼저입니다.** 한 수집기가 여러 노드 것을 모아
보내는데 주소의 `?host=` 를 먼저 쓰면 전부 한 호스트로 뭉갭니다.

소스는 팩의 시그니처가 보는 이름이어야 걸립니다. 지금 레코드 대부분이
`dmesg` 입니다.

```yaml
processors:
  resource/t2:
    attributes:
      - { key: host.name, value: gpu-07, action: upsert }
      - { key: t2.source, value: dmesg,  action: upsert }
```

### 무엇이 버려지나

| 이유 | 뜻 |
|---|---|
| 호스트를 모름 | `host.name` 이 어디에도 없습니다 |
| 본문이 글이 아님 | 구조화 로그(`kvlistValue`). 사전을 글로 펴면 **보낸 쪽이 모르는 줄**이 대조에 들어갑니다 |
| 시각을 모름 | `timeUnixNano` · `observedTimeUnixNano` 둘 다 없습니다 |
| 게이지·합계가 아님 | 히스토그램·요약. 레코드가 거는 건 전부 한 값짜리입니다 |

버려도 **200 으로 답하고** 규격의 `partialSuccess` 에 적습니다.

```json
{"partialSuccess": {"rejectedLogRecords": "1", "errorMessage": "호스트를 모름 1건"}}
```

400 으로 돌려주면 수집기가 묶음째 다시 보내서, 읽은 건이 두 번 쌓입니다.

### 지표는 이름이 바뀝니다

OTLP 이름의 `.` 과 `-` 는 `_` 로 바뀝니다. Prometheus 이름에 못 쓰는 글자라
안 바꾸면 뒤에서 통째로 버려집니다. `DCGM_FI_DEV_XID_ERRORS` 처럼 exporter
가 내놓은 이름 그대로 온 것은 바뀌는 데가 없습니다.

## 내보내기

```bash
t2 serve --otel http://collector:4318
# OTEL_EXPORTER_OTLP_ENDPOINT · T2_OTEL_ENDPOINT 로도 줍니다
# 헤더는 OTEL_EXPORTER_OTLP_HEADERS="a=1,b=2"
```

**안 적으면 안 보냅니다.** 폐쇄망에서 기본이 바깥으로 나가면 안 됩니다.

나가는 건 판정이 난 것뿐입니다. 로그 레코드 하나에 붙는 속성:

| 속성 | 보기 |
|---|---|
| `t2.record_id` | `GPU-XID-048` |
| `t2.verdict` | `known` · `possible` |
| `t2.severity` | `critical` · `high` · `medium` · `low` · `info` |
| `t2.status` | `verified` · `draft` |
| `t2.pack` | `nvidia-gpu` |
| `t2.kind` | `occurrence`(일어난 것) · `finding`(스스로 안 풀리는 조건) |
| `t2.entity.*` | `t2.entity.pci_addr=PCI:0000:3b:00.0` |
| `t2.sample` | 마스크를 씌운 줄 |

심각도는 `severityNumber` 로도 옮겨 적습니다(critical→FATAL, high→ERROR,
medium→WARN). 바깥 도구는 이 숫자 하나로 거릅니다 — 우리 말을 모르기
때문입니다. 원래 값은 속성에 그대로 있으니 잃는 건 없습니다.

### 원본 줄은 안 나갑니다

`t2.sample` 로 나가는 건 **마스크를 씌운 형태**입니다.

```
  저장: NVRM: Xid (PCI:0000:3b:00.0): 48, pid=1234, Double Bit ECC
  내보냄: NVRM: Xid (<PCI_ADDR>): 48, pid=1234, Double Bit ECC
```

원본은 어느 장비인지를 그대로 들고 있어서, 바깥 도구로 넘기면 그게 거기
쌓입니다. 어느 카드인지는 `t2.entity.*` 로 말해집니다.

### 숫자도 같이 나갑니다

로그만 내보내면 알림을 못 겁니다. 바깥 도구에서 거는 건 "critical 이 N 건
이상이면" 같은 숫자지 로그가 아닙니다. 1분마다 나갑니다.

| 이름 | 뜻 |
|---|---|
| `t2_records` | 몇 건과 대조하고 있는지. **0 으로 떨어지면 팩이 안 읽힌 것**입니다 |
| `t2_findings` | 스스로 안 풀리는 조건 수 (host.name · t2.severity · t2.status) |
| `t2_episodes` | 묶음 수 (host.name · t2.verdict · t2.severity) |

`t2_records` 가 0 일 때 화면은 "걸린 것 없음"과 똑같이 보입니다. 그래서
숫자로 따로 냅니다.

### 수집기가 죽어 있어도 받는 쪽은 안 멈춥니다

보내는 건 줄을 받는 길 위에서 하지 않습니다. 큐에 넣기만 하고 스레드
하나가 따로 보냅니다. 큐가 차면 새로 온 것부터 버리고 셉니다.

**못 보낸 것은 다시 안 보냅니다.** 발생 기록은 T2 안에 그대로 남아 있어서
화면과 `/episodes` 로 봅니다. 재시도 큐를 들면 수집기가 한나절 죽어 있다
살아날 때 한나절치가 한꺼번에 나갑니다.

상태는 `/health` 에 있습니다.

```json
{"otlp": {"endpoint": "http://collector:4318", "queued": 0, "sent": 12,
          "dropped": 0, "failed": 0, "last_error": null}}
```

## 데모 환경에 켜기

두 대입니다. **노드는 보내고, 서버는 받고 내보냅니다.**

### 1. 노드 — 커널 로그를 OTLP 로

```bash
sudo yum install -y otel-collector-contrib    # 또는 apt / tar
sudo cp deploy/node/otel-collector.yaml /etc/otelcol-contrib/config.yaml
sudo sed -i 's|http://t2:8420|http://172.31.2.36:8420|' /etc/otelcol-contrib/config.yaml
sudo usermod -aG systemd-journal otelcol-contrib
sudo systemctl enable --now otelcol-contrib
```

`t2 send` 나 vector 가 같은 노드에서 돌고 있으면 **하나만 남기세요.** 둘 다
돌면 같은 줄이 두 번 들어와 발생 건수가 두 배가 됩니다.

확인은 T2 쪽에서 합니다.

```bash
curl -s http://172.31.2.36:8420/intake | python3 -m json.tool
```

### 2. 서버 — 판정을 내보낼 곳

받을 수집기가 있어야 내보내기가 의미가 있습니다. 서버에 하나 띄웁니다.

```bash
sudo cp examples/otel/collector.yaml /etc/otelcol-contrib/config.yaml
sudo systemctl enable --now otelcol-contrib
```

그다음 T2 에 내보낼 곳을 적습니다.

```bash
sudo ./deploy/install.sh server --bind 0.0.0.0 --otel http://127.0.0.1:4318
```

`install.sh` 가 유닛을 고치고 다시 띄웁니다. 나가고 있는지는 `/health` 가
답합니다.

```bash
curl -s http://127.0.0.1:8420/health     # otlp.sent 가 올라가면 나가는 중입니다
```

## 시험

[`examples/otel/`](../examples/otel/) 에 있습니다. 수집기 없이, curl 과
python3 만으로 양쪽을 다 봅니다.

```bash
examples/otel/check.sh http://t2:8420     # 받는 쪽
python3 examples/otel/sink.py             # 내보내는 쪽 (4318 에서 기다립니다)
```

진짜 수집기로 보려면 [`examples/otel/collector.yaml`](../examples/otel/collector.yaml)
을 씁니다.
