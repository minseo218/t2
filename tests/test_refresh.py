"""받아 온 것을 팩에 반영합니다. 매일 도는 배치가 쓰는 쪽입니다.

표는 갱신됩니다. 사람이 안 보면 팩은 **조용히 낡습니다** — 아무 오류도 안
나면서요. 그렇다고 받은 것을 그대로 밀어 넣으면, 네트워크가 끊긴 날 팩이
통째로 망가집니다. 그 둘 사이가 이 모듈입니다.
"""

from __future__ import annotations

from pathlib import Path

from t2.cli import _draft_yaml
from t2.ingest import Skipped
from t2.loader import load_record
from t2.models import Axis, IssueRecord, Signature, Status
from t2.refresh import apply, report


def made(rid: str, pattern: str, source: str = "표 하나") -> IssueRecord:
    return IssueRecord(
        id=rid,
        title=rid,
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="dmesg", pattern=pattern)],
        source=source,
    )


def test_a_new_record_is_written(tmp_path: Path) -> None:
    got = apply(tmp_path, [made("A-1", "boom")], [], _draft_yaml)
    assert got.added == ["A-1"]
    assert (tmp_path / "issues" / "A-1.yaml").is_file()


def test_an_unchanged_record_is_left_alone(tmp_path: Path) -> None:
    """매일 돌아도 바뀐 게 없으면 **파일을 건드리지 않습니다.**

    건드리면 git 이 달라졌다고 하고, 아무 내용 없는 PR 이 매일 열립니다.
    """
    one = [made("A-1", "boom")]
    apply(tmp_path, one, [], _draft_yaml)
    before = (tmp_path / "issues" / "A-1.yaml").read_text(encoding="utf-8")

    again = apply(tmp_path, one, [], _draft_yaml)
    assert not again.any
    assert again.kept == 1
    assert (tmp_path / "issues" / "A-1.yaml").read_text(encoding="utf-8") == before


def test_a_changed_record_is_updated(tmp_path: Path) -> None:
    apply(tmp_path, [made("A-1", "boom")], [], _draft_yaml)
    got = apply(tmp_path, [made("A-1", "boom louder")], [], _draft_yaml)
    assert got.updated == ["A-1"]
    assert "boom louder" in (tmp_path / "issues" / "A-1.yaml").read_text(encoding="utf-8")


def test_a_record_gone_from_the_table_is_withdrawn_not_deleted(tmp_path: Path) -> None:
    """지우지 않습니다 — 과거에 왜 그렇게 판정했는지 설명해야 합니다.

    판정과 점검은 철회된 레코드를 이미 건너뜁니다.
    """
    apply(tmp_path, [made("A-1", "boom"), made("A-2", "bang")], [], _draft_yaml)
    got = apply(tmp_path, [made("A-1", "boom")], [], _draft_yaml, now="2026-11-10")

    assert got.withdrawn == ["A-2"]
    path = tmp_path / "issues" / "A-2.yaml"
    assert path.is_file(), "지우면 안 됩니다"
    assert load_record(path).withdrawn == "2026-11-10"


def test_a_source_that_failed_this_run_withdraws_nothing(tmp_path: Path) -> None:
    """**제일 위험한 경우입니다.**

    네트워크가 끊긴 날 "표에서 사라졌다" 로 읽으면 팩이 통째로 철회됩니다.
    다음 날 되돌아와도 그 사이 판정은 틀립니다.
    """
    apply(tmp_path, [made("A-1", "boom"), made("A-2", "bang")], [], _draft_yaml)
    got = apply(
        tmp_path,
        [made("A-1", "boom")],
        [Skipped("표 하나", "받다가 실패했습니다", produces="표 하나")],
        _draft_yaml,
    )

    assert got.withdrawn == []
    assert load_record(tmp_path / "issues" / "A-2.yaml").withdrawn is None
    assert got.held, "보류했다고 말해야 합니다"


def test_a_hand_written_record_is_never_touched(tmp_path: Path) -> None:
    """`source` 가 없는 것은 사람 몫입니다. 배치가 건드리면 안 됩니다."""
    issues = tmp_path / "issues"
    issues.mkdir(parents=True)
    hand = made("H-1", "by hand", source=None)
    (issues / "H-1.yaml").write_text(_draft_yaml(hand), encoding="utf-8")

    got = apply(tmp_path, [made("A-1", "boom")], [], _draft_yaml)
    assert got.withdrawn == []
    assert load_record(issues / "H-1.yaml").withdrawn is None


def test_another_source_is_not_withdrawn_by_this_run(tmp_path: Path) -> None:
    """팩 하나에 소스가 여럿입니다. 이번에 안 받은 소스를 사라졌다고 하면 안 됩니다."""
    apply(tmp_path, [made("B-1", "other", source="다른 표")], [], _draft_yaml)
    got = apply(tmp_path, [made("A-1", "boom", source="표 하나")], [], _draft_yaml)

    assert got.withdrawn == []
    assert load_record(tmp_path / "issues" / "B-1.yaml").withdrawn is None


