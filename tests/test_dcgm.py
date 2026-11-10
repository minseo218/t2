"""DCGM 오류표 → 레코드. 네트워크를 안 타는 부분만 봅니다.

Xid 카탈로그와 같은 방식인데 하나 다릅니다 — 메시지에 `%u`, `%d` 같은 형식 지정자가
들어 있어서 자리표시자로 바꿔야 합니다. 팩의 `dcgm` 마스크가 로그 쪽 숫자를 같은
자리표시자로 가려서 양쪽이 만납니다.
"""

from t2.dcgm import signature_of, to_records
from t2.models import Severity, Status

TABLE = """
dcgm_error_meta_t dcgmErrorMeta[] = {
    DCGM_ERROR_TABLE_ENTRY(DCGM_FR_OK, DCGM_ERROR_UNKNOWN, DCGM_FR_EC_NONE),
    DCGM_ERROR_TABLE_ENTRY(DCGM_FR_PCI_REPLAY_RATE, DCGM_ERROR_ISOLATE, DCGM_FR_EC_HARDWARE_PCIE),
    DCGM_ERROR_TABLE_ENTRY(DCGM_FR_VOLATILE_SBE_DETECTED, DCGM_ERROR_MONITOR, DCGM_FR_EC_HARDWARE_MEMORY),
    DCGM_ERROR_TABLE_ENTRY(DCGM_FR_CLOCK_THROTTLE, DCGM_ERROR_CONFIG, DCGM_FR_EC_PERF_THRESHOLD),
};
"""
MESSAGES = '''
#define DCGM_FR_OK_MSG "The operation completed successfully."
#define DCGM_FR_PCI_REPLAY_RATE_MSG "Detected more than %u PCIe replays per minute for GPU %u : %d"
#define DCGM_FR_VOLATILE_SBE_DETECTED_MSG "More than %u single-bit ECC error(s) detected in GPU %u"
#define DCGM_FR_CLOCK_THROTTLE_MSG "Detected clock throttling for GPU %u, reason %s during the test"
#define DCGM_FR_OK_NEXT "N/A"
#define DCGM_FR_VOLATILE_SBE_DETECTED_NEXT "Monitor - this GPU can still perform workload."
#define DCGM_FR_CLOCK_THROTTLE_NEXT ""
'''


def test_numbers_become_placeholders() -> None:
    """숫자가 장비마다 달라집니다. 팩의 dcgm 마스크와 같은 자리표시자를 씁니다."""
    assert signature_of("Detected more than %u replays for GPU %u : %d") == (
        "Detected more than <NUM> replays for GPU <NUM> : <NUM>"
    )


def test_string_specifier_cuts_the_pattern() -> None:
    """`%s`는 임의의 문자열이라 못 가립니다. 그 앞까지만 씁니다 — 부분 문자열이라 걸립니다."""
    got = signature_of("Detected clock throttling for GPU %u, reason %s during the test")
    assert got == "Detected clock throttling for GPU <NUM>, reason"


def test_too_short_is_dropped() -> None:
    """짧은 조각은 엉뚱한 데 걸립니다. 안 씁니다."""
    assert signature_of("%s failed") is None


def test_unknown_specifier_is_dropped() -> None:
    """모르는 지정자가 남으면 쓰지 않습니다. 추측해서 가리지 않습니다."""
    assert signature_of("A very long message that has a %p pointer in it somewhere") is None


def test_non_errors_are_skipped() -> None:
    """OK는 오류가 아닙니다. 레코드로 만들면 목록만 늘어납니다."""
    assert "GPU-DCGM-OK" not in [r.id for r in to_records(TABLE, MESSAGES)]


def test_severity_comes_from_the_dcgm_bucket() -> None:
    """우리가 판단하지 않습니다. DCGM이 정한 조치 분류를 옮길 뿐입니다."""
    by_id = {r.id: r for r in to_records(TABLE, MESSAGES)}
    assert by_id["GPU-DCGM-PCI_REPLAY_RATE"].severity is Severity.CRITICAL  # ISOLATE
    assert by_id["GPU-DCGM-VOLATILE_SBE_DETECTED"].severity is Severity.LOW  # MONITOR
    assert by_id["GPU-DCGM-CLOCK_THROTTLE"].severity is Severity.LOW  # CONFIG


def test_table_records_are_promoted() -> None:
    """추론이 0이라 자동 승격입니다. 라이선스도 같이 남깁니다."""
    r = to_records(TABLE, MESSAGES)[0]
    assert r.status is Status.VERIFIED
    assert r.license == "Apache-2.0"


def test_the_dcgm_suggestion_is_carried(): 
    """DCGM 구조체의 `suggestion` 칸입니다. 통째로 버리고 있었습니다.

    분류로 매긴 일반적인 조치보다 훨씬 구체적입니다. Apache-2.0 이라 원문을
    그대로 실어도 됩니다.
    """
    by_id = {r.id: r for r in to_records(TABLE, MESSAGES)}
    assert "DCGM 권장 조치: Monitor - this GPU can still perform workload." in (
        by_id["GPU-DCGM-VOLATILE_SBE_DETECTED"].details
    )


def test_an_empty_or_na_suggestion_is_not_carried() -> None:
    """`N/A` 와 빈 칸은 조치가 아닙니다. 적지 않습니다."""
    by_id = {r.id: r for r in to_records(TABLE, MESSAGES)}
    assert "DCGM 권장 조치" not in by_id["GPU-DCGM-CLOCK_THROTTLE"].details


def test_the_suggestion_does_not_replace_the_action_column() -> None:
    """점검은 **조치별로 묶습니다.** 원문을 조치 칸에 넣으면 한 줄짜리 묶음이 쏟아집니다."""
    by_id = {r.id: r for r in to_records(TABLE, MESSAGES)}
    action = by_id["GPU-DCGM-VOLATILE_SBE_DETECTED"].workaround
    assert action and "Monitor" not in action
