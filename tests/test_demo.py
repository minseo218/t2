"""데모 시나리오가 **각각 맞는 판정**을 내는지.

WBS 의 끝났다는 기준입니다 — "데모 시나리오 3개가 각각 Known / Possible /
Unknown 으로 맞게 판정". 11/28 라이브 데모에서 보여줄 것이고, 레코드를 늘리거나
엔진을 고치다 이게 깨지면 **그 자리에서 알아야 합니다.**

진짜 팩으로 돕니다. 가짜 레코드로는 "데모가 된다"를 증명하지 못합니다.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from t2.judge import judge
from t2.loader import load_environment, load_packs
from t2.models import Status, Verdict

DEMO = Path("examples/demo")
PACKS = Path("packs")


def verdict_of(name: str) -> tuple:
    records, masks, freshness = load_packs(PACKS)
    env = load_environment(DEMO / f"{name}.yaml")
    return judge(records, env, masks, freshness), records


@pytest.mark.parametrize(
    ("name", "want"),
    [("known", Verdict.KNOWN), ("possible", Verdict.POSSIBLE), ("unknown", Verdict.UNKNOWN)],
)
def test_each_demo_lands_on_its_verdict(name: str, want: Verdict) -> None:
    got, _ = verdict_of(name)
    assert got.verdict is want, f"{name} 이 {got.verdict.value} 로 나왔습니다"


def test_known_names_the_record_and_what_to_do() -> None:
    """판정만 내놓고 끝나면 데모가 아닙니다. **무엇을 해야 하는지**가 본론입니다."""
    got, _ = verdict_of("known")
    (one,) = [e for e in got.evidence if e.record_id == "GPU-XID-048"]
    assert one.action and "리셋" in one.action
    assert any("48," in line for line in one.observed), "걸린 원본 줄을 보여야 합니다"


def test_known_needs_no_network() -> None:
    """라이브 데모는 네트워크와 API가 배신합니다. Known 은 외부 호출이 0회입니다."""
    import t2.judge as j
    import t2.loader as loader

    for module in (j, loader):
        source = Path("src/t2") / f"{module.__name__.split('.')[-1]}.py"
        text = source.read_text(encoding="utf-8")
        assert "urllib" not in text and "requests" not in text


def test_possible_is_possible_because_the_record_is_not_verified() -> None:
    """"아직 못 믿는다" 와 "안 걸린다" 는 다릅니다. 섞으면 도구를 못 믿습니다."""
    got, records = verdict_of("possible")
    by_id = {r.id: r for r in records}
    assert got.evidence, "걸리기는 해야 합니다"
    assert all(by_id[e.record_id].status is Status.DRAFT for e in got.evidence)


def test_unknown_does_not_say_there_is_no_problem() -> None:
    """우리가 아는 것 중에 없다는 뜻이지, 문제가 없다는 뜻이 아닙니다."""
    got, _ = verdict_of("unknown")
    assert got.evidence == []
    assert got.verdict is Verdict.UNKNOWN


def test_the_quiet_node_does_not_borrow_a_version_record() -> None:
    """버전만 보는 레코드는 "방금 난 일" 의 답이 아닙니다.

    조용한 노드에서 그걸 답으로 쓰면 "알려진 문제입니다" 가 나옵니다. 오탐입니다.
    """
    got, _ = verdict_of("unknown")
    assert all(not any(a.symptom for a in e.axes) for e in got.context)


def test_incomplete_cannot_be_reached_by_any_record_today() -> None:
    """**판정 하나가 도달 불가입니다.** 엔진도 문서도 설명하는데 레코드가 없습니다.

    Incomplete 는 "시그니처는 걸렸는데 버전을 못 받아 판정을 못 한다" 를 위한
    것입니다. 그러려면 두 축을 같이 쓰는 레코드가 있어야 하는데, 지금은
    보안 공지가 버전만, Xid 카탈로그가 시그니처만 줍니다.

    이 테스트는 그 사실을 **적어 두는 것**입니다. 두 축 레코드가 생기면 여기서
    깨지고, 그때 데모에 Incomplete 시나리오를 넣으면 됩니다.
    """
    from t2.models import Axis

    records, _, _ = load_packs(PACKS)
    both = [
        r
        for r in records
        if Axis.SIGNATURE in r.decided_by and Axis.VERSION in r.decided_by
    ]
    assert both == [], (
        "두 축을 같이 쓰는 레코드가 생겼습니다. Incomplete 데모를 넣으세요: "
        f"{[r.id for r in both]}"
    )
