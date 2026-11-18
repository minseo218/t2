"""커널 SCSI 센스 키 → 레코드.

NVMe 와 같은 모양인데 하나 다릅니다 — **표와 출력 형식이 다른 파일에** 있습니다.
표만 보고 만들면 로그에 어떻게 찍히는지 모르는 채 시그니처를 짓게 됩니다.
"""

from __future__ import annotations

from t2.models import Severity, Status
from t2.scsi import ANCHOR, keys, to_records

TABLE = '''
static const char * const snstext[] = {
	"No Sense",	    /* 0: There is no sense information */
	"Recovered Error",  /* 1: The last command completed successfully
				  but used error correction */
	"Medium Error",	    /* 3: Data error detected on the medium */
	"Hardware Error",   /* 4: Controller or device failure */
	"Vendor Specific(9)",
};
'''
PRINTER = 'off = scnprintf(buffer, buf_len, "Sense Key : ");'


def test_the_table_and_the_kernel_note_both_come_through() -> None:
    got = dict(keys(TABLE))
    assert got["Medium Error"] == "Data error detected on the medium"
    assert "used error correction" in got["Recovered Error"]


def test_the_signature_matches_what_the_kernel_prints() -> None:
    """콜론 **앞에** 빈칸이 하나 있습니다. 한 칸 틀리면 하나도 안 걸립니다."""
    (medium,) = [r for r in to_records(TABLE, PRINTER) if "MEDIUM" in r.id]
    (sig,) = medium.signatures
    assert sig.pattern == "Sense Key : Medium Error"
    assert sig.pattern in "sd 0:0:0:0: [sda] tag#0 Sense Key : Medium Error [current]"


def test_entries_that_are_not_failures_are_skipped() -> None:
    """`No Sense` 는 센스 정보가 없다는 뜻이고 `Vendor Specific` 은 뜻이 없습니다."""
    made = {r.id for r in to_records(TABLE, PRINTER)}
    assert not any("NO_SENSE" in i or "VENDOR" in i for i in made)


def test_a_changed_print_format_makes_nothing_rather_than_nothing_matching() -> None:
    """머리말이 바뀌면 레코드를 만들어 봐야 **하나도 안 걸립니다.**

    조용히 0건이 되느니 아무것도 안 만드는 게 낫습니다 — 그래야 알아챕니다.
    """
    assert to_records(TABLE, "출력 형식이 바뀌었습니다") == []


def test_severity_follows_what_has_to_be_done() -> None:
    """커널은 뜻만 적지 급한 정도를 말하지 않습니다. 우리 판단이고, 문서에 적었습니다."""
    by_id = {r.id: r for r in to_records(TABLE, PRINTER)}
    assert by_id["LNX-SCSI-MEDIUM_ERROR"].severity is Severity.HIGH
    assert by_id["LNX-SCSI-RECOVERED_ERROR"].severity is Severity.INFO


def test_the_records_say_where_they_came_from() -> None:
    for record in to_records(TABLE, PRINTER):
        assert record.status is Status.VERIFIED
        assert record.source == "Linux SCSI sense keys"
        # 표와 출력 형식 **둘 다** 근거입니다.
        assert len(record.references) == 2


def test_the_anchor_keeps_its_spaces() -> None:
    assert ANCHOR == "Sense Key : "
