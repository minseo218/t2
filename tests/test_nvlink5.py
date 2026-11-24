"""Xid 144~150 디코드. 네트워크를 안 타는 부분만 봅니다.

이 일곱 코드만 번호가 조치를 말해 주지 않습니다. 같은 서브코드라도 ErrStatus 에
따라 "무시"와 "GPU 리셋"으로 갈립니다. 그래서 디코드가 필요합니다.
"""

from __future__ import annotations

from t2.nvlink5 import Row, decode, fits, is_v2, parse, to_rows

# 카탈로그 디코드 시트의 **머리글 그대로**입니다(11/24 판). 칸은 머리글로 찾으므로
# 순서가 바뀌어도 됩니다 — 이 줄이 진짜 표와 어긋나면 진짜 표를 못 읽는 것입니다.
HEADER = [
    "Xid", "Subcode V1(<R575)/V2(>=R575)",
    "(V1(<R575)) IntrInfo decode for Data Center Recovery Action",
    "(V2(>=R575)) IntrInfo decode for Data Center Recovery Action",
    "Error Status (hex)", "Tenant In-Operation Action",
    "(V1(<R575)) Decode for action 2", "(V2(>=R575)) Decode for action 2", "Action 2",
    "Tenant Investigatory Action", "Severity (for items with '*' please see User Guide tab)",
    "HW/SW", "Local/Remote (for items with '*' please see User Guide tab)",
]
SHEET = [
    HEADER,
    ["144", "SAW_MVB", "------000000----------0000100001", "------000000-------------0000001",
     "0x00000001", "IGNORE", "", "", "", "CONTACT_SUPPORT", "Non-fatal", "HW", "Local: none"],
    ["144", "SAW_MVB", "------000000----------0000100001", "------000000-------------0000001",
     "0x00000002", "RESET_GPU", "", "", "", "CONTACT_SUPPORT", "Fatal", "HW", "Local: Xid 48"],
    ["145", "NETIR/NETIR_INT", "------000000----------0000100010", "------000000-------------0000010",
     "", "RESET_GPU", "", "", "", "INVESTIGATE_LINK_SI", "Link Fatal", "HW", "Local: loss"],
    ["146", "MSE Degraded", "------000000----------0000100011", "------000000-------------0000011",
     "0x00000000/0xFFFFFFFF", "IGNORE", "", "", "", "IGNORE", "Non-fatal", "SW", "Local: none"],
    # 진짜 표의 145 RLW_RXPIPE 모양 그대로입니다 — 기본과 Action 2 가 24번 자리에서 갈립니다.
    ["145", "RLW_RXPIPE", "------000000---------00011000010", "------000000------------00000110",
     "0x00000001", "IGNORE", "------000000---------10011000010", "------000000------------10000110",
     "RESET_GPU", "CONTACT_SUPPORT", "Non-fatal*", "HW", "Local: none"],
]
TABLE = to_rows(SHEET)


def line(xid: int, subcode: str, intr: int, err: int, severity: str = "Fatal") -> str:
    return (
        f"NVRM: Xid (PCI:0000:3b:00): {xid}, {subcode} {severity} XC0 i0 Link 07 "
        f"(0x{intr:08x} 0x{err:08x} 0x0 0x0 0x0 0x0)"
    )


def test_the_message_format_comes_from_the_kernel_source() -> None:
    """`Xid (PCI:%s): %u, %s` + `%s %s XC%01u i%01u Link %02d (0x%08x ×6)`.

    카탈로그 산문에는 레지스터가 일곱 개라고 적혀 있는데 소스는 여섯 개를 찍습니다.
    소스가 맞습니다.
    """
    event = parse(line(144, "SAW_MVB", 0x01, 0x02))
    assert event is not None
    assert (event.xid, event.subcode, event.link) == (144, "SAW_MVB", "07")
    assert (event.intr_info, event.err_status) == (0x01, 0x02)


def test_a_subcode_with_a_space_is_read() -> None:
    """소스의 `_nvlinkMseLegacyXidErrorNameToString` 이 `"MSE degraded"` 를 돌려줍니다.

    서브코드 자리에 공백이 들어갑니다. `XC\\d+` 를 닻으로 잡아야 읽힙니다.
    """
    event = parse(line(146, "MSE degraded", 0x03, 0x00))
    assert event is not None
    assert event.subcode == "MSE degraded"


