"""레코드가 원본과 맞는지 대조하는 검사. 네트워크 없이 도는 부분만 봅니다.

**양보다 정확도입니다.** 대조가 안 되면 레코드를 늘리지 않습니다.
"""

from t2.models import IssueRecord, Reference, Signature, Status
from t2.verify import overlapping, probe_of, unconfirmed, unsourced


def rec(rid: str, pattern: str, refs=(), source=None) -> IssueRecord:
    return IssueRecord(
        id=rid,
        title=rid,
        status=Status.DRAFT,
        source=source,
        signatures=[Signature(source="dmesg", pattern=pattern)],
        references=[Reference(url=u) for u in refs],
    )


def test_a_shorter_signature_that_prefixes_another_is_caught() -> None:
    """실제로 그랬습니다 — `): 8`이 `): 80` 로그에 같이 걸렸습니다.

    부분 문자열로 대조하므로 짧은 쪽이 긴 쪽에 묻어 걸립니다.
    레코드가 189건이면 손으로는 못 찾습니다.
    """
    found = overlapping([rec("A", "Xid (<PCI_ADDR>): 8"), rec("B", "Xid (<PCI_ADDR>): 80")])

    assert [p.record_id for p in found] == ["A"]
    assert "B" in found[0].detail


def test_the_trailing_comma_removes_the_overlap() -> None:
    assert overlapping([rec("A", "Xid (<PCI_ADDR>): 8,"), rec("B", "Xid (<PCI_ADDR>): 80,")]) == []


def test_records_must_say_where_they_came_from() -> None:
    """어디서 왔는지 말 못 하면 레코드가 아닙니다."""
    assert [p.kind for p in unsourced([rec("A", "뭔가")])] == ["출처 없음"]
    assert unsourced([rec("A", "뭔가", refs=["https://example.test/a"])]) == []


def test_the_source_must_actually_contain_the_string() -> None:
    """출처를 열어서 그 글자가 거기 있는지 봅니다. 없으면 출처라고 할 수 없습니다."""
    pages = {"https://example.test/a": "여기에는 다른 말만 있습니다"}
    found = unconfirmed([rec("A", "nf_conntrack: table full", refs=list(pages))], pages.get)

    assert [p.kind for p in found] == ["원본에 없음"]


def test_a_confirmed_source_passes() -> None:
    body = "... nf_conntrack: table full, dropping packet ..."
    pages = {"https://example.test/a": body}

    assert unconfirmed([rec("A", "nf_conntrack: table full", refs=list(pages))], pages.get) == []


def test_a_dead_url_is_a_problem() -> None:
    found = unconfirmed([rec("A", "nf_conntrack: table full", refs=["https://x.test/"])], lambda _: None)

    assert "URL 죽음" in [p.kind for p in found]


def test_table_records_are_checked_against_the_table_not_the_doc() -> None:
    """표에서 만든 시그니처는 코드 칸과 문서 형식을 **조합**한 것이라
    어느 한 쪽에 글자 그대로 있지 않습니다. 대조 대상이 다릅니다."""
    made = rec("GPU-XID-079", "Xid (<PCI_ADDR>): 79,", refs=["https://x.test/"],
               source="NVIDIA Xid Catalog")

    assert unconfirmed([made], lambda _: "표 페이지 본문") == []


def test_probe_takes_the_longest_literal_run() -> None:
    assert probe_of(Signature(source="dmesg", pattern="XFS (<DEVICE>): Log I/O Error Detected")) == (
        "): Log I/O Error Detected"
    )
