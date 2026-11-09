"""NVIDIA Xid 카탈로그 → 레코드. 네트워크를 안 타는 부분만 봅니다.

GPU 팩의 자동화 소스입니다. osv.dev에 하드웨어·드라이버 생태계가 없어서
NVIDIA가 직접 내는 이 표가 사실상 유일한 기계 판독 소스입니다.
"""

from t2.models import Axis, Status
from t2.xid import to_records

HEADER = ["Type", "Code", "Mnemonic", "Description", "A100", "H100", "B100", "GB200", "Bucket"]
ROWS = [
    HEADER,
    ["XID", "1", "FIFO_METHOD", "Unused", "NO", "NO", "NO", "NO", "CONTACT_SUPPORT"],
    ["XID", "79", "GPU_HAS_FALLEN_OFF_THE_BUS", "GPU has fallen off the bus",
     "YES", "YES", "YES", "YES", "RESTART_BM"],
    ["XID", "13", "GR_EXCEPTION /\nGR_ERROR", "Graphics Engine Exception",
     "YES", "YES", "NO", "NO", "RESTART_APP"],
    ["XID", "60", "SOMETHING", "Informational", "YES", "NO", "NO", "NO", "IGNORE"],
]


def test_unused_codes_are_skipped() -> None:
    """쓰이지 않는 코드까지 레코드로 만들면 목록만 늘어납니다."""
    assert [r.id for r in to_records(ROWS)] == ["GPU-XID-079", "GPU-XID-013", "GPU-XID-060"]


def test_signature_is_built_from_the_code() -> None:
    """코드 번호가 곧 로그에 찍히는 모양입니다. 마스크 형태로 씁니다."""
    (sig,) = to_records(ROWS)[0].signatures
    assert sig.source == "dmesg"
    assert sig.pattern == "Xid (PCI:<PCI_ADDR>): 79"


def test_records_judge_by_signature_only() -> None:
    """Xid는 드라이버 버전과 무관한 사건입니다. 버전을 보면 안 됩니다."""
    assert to_records(ROWS)[0].decided_by == (Axis.SIGNATURE,)


def test_everything_arrives_as_draft() -> None:
    """받아왔다고 Known으로 올리지 않습니다. 사람이 보고 올립니다."""
    assert all(r.status is Status.DRAFT for r in to_records(ROWS))


def test_resolution_bucket_becomes_korean_action() -> None:
    """표의 분류를 우리 말 조치로 옮깁니다. 문장을 베끼지 않습니다."""
    by_id = {r.id: r for r in to_records(ROWS)}
    assert "재부팅" in by_id["GPU-XID-079"].workaround
    assert "다시 시작" in by_id["GPU-XID-013"].workaround
    assert "필요 없습니다" in by_id["GPU-XID-060"].workaround  # 무시해도 되는 것


def test_mnemonic_newlines_are_flattened() -> None:
    assert "\n" not in to_records(ROWS)[1].title


def test_applicable_gpus_are_kept_as_fact() -> None:
    assert "A100, H100" in to_records(ROWS)[1].details


def test_source_is_recorded() -> None:
    """어디서 왔는지 남깁니다. 사실만 가져왔으므로 license는 비어 있습니다."""
    r = to_records(ROWS)[0]
    assert r.source == "NVIDIA Xid Catalog"
    assert r.license is None


def test_severity_comes_from_the_vendor_bucket() -> None:
    """우리가 판단하지 않습니다. NVIDIA가 정한 조치 분류를 옮길 뿐입니다."""
    from t2.models import Severity

    by_id = {r.id: r for r in to_records(ROWS)}
    assert by_id["GPU-XID-079"].severity is Severity.HIGH  # RESTART_BM
    assert by_id["GPU-XID-013"].severity is Severity.MEDIUM  # RESTART_APP
    assert by_id["GPU-XID-060"].severity is Severity.INFO  # IGNORE


def test_unknown_bucket_falls_back_to_medium() -> None:
    """모르는 분류를 급하다고 올리지 않습니다."""
    from t2.models import Severity

    rows = [HEADER, ["XID", "99", "M", "뭔가", "YES", "NO", "NO", "NO", "WORKFLOW_SOMETHING"]]
    assert to_records(rows)[0].severity is Severity.MEDIUM
