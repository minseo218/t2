"""데이터가 얼마나 묵었나.

모니터링이 3시간 전에 멈췄는데 그때 값이 0이었다고 **지금 0이라고 쓰면 거짓말입니다.**
묵은 값은 "0이다"가 아니라 "모른다"입니다.

**얼마나 오래되면 묵은 거냐는 엔진이 정하지 않습니다.** DCGM은 10초 간격이고 어떤 지표는
5분 간격입니다. 팩이 소스마다 선언하고(`components.yaml`의 `freshness`),
엔진은 "선언된 것보다 오래되면 못 본 걸로 친다"까지만 압니다.

여기도 LLM을 부르지 않습니다.
"""

from __future__ import annotations

import re
from datetime import datetime

_DURATION = re.compile(r"^\s*(\d+)\s*([smhd])\s*$")
_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def parse_duration(text: str | int | None) -> int | None:
    """"5m" → 300. 못 읽으면 None — 추측해서 기본값을 쓰지 않습니다."""
    if text is None:
        return None
    if isinstance(text, int):
        return text
    m = _DURATION.match(text)
    return int(m.group(1)) * _SECONDS[m.group(2)] if m else None


def _moment(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def age_seconds(at: str | None, reference: str | None) -> int | None:
    """`reference` 시점에서 볼 때 `at`이 몇 초 전인가. 둘 중 하나라도 없으면 None."""
    moment, base = _moment(at), _moment(reference)
    if moment is None or base is None:
        return None
    if (moment.tzinfo is None) != (base.tzinfo is None):
        return None  # 한쪽만 시간대가 있으면 비교하지 않습니다
    return int((base - moment).total_seconds())


def describe(seconds: int) -> str:
    """사람이 읽는 경과 시간. "3시간 12분 전"."""
    if seconds < 0:
        return "앞선 시각"
    if seconds < 60:
        return f"{seconds}초 전"
    minutes, sec = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}분 전"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}시간 {minutes}분 전" if minutes else f"{hours}시간 전"
    days, hours = divmod(hours, 24)
    return f"{days}일 {hours}시간 전" if hours else f"{days}일 전"


def stale(at: str | None, reference: str | None, max_age: str | int | None) -> bool:
    """선언된 허용치보다 묵었나.

    허용치가 선언 안 됐거나 시각을 못 읽으면 **묵었다고 하지 않습니다.**
    모르는 것을 "묵었다"로 바꾸는 것도 추측입니다.
    """
    limit = parse_duration(max_age)
    if limit is None:
        return False
    seconds = age_seconds(at, reference)
    return seconds is not None and seconds > limit


def label(at: str | None) -> str:
    """사람이 읽는 시각. 못 읽으면 적힌 그대로 보여줍니다."""
    moment = _moment(at)
    return moment.strftime("%m-%d %H:%M") if moment else (at or "시각 없음")
