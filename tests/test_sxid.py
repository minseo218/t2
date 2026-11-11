"""NVSwitch SXid 헤더 → 레코드. 네트워크 없이 도는 부분만 봅니다.

코드 목록은 열린 헤더(`ctrl_dev_nvswitch.h`)에, 메시지 형식은 Fabric Manager
가이드에 있습니다. 둘 다 문서·소스라 추론이 없습니다.
"""

from t2.models import Axis, Severity, Status
from t2.sxid import classified, severity_of, to_records

GUIDE = """
<table><caption>Table 22 Potential Non-Fatal NVSwitch SXid Errors</caption>
<tr><th>SXid &amp; Error String</th></tr>
<tr><td>20001 (TX Replay Error)</td></tr>
</table>
<table><caption>Table 23 Potential Fatal NVSwitch SXid Errors</caption>
<tr><th>SXid</th><th>SXid Error String</th></tr>
<tr><td>11001</td><td>ingress invalid command</td></tr>
<tr><td>11009</td><td>ingress invalid VCSet</td></tr>
</table>
<table><caption>Table 24 Always Fatal NVSwitch SXid Errors</caption>
<tr><th>SXid</th><th>SXid Error String</th></tr>
<tr><td>12020</td><td>egress seq id error</td></tr>
<tr><td>23001</td><td>nxbar tile ingress buffer overflow</td></tr>
</table>
<table><caption>Table 25 Other Notable NVSwitch SXid Errors</caption>
<tr><th>SXid</th></tr><tr><td>10001</td></tr>
</table>
"""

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
    assert [r.id for r in to_records(HEADER, GUIDE)] == ["GPU-SXID-10001", "GPU-SXID-11001"]


def test_signature_follows_the_documented_format() -> None:
    """Fabric Manager 가이드의 예시 형식입니다.

        nvidia-nvswitch3: SXid (PCI:0000:c1:00.0): 28006, Non-fatal, Link 46 ...
    """
    (sig,) = to_records(HEADER, GUIDE)[0].signatures
    assert sig.source == "dmesg"
    assert sig.pattern == "SXid (<PCI_ADDR>): 10001,"


def test_the_trailing_comma_stops_prefix_false_positives() -> None:
    """쉼표가 없으면 `: 11001`이 `: 110010`에 걸립니다. Xid에서 겪은 그대로입니다."""
    assert all(r.signatures[0].pattern.endswith(",") for r in to_records(HEADER, GUIDE))


def test_records_judge_by_signature_only() -> None:
    assert to_records(HEADER, GUIDE)[0].decided_by == (Axis.SIGNATURE,)


def test_header_records_are_promoted() -> None:
    """코드도 형식도 문서·소스에서 왔습니다. 추론이 0이라 자동 승격입니다."""
    assert all(r.status is Status.VERIFIED for r in to_records(HEADER, GUIDE))


def test_the_classification_is_read_from_the_guide() -> None:
    """손으로 베껴두면 가이드가 바뀔 때 **조용히 낡습니다.** 그래서 받아서 읽습니다."""
    assert classified(GUIDE) == {
        "always": {12020, 23001},
        "potential": {11001, 11009},
        "nonfatal": {20001},
        # 가이드 25번 표("Other Notable"). 분류 셋 어디에도 안 들어가서
        # 통째로 버리고 있었습니다. **본보기에는 이미 들어 있었습니다** —
        # 읽는 쪽만 빠뜨리고 있었던 겁니다.
        "notable": {10001},
    }


def test_a_code_the_guide_never_mentions_is_not_sent_there() -> None:
    """**없는 것을 있다고 하면 안 됩니다.**

    399건 전부에 "자세한 분류는 가이드를 보세요" 라고 적어 두고 있었는데,
    가이드에 나오는 건 92건입니다. 나머지는 가서 찾으면 그 번호가 없습니다.
    """
    by_id = {r.id: r for r in to_records(HEADER, GUIDE)}
    said = [r for r in by_id.values() if "가이드를 보세요" in (r.details or "")]
    tables = classified(GUIDE)
    for r in said:
        code = int(r.id.removeprefix("GPU-SXID-"))
        assert any(code in codes for codes in tables.values()), (
            f"{r.id}: 가이드에 없는 번호인데 가이드를 보라고 합니다"
        )


def test_severity_follows_the_guide() -> None:
    """Always Fatal은 노드를 빼야 하고, Potential Fatal은 리셋·점검이 필요합니다."""
    by_id = {r.id: r for r in to_records(HEADER, GUIDE)}

    assert by_id["GPU-SXID-11001"].severity is Severity.HIGH  # Table 23
    assert by_id["GPU-SXID-10001"].severity is Severity.MEDIUM  # 표 밖 — 기본값