def test_case_differs_between_the_table_and_the_log() -> None:
    """표는 `MSE Degraded`, 소스는 `MSE degraded` 입니다.

    글자 그대로 맞추면 이 줄이 아무 말 없이 안 걸립니다.
    """
    got = decode(parse(line(146, "MSE degraded", 0x03, 0x00)), TABLE, driver="575.51.02")
    assert got.settled
    assert got.rows[0].immediate == "IGNORE"


def test_other_xids_are_not_touched() -> None:
    assert parse(line(94, "SAW_MVB", 0x01, 0x02)) is None
    assert parse("NVRM: Xid (PCI:0000:3b:00): 48, Row Remapper Failure") is None


def test_the_same_subcode_splits_on_error_status() -> None:
    """디코더가 있는 이유입니다. 번호도 서브코드도 같은데 조치가 갈립니다."""
    ignore = decode(parse(line(144, "SAW_MVB", 0x01, 0x01)), TABLE, driver="575.51.02")
    reset = decode(parse(line(144, "SAW_MVB", 0x01, 0x02)), TABLE, driver="575.51.02")
    assert ignore.rows[0].immediate == "IGNORE"
    assert reset.rows[0].immediate == "RESET_GPU"


def test_an_empty_error_status_cell_means_do_not_look_at_it() -> None:
    """빈 칸은 "아무 값이나"가 아니라 "이 칸으로 가르지 않는다"입니다."""
    got = decode(parse(line(145, "NETIR_INT", 0x02, 0xDEAD)), TABLE, driver="575.51.02")
    assert got.settled and got.rows[0].immediate == "RESET_GPU"


def test_both_revision_names_of_a_subcode_work() -> None:
    """표가 `NETIR/NETIR_INT` 로 적어 둔 것은 R575 전후로 이름이 바뀐 것입니다."""
    # 자리가 다르므로 같은 줄이라도 IntrInfo 값이 다릅니다.
    # V1 은 `...0000100010`(0x22), V2 는 `...0000010`(0x02) 입니다.
    old = decode(parse(line(145, "NETIR", 0x22, 0x00)), TABLE, driver="535.183.01")
    new = decode(parse(line(145, "NETIR_INT", 0x02, 0x00)), TABLE, driver="575.51.02")
    assert old.settled and old.version == "v1"
    assert new.settled and new.version == "v2"
    assert old.rows == new.rows  # 같은 줄입니다


def test_the_mask_is_read_from_bit_31_down() -> None:
    assert fits("-" * 31 + "1", 0b1)
    assert not fits("-" * 31 + "0", 0b1)
    assert fits("1" + "-" * 31, 0x80000000)
    assert not fits("1" + "-" * 31, 0x40000000)


def test_a_mask_of_the_wrong_length_never_matches() -> None:
    """표 모양이 바뀐 것입니다. 맞다고 하고 넘어가면 조용히 틀립니다."""
    assert not fits("1010", 0b1010)


def test_the_driver_branch_picks_the_decode() -> None:
    assert is_v2("575.51.02") is True
    assert is_v2("535.183.01") is False
    assert is_v2("") is None
    assert is_v2(None) is None


def test_without_a_driver_version_a_split_answer_is_said_not_chosen() -> None:
    """R575 전후로 서브코드 자리가 다릅니다. 모르면 모른다고 적습니다."""
    split = [
        Row(xid=144, subcodes=("X",), mask_v1="-" * 31 + "1", mask_v2="-" * 31 + "0",
            immediate="IGNORE"),
        Row(xid=144, subcodes=("X",), mask_v1="-" * 31 + "0", mask_v2="-" * 31 + "1",
            immediate="RESET_GPU"),
    ]
    got = decode(parse(line(144, "X", 0b1, 0x0)), split, driver=None)
    assert not got.version
    assert got.note and "갈립니다" in got.note


