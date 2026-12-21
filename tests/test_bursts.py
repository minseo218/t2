"""**같이 난 것**을 한 묶음으로 보여줍니다.

디스크 하나가 죽으면 화면에 여덟 줄이 뜹니다 — I/O 오류, 저널 중단, 태스크
멈춤, 디스크 압박, 파드 축출. 한 줄기인데 심각도로 줄을 세우면 원인과 결과가
서로 다른 칸에 들어갑니다. 위에서부터 읽는 사람은 같은 일이라는 걸 모릅니다.

여기서 못 박는 것은 두 가지입니다.

1. 같은 장비에서 잇따라 난 것은 **한 묶음**이고, 멀리 떨어진 것은 아닙니다.
2. 묶되 **원인이라고 말하지 않습니다.** 시각이 앞선다고 원인인 게 아닙니다.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from t2.server.store import Episode, Finding
from t2.server.web.detect import TOGETHER, bursts


def at(minutes: float = 0, day: int = 16) -> str:
    when = datetime(2026, 12, day, 8, 42, tzinfo=UTC) + timedelta(minutes=minutes)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def ep(record_id: str, start: float, end: float | None = None, host: str = "node-7",
       severity: str = "medium") -> Episode:
    # 줄 글자는 레코드마다 다르게 둡니다. 같은 글자면 **한 줄에 둘이 걸린 것**이라
    # 화면이 접습니다(test_same_line.py) — 여기서 보려는 건 묶는 쪽입니다.
    return Episode(host=host, record_id=record_id, entity={}, first_at=at(start),
                   last_at=at(end if end is not None else start), hits=1,
                   severity=severity, sample=f"{record_id} 가 걸린 줄")


def ids(groups: list[list]) -> list[list[str]]:
    return [sorted(x.record_id for x in g) for g in groups]


# ── 무엇을 묶는가 ────────────────────────────────────────────


def test_a_cascade_on_one_host_is_one_group():
    """실제로 데모에 난 디스크 줄기입니다. 08:42 에 시작해 09:06 까지 이어집니다."""
    got = bursts([
        ep("K8S-4004", 0, 24), ep("LNX-0016", 2), ep("LNX-0009", 2.5, severity="critical"),
        ep("LNX-0029", 2.6, severity="high"), ep("K8S-4039", 9.5), ep("K8S-4040", 9.6),
        ep("K8S-4018", 9.6, 24), ep("K8S-4034", 9.7),
    ], [])
    assert len(got) == 1
    assert len(got[0]) == 8


def test_things_far_apart_are_not_one_group():
    got = bursts([ep("LNX-0029", 0), ep("LNX-0001", TOGETHER.total_seconds() / 60 + 1)], [])
    assert ids(got) == [["LNX-0029"], ["LNX-0001"]] or ids(got) == [["LNX-0001"], ["LNX-0029"]]


def test_a_long_one_keeps_pulling_the_next_in():
    """조금씩 이어지면 길게 하나로 붙습니다. 장애가 실제로 그렇습니다."""
    step = TOGETHER.total_seconds() / 60 - 1
    got = bursts([ep("A", 0), ep("B", step), ep("C", step * 2), ep("D", step * 3)], [])
    assert len(got) == 1


def test_different_hosts_are_never_one_group():
    """같은 시각이어도 장비가 다르면 따로입니다. 묶는 건 **한 대 안에서**입니다."""
    got = bursts([ep("LNX-0029", 0, host="node-7"), ep("LNX-0029", 0, host="node-8")], [])
    assert len(got) == 2


def test_a_state_joins_the_group_it_happened_with():
    """지표로 걸린 것도 같이 묶입니다 — 사람이 보기엔 같은 사건입니다."""
    state = Finding(host="node-7", record_id="GPU-0003", entity={}, first_at=at(1),
                    last_at=at(3), severity="critical", sample="x")
    got = bursts([ep("LNX-0029", 0)], [state])
    assert len(got) == 1
    assert sorted(x.record_id for x in got[0]) == ["GPU-0003", "LNX-0029"]


def test_a_time_we_cannot_read_is_left_alone():
    """모르는 것을 아무 데나 붙이면 없는 인과를 만듭니다."""
    broken = Episode(host="node-7", record_id="LNX-0001", entity={}, first_at="언제였더라",
                     last_at="언제였더라", hits=1, severity="high", sample="x")
    got = bursts([ep("LNX-0029", 0), broken], [])
    assert len(got) == 2
    assert ["LNX-0001"] in ids(got)


def test_nothing_in_nothing_out():
    assert bursts([], []) == []


# ── 화면 ────────────────────────────────────────────────────


def page(episodes, findings=(), **kw):
    from t2.server.web.detect import View, render

    return render(episodes, {e.record_id: f"{e.record_id} 제목" for e in episodes},
                  ["node-7"], 10, datetime(2026, 12, 16, 9, 10, tzinfo=UTC),
                  findings=list(findings), view=View(**kw))


def test_the_group_head_says_the_host_and_how_many():
    text = page([ep("LNX-0029", 0, severity="high"), ep("LNX-0016", 2)])
    assert "node-7" in text
    assert "2건" in text


def test_the_group_head_says_how_long_it_ran():
    text = page([ep("LNX-0029", 0), ep("K8S-4018", 24)])
    assert "24분 동안" in text


def test_the_group_does_not_claim_a_cause():
    """**원인이라고 말하지 않습니다.** 시각이 앞선다고 원인인 게 아닙니다."""
    text = page([ep("LNX-0029", 0, severity="critical"), ep("K8S-4018", 9)])
    for word in ("원인", "때문", "탓", "유발", "이어서 발생"):
        assert word not in text.split("처리 기록")[0]


def table(text: str) -> str:
    """표 안만 봅니다. 위의 심각도 카드에도 레코드 이름이 적혀 있습니다."""
    return text[text.index("<tbody>"):text.index("</tbody>")]


def test_inside_a_group_time_wins_over_severity():
    """묶음 안에서까지 급한 것부터 놓으면 타임라인이 깨집니다."""
    rows = table(page([ep("LNX-0016", 2), ep("LNX-0009", 5, severity="critical")]))
    assert rows.index("LNX-0016") < rows.index("LNX-0009")


def test_the_flat_list_is_still_there():
    """예전 보기를 없애지 않습니다. 심각도부터 훑는 것도 쓰는 방법입니다."""
    text = page([ep("LNX-0016", 2), ep("LNX-0009", 5, severity="critical")], by="flat")
    rows = table(text)
    assert rows.index("LNX-0009") < rows.index("LNX-0016")
    assert "한꺼번에" in text