def test_an_unreadable_guide_is_refused_not_guessed() -> None:
    """표를 못 읽으면 **멈춥니다.** 묵은 목록으로 조용히 넘어가지 않습니다."""
    import pytest

    with pytest.raises(RuntimeError, match="못 읽었습니다"):
        classified("<html>표가 사라졌습니다</html>")

    with pytest.raises(RuntimeError):
        to_records(HEADER, "<html>표가 사라졌습니다</html>")


def test_both_sources_are_referenced() -> None:
    """코드는 헤더에서, 형식은 가이드에서 왔습니다. 둘 다 적습니다."""
    urls = [r.url for r in to_records(HEADER, GUIDE)[0].references]
    assert any("ctrl_dev_nvswitch.h" in u for u in urls)
    assert any("fabric-manager" in u for u in urls)


def test_non_fatal_codes_are_read_from_the_guide() -> None:
    """가이드 22번 표(Potential Non-Fatal)를 안 읽던 때는 21개 코드가 보통이었습니다.

    이 표만 칸 모양이 다릅니다 — 코드가 한 칸에 여럿 들어 있고 뒤에 설명이 붙습니다.
    """
    html = """
    <table><caption>Table 22 Potential Non-Fatal NVSwitch SXid Errors</caption>
      <tr><td>SXid &amp; Error String</td></tr>
      <tr><td>11004 (Ingress invalid ACL) This can happen within 30 seconds of a reset.</td></tr>
      <tr><td>11012, 11021, 11022. 11023, 24003 (Single bit ECC errors)</td></tr>
    </table>
    <table><caption>Table 23 Potential Fatal NVSwitch SXid Errors</caption>
      <tr><td>SXid</td></tr><tr><td>11001</td></tr>
    </table>
    <table><caption>Table 24 Always Fatal NVSwitch SXid Errors</caption>
      <tr><td>SXid</td></tr><tr><td>12020</td></tr>
    </table>
    <!-- 표 하나라도 비면 classified 가 멈춥니다. 25번 표를 통째로 버리고도
         아무 오류가 안 나던 게 11/11의 구멍이었습니다. -->
    <table><caption>Table 25 Other Notable NVSwitch SXid Errors</caption>
      <tr><td>SXid</td><td>String</td><td>Comments</td></tr>
      <tr><td>10001</td><td>Host_priv_error</td><td>Not fatal.</td></tr>
    </table>
    """
    got = classified(html)
    assert got["nonfatal"] == {11004, 11012, 11021, 11022, 11023, 24003}
    assert 30 not in got["nonfatal"]  # "30 seconds" 는 코드가 아닙니다


def test_non_fatal_is_low_not_medium() -> None:
    """스위치가 계속 돕니다. 리셋도 재시작도 필요 없으니 낮음입니다."""
    tables = {"always": {12020}, "potential": {11001}, "nonfatal": {20001}}
    assert severity_of(20001, tables) is Severity.LOW
    assert severity_of(11001, tables) is Severity.HIGH
    assert severity_of(12020, tables) is Severity.CRITICAL
    assert severity_of(99999, tables) is Severity.MEDIUM


def test_an_unreadable_non_fatal_table_is_refused() -> None:
    """못 읽으면 묵은 기본값으로 조용히 넘어가지 않고 멈춥니다."""
    import pytest

    only_fatal = """
    <table><caption>Table 23 Potential Fatal NVSwitch SXid Errors</caption>
      <tr><td>SXid</td></tr><tr><td>11001</td></tr></table>
    <table><caption>Table 24 Always Fatal NVSwitch SXid Errors</caption>
      <tr><td>SXid</td></tr><tr><td>12020</td></tr></table>
    """
    with pytest.raises(RuntimeError):
        classified(only_fatal)


def test_a_table_that_went_missing_stops_the_run() -> None:
    """**표 하나가 비면 멈춥니다.**

    11/11에 25번 표를 통째로 버리고 있었는데 아무 오류도 안 났습니다 — 다른
    셋이 차 있으면 넘어갔기 때문입니다. 가이드가 표를 옮기거나 이름을 바꾸면
    같은 일이 또 조용히 납니다.
    """
    import pytest

    without_25 = GUIDE.replace("Other Notable", "Something Else")
    with pytest.raises(RuntimeError, match="notable"):
        classified(without_25)
