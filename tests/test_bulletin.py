"""NVIDIA 보안 공지 → **버전형** 레코드. 네트워크 없이 도는 부분만 봅니다.

지금까지 모은 표는 "이 로그가 찍히면 이거다"였습니다. 이건 "이 버전에 결함이 있다"고
말하는 유일한 소스라 점검(`t2 scan`)이 쓸 레코드입니다.
"""

from t2.bulletin import linux_products, to_records
from t2.models import Axis, Severity, Status


def version(product: str, product_id: str, text: str) -> dict:
    """이 공지는 분기 이름이 제품이고 `product.name` 이 버전 문구입니다."""
    return {
        "category": "product_version",
        "name": product,
        "product": {"product_id": product_id, "name": text},
    }


CSAF = {
    "product_tree": {
        "branches": [
            {
                "category": "architecture",
                "name": "Linux(R580)",
                "branches": [
                    version("Tesla", "l580_tesla", "All driver versions prior to 580.126.09"),
                    version("GeForce", "l580_geforce", "All driver versions prior to 580.126.09"),
                ],
            },
            {
                "category": "architecture",
                "name": "Linux(R535)",
                "branches": [
                    version("Tesla", "l535_tesla", "All driver versions prior to 535.288.01")
                ],
            },
            {
                "category": "architecture",
                "name": "Windows(R580)",
                "branches": [
                    version("Tesla", "w580_tesla", "All driver versions prior to 582.16")
                ],
            },
            {
                "category": "architecture",
                "name": "Linux(R580 vGPU 19)",
                "branches": [
                    version("Tesla", "l580v_tesla", "All driver versions prior to 580.126.09")
                ],
            },
        ]
    },
    "vulnerabilities": [
        {
            "cve": "CVE-2025-00001",
            "product_status": {"known_affected": ["l580_tesla", "l535_tesla", "w580_tesla"]},
            "scores": [{"cvss_v3": {"baseSeverity": "HIGH"}}],
            "notes": [{"category": "summary", "text": "드라이버에 결함이 있습니다."}],
        },
        {
            "cve": "CVE-2025-00002",
            "product_status": {"known_affected": ["w580_tesla"]},
            "scores": [{"cvss_v3": {"baseSeverity": "CRITICAL"}}],
        },
    ],
}


def test_windows_rows_are_not_used() -> None:
    """`591.59` 같은 윈도우 번호를 리눅스 `550.54.15` 와 견주면 틀린 답이 나옵니다.

    색인 표를 안 쓰고 공지 본문을 읽는 이유가 이겁니다 — 거기에만 플랫폼이 붙어 있습니다.
    """
    assert "w580_tesla" not in linux_products(CSAF)


def test_vgpu_and_other_products_are_not_used() -> None:
    """`Linux(R580 vGPU 19)` 는 게스트 드라이버라 다른 제품입니다. GeForce도 서버가 아닙니다."""
    got = linux_products(CSAF)
    assert set(got) == {"l580_tesla", "l535_tesla"}


def test_the_range_is_scoped_to_the_branch() -> None:
    """아래 경계가 **브랜치**입니다. 없으면 550 드라이버가 R535 범위에 걸립니다."""
    (record,) = [r for r in to_records(CSAF, 2026, "5747") if r.id.endswith("00001")]

    assert [a.versions for a in record.affected] == [">=535,<535.288.01", ">=580,<580.126.09"]


def test_a_windows_only_cve_makes_no_record() -> None:
    """리눅스에 영향이 없으면 레코드도 없습니다."""
    assert [r.id for r in to_records(CSAF, 2026, "5747")] == ["GPU-CVE-2025-00001"]


def test_it_is_a_version_record() -> None:
    """로그가 아니라 버전으로 판정합니다. 점검 모드가 쓰는 쪽입니다."""
    (record,) = to_records(CSAF, 2026, "5747")
    assert record.decided_by == (Axis.VERSION,)
    assert record.aliases == ["CVE-2025-00001"]


def test_severity_comes_from_the_cvss_rating() -> None:
    """NVIDIA가 매긴 등급을 옮깁니다. 우리가 고르지 않습니다."""
    (record,) = to_records(CSAF, 2026, "5747")
    assert record.severity is Severity.HIGH
    assert record.status is Status.VERIFIED
