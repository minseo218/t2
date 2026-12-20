"""지표 값을 남기고 화면에 그립니다."""

from __future__ import annotations

from t2.server.gauges import Reader
from t2.server.store import Store

NODE = """\
node_load1 0.5
node_memory_MemTotal_bytes 1000
node_memory_MemAvailable_bytes 250
node_cpu_seconds_total{{cpu="0",mode="idle"}} {idle}
node_cpu_seconds_total{{cpu="0",mode="user"}} {user}
node_filesystem_size_bytes{{mountpoint="/"}} 100
node_filesystem_avail_bytes{{mountpoint="/"}} 40
node_network_receive_bytes_total{{device="eth0"}} {rx}
node_network_receive_bytes_total{{device="lo"}} 999999
node_network_transmit_bytes_total{{device="eth0"}} 0
"""

DCGM = """\
DCGM_FI_DEV_GPU_TEMP{gpu="0",UUID="a"} 61
DCGM_FI_DEV_GPU_UTIL{gpu="0",UUID="a"} 80
DCGM_FI_DEV_FB_USED{gpu="0",UUID="a"} 30
DCGM_FI_DEV_FB_FREE{gpu="0",UUID="a"} 70
"""


def test_node_values_and_rates():
    r = Reader()
    first = dict(((g, t), v) for g, t, v in r.read("h", NODE.format(idle=100, user=0, rx=0), "2026-12-20T00:00:00Z"))
    assert first[("mem", "")] == 75
    assert first[("disk", "")] == 60
    assert first[("load1", "")] == 0.5
    assert ("cpu", "") not in first  # 카운터는 두 번째부터
    second = dict(((g, t), v) for g, t, v in r.read("h", NODE.format(idle=130, user=30, rx=6000), "2026-12-20T00:01:00Z"))
    assert second[("cpu", "")] == 50
    assert second[("net_rx", "")] == 100  # lo 는 뺍니다


def test_dcgm_per_gpu():
    got = {(g, t): v for g, t, v in Reader().read("h", DCGM, "2026-12-20T00:00:00Z")}
    assert got[("gpu_temp", "GPU 0")] == 61
    assert got[("gpu_mem", "GPU 0")] == 30


def test_store_keeps_one_per_minute(tmp_path):
    s = Store(tmp_path / "x.db")
    s.keep_readings("h", "2026-12-20T00:00:05Z", [("mem", "", 10.0)])
    s.keep_readings("h", "2026-12-20T00:00:50Z", [("mem", "", 20.0)])
    rows = s.readings(0)
    assert [(r["gauge"], r["value"]) for r in rows] == [("mem", 20.0)]


def test_page_draws(tmp_path):
    from datetime import datetime, timezone

    from t2.server.web import metrics

    class Hub:
        store = Store(tmp_path / "y.db")

    class Ctx:
        hub = Hub()
        now = datetime(2026, 12, 20, 1, 0, tzinfo=timezone.utc)
        nav = None

    for m in range(30):
        Hub.store.keep_readings("node-a", f"2026-12-20T00:{m:02d}:00Z",
                                [("cpu", "", float(m))] + [("gpu_temp", f"GPU {i}", 50.0 + i) for i in range(8)])
    page = metrics.render(Ctx(), span="6h")
    assert "CPU 사용률" in page and "GPU 온도" in page
    assert "8개 평균" in page  # 여러 장은 평균과 범위로 접습니다
    assert metrics.render(Ctx(), span="1h", host="none").count('class="panel g-card"') == 0
