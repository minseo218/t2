"""화면에 그릴 지표 값. **판정용이 아니라 보는 용도입니다.**

팩이 판정에 쓰는 이름은 ECC 카운터 몇 개뿐이라, 그것만 남기면 "이 장비가
지금 어떤 상태인지"를 화면이 못 보여줍니다. 그래서 사람이 먼저 찾는 값
몇 개를 따로 골라 1분 칸으로 남깁니다.

카운터(`*_total`)는 그대로 그리면 계속 오르는 선이라 읽히지 않습니다. 직전
값과 빼서 초당으로 바꿔 남깁니다. 직전 값은 메모리에만 둡니다 — 서버를
다시 띄우면 첫 한 번은 비고, 다음 수집부터 채워집니다.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import UTC, datetime

from ..prom import samples


@dataclass(frozen=True)
class Gauge:
    key: str
    title: str
    unit: str
    lo: float | None = None
    hi: float | None = None


GAUGES: dict[str, Gauge] = {g.key: g for g in [
    Gauge("cpu", "CPU 사용률", "%", 0, 100),
    Gauge("mem", "메모리 사용률", "%", 0, 100),
    Gauge("load1", "부하 (1분)", ""),
    Gauge("disk", "디스크 사용률 /", "%", 0, 100),
    Gauge("net_rx", "네트워크 수신", "B/s", 0),
    Gauge("net_tx", "네트워크 송신", "B/s", 0),
    Gauge("gpu_temp", "GPU 온도", "℃"),
    Gauge("gpu_util", "GPU 사용률", "%", 0, 100),
    Gauge("gpu_mem", "GPU 메모리 사용률", "%", 0, 100),
    Gauge("gpu_power", "GPU 전력", "W", 0),
    Gauge("gpu_sbe", "ECC 단일 비트 오류 (누적)", "건", 0),
    Gauge("gpu_dbe", "ECC 이중 비트 오류 (누적)", "건", 0),
]}
"""순서가 곧 화면 순서입니다."""

_DCGM = {
    "DCGM_FI_DEV_GPU_TEMP": "gpu_temp",
    "DCGM_FI_DEV_GPU_UTIL": "gpu_util",
    "DCGM_FI_DEV_POWER_USAGE": "gpu_power",
    "DCGM_FI_DEV_ECC_SBE_VOL_TOTAL": "gpu_sbe",
    "DCGM_FI_DEV_ECC_DBE_VOL_TOTAL": "gpu_dbe",
}
_NODE = {
    "node_load1",
    "node_memory_MemTotal_bytes",
    "node_memory_MemAvailable_bytes",
    "node_cpu_seconds_total",
    "node_filesystem_size_bytes",
    "node_filesystem_avail_bytes",
    "node_network_receive_bytes_total",
    "node_network_transmit_bytes_total",
}
_KEEP = set(_DCGM) | _NODE | {"DCGM_FI_DEV_FB_USED", "DCGM_FI_DEV_FB_FREE"}


def _gpu(entity: dict[str, str]) -> str:
    """GPU 를 부르는 이름. 번호가 있으면 번호로."""
    num = entity.get("gpu")
    return f"GPU {num}" if num not in (None, "") else (entity.get("UUID") or entity.get("device") or "GPU")


def _epoch(at: str) -> float:
    when = datetime.fromisoformat(at.replace("Z", "+00:00"))
    return (when if when.tzinfo else when.replace(tzinfo=UTC)).timestamp()


class Reader:
    """지표 글 한 장 → (게이지, 대상, 값) 들. 카운터용 직전 값을 들고 있습니다."""

    def __init__(self) -> None:
        self._last: dict[tuple[str, str], tuple[float, float]] = {}
        self._lock = threading.Lock()

    def _rate(self, host: str, key: str, value: float, now: float) -> float | None:
        with self._lock:
            before = self._last.get((host, key))
            self._last[(host, key)] = (now, value)
        if before is None:
            return None
        t0, v0 = before
        if now <= t0 or value < v0:  # 처음이거나 카운터가 되돌아감(재시작)
            return None
        return (value - v0) / (now - t0)

    def read(self, host: str, text: str, at: str) -> list[tuple[str, str, float]]:
        got = samples(text, "", at, _KEEP)
        if not got:
            return []
        now = _epoch(at)
        out: list[tuple[str, str, float]] = []
        fb: dict[str, list[float | None]] = {}
        cpu_all = cpu_idle = 0.0
        mem: dict[str, float] = {}
        fs: dict[str, float] = {}
        rx = tx = 0.0
        has_net = False
        for s in got:
            if s.name in _DCGM:
                out.append((_DCGM[s.name], _gpu(s.entity), s.value))
            elif s.name in {"DCGM_FI_DEV_FB_USED", "DCGM_FI_DEV_FB_FREE"}:
                pair = fb.setdefault(_gpu(s.entity), [None, None])
                pair[0 if s.name.endswith("USED") else 1] = s.value
            elif s.name == "node_load1":
                out.append(("load1", "", s.value))
            elif s.name == "node_cpu_seconds_total":
                cpu_all += s.value
                if s.entity.get("mode") == "idle":
                    cpu_idle += s.value
            elif s.name.startswith("node_memory_"):
                mem[s.name] = s.value
            elif s.name.startswith("node_filesystem_") and s.entity.get("mountpoint") == "/":
                fs[s.name] = s.value
            elif s.name.startswith("node_network_"):
                dev = s.entity.get("device", "")
                if dev == "lo" or dev.startswith(("veth", "cali", "flannel", "cni", "docker", "br-")):
                    continue
                has_net = True
                if "receive" in s.name:
                    rx += s.value
                else:
                    tx += s.value
        for name, (used, free) in fb.items():
            if used is not None and free is not None and used + free > 0:
                out.append(("gpu_mem", name, 100 * used / (used + free)))
        total, avail = mem.get("node_memory_MemTotal_bytes"), mem.get("node_memory_MemAvailable_bytes")
        if total and avail is not None:
            out.append(("mem", "", 100 * (1 - avail / total)))
        size, free_ = fs.get("node_filesystem_size_bytes"), fs.get("node_filesystem_avail_bytes")
        if size and free_ is not None:
            out.append(("disk", "", 100 * (1 - free_ / size)))
        if cpu_all:
            d_all = self._rate(host, "cpu_all", cpu_all, now)
            d_idle = self._rate(host, "cpu_idle", cpu_idle, now)
            if d_all and d_idle is not None:
                out.append(("cpu", "", max(0.0, min(100.0, 100 * (1 - d_idle / d_all)))))
        if has_net:
            for key, value in (("net_rx", rx), ("net_tx", tx)):
                rate = self._rate(host, key, value, now)
                if rate is not None:
                    out.append((key, "", rate))
        return out
