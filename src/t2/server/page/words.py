"""화면에 찍히는 **말과 시각**. 그리기와 계산 어느 쪽에도 안 묶입니다.

문구는 운영자가 처음 보고도 읽히게 씁니다. 설계 용어(상시 사실, 판정 축,
묶음)는 화면 겉에 안 내놓고, 꼭 필요하면 펼친 근거 안에서만 씁니다.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from ...models import SEVERITY_LABEL, Severity

# 마지막 줄이 이보다 최근이면 아직 오는 중으로 봅니다. 팩이 적어 둔 freshness
# (10분)와 같은 크기입니다 — 그보다 길게 잡으면 끝난 걸 진행중으로 보여주고,
# 짧게 잡으면 띄엄띄엄 나는 장애가 매번 새로 시작한 것처럼 보입니다.
LIVE = timedelta(minutes=10)

# 화면이 스스로 다시 읽는 간격(초). 자바스크립트가 꺼져 있으면 <noscript> 의
# meta refresh 가 같은 일을 조금 거칠게 합니다.
REFRESH = 30

# 엔진이 내놓은 판정을 사람 말로. **심각도와 섞지 않습니다** — 심각도는
# 얼마나 급한지고, 판정은 얼마나 믿을 수 있는지입니다.
VERDICT_LABEL = {
    "known": "알려진 문제",
    "possible": "추정",
    "incomplete": "정보 부족",
    "unknown": "미분류",
}
VERDICT_NOTE = {
    "known": "검증된 레코드와 일치합니다. 아래 조치를 그대로 따르면 됩니다.",
    "possible": "일치하지만 레코드가 아직 검토 전(초안)입니다. 확정으로 보지 마십시오.",
    "incomplete": "판정에 필요한 정보가 다 올라오지 않았습니다.",
    "unknown": "알려진 레코드 중에는 맞는 것이 없습니다.",
}
VERDICT_ORDER = ("known", "possible", "incomplete", "unknown")

# 팩 이름을 분류 이름으로. 모르는 팩은 이름 그대로 씁니다.
CATEGORY = {
    "nvidia-gpu": "GPU",
    "kube-gpu": "K8s GPU",
    "kubernetes": "Kubernetes",
    "linux": "Linux",
    "vllm": "vLLM",
}

TABS = (
    (None, "장애"),
    ("hosts", "호스트"),
    ("collect", "수집 상태"),
    ("packs", "감시 범위"),
)


def category(pack: str | None) -> str:
    return CATEGORY.get(pack or "", pack or "기타")


# 기간. 값은 주소에 그대로 적힙니다.
SINCE = {
    "live": ("진행중만", LIVE),
    "1h": ("최근 1시간", timedelta(hours=1)),
    "24h": ("최근 24시간", timedelta(hours=24)),
    "7d": ("최근 7일", timedelta(days=7)),
}


def parse(text: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))  # type: ignore[union-attr]
    except (ValueError, AttributeError):
        return None


def picked(start: str | None, end: str | None) -> str:
    """고른 구간 한 줄. 한쪽만 고른 것도 말이 되게 적습니다.

    아래 `span` 과 헷갈리지 마세요. 그쪽은 길이(`3분 20초`)이고 이쪽은
    언제부터 언제까지입니다.
    """
    nice = lambda t: (t or "").replace("T", " ")
    if start and end:
        return f"{nice(start)} ~ {nice(end)}"
    if start:
        return f"{nice(start)} 부터"
    return f"{nice(end)} 까지"


def moment(text: str | None, like: datetime) -> datetime | None:
    """브라우저의 datetime-local 한 칸(`2026-12-12T09:30`)을 시각으로.

    그 칸은 **시간대를 안 적어 보냅니다.** 보는 사람이 자기 시계로 고른
    값이니, 화면이 쓰는 시간대를 그대로 붙입니다. 안 붙이면 UTC 로 읽혀서
    아홉 시간 어긋난 구간이 나옵니다.
    """
    when = parse(text)
    if when is None:
        return None
    return when.replace(tzinfo=like.tzinfo) if when.tzinfo is None else when


def since(when: datetime, now: datetime) -> timedelta:
    """`now - when`. 한쪽만 시간대가 있으면 맞춰서 뺍니다."""
    if when.tzinfo and now.tzinfo is None:
        now = now.astimezone(when.tzinfo)
    elif now.tzinfo and when.tzinfo is None:
        when = when.replace(tzinfo=now.tzinfo)
    return now - when


def gap(delta: timedelta) -> str:
    """얼마나 지났는지. 초 단위는 안 보여줍니다 — 쓸 데가 없습니다."""
    total = int(delta.total_seconds())
    if total < 60:
        return "방금"
    if total < 3600:
        return f"{total // 60}분"
    if total < 86400:
        hours, mins = divmod(total // 60, 60)
        return f"{hours}시간 {mins}분" if mins else f"{hours}시간"
    return f"{total // 86400}일"


def ago(text: str | None, now: datetime) -> str:
    """'3분 전' 처럼. 시각을 못 읽으면 '시각 모름'."""
    when = parse(text)
    if when is None:
        return "시각 모름"
    g = gap(since(when, now))
    return g if g == "방금" else f"{g} 전"


def span(delta: timedelta) -> str:
    """길이. `gap` 과 달리 **초를 보여줍니다** — 한 칸이 몇 초인지는 자주
    초 단위입니다."""
    total = delta.total_seconds()
    if total < 60:
        return f"{total:.0f}초" if total >= 1 else "1초 미만"
    return gap(delta)


def state(last_at: str, now: datetime) -> tuple[str, str]:
    """(class, 글). **해결됐다는 말은 없습니다.** 안 들어오는 건 확인 못 한 것입니다."""
    when = parse(last_at)
    if when is None:
        return "quiet", "시각 모름"
    g = since(when, now)
    if g < LIVE:
        return "live", "진행중"
    return "quiet", f"조용함 · {gap(g)}"


def is_live(last_at: str, now: datetime) -> bool:
    return state(last_at, now)[0] == "live"


def newest_first(text: str) -> tuple:
    """최근 것이 앞에 오도록. 시각을 못 읽으면 맨 뒤로 보냅니다."""
    when = parse(text)
    return (0, -when.timestamp()) if when else (1, 0.0)


def severity_rank(value: str) -> int:
    try:
        return Severity(value).rank
    except ValueError:
        return 99


def sev_label(value: str) -> str:
    """심각도를 한국말로. 모르는 값이면 **그대로 보여줍니다** — 우리가 모르는
    말이 들어왔다는 것 자체가 봐야 할 사실입니다."""
    try:
        return SEVERITY_LABEL[Severity(value)]
    except (ValueError, KeyError):
        return value


def short(text: str) -> str:
    when = parse(text)
    return when.strftime("%m-%d %H:%M") if when else text


def stamp(text: str) -> str:
    """초까지 찍습니다. 같은 분 안에 몇 건이 몰렸는지는 초가 있어야 보입니다."""
    when = parse(text)
    return when.strftime("%m-%d %H:%M:%S") if when else text
