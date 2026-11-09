"""수입기의 거르는 규칙. 네트워크를 타지 않는 부분만 봅니다.

제일 중요한 건 **모르는 소스는 거부가 기본**이라는 것입니다.
"아마 괜찮겠지"로 받으면 나중에 레코드 50건을 다시 훑어야 합니다.
"""

import pytest

from t2.ingest import license_of, usable
from t2.models import Affected, IssueRecord, Package, Status


@pytest.mark.parametrize(
    "osv_id, allowed",
    [
        ("GHSA-27wf-5967-98gx", True),  # GitHub Advisory — CC-BY-4.0
        ("GO-2024-3286", True),
        ("RUSTSEC-2021-0001", True),  # CC0
        ("CGA-xxxx-yyyy-zzzz", False),  # Chainguard — 상용 금지, 파생 금지
        ("USN-1234-1", False),  # Ubuntu — ShareAlike
        ("CVE-2024-1086", True),  # 11/9 확인 — 출처 표기 조건으로 허용
        ("WHATEVER-1", False),  # 모르는 접두어는 거부가 기본
    ],
)
def test_license_allowlist(osv_id: str, allowed: bool) -> None:
    licence, why = license_of(osv_id)
    assert (licence is not None) is allowed, why


def test_borrowed_records_carry_their_condition() -> None:
    """받아온 레코드는 조건을 달고 옵니다. 나중에 NOTICE를 만들 수 있어야 합니다."""
    licence, _ = license_of("CVE-2024-1086")
    assert licence and "MITRE" in licence


def test_refusal_always_says_why() -> None:
    """조용히 버리지 않습니다. 왜 안 받았는지 말합니다."""
    _, why = license_of("CGA-aaaa-bbbb-cccc")
    assert "상용 금지" in why


def test_commit_hash_ranges_are_not_usable() -> None:
    """커널 CVE가 그렇습니다. 커밋 해시는 uname -r 과 대조할 수 없습니다."""
    record = IssueRecord(
        id="CVE-2022-48626",
        title="커밋 범위만 있는 레코드",
        status=Status.DRAFT,
        affected=[Affected(package=Package(name=""), versions=">=aaaa,<bbbb", scheme="git")],
    )
    assert usable(record) is not None


def test_empty_range_is_not_usable() -> None:
    assert usable(IssueRecord(id="X", title="빈 것", status=Status.DRAFT)) is not None


def test_component_name_is_renamed_to_the_packs_name() -> None:
    """osv는 `Kernel`, 우리 팩은 `kernel`입니다. 이름이 다르면 수집해놓고도 못 씁니다."""
    from t2.ingest import rename

    record = IssueRecord(
        id="CVE-0000-0000",
        title="커널",
        status=Status.DRAFT,
        affected=[Affected(package=Package(name="Kernel"), versions="<9")],
    )
    assert rename(record, "kernel").affected[0].component == "kernel"