def test_nothing_in_the_table_is_said_plainly() -> None:
    got = decode(parse(line(144, "NO_SUCH_THING", 0x01, 0x01)), TABLE, driver="575.51.02")
    assert not got.rows
    assert got.note == "표에 맞는 줄이 없습니다"


# --- 팩에 들어간 진짜 표로 ----------------------------------------------------

def test_every_row_of_the_real_table_decodes_to_itself() -> None:
    """표의 95줄을 **그 줄이 말하는 값 그대로** 넣으면 그 줄 하나가 나와야 합니다.

    네트워크를 안 탑니다 — 팩에 받아 둔 표를 씁니다. 표가 갱신돼서 두 줄이
    같은 값을 주장하게 되면 여기서 걸립니다. 그런 표는 디코드를 못 합니다.
    """
    from pathlib import Path

    from t2.nvlink5 import FILE, load

    table = load(Path("packs/nvidia-gpu") / FILE)
    assert len(table) > 50, "팩에 디코드 표가 없습니다. t2 ingest --pack 을 도세요"

    for row in table:
        value = int("".join("0" if c == "-" else c for c in row.mask_v2), 2)
        err = row.err_status[0] if row.err_status else 0
        # 11/24 판은 메시지 심각도로 줄을 가르기도 합니다. 그 줄이 말하는 심각도로 찍고,
        # 안 가리는 줄(`-`)은 Fatal 전용 줄과 안 겹치게 Nonfatal 로 찍습니다.
        event = parse(line(row.xid, row.subcodes[-1], value, err, row.reported or "Nonfatal"))
        assert event is not None, f"{row.xid} {row.subcodes} 줄을 못 읽었습니다"
        got = decode(event, table, driver="575.51.02")
        if row.reported:
            # 심각도로 가르는 줄은 그 심각도의 메시지에 **자기 자신**이 나와야 합니다.
            assert got.rows and got.rows[0].row == row, (
                f"Xid {row.xid} {row.subcodes[-1]} ({row.reported}) 가 다른 줄로 풀립니다"
            )
        assert got.settled, (
            f"Xid {row.xid} {row.subcodes[-1]} ErrStatus 0x{err:08x} 가 "
            f"{len(got.rows)}줄에 걸립니다 — 표로는 조치를 못 정합니다"
        )


def test_action_2_is_a_second_mask_on_the_same_intrinfo() -> None:
    """같은 Xid·서브코드·ErrStatus 인데 IntrInfo 한 비트로 조치가 갈립니다.

    표의 145 RLW_RXPIPE 가 그렇습니다 — 기본은 `IGNORE`, Action 2 조건에 맞으면
    `RESET_GPU` 입니다. 무시와 리셋이 갈리는 자리입니다.
    """
    base = decode(parse(line(145, "RLW_RXPIPE", 0b0000_0110, 0x1)), TABLE, driver="575.51.02")
    alt = decode(parse(line(145, "RLW_RXPIPE", 0b1000_0110, 0x1)), TABLE, driver="575.51.02")

    assert base.settled and base.rows[0].immediate == "IGNORE"
    assert not base.rows[0].by_action2

    assert alt.settled and alt.rows[0].immediate == "RESET_GPU"
    assert alt.rows[0].by_action2


def test_the_two_masks_cannot_both_match() -> None:
    """배타적입니다. 24번 자리가 기본은 0, Action 2 는 1입니다.

    그래서 Action 2 를 안 보면 조치가 틀리는 게 아니라 **아무것도 안 걸립니다** —
    표에 "리셋" 이라고 적힌 로그에 "모르겠다" 고 답하게 됩니다.
    """
    row = next(r for r in TABLE if r.action2)
    clash = [
        i
        for i, (a, b) in enumerate(zip(row.mask_v2, row.action2_v2))
        if a != "-" and b != "-" and a != b
    ]
    assert clash, "두 마스크가 겹치면 한 값이 둘 다 걸려 조치를 못 정합니다"


def test_an_action_2_match_says_so() -> None:
    """같은 줄인데 조치만 다른 것이라, 왜 다른지 보여야 표를 다시 볼 수 있습니다."""
    alt = decode(parse(line(145, "RLW_RXPIPE", 0b1000_0110, 0x1)), TABLE, driver="575.51.02")
    assert alt.note and "Action 2" in alt.note


