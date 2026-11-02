from t2.judge import judge, version_affected
from t2.models import Affected, Environment, IssueRecord, Observation, Signature, Status, Verdict


def record(status: Status = Status.VERIFIED) -> IssueRecord:
    return IssueRecord(
        id="GPU-0001",
        title="Xid 79: GPU가 버스에서 떨어짐",
        status=status,
        affected=[Affected(component="nvidia-driver", introduced_in="535.0", fixed_in="550.54")],
        signatures=[Signature(source="dmesg", pattern="Xid (PCI:0000:17:00): 79")],
    )


def env(driver: str = "535.129.03", log: str = "NVRM: Xid (PCI:0000:17:00): 79, GPU has fallen off the bus") -> Environment:
    return Environment(
        components={"nvidia-driver": driver},
        observations=[Observation(source="dmesg", text=log)],
    )


def test_signature_and_version_match_is_known() -> None:
    assert judge([record()], env()).verdict is Verdict.KNOWN


def test_draft_record_never_reaches_known() -> None:
    assert judge([record(Status.DRAFT)], env()).verdict is Verdict.POSSIBLE


def test_version_outside_range_is_possible() -> None:
    assert judge([record()], env(driver="550.90")).verdict is Verdict.POSSIBLE


def test_nothing_matches_is_unknown() -> None:
    assert judge([record()], env(driver="520.0", log="아무 일도 없었습니다")).verdict is Verdict.UNKNOWN


def test_unparseable_version_is_not_affected() -> None:
    assert version_affected("알 수 없음", "535.0", "550.54") is False
