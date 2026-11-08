"""커널 버전 비교. `uname -r` 값은 pep440이 아닙니다.

여기서 제일 중요한 건 마지막 두 개입니다 — **배포판 계열이 다르면 비교하지 않습니다.**
el8 커널을 el9 범위와 견줘서 "영향 없음"이라고 하면 조용히 틀린 답이 됩니다.
"""

import pytest

from t2.models import VersionMatch
from t2.versions import spec_is_readable, upper_bounds, version_state

RANGE = ">=5.15.0-70,<5.15.0-92"


@pytest.mark.parametrize(
    "installed, expected",
    [
        ("5.15.0-91-generic", VersionMatch.AFFECTED),
        ("5.15.0-70-generic", VersionMatch.AFFECTED),  # 아래 경계는 포함
        ("5.15.0-92-generic", VersionMatch.NOT_AFFECTED),  # 위 경계는 제외
        ("5.15.0-69-generic", VersionMatch.NOT_AFFECTED),
        ("6.1.0-17-amd64", VersionMatch.NOT_AFFECTED),
    ],
)
def test_real_uname_values(installed: str, expected: VersionMatch) -> None:
    """pep440으로는 전부 UNKNOWN이던 값들입니다."""
    assert version_state(installed, RANGE, "kernel") is expected


def test_pep440_still_cannot_read_them() -> None:
    """체계를 안 고르면 여전히 모릅니다. 조용히 추측하지 않습니다."""
    assert version_state("5.15.0-91-generic", RANGE, "pep440") is VersionMatch.UNKNOWN


def test_rhel_release_numbers_compare() -> None:
    """RHEL은 4.18.0-513.9.1 처럼 뒤쪽 숫자가 실제 순서를 담습니다."""
    rhel = ">=4.18.0-400,<4.18.0-600"
    assert version_state("4.18.0-513.9.1.el8_9.x86_64", rhel, "kernel") is VersionMatch.AFFECTED
    assert version_state("4.18.0-305.el8_4.x86_64", rhel, "kernel") is VersionMatch.NOT_AFFECTED


def test_different_distro_family_is_unknown_not_false() -> None:
    """el8 커널을 el9 범위와 견주지 않습니다. 같은 줄이 아닙니다."""
    el9 = ">=5.14.0-100.el9,<5.14.0-400.el9"
    assert version_state("4.18.0-513.el8_9.x86_64", el9, "kernel") is VersionMatch.UNKNOWN


def test_same_family_compares() -> None:
    el8 = ">=4.18.0-400.el8,<4.18.0-600.el8"
    assert version_state("4.18.0-513.el8_9.x86_64", el8, "kernel") is VersionMatch.AFFECTED


def test_unreadable_values_are_unknown() -> None:
    assert version_state("아무거나", RANGE, "kernel") is VersionMatch.UNKNOWN
    assert not spec_is_readable("5.15 이후", "kernel")
    assert spec_is_readable(RANGE, "kernel")


def test_upgrade_candidate_is_offered() -> None:
    """점검의 "한 번에 해소되는 것"이 커널에서도 돕니다."""
    assert upper_bounds(RANGE, "kernel") == ["5.15.0-92"]