def test_a_plain_match_says_nothing_extra() -> None:
    base = decode(parse(line(145, "RLW_RXPIPE", 0b0000_0110, 0x1)), TABLE, driver="575.51.02")
    assert base.note is None


def test_every_action_2_row_of_the_real_table_decodes_too() -> None:
    """팩의 진짜 표에서도 Action 2 조건이 그 줄로 돌아와야 합니다."""
    from pathlib import Path

    from t2.nvlink5 import FILE, load

    table = load(Path("packs/nvidia-gpu") / FILE)
    rows = [r for r in table if r.action2 and r.action2_v2]
    if not rows:
        import pytest

        # 11/24 판부터 카탈로그가 Action 2 를 칸이 아니라 **따로 줄**로 적습니다
        # (145 RLW_RXPIPE 의 `10000110 → RESET_GPU`). 그 줄들은 위 검사가 봅니다.
        pytest.skip("이 판의 표에는 Action 2 칸을 쓰는 줄이 없습니다")

    for row in rows:
        value = int("".join("0" if c == "-" else c for c in row.action2_v2), 2)
        err = row.err_status[0] if row.err_status else 0
        got = decode(parse(line(row.xid, row.subcodes[-1], value, err)), table, driver="575.51.02")
        assert got.settled, f"Xid {row.xid} Action 2 가 {len(got.rows)}줄에 걸립니다"
        assert got.rows[0].by_action2
        assert got.rows[0].immediate == row.action2


def test_a_missing_log_file_does_not_throw_a_traceback() -> None:
    """장애 때 쓰는 도구가 파이썬 스택을 뱉으면 쓰는 사람은 도구가 깨진 줄 압니다."""
    import io
    from contextlib import redirect_stdout

    from t2.cli import main

    out = io.StringIO()
    with redirect_stdout(out):
        code = main(["decode", "--log", "없는파일.log", "--driver", "575.51.02"])
    assert code == 2
    assert "열 수 없습니다" in out.getvalue()


def test_the_columns_are_found_by_their_header_not_their_place() -> None:
    """11/24 판에서 `Reported Severity` 가 끼면서 뒤 칸이 한 칸씩 밀렸습니다.
    번호로 읽었으면 HW/SW 자리에 심각도가 들어갔습니다."""
    shifted = [HEADER[:11] + ["Reported Severity"] + HEADER[11:]]
    shifted.append(SHEET[1][:11] + ["-"] + SHEET[1][11:])
    (row,) = to_rows(shifted)
    assert row.hw_sw == "HW"
    assert row.impact == "Local: none"
    assert row.reported == ""          # "-" 는 가리지 않는다는 뜻입니다


def test_a_table_without_the_columns_stops() -> None:
    """칸을 못 찾으면 멈춥니다. 빈 마스크로 넘어가면 아무것도 안 맞는 표가 조용히 생깁니다."""
    import pytest

    with pytest.raises(ValueError, match="칸을 못 찾았습니다"):
        to_rows([["Xid", "Something else"], ["144", "x"]])


def test_reported_severity_picks_the_row_that_matches_the_message() -> None:
    """같은 서브코드·같은 마스크라도 메시지의 심각도로 줄이 갈립니다(`Reported Severity`)."""
    head = HEADER[:11] + ["Reported Severity"] + HEADER[11:]
    base = ["149", "NETIR_LINK_EVT", "------000000----------0000100001", "------000000-------------0000001",
            "", "RESET_GPU", "", "", "", "CONTACT_SUPPORT", "Link Fatal"]
    table = to_rows([
        head,
        base + ["Link-Fatal", "HW", "Local: link down"],
        [*base[:5], "IGNORE", *base[6:]] + ["Nonfatal", "HW", "Local: none"],
    ])
    fatal = parse(
        "NVRM: Xid (PCI:0000:3b:00): 149, NETIR_LINK_EVT Link-Fatal XC0 i0 Link 07 "
        "(0x00000001 0x00000000 0x0 0x0 0x0 0x0)"
    )
    got = decode(fatal, table, "575.51.02")
    assert [m.immediate for m in got.rows] == ["RESET_GPU"]
