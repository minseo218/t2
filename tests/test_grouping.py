"""같은 장애는 한 건으로, 다른 장치는 다른 건으로.

서버는 가린 값으로 사건을 가릅니다. 줄마다 바뀌는 값(부팅 후 경과 시간, pid,
커널 주소, 시각)이 거기 끼면 같은 장애가 줄 수만큼 쪼개집니다(12/20 발견).
"""

from __future__ import annotations

from pathlib import Path

from t2.server.core import Hub
from t2.server.store import Store

PACKS = Path(__file__).resolve().parent.parent / "packs"
AT = "2026-12-20T03:00:{:02d}Z"


def test_lines_that_differ_only_by_uptime_are_one_incident(tmp_path):
    h = Hub(PACKS, Store(tmp_path / "t.db"))
    for i, stamp in enumerate(["2210331.120443", "2210331.120891", "2210331.121337", "2210336.124022"]):
        h.take("node-1", "dmesg", f"[{stamp}] nf_conntrack: nf_conntrack: table full, dropping packet", AT.format(i))
    eps = [e for e in h.store.episodes() if e.record_id == "LNX-0006"]
    assert len(eps) == 1
    assert eps[0].hits == 4


def test_two_gpus_are_still_two_incidents(tmp_path):
    h = Hub(PACKS, Store(tmp_path / "t.db"))
    for i, (stamp, pci) in enumerate([("9431.551207", "9d:00"), ("9437.552118", "9d:00"), ("9440.1", "b1:00")]):
        h.take("gpu-1", "dmesg",
               f"[{stamp}] NVRM: Xid (PCI:0000:{pci}): 119, pid=2283, name=python3, Timeout after 6s",
               AT.format(i))
    eps = sorted((e for e in h.store.episodes() if e.record_id == "GPU-XID-119"), key=lambda e: e.label)
    assert [(e.label, e.hits) for e in eps] == [("PCI:0000:9d:00", 2), ("PCI:0000:b1:00", 1)]
