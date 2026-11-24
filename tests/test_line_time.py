"""줄에 찍힌 시각. dmesg 는 부팅 이후 전부를 줍니다.

수집 시각만 보면 사흘 전 Xid 가 "방금 난 장애" 로 읽힙니다. 판정은 그대로 두되
(일어난 일입니다) 근거와 출력이 **방금이 아니다** 를 말해야 합니다.
"""

from __future__ import annotations

from pathlib import Path

from t2.judge import judge, line_time
from t2.loader import load_packs
from t2.models import Environment, Observation

PACKS = Path(__file__).resolve().parents[1] / "packs"
RECORDS, MASKS, FRESH = load_packs(PACKS)
AT = "2026-11-23T09:00:00+09:00"
XID = "NVRM: Xid (PCI:0000:3b:00): 79, GPU has fallen off the bus"


def _judge(text: str):
    env = Environment(observations=[Observation("dmesg", text, AT)], collected_at=AT)
    return judge(RECORDS, env, MASKS, FRESH)


def test_the_two_shapes_collectors_print_are_read() -> None:
    """팩이 뜨는 두 명령의 앞머리. 둘 다 시각으로 읽혀야 합니다."""
    assert line_time(f"2026-11-20T03:00:00,123456+09:00 {XID}", MASKS, "dmesg")
    assert line_time(f"2026-11-20T03:00:00+0900 gpu-07 kernel: {XID}", MASKS, "dmesg")


def test_a_line_with_no_time_is_not_given_one() -> None:
    """vector 가 보낸 줄처럼 시각이 없으면 **지어내지 않습니다.**"""
    assert line_time(XID, MASKS, "dmesg") is None
    assert line_time(f"[12345.678901] {XID}", MASKS, "dmesg") is None   # 부팅 후 초는 시각이 아닙니다


def test_an_old_line_is_marked_but_still_counts() -> None:
    got = _judge(f"2026-11-20T03:00:00,123456+09:00 {XID}")
    assert [e.record_id for e in got.evidence] == ["GPU-XID-079"]
    assert got.evidence[0].old
    assert any("방금 난 일이 아닙니다" in n for n in got.evidence[0].notes)
    assert got.stale == []   # 수집이 멎은 게 아닙니다


def test_a_fresh_line_is_not_marked() -> None:
    got = _judge(f"2026-11-23T08:59:30,000000+09:00 {XID}")
    assert not got.evidence[0].old


def test_one_fresh_line_among_old_ones_is_fresh() -> None:
    """사흘 전에도 났고 방금 또 났으면 **지금 일**입니다."""
    got = _judge(f"2026-11-20T03:00:00,1+09:00 {XID}\n2026-11-23T08:59:30,1+09:00 {XID}")
    assert not got.evidence[0].old


def test_the_cli_says_it_first(tmp_path, capsys) -> None:
    from t2.cli import main

    env = tmp_path / "env.yaml"
    env.write_text(
        f'collected_at: "{AT}"\nobservations:\n  - source: dmesg\n    at: "{AT}"\n'
        f'    text: "2026-11-20T03:00:00,123456+09:00 {XID}"\n',
        encoding="utf-8",
    )
    main(["judge", "--packs", str(PACKS), "--env", str(env)])
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("Known")
    assert "오래전에 찍힌 것" in lines[2]
