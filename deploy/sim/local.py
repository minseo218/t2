"""도커 없이 한 프로세스로 띄우는 데모. **맥에서 바로 화면을 봅니다.**

    .venv/bin/python deploy/sim/local.py            # http://127.0.0.1:8420/

진짜와 바뀌는 건 **글의 출처 하나**입니다. 판정 서버(`serve`), 긁기(`Scraper`),
팩, 판정, 검토는 진짜 코드 그대로 돕니다. 대신

- exporter 셋을 이 프로세스 안에 띄웁니다(9401·9402·9403). 9404 는 일부러 안 띄웁니다.
- 지난 36시간치 커널 줄을 시각을 붙여 넣습니다(실제 레코드에 걸리는 줄들).
- 호스트 여섯 대의 상시 사실을 올리고, 어제 점검 한 번과 오늘 점검 한 번을 돌립니다.
- 그다음 1~2분마다 줄을 하나씩 흘려 "진행중" 이 살아 있게 합니다.

호스트마다 보여주려는 것이 다릅니다.

    gpu-node-01  dcgm-exporter 4.5.3 기본 설정 — 팩이 보는 지표 대부분이 꺼져 있음 (설정)
    gpu-node-02  counters 를 켠 exporter — ECC DBE 가 2 (풀리지 않는 상태), Xid 79 진행중
    gpu-node-03  최신 exporter — 같은 값이 다른 이름(ROW_REMAP_FAILED)으로 옴 (판 차이), 오늘 처음 올라옴
    gpu-node-04  exporter 가 안 뜸 — 긁기 실패 (끊김)
    gpu-node-05  보내 주는 길만 쓰다가 2시간 전에 멎음 (묵음), 그때 온도 여유 0 이하
    web-01       줄만 보냄, 상시 사실 없음 — OOM·conntrack
    db-01        커널만 — 하드웨어 오류(MCE, 심각), XFS 셧다운

미분류(레코드에는 안 걸리는데 오류인 줄)도 셋 넣습니다.

    gpu-node-02  팩에 없는 Xid 번호, Xid 79 바로 옆 (레코드 없는 번호 · 같은 시간대)
    web-01       err 등급 줄이 한 시간에 네 번 (처음 보는 오류 · 반복)
    db-01        err 등급 줄이 나흘 연속 (평소에도 나는 오류, 접힘)

데모 기록은 매번 새로 만듭니다(`.t2/demo.db`).
"""

from __future__ import annotations

import argparse
import http.server
import os
import random
import sys
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from t2.server.app import serve
from t2.server.core import Hub
from t2.server.review import Reviewer, record_hashes
from t2.server.scrape import Scraper, Target
from t2.server.store import Store

GPU = 'gpu="{i}",UUID="GPU-{u}-0000-0000-0000-00000000000{i}",pci_bus_id="0000:{bus}:00.0",modelName="NVIDIA H100 80GB HBM3"'
BUSES = ["3b", "5e", "86", "af"]


def labels(i: int, u: str) -> str:
    return "{" + GPU.format(i=i, u=u, bus=BUSES[i]) + "}"


def exporter_text(kind: str) -> str:
    """exporter 가 내놓는 글. 이름은 진짜 dcgm-exporter 가 쓰는 것 그대로입니다."""
    out = []
    for i in range(4):
        lab = labels(i, {"default": "aaaaaaaa", "enabled": "bbbbbbbb", "newest": "cccccccc"}[kind])
        out.append(f"DCGM_FI_DEV_SM_CLOCK{lab} {1980 - i * 15}")
        out.append(f"DCGM_FI_DEV_GPU_UTIL{lab} {random.randint(60, 99)}")
        out.append(f"DCGM_FI_DEV_ECC_DBE_AGG_TOTAL{lab} {1 if i == 1 else 0}")
        if kind == "newest":
            # 최신 판은 세대째 이름이 바뀌었습니다.
            out.append(f"DCGM_FI_DEV_GPU_TEMP_CELSIUS{lab} {44 + i}")
            out.append(f"DCGM_FI_DEV_ROW_REMAP_FAILED{lab} 0")
        else:
            out.append(f"DCGM_FI_DEV_GPU_TEMP{lab} {44 + i}")
            out.append(f"DCGM_FI_DEV_ROW_REMAP_FAILURE{lab} 0")
        if kind in {"enabled", "newest"}:
            out.append(f"DCGM_FI_DEV_ECC_DBE_VOL_TOTAL{lab} {2 if (kind == 'enabled' and i == 1) else 0}")
            out.append(f"DCGM_FI_DEV_ECC_SBE_VOL_TOTAL{lab} {3 if i == 1 else 0}")
        if kind == "enabled":
            out.append(f"DCGM_FI_DEV_ECC_CURRENT{lab} 1")
    return "# HELP DCGM_FI_DEV_SM_CLOCK SM clock frequency (in MHz).\n" + "\n".join(out) + "\n"


