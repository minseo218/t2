"""CUDA 툴킷이 요구하는 최소 드라이버.

지금까지 레코드는 전부 구성 요소 **하나**를 봤습니다. 이건 **둘이 맞물려야**
문제입니다 — CUDA 만 보거나 드라이버만 봐서는 아무 말도 못 합니다.
"""

from __future__ import annotations

from t2.cuda import rows, to_records
from t2.judge import judge
from t2.models import Axis, Environment, Status, Verdict

# 릴리즈노트 표를 그대로 옮긴 모양입니다.
PAGE = """
<table>
  <caption>Table 3 CUDA Toolkit and Minimum Required Driver Version for CUDA Minor
  Version Compatibility</caption>
  <tr><th>CTK Version</th><th>Driver Range for Minor Version Compatibility</th></tr>
  <tr><th></th><th>Min</th><th>Max</th></tr>
  <tr><td>13.x</td><td>&gt;= 580</td><td>N/A</td></tr>
  <tr><td>12.x</td><td>&gt;= 525</td><td>&lt; 580</td></tr>
  <tr><td>11.x</td><td>&gt;= 450</td><td>&lt; 525</td></tr>
</table>
"""


def test_the_table_is_read_as_the_table_says() -> None:
    assert rows(PAGE) == [("13", "580"), ("12", "525"), ("11", "450")]


def test_only_the_min_column_is_used() -> None:
    """Max 는 마이너 호환 구간이지 그 위에서 못 돈다는 말이 아닙니다.

    모르는 것을 문제라고 적지 않습니다.
    """
    (twelve,) = [r for r in to_records(PAGE) if "12.x" in r.title]
    specs = {a.component: a.versions for a in twelve.affected_all}
    assert specs["nvidia-driver"] == "<525"
    assert "580" not in str(specs)


def test_both_conditions_must_hold() -> None:
    """CUDA 만 맞으면 멀쩡한 장비, 드라이버만 낮으면 그 CUDA 를 안 쓰는 장비입니다."""
    records = to_records(PAGE)

    def context_of(**components: str) -> list[str]:
        got = judge(records, Environment(components=components), masks=[])
        return [e.record_id for e in got.context]

    assert context_of(cuda="12.2", **{"nvidia-driver": "470.1"}) == ["GPU-CUDA-12X-DRIVER"]
    assert context_of(cuda="12.2", **{"nvidia-driver": "535.1"}) == []
    # 11.x 가 요구하는 건 450 입니다. 470 은 넘으므로 안 걸립니다.
    assert context_of(cuda="11.8", **{"nvidia-driver": "470.1"}) == []
    assert context_of(cuda="11.8", **{"nvidia-driver": "440.1"}) == ["GPU-CUDA-11X-DRIVER"]
    # 같은 드라이버라도 CUDA 가 12.x 면 12.x 쪽 문턱(525)으로 걸립니다.
    assert context_of(cuda="12.2", **{"nvidia-driver": "440.1"}) == ["GPU-CUDA-12X-DRIVER"]


def test_a_missing_half_is_not_an_accusation() -> None:
    """드라이버를 못 받았으면 "모른다" 이지 "걸린다" 가 아닙니다."""
    got = judge(to_records(PAGE), Environment(components={"cuda": "12.2"}), masks=[])
    assert got.context == []
    assert got.verdict is Verdict.UNKNOWN


def test_it_is_a_standing_condition_not_an_answer() -> None:
    """버전만 보는 레코드는 "방금 난 일" 의 답이 아닙니다. 점검이 볼 쪽입니다."""
    records = to_records(PAGE)
    assert all(r.decided_by == (Axis.VERSION,) for r in records)
    got = judge(records, Environment(components={"cuda": "12.2", "nvidia-driver": "470.1"}), masks=[])
    assert got.evidence == [] and got.context


def test_the_records_ship_verified() -> None:
    """표를 옮긴 것뿐이라 추론이 없습니다."""
    assert all(r.status is Status.VERIFIED for r in to_records(PAGE))


def test_a_page_without_that_table_makes_nothing() -> None:
    """표 제목이 바뀌면 **조용히 0건**이 됩니다. CLAIMS 가 그걸 잡습니다."""
    assert to_records("<table><caption>다른 표</caption></table>") == []
