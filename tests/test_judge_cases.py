"""판정 사례. 규칙 하나에 파일 하나, YAML 로 적습니다.

**왜 파이썬이 아니라 YAML 인가.**

판정 규칙은 엔진이 팩 쓰는 사람에게 하는 약속입니다. 약속은 파이썬을 못 읽는
사람도 읽고 보탤 수 있어야 합니다. "내 레코드가 왜 Possible 로 나오죠" 라는
물음의 답은, 여기에 사례를 하나 더하는 것이어야 합니다.

**로더의 같은 문으로 들어옵니다.** 픽스처는 `record_from` · `environment_from`
을 거칩니다. 테스트가 제 손으로 레코드를 지어내면 로더가 틀려도 테스트는
통과합니다 — 그러면 지키는 게 아니라 지키는 척입니다.

픽스처 한 장의 모양:

    about:    이 사례가 못 박는 규칙 한 줄
    masks:    (선택) 비교 전에 가릴 자리
    records:  레코드 — 팩에 쓰는 것과 같은 모양
    env:      환경 — env.yaml 과 같은 모양
    expect:
      verdict:  known | possible | unknown | incomplete
      evidence: 답으로 나와야 하는 레코드 id (순서까지)
      context:  답은 아니지만 같이 보여야 하는 id
      rules:    조합 규칙(규칙표)의 답 id — 장치마다 먼저 맞은 규칙 하나
      needs:    INCOMPLETE 일 때 요구해야 하는 말 (부분 일치)
      problems: 수집으로는 안 풀리는 문제 (부분 일치)
      stale:    수집이 멎었다고 말해야 하는 소스 (부분 일치). 빈 목록이면 "말하면 안 됨"
"""

from pathlib import Path

import pytest
import yaml

from t2.judge import judge
from t2.loader import environment_from, record_from
from t2.models import Mask, Verdict

CASES = sorted((Path(__file__).parent / "fixtures" / "judge").glob("*.yaml"))

assert CASES, "판정 사례가 하나도 없습니다 — tests/fixtures/judge/ 를 확인하세요"


def _ids(evidence) -> list[str]:
    return [e.record_id for e in evidence]


@pytest.mark.parametrize("path", CASES, ids=[p.stem for p in CASES])
def test_case(path: Path) -> None:
    case = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert case.get("about"), f"{path.name}: about 에 이 사례가 무엇을 못 박는지 한 줄 적으세요"

    records = [record_from(r) for r in case["records"]]
    env = environment_from(case["env"])
    masks = [Mask(**m) for m in case.get("masks", [])]
    freshness = case.get("freshness") or {}

    got = judge(records, env, masks, freshness)
    want = case["expect"]
    why = f"\n{path.name}: {case['about']}\n근거: {[n for e in got.evidence + got.context for n in e.notes]}"

    assert got.verdict is Verdict(want["verdict"]), f"판정이 다릅니다{why}"
    if "evidence" in want:
        assert _ids(got.evidence) == want["evidence"], f"답으로 나온 레코드가 다릅니다{why}"
    if "context" in want:
        assert _ids(got.context) == want["context"], f"같이 보여준 레코드가 다릅니다{why}"
    if "rules" in want:
        assert _ids(got.rules) == want["rules"], f"조합 규칙의 답이 다릅니다{why}"
    for need in want.get("needs", []):
        assert any(need in n for n in got.needs), f"{need!r} 를 요구하지 않았습니다 — 받은 것: {got.needs}{why}"
    if "needs" in want and not want["needs"]:
        assert not got.needs, f"요구할 게 없는데 요구했습니다: {got.needs}{why}"
    for line in want.get("stale", []):
        assert any(line in n for n in got.stale), (
            f"{line!r} 를 말하지 않았습니다 — 받은 것: {got.stale}{why}"
        )
    if "stale" in want and not want["stale"]:
        assert not got.stale, f"수집이 멎지 않았는데 멎었다고 했습니다: {got.stale}{why}"
    for problem in want.get("problems", []):
        assert any(problem in p for p in got.problems), f"{problem!r} 를 알리지 않았습니다 — 받은 것: {got.problems}{why}"


def test_every_verdict_has_a_case() -> None:
    """네 판정에 사례가 하나씩은 있어야 합니다.

    판정을 늘리면서 사례를 안 쓰면, 그 판정이 어떤 상황에서 나오는지 아무 데도
    안 적힌 채로 남습니다.
    """
    seen = {
        yaml.safe_load(p.read_text(encoding="utf-8"))["expect"]["verdict"] for p in CASES
    }
    missing = {v.value for v in Verdict} - seen
    assert not missing, f"사례가 없는 판정: {sorted(missing)}"
