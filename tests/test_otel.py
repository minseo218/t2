"""OpenTelemetry 연동 — 지켜야 하는 선들.

받는 쪽과 내보내는 쪽이 다 있지만, 둘 다 **판정을 안 바꿉니다.** 그래서
여기서 못 박는 것은 변환의 정확도와 **경계**입니다.

1. OTLP 로 온 줄은 `/lines` 로 온 줄과 **같은 판정**이 납니다. 받는 길이
   둘이어도 답은 하나여야 합니다.
2. 호스트는 **글에 적힌 것이 먼저**입니다. 한 수집기가 여러 노드 것을 모아
   보내니, 주소의 `?host=` 를 먼저 쓰면 전부 한 호스트로 뭉갭니다.
3. 못 읽은 건은 **버리고 200** 입니다. 400 으로 돌려주면 수집기가 묶음째
   다시 보내서 읽은 건이 두 번 쌓입니다.
4. 내보낼 때 **원본 줄은 안 나갑니다.** 마스크를 씌운 형태만 나갑니다.
5. 수집기가 죽어 있어도 **받는 쪽은 안 멈춥니다.**
6. 안 적으면 **안 보냅니다.** 폐쇄망에서 기본이 바깥으로 나가면 안 됩니다.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from t2 import otel
from t2.server.core import Hub
from t2.server.otlp import Sender
from t2.server.store import Store

PACKS = Path(__file__).resolve().parent.parent / "packs"

OOM = "kernel: Out of memory: Killed process 1234 (python3) total-vm:92341820kB"
XID = "NVRM: Xid (PCI:0000:3b:00.0): 48, pid=1234, Double Bit ECC"


def at(minutes: int = 0) -> str:
    when = datetime(2026, 11, 16, 3, 12, tzinfo=UTC) + timedelta(minutes=minutes)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def nanos(minutes: int = 0) -> str:
    when = datetime(2026, 11, 16, 3, 12, tzinfo=UTC) + timedelta(minutes=minutes)
    return str(int(when.timestamp() * 1_000_000_000))


def hub(tmp_path: Path) -> Hub:
    tmp_path.mkdir(parents=True, exist_ok=True)
    return Hub(PACKS, Store(tmp_path / "t.db"))


def logs(*records, resource: dict[str, str] | None = None) -> dict:
    def pairs(mapping):
        return [{"key": k, "value": {"stringValue": v}} for k, v in mapping.items()]

    return {"resourceLogs": [{
        "resource": {"attributes": pairs(resource or {"host.name": "gpu-07"})},
        "scopeLogs": [{"scope": {"name": "otelcol"}, "logRecords": list(records)}],
    }]}


def record(text: str, *, minutes: int = 0, marks: dict[str, str] | None = None) -> dict:
    out = {"timeUnixNano": nanos(minutes), "body": {"stringValue": text}}
    if marks:
        out["attributes"] = [
            {"key": k, "value": {"stringValue": v}} for k, v in marks.items()
        ]
    return out


# ── 받는 쪽 ─────────────────────────────────────────────────────────────


def test_an_otlp_line_judges_the_same_as_a_plain_line(tmp_path):
    """받는 길이 둘이어도 **답은 하나**입니다."""
    plain = hub(tmp_path / "a")
    direct = plain.take("web-01", "journal", OOM, at())

    taken = otel.logs_in(logs(
        record(OOM, marks={"t2.source": "journal"}),
        resource={"host.name": "web-01"},
    ))
    assert len(taken.lines) == 1
    one = taken.lines[0]
    assert (one.host, one.source, one.line) == ("web-01", "journal", OOM)

    through = hub(tmp_path / "b")
    assert through.take(one.host, one.source, one.line, one.at).matched == direct.matched
    assert direct.matched == ["LNX-0001"]


def test_the_payload_wins_over_the_query(tmp_path):
    """한 수집기가 여러 노드 것을 모아 보냅니다."""
    taken = otel.logs_in(
        logs(record(XID), resource={"host.name": "gpu-09"}),
        host="collector-01",
        source="otlp",
    )
    assert [one.host for one in taken.lines] == ["gpu-09"]


def test_the_query_fills_in_only_what_is_missing():
    taken = otel.logs_in(logs(record(XID), resource={}), host="gpu-07", source="dmesg")
    assert [(one.host, one.source) for one in taken.lines] == [("gpu-07", "dmesg")]


def test_a_record_attribute_beats_the_resource():
    taken = otel.logs_in(logs(
        record(XID, marks={"host.name": "gpu-11", "t2.source": "dmesg"}),
        resource={"host.name": "gpu-07", "t2.source": "journal"},
    ))
    assert [(one.host, one.source) for one in taken.lines] == [("gpu-11", "dmesg")]


def test_k8s_node_name_is_a_host_too():
    taken = otel.logs_in(logs(record(XID), resource={"k8s.node.name": "node-3"}))
    assert [one.host for one in taken.lines] == ["node-3"]


def test_time_comes_from_the_record_not_from_arrival():
    taken = otel.logs_in(logs(record(XID, minutes=7)), host="gpu-07", at=at(99))
    assert [one.at for one in taken.lines] == [at(7)]


def test_observed_time_is_used_when_there_is_no_timestamp():
    one = {"observedTimeUnixNano": nanos(3), "body": {"stringValue": XID}}
    taken = otel.logs_in(logs(one), host="gpu-07")
    assert [item.at for item in taken.lines] == [at(3)]


def test_what_cannot_be_read_is_dropped_and_counted():
    """호스트를 모르거나 본문이 글이 아니면 **지어내지 않습니다.**"""
    taken = otel.logs_in({"resourceLogs": [{
        "resource": {"attributes": []},
        "scopeLogs": [{"logRecords": [
            {"timeUnixNano": nanos(), "body": {"stringValue": XID}},
            {"timeUnixNano": nanos(), "body": {"kvlistValue": {"values": []}}},
        ]}],
    }]})
    assert taken.lines == []
    assert sum(taken.dropped.values()) == 2
    assert "호스트를 모름" in taken.dropped


def test_structured_bodies_are_not_flattened_into_lines():
    """사전을 글로 펴면 **보낸 쪽이 모르는 줄**이 대조에 들어갑니다."""
    taken = otel.logs_in(
        logs({"timeUnixNano": nanos(), "body": {"kvlistValue": {"values": []}}}),
        host="gpu-07",
    )
    assert taken.lines == []
    assert taken.dropped == {"본문이 글이 아님": 1}


def test_garbage_does_not_raise():
    for junk in ({}, {"resourceLogs": None}, {"resourceLogs": ["x"]},
                 {"resourceLogs": [{"scopeLogs": [{"logRecords": ["x"]}]}]}):
        assert otel.logs_in(junk, host="h").lines == []


# ── 지표 ────────────────────────────────────────────────────────────────


def metrics(*rows, resource: dict[str, str] | None = None) -> dict:
    def pairs(mapping):
        return [{"key": k, "value": {"stringValue": v}} for k, v in mapping.items()]

    return {"resourceMetrics": [{
        "resource": {"attributes": pairs(resource or {"host.name": "gpu-07"})},
        "scopeMetrics": [{"metrics": list(rows)}],
    }]}


def gauge(name: str, value, labels: dict[str, str] | None = None) -> dict:
    def pairs(mapping):
        return [{"key": k, "value": {"stringValue": v}} for k, v in mapping.items()]

    return {"name": name, "gauge": {"dataPoints": [{
        "attributes": pairs(labels or {}),
        "timeUnixNano": nanos(),
        "asDouble": value,
    }]}}


def test_otlp_metrics_become_the_text_the_server_already_reads():
    taken = otel.metrics_in(metrics(
        gauge("DCGM_FI_DEV_XID_ERRORS", 48, {"gpu": "3", "UUID": "GPU-abc"}),
    ))
    assert len(taken.scrapes) == 1
    one = taken.scrapes[0]
    assert one.host == "gpu-07"
    assert one.text.strip() == 'DCGM_FI_DEV_XID_ERRORS{UUID="GPU-abc",gpu="3"} 48.0'


def test_dotted_otel_names_become_prometheus_names():
    """`.` 과 `-` 는 Prometheus 이름에 못 씁니다. 안 바꾸면 뒤에서 통째로 버려집니다."""
    taken = otel.metrics_in(metrics(gauge("system.cpu-util", 0.5)))
    assert taken.scrapes[0].text.strip() == "system_cpu_util 0.5"


def test_a_sum_counts_too_and_a_histogram_does_not():
    body = metrics({"name": "t2.x", "sum": {"dataPoints": [
        {"timeUnixNano": nanos(), "asInt": "4"}]}})
    assert otel.metrics_in(body).scrapes[0].text.strip() == "t2_x 4.0"

    hist = metrics({"name": "t2.h", "histogram": {"dataPoints": [{}]}})
    taken = otel.metrics_in(hist)
    assert taken.scrapes == []
    assert taken.dropped == {"게이지·합계가 아님": 1}


def test_metrics_from_two_hosts_do_not_mix():
    body = metrics(gauge("a", 1), resource={"host.name": "gpu-07"})
    body["resourceMetrics"].append(
        metrics(gauge("b", 2), resource={"host.name": "gpu-09"})["resourceMetrics"][0]
    )
    taken = otel.metrics_in(body)
    assert sorted(one.host for one in taken.scrapes) == ["gpu-07", "gpu-09"]


def test_otlp_metrics_reach_the_same_judgement(tmp_path):
    """OTLP 로 온 지표도 exporter 를 긁어 온 것과 **같은 코드**를 지납니다."""
    h = hub(tmp_path)
    taken = otel.metrics_in(metrics(
        gauge("DCGM_FI_DEV_XID_ERRORS", 48, {"gpu": "3"}),
        resource={"host.name": "gpu-07", "t2.source": "dcgm"},
    ))
    one = taken.scrapes[0]
    assert one.source == "dcgm"
    # 무엇이 걸리느냐는 팩의 몫입니다. 여기서 보는 건 **같은 답이 나오느냐**
    # 하나입니다 — OTLP 로 온 것과 exporter 를 그대로 긁어 온 것.
    through = h.take_metrics("gpu-07", one.text, "dcgm", one.at)
    plain = hub(tmp_path / "b").take_metrics(
        "gpu-07", 'DCGM_FI_DEV_XID_ERRORS{gpu="3"} 48.0\n', "dcgm", one.at)
    assert through.matched == plain.matched
    assert through.missing == plain.missing
    assert plain.missing  # 팩이 보겠다고 한 이름 중 이 글에 없는 것


# ── 내보내는 쪽 ─────────────────────────────────────────────────────────


def test_nothing_is_sent_unless_an_endpoint_is_given(tmp_path, monkeypatch):
    """폐쇄망에서 기본이 바깥으로 나가면 안 됩니다."""
    for name in ("T2_OTEL_ENDPOINT", "OTEL_EXPORTER_OTLP_ENDPOINT"):
        monkeypatch.delenv(name, raising=False)
    from t2.server.otlp import endpoint_from

    assert endpoint_from(None) is None
    h = hub(tmp_path)
    assert h.out is None
    h.take("gpu-07", "dmesg", XID, at())  # 안 터집니다


def test_a_verdict_goes_out_with_the_masked_line_not_the_raw_one(tmp_path):
    """원본은 어느 장비인지를 그대로 들고 있습니다. 바깥으로 안 보냅니다."""
    sent: list = []
    h = hub(tmp_path)
    h.out = type("Catch", (), {"report": lambda self, one: sent.append(one)})()
    h.take("gpu-07", "dmesg", XID, at())

    assert sent                           # 걸린 레코드 수만큼 나갑니다
    for one in sent:
        assert one.host == "gpu-07"
        assert one.source == "dmesg"
        assert one.verdict in {"known", "possible"}
        assert XID not in one.sample      # 원본 줄 그대로는 안 나갑니다
        assert "0000:3b:00" not in one.sample
        assert one.entity                 # 어느 카드인지는 가린 값으로 말합니다
        assert one.sample                 # 그래도 비어 있지는 않습니다
        assert one.pack == "nvidia-gpu"


def test_the_wire_shape_is_otlp():
    one = otel.Report(
        host="gpu-07", record_id="NV-0001", verdict="known", severity="critical",
        at=at(), title="Xid 48", pack="nvidia-gpu", entity={"PCI_ADDR": "0000:3b:00"},
        sample="NVRM: Xid (PCI:<ADDR>): 48",
    )
    body = otel.logs_out([one])
    group = body["resourceLogs"][0]
    assert otel.attrs(group["resource"]["attributes"])["host.name"] == "gpu-07"
    row = group["scopeLogs"][0]["logRecords"][0]
    assert row["severityText"] == "FATAL"
    marks = otel.attrs(row["attributes"])
    assert marks["t2.record_id"] == "NV-0001"
    assert marks["t2.verdict"] == "known"
    assert marks["t2.pack"] == "nvidia-gpu"
    assert marks["t2.entity.pci_addr"] == "0000:3b:00"
    assert "Xid 48" in row["body"]["stringValue"]
    # uint64 는 글로 적습니다. 숫자로 적으면 큰 값에서 정밀도가 깎입니다.
    assert isinstance(row["timeUnixNano"], str)
    assert json.dumps(body)  # 그대로 실려 나갑니다


def test_one_resource_per_host():
    rows = [
        otel.Report(host="gpu-07", record_id="a", verdict="known", severity="high", at=at()),
        otel.Report(host="gpu-09", record_id="b", verdict="known", severity="high", at=at()),
        otel.Report(host="gpu-07", record_id="c", verdict="known", severity="high", at=at()),
    ]
    groups = otel.logs_out(rows)["resourceLogs"]
    assert len(groups) == 2
    counts = sorted(len(g["scopeLogs"][0]["logRecords"]) for g in groups)
    assert counts == [1, 2]


def test_gauges_go_out_as_gauges():
    body = otel.metrics_out([otel.Gauge("t2_records", 1120),
                             otel.Gauge("t2_findings", 2, {"host.name": "gpu-07"})])
    rows = body["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]
    assert [r["name"] for r in rows] == ["t2_records", "t2_findings"]
    assert rows[0]["gauge"]["dataPoints"][0]["asDouble"] == 1120.0


def test_a_dead_collector_does_not_stop_intake(tmp_path):
    """바깥 도구를 붙인 대가로 **대조가 멈추면** 안 됩니다."""
    tries: list = []

    def refuse(url, body, headers):
        tries.append(url)
        raise OSError("연결 거부")

    sender = Sender("http://nowhere:4318", post=refuse)
    h = hub(tmp_path)
    h.out = sender
    sender.start()
    try:
        for n in range(20):
            assert h.take("gpu-07", "dmesg", XID, at(n)).stored >= 0
        _wait(lambda: sender.state()["failed"] > 0)
    finally:
        sender.stop()
    assert sender.state()["failed"] > 0
    assert sender.state()["sent"] == 0
    assert tries
    # 받은 것은 전부 남아 있습니다 — 내보내기를 안 켠 것과 **같은 수**입니다.
    quiet = hub(tmp_path / "quiet")
    for n in range(20):
        quiet.take("gpu-07", "dmesg", XID, at(n))
    assert h.store.count() == quiet.store.count()


def test_a_full_queue_drops_and_says_so():
    """조용히 버리면 '바깥에 안 보이는 것'과 '안 걸린 것'이 같아 보입니다."""
    sender = Sender("http://nowhere:4318", post=lambda *a: None)
    one = otel.Report(host="h", record_id="r", verdict="known", severity="high", at=at())
    for _ in range(7000):  # DEPTH 는 5000
        sender.report(one)
    assert sender.state()["dropped"] > 0


def test_what_is_sent_reaches_the_collector():
    got: list = []
    sender = Sender(
        "http://collector:4318/",
        post=lambda url, body, headers: got.append((url, json.loads(body))),
    )
    sender.report(otel.Report(host="gpu-07", record_id="NV-1", verdict="known",
                              severity="high", at=at()))
    sender.start()
    try:
        _wait(lambda: got)
    finally:
        sender.stop()
    url, body = got[0]
    assert url == "http://collector:4318/v1/logs"
    assert body["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]["severityText"] == "ERROR"
    assert sender.state()["sent"] == 1


def test_a_signal_path_on_the_endpoint_is_stripped():
    """안 떼면 보내는 곳이 /v1/logs/v1/logs 가 되고, 수집기는 조용히 404 입니다."""
    for given in ("http://c:4318", "http://c:4318/", "http://c:4318/v1/logs",
                  "http://c:4318/v1/metrics"):
        assert Sender(given, post=lambda *a: None).base == "http://c:4318"


def test_headers_are_read_the_way_the_spec_writes_them():
    from t2.server.otlp import headers_from

    assert headers_from("a=1,b=2") == {"a": "1", "b": "2"}
    assert headers_from(None) == {}
    assert headers_from("쓰레기") == {}


# ── HTTP 로 끝까지 ──────────────────────────────────────────────────────


@pytest.fixture
def live(tmp_path):
    from urllib.request import Request, urlopen

    from t2.server.app import serve

    httpd = serve(hub(tmp_path), "127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def call(method: str, path: str, body: bytes | None = None):
        request = Request(base + path, data=body, method=method)
        if body:
            request.add_header("Content-Type", "application/json")
        try:
            with urlopen(request, timeout=5) as answer:
                return answer.status, json.loads(answer.read() or b"{}")
        except Exception as exc:
            return getattr(exc, "code", 0), {}

    try:
        yield call, httpd.RequestHandlerClass.hub
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_a_collector_can_post_straight_to_the_server(live):
    call, h = live
    body = json.dumps(logs(
        record(OOM, marks={"t2.source": "journal"}),
        resource={"host.name": "web-01"},
    )).encode()
    code, answer = call("POST", "/v1/logs", body)
    assert code == 200
    assert answer == {}                      # 규격 그대로. 다 받았으면 빈 객체
    assert h.store.count() == 1
    assert [e.record_id for e in h.store.episodes()] == ["LNX-0001"]


def test_partial_success_instead_of_an_error(live):
    """400 으로 돌려주면 수집기가 묶음째 다시 보내서 읽은 건이 두 번 쌓입니다."""
    call, h = live
    body = json.dumps({"resourceLogs": [{
        "resource": {"attributes": []},
        "scopeLogs": [{"logRecords": [record(OOM)]}],
    }]}).encode()
    code, answer = call("POST", "/v1/logs", body)
    assert code == 200
    assert answer["partialSuccess"]["rejectedLogRecords"] == "1"
    assert h.store.count() == 0


def test_broken_json_is_still_an_error(live):
    call, _ = live
    code, _ = call("POST", "/v1/logs", b"{")
    assert code == 400


def test_health_says_nothing_about_otlp_when_it_is_off(live):
    call, _ = live
    code, answer = call("GET", "/health")
    assert code == 200
    assert "otlp" not in answer


def _wait(until, seconds: float = 5.0) -> None:
    import time

    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if until():
            return
        time.sleep(0.05)
    raise AssertionError("기다렸는데 안 왔습니다")


# ── 진짜 수집기가 보내는 모양 ────────────────────────────────────
#
# 여기까지는 우리가 만든 글로 시험했습니다. 그런데 수집기는 **우리가 안 쓰는
# 기본값**을 켜고 보냅니다. 12/12 에 둘이 걸렸습니다.
#
#   1. otlphttp 내보내기는 **gzip 이 기본**입니다. 안 풀면 JSON 을 못 읽습니다.
#   2. journald 수집기는 본문에 journal 레코드를 통째로 넣습니다.
#      `convert_to_semantic_conventions: true` 를 켜야 MESSAGE 글자만 옵니다.


def journald_payload(line: str, when: str, host: str = "gpu-07") -> dict:
    """otelcol 의 journald 수집기가 `convert_to_semantic_conventions` 로 내는 모양.

    MESSAGE 가 본문, _HOSTNAME 이 `host.name`, PRIORITY 가 severity 로 옵니다.
    """
    return {
        "resourceLogs": [{
            "resource": {"attributes": [
                {"key": "host.name", "value": {"stringValue": host}},
                {"key": "t2.source", "value": {"stringValue": "dmesg"}},
            ]},
            "scopeLogs": [{
                "scope": {"name": "otelcol/journaldreceiver"},
                "logRecords": [{
                    "timeUnixNano": otel.nanos(when),
                    "observedTimeUnixNano": otel.nanos(when),
                    "severityNumber": 11,
                    "severityText": "ERROR",
                    "body": {"stringValue": line},
                    "attributes": [
                        {"key": "_TRANSPORT", "value": {"stringValue": "kernel"}},
                        {"key": "SYSLOG_FACILITY", "value": {"intValue": "0"}},
                    ],
                }],
            }],
        }],
    }


def test_a_journald_record_judges_like_a_plain_line(tmp_path):
    h = hub(tmp_path)
    taken = otel.logs_in(journald_payload(XID, at()), at=at())
    assert not taken.dropped, taken.dropped
    assert len(taken.lines) == 1
    one = taken.lines[0]
    assert one.host == "gpu-07"
    assert one.source == "dmesg", "소스가 dmesg 가 아니면 어떤 레코드에도 안 걸립니다"
    got = h.take(one.host, one.source, one.line, one.at)
    assert "GPU-XID-048" in got.matched, got.matched


def test_a_raw_journal_record_in_the_body_is_dropped_and_said_so(tmp_path):
    """`convert_to_semantic_conventions` 를 안 켜면 본문이 레코드 통째입니다."""
    payload = journald_payload(XID, at())
    record = payload["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]
    record["body"] = {"kvlistValue": {"values": [
        {"key": "MESSAGE", "value": {"stringValue": XID}},
        {"key": "_TRANSPORT", "value": {"stringValue": "kernel"}},
    ]}}
    taken = otel.logs_in(payload, at=at())
    assert not taken.lines
    assert taken.dropped, "버렸으면 왜 버렸는지 말해야 합니다"


def test_a_gzipped_body_is_read(tmp_path):
    """수집기는 **기본으로 gzip 을 켭니다.** 안 풀면 아무것도 안 들어옵니다."""
    import gzip as gz
    import threading
    import urllib.request

    from t2.server.app import serve

    h = hub(tmp_path)
    srv = serve(h, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    body = gz.compress(json.dumps(journald_payload(XID, at())).encode("utf-8"))
    ask = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/logs", data=body,
        headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
    )
    try:
        with urllib.request.urlopen(ask) as answer:
            assert answer.status == 200
            assert json.loads(answer.read() or b"{}") == {}
    finally:
        srv.shutdown()
    assert any(e.record_id == "GPU-XID-048" for e in h.store.episodes()), "판정이 안 났습니다"


def test_a_broken_gzip_body_says_so_instead_of_blaming_the_json(tmp_path):
    import threading
    import urllib.error
    import urllib.request

    from t2.server.app import serve

    h = hub(tmp_path)
    srv = serve(h, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    ask = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/logs", data=b"not gzip at all",
        headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
    )
    try:
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(ask)
    finally:
        srv.shutdown()
    assert caught.value.code == 400
    assert "압축" in caught.value.read().decode("utf-8")
