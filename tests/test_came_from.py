"""**어디서 받은 것인지**를 화면이 적습니다.

같은 줄이라도 vector 가 `/lines` 로 밀어 넣은 것과 OTel 수집기가 `/v1/logs`
로 보낸 것과 T2 가 직접 긁어 온 것은 끊겼을 때 손댈 곳이 다릅니다. 안 적어
두면 화면을 보는 사람이 장비에 들어가 수집기 설정을 열어야 압니다.

길을 모르는 예전 기록은 **모른다고 적습니다.** 지어내지 않습니다.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from urllib.request import Request, urlopen

import pytest

from t2.server.core import Hub
from t2.server.store import Store, Via

PACKS = Path(__file__).resolve().parent.parent / "packs"
XID = "NVRM: Xid (PCI:0000:1b:00.0): 48, pid=1, Double Bit ECC"
AT = "2026-12-20T03:45:27Z"


@pytest.fixture
def live(tmp_path):
    from t2.server.app import serve

    httpd = serve(Hub(PACKS, Store(tmp_path / "t.db")), "127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def call(method: str, path: str, body: bytes | None = None, agent: str | None = None):
        request = Request(base + path, data=body, method=method)
        if body:
            request.add_header("Content-Type", "application/json")
        if agent:
            request.add_header("User-Agent", agent)
        try:
            with urlopen(request, timeout=5) as answer:
                return answer.status, answer.read()
        except Exception as exc:  # HTTPError 도 답입니다
            return getattr(exc, "code", 0), getattr(exc, "read", lambda: b"")()

    try:
        yield call
    finally:
        httpd.shutdown()
        httpd.server_close()


def otlp(host: str, line: str) -> bytes:
    return json.dumps({"resourceLogs": [{
        "resource": {"attributes": [
            {"key": "host.name", "value": {"stringValue": host}},
            {"key": "t2.source", "value": {"stringValue": "dmesg"}},
        ]},
        "scopeLogs": [{"logRecords": [
            {"timeUnixNano": "1766202327000000000", "body": {"stringValue": line}},
        ]}],
    }]}).encode()


# ── 들어온 길이 남는가 ────────────────────────────────────────


def test_a_line_pushed_to_lines_is_marked_as_such(live):
    body = json.dumps({"host": "web-01", "source": "dmesg", "line": XID, "at": AT}).encode()
    live("POST", "/lines", body, agent="Vector/0.61.0")
    _, answer = live("GET", "/episodes")
    one = json.loads(answer)["episodes"][0]
    assert one["source"] == "dmesg"
    assert one["via"]["route"] == "lines"
    assert one["via"]["agent"] == "Vector/0.61.0"


def test_a_line_sent_over_otlp_is_marked_as_otlp(live):
    live("POST", "/v1/logs", otlp("web-01", XID), agent="OpenTelemetry Collector Contrib/0.167.0")
    _, answer = live("GET", "/episodes")
    one = json.loads(answer)["episodes"][0]
    assert one["via"]["route"] == "otlp"
    assert "OpenTelemetry" in one["via"]["agent"]


def test_pushed_metrics_are_marked_as_push(live):
    live("POST", "/metrics?host=gpu-07&source=dcgm",
         b'DCGM_FI_DEV_ECC_DBE_VOL_TOTAL{gpu="0"} 3\n', agent="curl/8.4.0")
    _, answer = live("GET", "/findings")
    one = json.loads(answer)["findings"][0]
    assert one["source"] == "dcgm"
    assert one["via"]["route"] == "push"


def test_metrics_over_otlp_are_not_called_post_metrics(live):
    """예전에는 긁어 온 게 아니면 전부 `POST /metrics` 라고 적었습니다."""
    payload = {"resourceMetrics": [{
        "resource": {"attributes": [
            {"key": "host.name", "value": {"stringValue": "gpu-07"}},
            {"key": "t2.source", "value": {"stringValue": "dcgm"}},
        ]},
        "scopeMetrics": [{"metrics": [{
            "name": "DCGM_FI_DEV_ECC_DBE_VOL_TOTAL",
            "gauge": {"dataPoints": [{"timeUnixNano": "1766202327000000000", "asDouble": 3,
                                      "attributes": [{"key": "gpu", "value": {"stringValue": "0"}}]}]},
        }]}],
    }]}
    live("POST", "/v1/metrics", json.dumps(payload).encode(), agent="otelcol-contrib/0.167.0")
    _, answer = live("GET", "/second/collect")
    text = answer.decode("utf-8")
    assert "OTLP 로 받음" in text
    assert "POST /metrics" not in text


# ── 화면에 적히는가 ──────────────────────────────────────────


def test_the_detect_card_says_where_it_came_from(live):
    body = json.dumps({"host": "web-01", "source": "dmesg", "line": XID, "at": AT}).encode()
    live("POST", "/lines", body, agent="Vector/0.61.0")
    _, answer = live("GET", "/second/detect")
    text = answer.decode("utf-8")
    assert "via-src" in text
    assert "밀어 넣음 (POST /lines)" in text


def test_the_collect_screen_names_the_scrape_url(tmp_path):
    """긁어 온 것은 **주소와 주기**를 적습니다 — 끊기면 거길 봐야 합니다."""
    from t2.server.web.collect import _came_from

    said = _came_from("scrape", "http://node:9400/metrics", 60, "")
    assert "http://node:9400/metrics" in said
    assert "60초마다" in said
    assert "T2 가 긁어옴" in said


def test_an_old_row_says_it_does_not_know(tmp_path):
    from t2.server.web.collect import _came_from

    assert _came_from("", None, None, "") == "들어온 길 모름"


def test_a_record_kept_before_this_column_existed_still_reads(tmp_path):
    """예전 파일에는 이 칸이 없습니다. 열다 터지면 안 됩니다."""
    store = Store(tmp_path / "t.db")
    store.add(host="web-01", record_id="LNX-0001", entity={}, at=AT,
              source="journal", line="x", severity="high", verdict="known")
    one = store.episodes()[0]
    assert one.via == Via()
    assert one.source == "journal"


def test_an_otlp_line_from_a_clock_ahead_is_kept_at_arrival(live):
    """수집기 시계가 앞서도 `/lines` 와 같게 받은 때로 씁니다."""
    import time

    ahead = int((time.time() + 5 * 3600) * 1e9)
    body = otlp("web-01", XID).replace(b"1766202327000000000", str(ahead).encode())
    live("POST", "/v1/logs", body, agent="OpenTelemetry Collector Contrib/0.167.0")
    _, answer = live("GET", "/episodes")
    last = json.loads(answer)["episodes"][0]["last_at"]
    from datetime import UTC, datetime
    assert abs((datetime.now(UTC) - datetime.fromisoformat(last)).total_seconds()) < 60
