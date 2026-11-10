"""심각도는 **우리가 정한 것**입니다. 벤더 문서에 없습니다.

Xid 카탈로그는 "RESET_GPU" 라고만 하지 그게 높음인지 심각인지 말하지 않습니다.
DCGM 도, Fabric Manager 가이드도 마찬가지입니다. 그러니 이건 문서 기반이 아니라
**우리 판단**이고, 틀릴 수 있습니다.

틀려도 답이 바뀌면 안 됩니다. 심각도는 **순서만** 정합니다. 여기서 그걸 못박습니다.
"""

from __future__ import annotations

from dataclasses import replace

from t2.judge import judge
from t2.models import (
    Axis,
    Environment,
    IssueRecord,
    Observation,
    Severity,
    Signature,
    Status,
)

LOG = Environment(
    observations=[Observation(source="dmesg", text="boom A\nboom B\nboom C")]
)


def record(rid: str, pattern: str, severity: Severity) -> IssueRecord:
    return IssueRecord(
        id=rid,
        title=rid,
        status=Status.VERIFIED,
        severity=severity,
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="dmesg", pattern=pattern)],
        workaround=f"{rid} 조치",
    )


RECORDS = [
    record("R-A", "boom A", Severity.LOW),
    record("R-B", "boom B", Severity.CRITICAL),
    record("R-C", "boom C", Severity.INFO),
]


def test_severity_changes_the_order_and_nothing_else() -> None:
    """심각도를 뒤집어도 **판정도, 걸리는 레코드도, 조치도** 그대로여야 합니다."""
    normal = judge(RECORDS, LOG, masks=[])
    flipped = judge(
        [replace(r, severity=Severity.INFO if r.severity is Severity.CRITICAL else Severity.CRITICAL)
         for r in RECORDS],
        LOG,
        masks=[],
    )

    assert normal.verdict is flipped.verdict
    assert {e.record_id for e in normal.evidence} == {e.record_id for e in flipped.evidence}
    assert {e.record_id: e.action for e in normal.evidence} == {
        e.record_id: e.action for e in flipped.evidence
    }


def test_the_order_itself_follows_severity() -> None:
    """순서는 정합니다 — 급한 것이 위로. 그것만 합니다."""
    got = judge(RECORDS, LOG, masks=[])
    assert [e.record_id for e in got.evidence] == ["R-B", "R-A", "R-C"]


def test_a_wrong_severity_never_hides_a_record() -> None:
    """제일 낮게 매겨도 사라지지 않습니다. 걸린 건 다 보여줍니다."""
    buried = [replace(r, severity=Severity.INFO) for r in RECORDS]
    assert len(judge(buried, LOG, masks=[]).evidence) == len(RECORDS)
