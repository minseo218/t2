"""안 펴진 설정 변수를 호스트 이름으로 받지 않습니다.

vector 는 `payload_prefix` 안의 `${VAR}` 를 펴지 않습니다(0.61 기준). 설정을
베껴 쓴 장비가 변수 이름 그대로를 보내면, 장비 한 대가 화면에서 **두 대로**
보입니다. 보고서의 호스트 수가 틀어지고 같은 장비의 장애가 두 군데로 갈립니다.

받아 두고 나중에 지우는 건 늦습니다. 지울 때까지 화면이 틀린 수를 말하고,
T2 에는 호스트를 지우는 명령이 없어 DB 를 직접 건드려야 합니다. 그래서
**받는 자리에서** 막습니다.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from urllib.request import Request, urlopen

import pytest

from t2.server.core import Hub, unexpanded
from t2.server.store import Store

PACKS = Path(__file__).resolve().parent.parent / "packs"
BAD = "${VECTOR_SELF_NODE_NAME:-unknown}"


@pytest.fixture
def live(tmp_path):
    from t2.server.app import serve

    httpd = serve(Hub(PACKS, Store(tmp_path / "t.db")), "127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def call(method: str, path: str, body: bytes | None = None):
        request = Request(base + path, data=body, method=method)
        if body:
            request.add_header("Content-Type", "application/json")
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


# ── 무엇을 안 편 것으로 보는가 ────────────────────────────────


@pytest.mark.parametrize("name", [
    BAD,
    "${HOSTNAME}",
    "${VECTOR_SELF_NODE_NAME}",
    "$HOSTNAME",
    "node-${INDEX}",
])
def test_a_shell_variable_is_not_a_host_name(name):
    assert unexpanded(name)


@pytest.mark.parametrize("name", [
    "t2-k8s-node",
    "web-01",
    "gpu-07.dc1.example.com",
    "node_3",
    "호스트1",
])
def test_a_real_name_passes(name):
    """멀쩡한 이름을 막으면 안 됩니다. 호스트 이름에 `$` 는 애초에 못 씁니다."""
    assert unexpanded(name) is None


def test_it_says_which_piece_was_not_expanded():
    """무엇을 고쳐야 하는지 보내는 쪽이 바로 알아야 합니다."""
    assert unexpanded(BAD) == BAD
    assert unexpanded("node-${INDEX}") == "${INDEX}"


# ── 받는 자리 ────────────────────────────────────────────────


def test_lines_with_an_unexpanded_host_are_refused(live):
    body = json.dumps({"host": BAD, "source": "dmesg", "line": "hello"}).encode()
    status, answer = live("POST", "/lines", body)
    assert status == 400
    assert "안 펴진 설정 변수" in answer.decode("utf-8")
    assert "VECTOR_SELF_NODE_NAME" in answer.decode("utf-8")


def test_a_refused_batch_leaves_no_host_behind(live):
    """막는 이유가 이것입니다 — 한 번 들어오면 호스트 목록에 섭니다."""
    body = json.dumps({"host": BAD, "source": "dmesg", "line": "hello"}).encode()
    live("POST", "/lines", body)
    status, answer = live("GET", "/second/intake")
    assert status == 200
    assert BAD not in answer.decode("utf-8")


def test_metrics_with_an_unexpanded_host_are_refused(live):
    from urllib.parse import quote

    status, answer = live("POST", f"/metrics?host={quote(BAD)}", b"DCGM_FI_DEV_ECC_MODE 1\n")
    assert status == 400
    assert "안 펴진 설정 변수" in answer.decode("utf-8")


def test_standing_with_an_unexpanded_host_is_refused(live):
    from urllib.parse import quote

    status, answer = live("PUT", f"/standing/{quote(BAD)}", b"host: x\n")
    assert status == 400
    assert "안 펴진 설정 변수" in answer.decode("utf-8")


def test_a_real_host_still_gets_through(live):
    body = json.dumps({"host": "t2-k8s-node", "source": "dmesg", "line": "hello"}).encode()
    status, _ = live("POST", "/lines", body)
    assert status == 200


# ── OTLP 는 400 을 못 냅니다 ──────────────────────────────────


def otlp(host: str, line: str) -> bytes:
    return json.dumps({"resourceLogs": [{
        "resource": {"attributes": [
            {"key": "host.name", "value": {"stringValue": host}},
            {"key": "t2.source", "value": {"stringValue": "dmesg"}},
        ]},
        "scopeLogs": [{"logRecords": [
            {"timeUnixNano": "1763262720000000000", "body": {"stringValue": line}},
        ]}],
    }]}).encode()


def test_otlp_drops_the_line_and_says_why(live):
    """묶음째 400 을 내면 수집기가 다시 보내서 멀쩡한 줄이 두 번 쌓입니다.

    규격의 partialSuccess 로 **그 줄만** 빼고 이유를 돌려줍니다.
    """
    status, answer = live("POST", "/v1/logs", otlp(BAD, "kernel: hello"))
    assert status == 200
    said = json.loads(answer)
    assert said["partialSuccess"]["rejectedLogRecords"] == "1"
    assert "호스트 이름이 안 펴짐" in said["partialSuccess"]["errorMessage"]


def test_otlp_keeps_the_good_lines_in_the_same_batch(live):
    one = json.loads(otlp(BAD, "kernel: bad"))
    two = json.loads(otlp("t2-k8s-node", "kernel: good"))
    both = {"resourceLogs": one["resourceLogs"] + two["resourceLogs"]}
    status, answer = live("POST", "/v1/logs", json.dumps(both).encode())
    assert status == 200
    assert json.loads(answer)["partialSuccess"]["rejectedLogRecords"] == "1"
    _, intake = live("GET", "/second/intake")
    text = intake.decode("utf-8")
    assert "t2-k8s-node" in text
    assert BAD not in text
