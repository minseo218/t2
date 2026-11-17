"""판정 계약이 코드와 어긋나면 잡습니다.

`docs/judging.md` 는 엔진이 팩 쓰는 사람에게 하는 약속입니다. 약속은 코드가
바뀌면 같이 바뀌어야 하는데, 문서는 조용히 썩습니다 — 아무도 안 깨지니까요.

그래서 **판정이 읽는 칸은 전부 문서에 이름이 나와야** 합니다. 칸을 새로 만들고
문서를 안 고치면 이 검사가 떨어집니다. 실제로 `differs_from` 이 그랬습니다.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOC = (ROOT / "docs" / "judging.md").read_text(encoding="utf-8")
LOADER = (ROOT / "src" / "t2" / "loader.py").read_text(encoding="utf-8")
JUDGE = (ROOT / "src" / "t2" / "judge.py").read_text(encoding="utf-8")

PAIRS = re.compile(r'^\s*(\w+)=.*?raw(?:\.get\(|\[)"(\w+)"', re.M)
"""로더의 `필드=raw.get("키")` 한 줄에서 (모델 칸, YAML 키)를 뽑습니다."""


def _body(name: str) -> str:
    """로더에서 함수 하나의 본문. 다음 최상위 def 까지."""
    start = LOADER.index(f"def {name}(")
    rest = LOADER[start:]
    end = re.search(r"\n(?=def )", rest[1:])
    return rest[: end.start() + 1] if end else rest


def _fields() -> list[tuple[str, str]]:
    return PAIRS.findall(_body("record_from")) + PAIRS.findall(_body("_affected"))


BOOKKEEPING = {"id"}
"""판정 조건이 아니라 레코드를 가리키는 이름. 문서 전체가 이걸로 쓰여 있어서
이름을 찾아봐야 뜻이 없습니다."""


READ_BY_JUDGE = [
    (field, key)
    for field, key in _fields()
    if key not in BOOKKEEPING and re.search(rf"\.{re.escape(field)}\b", JUDGE)
]


def test_found_the_fields() -> None:
    """뽑기 자체가 고장나면 검사가 조용히 통과합니다. 몇 개는 나와야 합니다."""
    assert len(READ_BY_JUDGE) >= 8, f"로더에서 칸을 제대로 못 뽑았습니다: {READ_BY_JUDGE}"


@pytest.mark.parametrize("field,key", READ_BY_JUDGE, ids=lambda v: str(v))
def test_judgement_field_is_documented(field: str, key: str) -> None:
    named = f"`{key}`" in DOC or f"{key}:" in DOC
    assert named, (
        f"판정이 읽는 칸 {field}(YAML 키 {key!r})가 docs/judging.md 에 없습니다. "
        "칸을 늘렸으면 계약도 같이 적으세요 — 쓰는 사람은 코드를 안 읽습니다."
    )


def test_verdicts_are_documented() -> None:
    """네 판정이 전부 문서에 나와야 합니다."""
    for verdict in ("Known", "Possible", "Unknown", "Incomplete"):
        assert verdict in DOC, f"{verdict} 판정이 docs/judging.md 에 없습니다"
