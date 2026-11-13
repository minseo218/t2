"""Xid Catalog에서 만든 레코드(GPU-XID-*)를 검사합니다.

- 카탈로그의 Xid 1~172가 빠짐없이 있고, 모두 verified이며 시그니처 축만 씁니다
- 일반 형식·기능 번호 형식·MIG 형식 로그에 모두 걸립니다
- 다른 번호의 Xid에는 걸리지 않습니다 (13이 130~139에 걸리면 안 됩니다)
- MIG 로그 한 줄로 judge가 Known을 냅니다
"""

from __future__ import annotations

from pathlib import Path

import pytest

from t2.judge import judge
from t2.loader import load_pack
from t2.models import Axis, Environment, Observation, Status, Verdict
from t2.normalize import normalize

PACK = Path(__file__).resolve().parents[1] / "packs" / "nvidia-gpu"
RECORDS, MASKS, _ = load_pack(PACK)
XIDS = {int(r.id.removeprefix("GPU-XID-")): r for r in RECORDS if r.id.startswith("GPU-XID-")}

ADDRESSES = {
    "기본": "0000:65:00",
    "기능 번호": "0000:65:00.0",
    "MIG": "0000:65:00.0 GPU-I:3 GPU-CI:1",
}


def line(code: int, address: str) -> str:
    return f"[ 1234.567890] NVRM: Xid (PCI:{address}): {code}, pid=4242, name=python3, Ch 00000008"


def test_catalog_records_are_all_there() -> None:
    assert sorted(XIDS) == list(range(1, 173)), "카탈로그 번호가 빠짐없이 있어야 합니다"
    for r in XIDS.values():
        assert r.status is Status.VERIFIED
        assert r.decided_by == (Axis.SIGNATURE,)
        assert len(r.signatures) == 1


@pytest.mark.parametrize("form", ADDRESSES)
def test_every_record_matches_its_own_log(form: str) -> None:
    missed = [
        code
        for code, r in XIDS.items()
        if r.signatures[0].pattern not in normalize(line(code, ADDRESSES[form]), MASKS)
    ]
    assert not missed, f"{form} 형식에서 못 잡은 Xid: {missed}"


def test_no_record_matches_another_code() -> None:
    clashes = [
        (code, other)
        for code, r in XIDS.items()
        for other in range(1, 200)
        if other != code and r.signatures[0].pattern in normalize(line(other, ADDRESSES["MIG"]), MASKS)
    ]
    assert not clashes, f"다른 번호에 걸리는 레코드: {clashes}"


def test_mig_log_is_known() -> None:
    env = Environment(observations=[Observation(source="dmesg", text=line(31, ADDRESSES["MIG"]))])
    result = judge(RECORDS, env, MASKS)
    assert result.verdict is Verdict.KNOWN
    assert "GPU-XID-031" in [e.record_id for e in result.evidence]
