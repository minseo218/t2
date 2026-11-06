"""수치 조건과 신선도. 둘 다 "모른다"를 "아니다"로 바꾸지 않는지가 핵심입니다."""

from t2.freshness import age_seconds, describe, parse_duration, stale
from t2.metrics import condition_is_readable, metric_state
from t2.models import AxisState

NOW = "2026-11-05T09:00:00+09:00"


def test_conditions() -> None:
    assert metric_state(3, "> 0") is AxisState.SATISFIED
    assert metric_state(0, "> 0") is AxisState.UNSATISFIED
    assert metric_state(50, ">0,<100") is AxisState.SATISFIED  # 쉼표면 전부 맞아야 합니다
    assert metric_state(150, ">0,<100") is AxisState.UNSATISFIED
    assert metric_state(85, ">=85") is AxisState.SATISFIED


def test_unreadable_condition_is_unknown_not_false() -> None:
    """레코드 식이 깨졌으면 "조건 안 맞음"이 아니라 "모름"입니다."""
    assert not condition_is_readable("0보다 크면")
    assert metric_state(3, "0보다 크면") is AxisState.UNKNOWN


def test_missing_value_is_unknown() -> None:
    assert metric_state(None, "> 0") is AxisState.UNKNOWN


def test_durations() -> None:
    assert parse_duration("1m") == 60
    assert parse_duration("10m") == 600
    assert parse_duration("2h") == 7200
    assert parse_duration("하루") is None  # 못 읽으면 기본값을 추측하지 않습니다


def test_age_and_description() -> None:
    assert age_seconds("2026-11-05T06:14:00+09:00", NOW) == 2 * 3600 + 46 * 60
    assert describe(2 * 3600 + 46 * 60) == "2시간 46분 전"
    assert describe(45) == "45초 전"


def test_age_needs_both_moments() -> None:
    assert age_seconds(None, NOW) is None
    assert age_seconds(NOW, None) is None
    assert age_seconds("어제", NOW) is None


def test_stale_only_when_the_pack_said_so() -> None:
    """허용치를 선언 안 했으면 묵었다고 하지 않습니다. 엔진이 숫자를 정하지 않습니다."""
    old = "2026-11-05T06:14:00+09:00"
    assert stale(old, NOW, "1m")
    assert not stale(old, NOW, "4h")
    assert not stale(old, NOW, None)
    assert not stale(None, NOW, "1m")  # 시각을 모르면 묵었다고도 못 합니다
