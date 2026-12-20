"""수치 조건 대조. 어떤 숫자를 보는지는 레코드가 정합니다.

엔진은 "값이 식에 맞는지 본다"까지만 압니다. ECC 카운터인지 온도인지 모릅니다.
`versions.py`와 같은 모양입니다 — 읽고, 비교하고, 못 읽으면 UNKNOWN.
"""

from __future__ import annotations

import math
import re

from .models import AxisState

_TERM = re.compile(r"^\s*(>=|<=|==|!=|>|<)?\s*(-?\d+(?:\.\d+)?)\s*$")
_OPS = {
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
}


def _terms(condition: str) -> list[tuple[str, float]] | None:
    out: list[tuple[str, float]] = []
    for part in condition.split(","):
        if not part.strip():
            continue
        m = _TERM.match(part)
        if not m:
            return None
        out.append((m.group(1) or "==", float(m.group(2))))
    return out or None


def condition_is_readable(condition: str) -> bool:
    """레코드가 적은 조건식을 읽을 수 있는가. 못 읽으면 레코드를 고쳐야 합니다."""
    return _terms(condition) is not None


def metric_state(value: float | None, condition: str) -> AxisState:
    """값이 조건에 맞는가. 쉼표로 이으면 **전부** 맞아야 합니다(">0,<100")."""
    terms = _terms(condition)
    if terms is None:
        return AxisState.UNKNOWN  # 레코드 쪽 식이 깨진 것
    if value is None or (isinstance(value, float) and math.isnan(value)):
        # NaN 은 "값이 없다" 입니다. 숫자로 견주면 `!= 0` 은 맞고 `> 0` 은 안 맞는,
        # 이상한 답이 납니다. 프로메테우스 글을 읽는 쪽(prom.py)이 이미 거르지만,
        # env.yaml 을 손으로 쓰거나 다른 입구로 들어오면 거기를 안 거칩니다.
        return AxisState.UNKNOWN
    met = all(_OPS[op](value, wanted) for op, wanted in terms)
    return AxisState.SATISFIED if met else AxisState.UNSATISFIED
