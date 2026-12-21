"""**한 줄이 두 번 서는 것**을 접습니다.

커널이 Xid 48 을 한 줄 뱉으면 카탈로그(`GPU-XID-048`)와 규칙표(`GPU-XPA-20`)가
둘 다 맞습니다. 둘 다 맞는 판정이라 지울 건 아닌데, 목록은 그냥 두 배가 됩니다.
새벽에 읽는 사람 눈에는 장애가 두 개입니다.

여기서 못 박는 것은 넷입니다.

1. 같은 호스트에서 **같은 줄**이면 한 줄로 접는다.
2. 머리는 **제일 급한 것**이다.
3. 접힌 것도 **지우지 않는다** — 딱지로 남고 눌러서 열린다.
4. **건수는 안 줄인다.** 일곱 건이면 일곱 건입니다.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from t2.server.store import Episode, Finding
from t2.server.web.detect import View, render, same_line

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
XID48 = "NVRM: Xid (PCI:0000:3b:00.0): 48, pid=1234, Double Bit ECC"


def at(minutes: float) -> str:
    return (NOW - timedelta(minutes=30 - minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def ep(rid, line=XID48, sev="high", minutes=0.0, host="node-7", hits=1) -> Episode:
    return Episode(host=host, record_id=rid, entity={}, first_at=at(minutes),
                   last_at=at(minutes), hits=hits, severity=sev, sample=line)


def heads(pairs) -> list[str]:
    return [x.record_id for x, _ in pairs]


# ── 무엇을 접는가 ───────────────────────────────────────────


def test_two_records_on_one_line_become_one_row():
    pairs = same_line([ep("GPU-XID-048"), ep("GPU-XPA-20", sev="critical")])
    assert heads(pairs) == ["GPU-XPA-20"]
    assert [x.record_id for x in pairs[0][1]] == ["GPU-XID-048"]


def test_the_most_urgent_leads():
    """새벽에 위에서부터 읽는 사람에게 제일 급한 판정이 먼저 와야 합니다."""
    pairs = same_line([ep("A", sev="info"), ep("B", sev="critical"), ep("C", sev="medium")])
    assert heads(pairs) == ["B"]


def test_a_tie_goes_to_the_one_that_fired_more():
    pairs = same_line([ep("A", hits=2), ep("B", hits=9)])
    assert heads(pairs) == ["B"]


def test_different_lines_stay_apart():
    pairs = same_line([ep("GPU-XID-048"), ep("LNX-0029", line="ext4 저널이 중단됐습니다")])
    assert sorted(heads(pairs)) == ["GPU-XID-048", "LNX-0029"]


def test_the_same_line_on_two_hosts_is_two_things():
    """글자가 같아도 장비가 다르면 다른 일입니다."""
    pairs = same_line([ep("GPU-XID-048", host="node-7"), ep("GPU-XID-048", host="node-8")])
    assert len(pairs) == 2


def test_a_state_has_no_line_so_it_is_never_folded():
    """지표로 걸린 것은 줄이 없습니다. 줄 글자로는 판단할 수 없습니다."""
    state = Finding(host="node-7", record_id="GPU-0003", entity={}, first_at=at(0),
                    last_at=at(0), severity="critical", sample="")
    pairs = same_line([state, ep("GPU-XID-048")])
    assert len(pairs) == 2


def test_order_is_kept():
    """접어도 시각순이 흐트러지면 안 됩니다 — 그게 이 화면의 전부입니다."""
    pairs = same_line([ep("LNX-0016", line="hung task", minutes=0),
                       ep("GPU-XID-048", minutes=2), ep("GPU-XPA-20", minutes=2, sev="critical"),
                       ep("LNX-0029", line="aborted journal", minutes=6)])
    assert heads(pairs) == ["LNX-0016", "GPU-XPA-20", "LNX-0029"]


def test_nothing_in_nothing_out():
    assert same_line([]) == []


# ── 화면 ────────────────────────────────────────────────────


def page(episodes, **kw):
    titles = {e.record_id: f"{e.record_id} 제목" for e in episodes}
    return render(episodes, titles, ["node-7"], 10, NOW, view=View(**kw))


def rows(text: str) -> str:
    return text[text.index("<tbody>"):text.index("</tbody>")]


def test_the_folded_one_is_named_not_dropped():
    text = page([ep("GPU-XID-048"), ep("GPU-XPA-20", sev="critical")])
    assert "같은 줄" in text
    assert "GPU-XID-048" in rows(text)


def test_the_folded_one_still_opens():
    """줄은 안 서도 **열리기는 해야** 합니다."""
    import re

    text = page([ep("GPU-XID-048"), ep("GPU-XPA-20", sev="critical")])
    want = re.findall(r'class="twin" href="#(ev-\d+)"', text)
    assert want
    assert all(f'id="{one}"' in text for one in want)


def test_the_count_is_not_cut():
    """일곱 건이면 일곱 건입니다. 접은 건 보는 방식이지 건수가 아닙니다."""
    text = page([ep("GPU-XID-048"), ep("GPU-XPA-20", sev="critical"),
                 ep("LNX-0016", line="hung task")])
    assert "3건" in text
    assert "같은 줄 1" in text


def test_the_flat_view_still_shows_every_row():
    """심각도별로 훑을 때는 하나도 빼지 않습니다 — 왼쪽 숫자와 맞아야 합니다."""
    text = rows(page([ep("GPU-XID-048"), ep("GPU-XPA-20", sev="critical")], by="flat"))
    assert "GPU-XID-048" in text
    assert "GPU-XPA-20" in text
    assert "같은 줄" not in text
