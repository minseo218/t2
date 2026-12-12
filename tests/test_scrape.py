"""서버가 exporter 를 긁어 오는 쪽 — **지켜야 하는 선**들.

노드에 T2 것을 안 두려고 만든 길입니다. 그래서 여기서 못 박는 것은 긁기의
성능이 아니라 **경계**입니다.

1. 긁어서 넣은 것과 `POST /metrics` 로 받은 것이 **같습니다.** 길이 둘이라고
   판정이 둘이면 안 됩니다.
2. 못 긁어도 **서버가 안 죽습니다.** 긁기는 입력이지 서버의 조건이 아닙니다.
3. `host` 를 안 적으면 **URL 의 호스트**입니다. 둘을 따로 적게 하면 어긋납니다.
4. OpenMetrics 로 받은 **초 단위 시각**을 밀리초로 안 읽습니다.
"""

from __future__ import annotations

import http.server
import threading
from pathlib import Path

import pytest

from t2.prom import samples
from t2.server.core import Hub
from t2.server.scrape import Scraper, Target, targets_from
from t2.server.store import Store

PACKS = Path(__file__).resolve().parent.parent / "packs"

TEXT = """# HELP DCGM_FI_DEV_ECC_CURRENT ECC mode
# TYPE DCGM_FI_DEV_ECC_CURRENT gauge
DCGM_FI_DEV_ECC_CURRENT{gpu="0",UUID="GPU-aaa",modelName="NVIDIA H100"} 0
# EOF
"""


def hub(tmp_path: Path) -> Hub:
    tmp_path.mkdir(parents=True, exist_ok=True)
    return Hub(PACKS, Store(tmp_path / "t.db"))


class _Serve(http.server.BaseHTTPRequestHandler):
    body = TEXT.encode("utf-8")
    code = 200

    def do_GET(self):  # noqa: N802
        self.send_response(self.code)
        self.send_header("Content-Type", "application/openmetrics-text; version=1.0.0")
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args):
        pass


@pytest.fixture
def exporter():
    """진짜 HTTP 로 띄웁니다 — 긁는 쪽이 네트워크를 타는 게 요점이라서."""
    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Serve)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}/metrics"
    httpd.shutdown()
    httpd.server_close()


def test_scraped_and_posted_land_the_same(tmp_path, exporter):
    """긁은 것과 받은 것이 같은 자리에 같게 들어갑니다."""
    pulled, pushed = hub(tmp_path / "a"), hub(tmp_path / "b")

    why = Scraper(pulled, []).once(Target(url=exporter, host="gpu-07", source="dcgm"))
    assert why is None
    pushed.take_metrics("gpu-07", TEXT, "dcgm", "2026-01-01T00:00:00Z")

    def what(store):
        # 시각은 다릅니다 — 긁은 쪽은 **읽은 때**라서요. 나머지가 같아야 합니다.
        return [
            (f.record_id, sorted(f.entity.items()), f.severity, f.status)
            for f in store.findings("gpu-07")
        ]

    assert what(pulled.store) == what(pushed.store)
    # 이 글은 ECC 가 꺼진 카드라 점검 칸에 한 건 걸립니다. 둘 다 빈 것을
    # 비교하면 "같다"가 아무것도 안 말합니다.
    assert [one[0] for one in what(pulled.store)] == ["GPU-0015"]
    assert pulled.store.episodes("gpu-07") == pushed.store.episodes("gpu-07")


def test_a_dead_exporter_is_a_reason_not_a_crash(tmp_path):
    """못 긁으면 사유를 돌려주고 끝입니다. 올리면 서버가 같이 죽습니다."""
    why = Scraper(hub(tmp_path), []).once(
        # 닫힌 포트. 붙자마자 거절당합니다.
        Target(url="http://127.0.0.1:1/metrics", host="gpu-07", timeout=2)
    )
    assert why is not None


def test_host_defaults_to_the_url(tmp_path):
    """이름을 안 적으면 주소에서 가져옵니다."""
    [one] = targets_from({"targets": ["http://node-5:9400/metrics"]})
    assert one.host == "node-5"
    assert one.source == "dcgm"


def test_only_http(tmp_path):
    with pytest.raises(ValueError):
        targets_from({"targets": ["file:///etc/passwd"]})


def test_openmetrics_seconds_are_not_read_as_millis():
    """OpenMetrics 는 초로 적습니다. 밀리초로 읽으면 1970년이 됩니다."""
    [one] = samples('x 1 1767225600.0\n', "dcgm", "2026-01-01T00:00:00Z")
    assert one.at == "2026-01-01T00:00:00Z"

    # 프로메테우스 텍스트는 밀리초(정수)입니다. 그건 그대로 읽습니다.
    [two] = samples("x 1 1767225600000\n", "dcgm", "2026-01-01T00:00:00Z")
    assert two.at == "2026-01-01T00:00:00Z"
