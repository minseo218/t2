import pytest

from t2.judge import judge
from t2.models import (
    Affected,
    Axis,
    Environment,
    IssueRecord,
    Mask,
    Observation,
    Signature,
    Status,
    Verdict,
    VersionMatch,
)
from t2.versions import version_state

MASKS = [
    Mask(name="PCI_ADDR", pattern=r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-9a-f]"),
    Mask(name="PCI_ADDR", pattern=r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}"),
]
XID79 = "NVRM: Xid (PCI:0000:65:00.0): 79, GPU has fallen off the bus"


def hardware_record(status: Status = Status.VERIFIED) -> IssueRecord:
    """버전과 무관한 사건. 시그니처만으로 판정합니다."""
    return IssueRecord(
        id="GPU-0001",
        title="Xid 79",
        status=status,
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="dmesg", pattern="Xid (PCI:<PCI_ADDR>): 79")],
    )


def driver_record(status: Status = Status.VERIFIED) -> IssueRecord:
    """드라이버 버그. 시그니처와 버전 둘 다 봅니다 (기본)."""
    return IssueRecord(
        id="GPU-0002",
        title="ECC 보고 누락",
        status=status,
        affected=[Affected(component="nvidia-driver", versions=">=535.0,<550.54")],
        signatures=[Signature(source="dmesg", pattern="Xid (PCI:<PCI_ADDR>): 48")],
    )


def env(driver: str | None = "535.129.03", log: str = XID79) -> Environment:
    return Environment(
        components={} if driver is None else {"nvidia-driver": driver},
        observations=[Observation(source="dmesg", text=log)],
    )


# --- 정규화 -------------------------------------------------------------


def test_signature_matches_a_different_pci_address() -> None:
    """레코드는 17:00에서 쓰였고 로그는 65:00입니다. 가린 뒤 비교하므로 걸립니다."""
    assert judge([hardware_record()], env(), MASKS).verdict is Verdict.KNOWN


def test_without_masks_the_same_signature_does_not_match() -> None:
    """정규화가 없으면 못 찾습니다. 마스크가 일하고 있다는 확인입니다."""
    assert judge([hardware_record()], env(), []).verdict is Verdict.UNKNOWN


# --- 판정 축 ------------------------------------------------------------


def test_signature_only_record_ignores_unreadable_version() -> None:
    """Xid 79가 날 때는 드라이버가 죽어 버전을 못 읽는 일이 흔합니다.

    버전을 축으로 쓰지 않는 레코드는 거기에 영향받지 않아야 합니다.
    """
    result = judge([hardware_record()], env(driver="알 수 없음"), MASKS)
    assert result.verdict is Verdict.KNOWN
    assert result.warnings == []


def test_signature_only_record_ignores_missing_version() -> None:
    assert judge([hardware_record()], env(driver=None), MASKS).verdict is Verdict.KNOWN


def test_default_record_needs_both_axes() -> None:
    log = "NVRM: Xid (PCI:0000:65:00.0): 48, ECC error"
    assert judge([driver_record()], env(log=log), MASKS).verdict is Verdict.KNOWN
    assert judge([driver_record()], env("550.90", log), MASKS).verdict is Verdict.POSSIBLE


def test_version_axis_without_a_range_does_not_pass() -> None:
    """버전을 본다면서 범위를 안 적은 레코드를 통과시키지 않습니다."""
    broken = IssueRecord(
        id="GPU-9999",
        title="범위를 안 적음",
        status=Status.VERIFIED,
        signatures=[Signature(source="dmesg", pattern="Xid (PCI:<PCI_ADDR>): 79")],
    )
    result = judge([broken], env(), MASKS)
    assert result.verdict is Verdict.POSSIBLE
    assert result.warnings


# --- 검증 상태 ----------------------------------------------------------


def test_draft_record_never_reaches_known() -> None:
    assert judge([hardware_record(Status.DRAFT)], env(), MASKS).verdict is Verdict.POSSIBLE


def test_nothing_matches_is_unknown() -> None:
    assert judge([hardware_record()], env(log="아무 일도 없었습니다"), MASKS).verdict is Verdict.UNKNOWN


# --- 버전 식 ------------------------------------------------------------


@pytest.mark.parametrize(
    "installed,spec,expected",
    [
        ("535.129.03", ">=535.0,<550.54", VersionMatch.AFFECTED),
        ("550.90", ">=535.0,<550.54", VersionMatch.NOT_AFFECTED),
        ("520.0", ">=535.0,<550.54", VersionMatch.NOT_AFFECTED),
        ("550.90", ">=550.54", VersionMatch.AFFECTED),  # "550.54 이후"를 적을 수 있습니다
        ("550.0", ">=550.54", VersionMatch.NOT_AFFECTED),
        ("v1.28.3", "<1.29.0", VersionMatch.AFFECTED),
        ("0.6.3.post1", ">=0.6.0", VersionMatch.AFFECTED),
    ],
)
def test_version_expressions(installed: str, spec: str, expected: VersionMatch) -> None:
    assert version_state(installed, spec, "pep440") is expected


def test_unreadable_values_are_unknown_not_not_affected() -> None:
    assert version_state("알 수 없음", ">=535.0", "pep440") is VersionMatch.UNKNOWN
    assert version_state(None, ">=535.0", "pep440") is VersionMatch.UNKNOWN
    assert version_state("535.1", "550.54 이후", "pep440") is VersionMatch.UNKNOWN


def test_unsupported_scheme_is_unknown() -> None:
    """커널 버전은 아직 비교하지 못합니다. 조용히 통과시키지 않습니다."""
    assert version_state("5.15.0-91-generic", ">=5.15.0", "debian") is VersionMatch.UNKNOWN


def test_exact_scheme_for_values_that_are_not_numbers() -> None:
    assert version_state("R535 U8", "R535 U8, R535 U9", "exact") is VersionMatch.AFFECTED
    assert version_state("R535 U7", "R535 U8", "exact") is VersionMatch.NOT_AFFECTED
