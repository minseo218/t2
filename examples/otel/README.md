# OTLP 입구 시험

수집기를 먼저 세우고 안 보이면 원인이 둘입니다 — 수집기가 안 보낸 것인지,
T2 가 안 받은 것인지. 여기서는 **T2 쪽부터 끊어 놓고** 봅니다.
설치할 게 없습니다. curl 과 python3 만 씁니다.

설명은 [`docs/otel.md`](../../docs/otel.md) 에 있습니다.

## 1. 받는 쪽

서버를 띄워 놓고(이미 떠 있으면 그대로):

```bash
t2 serve --packs packs --db .t2/server.db --port 8420
```

다른 창에서:

```bash
examples/otel/check.sh                    # http://127.0.0.1:8420
examples/otel/check.sh http://t2:8420     # 다른 데로
```

이렇게 나옵니다.

```
== 로그 보내기  POST http://127.0.0.1:8420/v1/logs
{}

== 호스트를 안 적으면  (버리고 200 + partialSuccess)
{"partialSuccess": {"rejectedLogRecords": "1", "errorMessage": "호스트를 모름 1건"}}

== 들어왔나  GET http://127.0.0.1:8420/episodes
레코드 1120건과 대조 · 묶음 5건
  gpu-07    GPU-XID-048   high      1회      Xid 48 — Double Bit ECC Error
  gpu-07    GPU-XPA-20    critical  1회      Xid 규칙 20 — SRAM(Cache) · L2 Slice Repair Not Applicable
  gpu-07    LNX-0001      high      1회      OOM Killer가 프로세스를 종료했습니다
```

보내는 줄은 [`sample.log`](sample.log) 입니다. 시각은 보낼 때 찍습니다 —
파일에 박아 두면 하루만 지나도 화면에서 "이 기간 감지 없음"이 됩니다.

## 2. 내보내는 쪽

받을 자리를 먼저 띄웁니다.

```bash
python3 examples/otel/sink.py             # 4318 에서 기다립니다
```

다른 창에서 서버를 내보내기를 켠 채로 띄웁니다.

```bash
t2 serve --packs packs --db .t2/server.db --port 8420 --otel http://127.0.0.1:4318
```

줄을 하나 넣으면(`check.sh` 를 돌려도 됩니다) 받는 창에 이렇게 찍힙니다.

```
[숫자] t2_records    1120.0
[판정] gpu-07  known    high     GPU-XID-048   Xid 48 — Double Bit ECC Error (PCI_ADDR=PCI:0000:3b:00.0)
        팩 nvidia-gpu  상태 verified  소스 dmesg
        NVRM: Xid (<PCI_ADDR>): 48, pid=1234, Double Bit ECC
```

마지막 줄이 **마스크를 씌운 형태**입니다. 원본은 안 나갑니다.

## 3. 진짜 수집기로

[`collector.yaml`](collector.yaml) 이 양쪽을 한 번에 겁니다.
`filelog` 이 contrib 에만 있어서 이미지는 contrib 를 씁니다.

```bash
docker run --rm -it \
  -v "$PWD/examples/otel/collector.yaml:/etc/otelcol/config.yaml:ro" \
  -v "$PWD/examples/otel/sample.log:/sample.log:ro" \
  --network host \
  otel/opentelemetry-collector-contrib:latest \
  --config /etc/otelcol/config.yaml
```

`resource/t2` 의 `host.name` 을 실제 호스트 이름으로 바꾸고 씁니다.

## 파일

| | |
|---|---|
| `check.sh` | 받는 쪽 확인. curl 만 씁니다 |
| `payload.py` | 보낼 본문을 찍습니다. 시각은 지금. `show` 로 답을 표로 폅니다 |
| `sink.py` | 내보낸 것을 받아 찍는 작은 서버 |
| `collector.yaml` | 진짜 수집기 설정 (양방향) |
| `sample.log` | 걸리는 줄 넷 |