def test_withdrawing_twice_does_not_pile_up(tmp_path: Path) -> None:
    """매일 돌면 같은 레코드를 또 만납니다. 두 번 적으면 파일이 지저분해집니다."""
    apply(tmp_path, [made("A-1", "boom"), made("A-2", "bang")], [], _draft_yaml)
    apply(tmp_path, [made("A-1", "boom")], [], _draft_yaml, now="2026-11-10")
    again = apply(tmp_path, [made("A-1", "boom")], [], _draft_yaml, now="2026-11-11")

    assert again.withdrawn == []
    assert load_record(tmp_path / "issues" / "A-2.yaml").withdrawn == "2026-11-10"


def test_the_report_says_nothing_when_nothing_changed(tmp_path: Path) -> None:
    """바뀐 게 없으면 PR 도 안 열립니다. 그 신호가 여기서 나옵니다."""
    one = [made("A-1", "boom")]
    apply(tmp_path, one, [], _draft_yaml)
    assert report(apply(tmp_path, one, [], _draft_yaml)) == "달라진 것 없음."


def test_a_deliberate_skip_does_not_hold_the_withdrawal(tmp_path: Path) -> None:
    """**일부러 안 받은 것은 다릅니다.**

    라이선스 때문에 거른 것은 내일도 거릅니다. 그걸 "못 받았다" 로 읽으면 팩은
    영영 안 바뀝니다 — 반대쪽 고장입니다. `produces` 가 그 둘을 가릅니다.
    """
    apply(tmp_path, [made("A-1", "boom"), made("A-2", "bang")], [], _draft_yaml)
    got = apply(
        tmp_path,
        [made("A-1", "boom")],
        [Skipped("CGA-xxxx", "상용 금지 라이선스입니다")],
        _draft_yaml,
    )
    assert got.withdrawn == ["A-2"]
    assert got.held == []


def test_a_similar_name_does_not_get_caught(tmp_path: Path) -> None:
    """"NVIDIA DCGM" 과 "NVIDIA 보안 공지" 는 글자가 겹칩니다.

    글자를 비슷하게 맞춰 보면 한쪽이 실패했을 때 다른 쪽 레코드까지 묶입니다.
    """
    one = made("A-1", "boom", source="NVIDIA DCGM")
    two = made("A-2", "bang", source="NVIDIA security bulletin")
    apply(tmp_path, [one, two], [], _draft_yaml)
    got = apply(
        tmp_path,
        [one],
        [Skipped("nvidia_bulletins", "받다가 실패", produces="NVIDIA security bulletin")],
        _draft_yaml,
    )
    assert got.withdrawn == [], "실패한 쪽은 철회하면 안 됩니다"
    assert got.held == ["NVIDIA security bulletin"]


def test_every_adapter_says_what_it_produces() -> None:
    """어댑터를 늘리고 `PRODUCES` 를 안 늘리면 **조용히** 틀립니다.

    그 소스가 받다 실패한 날, 배치는 "표에서 빠졌다" 로 읽고 레코드를 철회합니다.
    오류는 하나도 안 납니다.
    """
    import re

    from t2.ingest import PRODUCES

    src = Path(__file__).resolve().parents[1] / "src" / "t2"
    body = (src / "ingest.py").read_text(encoding="utf-8")
    one = body[body.index("def _one("):]
    handled = set(re.findall(r'kind == "([a-z_]+)"', one))

    missing = sorted(handled - set(PRODUCES))
    assert not missing, "PRODUCES 에 없는 어댑터가 있습니다: " + ", ".join(missing)


def test_the_produced_names_are_the_names_records_really_carry() -> None:
    """이름이 한 글자만 달라도 **보호가 통째로 사라집니다.**

    `_unsure` 는 이제 그대로 비교합니다 — 비슷하게 맞춰 보지 않습니다. 그래서
    여기 적힌 이름이 어댑터가 레코드에 박는 이름과 같아야 합니다.
    """
    import re

    from t2.ingest import PRODUCES

    src = Path(__file__).resolve().parents[1] / "src" / "t2"
    written = {
        name
        for path in src.glob("*.py")
        # `source=` 로도 `"source":` 로도 박습니다. 둘 다 봅니다.
        for name in re.findall(
            r'"?source"?\s*[=:]\s*"([^"]+)"', path.read_text(encoding="utf-8")
        )
    }
    stray = sorted(set(PRODUCES.values()) - written)
    assert not stray, "어떤 어댑터도 안 쓰는 이름이 PRODUCES 에 있습니다: " + ", ".join(stray)


def test_two_records_with_one_id_stop_the_run(tmp_path: Path) -> None:
    """한 파일에 두 번 쓰면 **나중 것이 먼저 것을 지웁니다.** 오류는 안 납니다.

    11/11에 CVE-2022-42265 가 그랬습니다 — 공지 둘이 같은 CVE 를 내서 R515
    범위가 통째로 사라졌고, 팩에는 R470 만 남았습니다.
    """
    import pytest

    with pytest.raises(ValueError, match="조용히 사라집니다"):
        apply(tmp_path, [made("A-1", "boom"), made("A-1", "bang")], [], _draft_yaml)
