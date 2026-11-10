"""NVSwitch SXid 헤더 → 레코드. 네트워크 없이 도는 부분만 봅니다.

코드 목록은 열린 헤더(`ctrl_dev_nvswitch.h`)에, 메시지 형식은 Fabric Manager
가이드에 있습니다. 둘 다 문서·소스라 추론이 없습니다.
"""

from t2.models import Axis, Severity, Status
from t2.sxid import to_records

HEADER = """
typedef enum nvswitch_err_type {
    NVSWITCH_ERR_NO_ERROR                           = 0x0,
    NVSWITCH_ERR_HW_HOST                            = 10000,
    NVSWITCH_ERR_HW_HOST_PRIV_ERROR                 = 10001,
    NVSWITCH_ERR_HW_NPORT_INGRESS                   = 11000,
    NVSWITCH_ERR_HW_NPORT_INGRESS_CMDDECODEERR      = 11001,
} NVSWITCH_ERR_TYPE;
"""


def test_range_markers_are_skipped() -> None:
    """1000의 배수는 **구간 기준점**이지 실제 오류가 아닙니다.

    안 거르면 영영 안 나는 오류의 레코드가 생깁니다.
    """
    assert [r.id for r in to_records(HEADER)] == ["GPU-SXID-10001", "GPU-SXID-11001"]


def test_signature_follows_the_documented_format() -> None:
    """Fabric Manager 가이드의 예시 형식입니다.

        nvidia-nvswitch3: SXid (PCI:0000:c1:00.0): 28006, Non-fatal, Link 46 ...
    """
    (sig,) = to_records(HEADER)[0].signatures
    assert sig.source == "dmesg"
    assert sig.pattern == "SXid (<PCI_ADDR>): 10001,"


def test_the_trailing_comma_stops_prefix_false_positives() -> None:
    """쉼표가 없으면 `: 11001`이 `: 110010`에 걸립니다. Xid에서 겪은 그대로입니다."""
    assert all(r.signatures[0].pattern.endswith(",") for r in to_records(HEADER))


def test_records_judge_by_signature_only() -> None:
    assert to_records(HEADER)[0].decided_by == (Axis.SIGNATURE,)


def test_header_records_are_promoted() -> None:
    """코드도 형식도 문서·소스에서 왔습니다. 추론이 0이라 자동 승격입니다."""
    assert all(r.status is Status.VERIFIED for r in to_records(HEADER))


def test_severity_comes_from_the_guide_tables() -> None:
    """가이드가 직접 분류해둔 것을 옮깁니다. 우리가 고르지 않습니다.

        Table 24  Always Fatal      → 스위치가 죽은 것. 노드를 빼야 함 → critical
        Table 23  Potential Fatal   → 서비스 영향. 리셋·점검 필요      → high
    """
    from t2.sxid import severity_of

    assert severity_of(23001) is Severity.CRITICAL  # Table 24
    assert severity_of(11001) is Severity.HIGH  # Table 23


def test_codes_outside_the_tables_stay_at_the_default() -> None:
    """모르는 것을 급하다고 올리지 않습니다."""
    from t2.sxid import severity_of

    assert severity_of(10001) is Severity.MEDIUM  # Table 25는 Fatal 분류가 아닙니다
    assert severity_of(99999) is Severity.MEDIUM

    # 예시 헤더의 11001은 Table 23에 있으므로 high 입니다. 10001만 기본값입니다.
    by_id = {r.id: r for r in to_records(HEADER)}
    assert by_id["GPU-SXID-10001"].severity is Severity.MEDIUM
    assert by_id["GPU-SXID-11001"].severity is Severity.HIGH


def test_both_sources_are_referenced() -> None:
    """코드는 헤더에서, 형식은 가이드에서 왔습니다. 둘 다 적습니다."""
    urls = [r.url for r in to_records(HEADER)[0].references]
    assert any("ctrl_dev_nvswitch.h" in u for u in urls)
    assert any("fabric-manager" in u for u in urls)