def start_exporter(port: int, kind: str) -> http.server.ThreadingHTTPServer:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = exporter_text(kind).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def iso(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


STANDING = {
    "gpu-node-01": "components:\n  nvidia-driver: 535.129.03\n  cuda: '12.2'\n  dcgm: 3.3.5\n  kernel: 5.15.0-91-generic\nhardware:\n  gpu: NVIDIA H100 80GB HBM3\n",
    "gpu-node-02": "components:\n  nvidia-driver: 535.129.03\n  cuda: '12.2'\n  kernel: 5.15.0-91-generic\nhardware:\n  gpu: NVIDIA H100 80GB HBM3\n",
    "gpu-node-04": "components:\n  nvidia-driver: 535.129.03\n  cuda: '12.2'\n",
    "gpu-node-05": "components:\n  nvidia-driver: 550.54.15\n  cuda: '12.4'\n  fabric-manager: 550.54.14\n",
    "db-01": "components:\n  kernel: 5.15.0-91-generic\n",
}
TODAY_STANDING = {
    "gpu-node-03": "components:\n  nvidia-driver: 550.127.05\n  cuda: '12.6'\n  kernel: 6.8.0-40-generic\nhardware:\n  gpu: NVIDIA H100 80GB HBM3\n",
}

XID = "NVRM: Xid (PCI:0000:{bus}:00.0): {code}, pid={pid}, name=python, {msg}"
HISTORY = [
    # (몇 시간 전, 호스트, 소스, 줄)
    *[(30 - k * 0.07, "gpu-node-02", "dmesg", XID.format(bus="5e", code=48, pid=31847, msg="An uncorrectable double bit error (DBE) has been detected on GPU in the framebuffer at partition 3, subpartition 0.")) for k in range(3)],
    (26.5, "gpu-node-01", "dmesg", XID.format(bus="86", code=13, pid=4410, msg="Graphics Exception: ESR 0x404600=0x80000002")),
    (26.4, "gpu-node-01", "dmesg", XID.format(bus="86", code=13, pid=4410, msg="Graphics Exception: ESR 0x404600=0x80000002")),
    (22.0, "gpu-node-01", "dmesg", XID.format(bus="3b", code=31, pid=5120, msg="MMU Fault: ENGINE GRAPHICS GPCCLIENT_T1_0 faulted @ 0x7f2a_1c000000")),
    (19.2, "web-01", "dmesg", "nf_conntrack: table full, dropping packet"),
    (19.1, "web-01", "dmesg", "nf_conntrack: table full, dropping packet"),
    (19.0, "web-01", "dmesg", "nf_conntrack: table full, dropping packet"),
    (14.0, "db-01", "dmesg", "blk_update_request: I/O error, dev sdb, sector 81927424 op 0x0:(READ) flags 0x0"),
    (13.9, "db-01", "dmesg", "blk_update_request: I/O error, dev sdb, sector 81927432 op 0x0:(READ) flags 0x0"),
    (13.8, "db-01", "dmesg", "blk_update_request: I/O error, dev sdb, sector 81927440 op 0x0:(READ) flags 0x0"),
    (13.75, "db-01", "dmesg", "mce: [Hardware Error]: Machine check events logged"),
    (13.7, "db-01", "dmesg", "XFS (sdb1): log I/O error -5"),
    (13.7, "db-01", "dmesg", "XFS (sdb1): Filesystem has been shut down due to log error (0x2)."),
    (9.0, "gpu-node-05", "dmesg", XID.format(bus="3b", code=119, pid=0, msg="Timeout after 6s of waiting for RPC response from GPU0 GSP!")),
    (6.0, "web-01", "dmesg", "Out of memory: Killed process 31847 (python) total-vm:68492112kB, anon-rss:64221884kB, file-rss:0kB"),
    (3.0, "gpu-node-01", "dmesg", XID.format(bus="af", code=43, pid=7781, msg="Ch 00000010")),
    (1.2, "web-01", "dmesg", "Out of memory: Killed process 40211 (java) total-vm:12492112kB, anon-rss:10221884kB, file-rss:0kB"),
    (0.6, "gpu-node-02", "dmesg", "watchdog: BUG: soft lockup - CPU#17 stuck for 23s! [python:31847]"),
    (0.05, "gpu-node-02", "dmesg", XID.format(bus="af", code=79, pid=31847, msg="GPU has fallen off the bus.")),
]
UNKNOWN = [
    # (몇 시간 전, 호스트, 소스, 줄, 보낸 쪽 등급). 레코드에 안 걸리는 줄입니다.
    (0.04, "gpu-node-02", "dmesg", XID.format(bus="af", code=999, pid=31847, msg="Unrecognized error"), None),
    *[(1.0 - k * 0.2, "web-01", "dmesg", "mlx5_core 0000:5e:00.0: mlx5_cmd_out_err:838:(pid 1234): QUERY_VPORT_COUNTER(0x770) op_mod(0x0) failed, status bad parameter(0x3)", 3) for k in range(4)],
    *[(2.0 + d * 24, "db-01", "dmesg", "ACPI Error: AE_NOT_FOUND, While resolving a named reference package element", 3)
      for d in range(4)],
]
NOISE = [
    "eth0: Link is Up - 10Gbps/Full - flow control rx/tx",
    "audit: type=1400 audit(1763000000.123:456): apparmor=\"STATUS\" operation=\"profile_load\"",
    "systemd[1]: Started Daily apt activities.",
]
LIVE = [
    ("gpu-node-02", XID.format(bus="af", code=79, pid=31847, msg="GPU has fallen off the bus.")),
    ("web-01", "nf_conntrack: table full, dropping packet"),
    ("gpu-node-01", XID.format(bus="86", code=13, pid=4410, msg="Graphics Exception: ESR 0x404600=0x80000002")),
    ("db-01", "mce: [Hardware Error]: Machine check events logged"),
]


def push_line(hub: Hub, host: str, source: str, line: str, at: str, level: int | None = None) -> None:
    """`POST /lines` 와 같은 일. 데모라 HTTP 를 건너뜁니다."""
    taken = hub.take(host, source, line, at, level=level)
    hub.store.heard(host=host, source=source, at=at, lines=1, hits=len(taken.matched),
                    unknowns=int(taken.unknown in {"family", "level"}))


def seed(hub: Hub, reviewer: Reviewer, now: datetime) -> None:
    yesterday = now - timedelta(days=1)

    for host, text in STANDING.items():
        hub.store.put_standing(host, text, iso(yesterday + timedelta(minutes=5)))
    # 어제 점검. 이게 기준이 됩니다 — 오늘 새로 걸린 것은 여기 없던 것입니다.
    reviewer.run(iso(yesterday + timedelta(minutes=10)))
    rows = {r["key"]: r for r in hub.store.reviews()}
    keys = sorted(rows)
    # 판 단위로 정합니다. 사람이 움직이는 단위가 판이라서입니다.
    cuda = [k for k in keys if k.split("|")[1:] == ["cuda", "12.2"]]
    if cuda:
        reviewer.decide(cuda, "not_needed", "당직 A", "학습 노드는 CUDA 를 컨테이너로 사용, 호스트 툴킷 미사용",
                        at=iso(yesterday + timedelta(hours=2)))
    drv = [k for k in keys if k.split("|")[1:] == ["nvidia-driver", "535.129.03"]]
    if drv:
        reviewer.decide(drv, "needed", "당직 A", "12월 정기 점검 때 535.309.01 로", at=iso(yesterday + timedelta(hours=2, minutes=5)))

    # 오늘 — 새 호스트가 올라오고, 팩이 갱신된 것처럼 몇 건을 "새로 온 것" 으로 만듭니다.
    for host, text in TODAY_STANDING.items():
        hub.store.put_standing(host, text, iso(now - timedelta(hours=3)))
    hashes = record_hashes(hub.packs_dir)
    picked = [i for i in sorted(hashes) if i.startswith("GPU-CVE-2026")][:3]
    with hub.store._db() as db:
        for rid in picked:
            db.execute("DELETE FROM record_seen WHERE record_id = ?", (rid,))
        db.execute("UPDATE record_seen SET sha = 'old' WHERE record_id = 'GPU-CVE-2025-23280'")
    reviewer.run(iso(now - timedelta(minutes=20)))

    for hours, host, source, line in HISTORY:
        push_line(hub, host, source, line, iso(now - timedelta(hours=hours)))
    for k, line in enumerate(NOISE):
        push_line(hub, "web-01", "dmesg", line, iso(now - timedelta(hours=5 - k)))
    for hours, host, source, line, level in UNKNOWN:
        push_line(hub, host, source, line, iso(now - timedelta(hours=hours)), level=level)

    # gpu-node-05: 보내 주는 길만 쓰다가 2시간 전에 멎었습니다. 멎기 전에 온도 여유가 0 이하였습니다.
    for m in (150, 140, 130, 125):
        when = iso(now - timedelta(minutes=m))
        text = "\n".join(
            [f'DCGM_FI_DEV_GPU_TEMP_LIMIT{labels(i, "dddddddd")} {-2 if i == 2 else 18}' for i in range(4)]
            + [f'DCGM_FI_DEV_GPU_TEMP{labels(i, "dddddddd")} 88' for i in range(4)]
        )
        hub.take_metrics("gpu-node-05", text, "dcgm", when)


def seed_pulses(hub: Hub, now: datetime) -> None:
    """지난 24시간의 수신 이력. 실제로는 긁을 때마다 쌓이는 것을 미리 채웁니다."""
    store = hub.store
    for k in range(144, 0, -1):
        when = iso(now - timedelta(minutes=10 * k))
        hours = k / 6
        store.pulse(host="gpu-node-01", source="dcgm", at=when, kind="partial")
        # gpu-node-02 는 9시간 전 한 시간 동안 아무것도 못 받았습니다(노드 재부팅).
        if not 8 <= hours < 9:
            store.pulse(host="gpu-node-02", source="dcgm", at=when, kind="ok")
        # gpu-node-03 은 오늘 3시간 전에 처음 붙었습니다.
        if hours < 3:
            store.pulse(host="gpu-node-03", source="dcgm", at=when, kind="partial")
        # gpu-node-04 는 3시간 전부터 exporter 가 안 뜹니다.
        store.pulse(host="gpu-node-04", source="dcgm", at=when, kind="failed" if hours < 3 else "ok")
        # gpu-node-05 는 보내 주는 길이 2시간 전에 멎었습니다.
        if hours >= 2:
            store.pulse(host="gpu-node-05", source="dcgm", at=when, kind="partial")


def live(hub: Hub, stop: threading.Event) -> None:
    """1~2분마다 줄 하나. 화면의 "진행중" 과 시간 막대가 살아 있게."""
    k = 0
    while not stop.wait(random.uniform(60, 120)):
        host, line = LIVE[k % len(LIVE)]
        push_line(hub, host, "dmesg", line, iso(datetime.now(UTC)))
        if k % 3 == 2:
            push_line(hub, "web-01", "dmesg", random.choice(NOISE), iso(datetime.now(UTC)))
        k += 1


def main() -> int:
    parser = argparse.ArgumentParser(description="T2 대시보드 로컬 데모")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT") or 8420))
    parser.add_argument("--db", default=str(ROOT / ".t2" / "demo.db"))
    args = parser.parse_args()

    db = Path(args.db)
    db.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        Path(str(db) + suffix).unlink(missing_ok=True)

    exporters = [start_exporter(9401, "default"), start_exporter(9402, "enabled"), start_exporter(9403, "newest")]
    targets = [
        Target(url="http://127.0.0.1:9401/metrics", host="gpu-node-01", every=15),
        Target(url="http://127.0.0.1:9402/metrics", host="gpu-node-02", every=15),
        Target(url="http://127.0.0.1:9403/metrics", host="gpu-node-03", every=15),
        Target(url="http://127.0.0.1:9404/metrics", host="gpu-node-04", every=15, timeout=2),
    ]

    hub = Hub(ROOT / "packs", Store(db))
    hub.targets = targets
    hub.started_at = iso(datetime.now(UTC))
    reviewer = Reviewer(hub, every_hours=24)
    hub.reviewer = reviewer
    now = datetime.now(UTC)
    print("데모 자료를 넣습니다…", flush=True)
    seed(hub, reviewer, now)
    seed_pulses(hub, now)

    scraper = Scraper(hub, targets, log=open("/dev/null", "w"))  # noqa: SIM115
    scraper.start()
    stop = threading.Event()
    threading.Thread(target=live, args=(hub, stop), daemon=True).start()

    httpd = serve(hub, "127.0.0.1", args.port)
    print(f"T2 데모 — 레코드 {hub.record_count}건 · http://127.0.0.1:{args.port}/ · 두 번째 화면 /second/", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        scraper.stop()
        httpd.server_close()
        for e in exporters:
            e.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
