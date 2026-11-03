from t2.judge import judge, version_state
from t2.models import (
    Affected,
    Environment,
    IssueRecord,
    Observation,
    Signature,
    Status,
    Verdict,
    VersionMatch,
)

XID79 = "NVRM: Xid (PCI:0000:17:00): 79, GPU has fallen off the bus"


def record(status: Status = Status.VERIFIED) -> IssueRecord:
    return IssueRecord(
        id="GPU-0001",
        title="Xid 79: GPU가 버스에서 떨어짐",
        status=status,
        affected=[Affected(component="nvidia-driver", introduced_in="535.0", fixed_in="550.54")],
        signatures=[Signature(source="dmesg", pattern="Xid (PCI:0000:17:00): 79")],
    )


def env(driver: str | None = "535.129.03", log: str = XID79) -> Environment:
    return Environment(
        components={} if driver is None else {"nvidia-driver": driver},
        observations=[Observation(source="dmesg", text=log)],
    )


# --- 판정 ---------------------------------------------------------------


def test_signature_and_version_match_is_known() -> None:
    assert judge([record()], env()).verdict is Verdict.KNOWN


def test_draft_record_never_reaches_known() -> None:
    assert judge([record(Status.DRAFT)], env()).verdict is Verdict.POSSIBLE


def test_version_outside_range_is_possible() -> None:
    assert judge([record()], env(driver="550.90")).verdict is Verdict.POSSIBLE


def test_nothing_matches_is_unknown() -> None:
    assert judge([record()], env(driver="520.0", log="아무 일도 없었습니다")).verdict is Verdict.UNKNOWN


# --- 버전을 확인하지 못했을 때 -------------------------------------------


def test_unreadable_version_is_unknown_not_not_affected() -> None:
    """못 읽은 것을 "영향 없음"으로 바꾸지 않습니다."""
    assert version_state("알 수 없음", "535.0", "550.54") is VersionMatch.UNKNOWN
    assert version_state("520.0", "535.0", "550.54") is VersionMatch.NOT_AFFECTED
    assert version_state("535.129.03", "535.0", "550.54") is VersionMatch.AFFECTED


def test_missing_version_is_unknown() -> None:
    assert version_state(None, "535.0", "550.54") is VersionMatch.UNKNOWN


def test_broken_range_in_record_is_unknown() -> None:
    """레코드 쪽 범위가 깨져도 "영향 없음"이 아닙니다."""
    assert version_state("535.129.03", "오백삼십오", None) is VersionMatch.UNKNOWN


def test_unreadable_version_stops_at_possible() -> None:
    """흔적이 맞아도 버전을 확인 못 했으면 Known까지 가지 않습니다."""
    result = judge([record()], env(driver="알 수 없음"))
    assert result.verdict is Verdict.POSSIBLE
    assert result.evidence[0].version is VersionMatch.UNKNOWN


def test_unreadable_version_is_reported_so_collection_can_be_fixed() -> None:
    """왜 Known까지 못 갔는지 말해줘야 수집을 고칠 수 있습니다."""
    result = judge([record()], env(driver="알 수 없음"))
    assert result.warnings
    assert "nvidia-driver" in result.warnings[0]


def test_missing_version_is_reported_differently_from_unreadable() -> None:
    assert "수집되지 않았습니다" in judge([record()], env(driver=None)).warnings[0]


def test_version_read_fine_produces_no_warning() -> None:
    assert judge([record()], env(driver="550.90")).warnings == []


def test_unreadable_version_alone_does_not_pull_in_a_record() -> None:
    """흔적이 하나도 없으면, 버전을 못 읽었다는 이유만으로 레코드를 끌어오지 않습니다.

    그랬다가는 그 구성 요소를 적은 레코드가 전부 Possible이 됩니다.
    """
    result = judge([record()], env(driver="알 수 없음", log="아무 일도 없었습니다"))
    assert result.verdict is Verdict.UNKNOWN
