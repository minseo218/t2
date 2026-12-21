"""화면들이 같이 쓰는 틀. **바깥에서 아무것도 안 받아옵니다.**

CSS 도 글꼴도 그림도 스크립트도 안에 있습니다. 폐쇄망에 올리는 게 전제라 CDN
한 줄이 섞이면 화면이 깨집니다. 스크립트는 페이지에 같이 실려 가고(`script.py`),
**꺼져 있어도 화면은 그대로 읽힙니다** — 좁히는 건 링크, 펴는 건 `<details>`,
고치는 건 `<form>`, 새로 고침은 `<noscript>` 안의 meta refresh 가 합니다.

**그림도 여기서 글로 그립니다.** 막대·분할 막대·칸은 HTML 과 CSS 입니다. 값이
글자로 같이 있어서 긁어 붙일 수 있고, 인쇄해도 그대로 나오고, 그림마다
"표로 보기" 가 붙습니다. 색만으로는 아무 말도 안 합니다 — 심각도와 상태에는
늘 이름이 같이 붙습니다.

링크는 전부 **상대 주소**입니다(`detect?host=…`). 앞에 프록시를 세우고
`/t2/` 밑에 달아도 그대로 돕니다.
"""

from __future__ import annotations

import contextvars
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from html import escape
from urllib.parse import quote

from ...models import SEVERITY_LABEL, Severity
from .script import JS

# ── 낱말 ─────────────────────────────────────────────────────

SEVERITIES = ("critical", "high", "medium", "low", "info")
"""급한 것부터. 화면의 모든 심각도 순서가 여기서 나옵니다."""

SEVERITY_SAYS = {
    "critical": "하드웨어 손상 진행 · 드레인/교체 검토",
    "high": "서비스 영향 · 리셋/재부팅 필요",
    "medium": "작업 재시작으로 복구",
    "low": "성능 저하 또는 설정 문제",
    "info": "조치 불필요 · 참고",
}
"""심각도가 무슨 뜻인지 한 줄. `models.Severity` 의 주석과 같은 말입니다."""

# 엔진이 내놓은 판정을 사람 말로. **심각도와 섞지 않습니다** — 심각도는
# 얼마나 급한지고, 판정은 얼마나 믿을 수 있는지입니다. 급한데 못 믿는 것과
# 안 급한데 확실한 것은 전혀 다르게 다뤄야 합니다.
VERDICT_LABEL = {
    "known": "Known",
    "possible": "Possible",
    "incomplete": "Incomplete",
    "unknown": "Unknown",
}
VERDICT_NOTE = {
    "known": "검증된 레코드와 일치",
    "possible": "초안 레코드와 일치 · 확정 아님",
    "incomplete": "판정에 필요한 정보 부족",
    "unknown": "일치하는 레코드 없음",
}
VERDICT_ORDER = ("known", "possible", "incomplete", "unknown")

# 수집 현황의 상태. 심각도와 **모양이 다릅니다** — 심각도는 네모 딱지,
# 상태는 점입니다. 같은 빨강이 한 화면에서 두 가지 뜻으로 읽히면 안 됩니다.
FEED_LABEL = {
    "ok": "정상",
    "partial": "누락",
    "late": "지연",
    "down": "중단",
    "never": "미수집",
    "quiet": "수신",
    "idle": "수신 없음",
}

PAGES = (
    ("hosts", "hosts", "호스트", ""),
    ("metrics", "metrics", "지표", ""),
    ("collect", "collect", "수집", "1"),
    ("detect", "detect", "감지", "2"),
    ("review", "review", "버전 검토", "3"),
    ("settings", "settings", "설정", "4"),
    ("report", "report", "보고서", ""),
)
"""(이름, 주소, 글, 동선 번호). **순서가 곧 운영 동선입니다.**"""


# ── 시각 ─────────────────────────────────────────────────────


def parse(text: str | None) -> datetime | None:
    """저장된 시각 글을 읽습니다. 못 읽으면 None — 추측하지 않습니다."""
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def at_zone(when: datetime, now: datetime) -> datetime:
    """화면의 기준 시간대로 옮깁니다. **화면 한 장에 시간대는 하나입니다.**

    보내는 쪽이 `Z` 로도 `+09:00` 으로도 적어 보냅니다. 글자 그대로 찍으면
    한 표 안에 두 시간대가 섞여서, 03:12 와 12:12 가 같은 순간이라는 걸
    사람이 계산해야 합니다. 시간대가 없는 값은 **건드리지 않습니다** —
    어느 시간대인지 모르는 걸 옮기면 지어내는 겁니다.
    """
    if when.tzinfo is None or now.tzinfo is None:
        return when
    return when.astimezone(now.tzinfo)


def since(text: str | None, now: datetime) -> timedelta | None:
    """얼마나 지났는지. 시각을 못 읽으면 None."""
    when = parse(text)
    if when is None:
        return None
    if (when.tzinfo is None) != (now.tzinfo is None):
        # 한쪽만 시간대가 있습니다. 화면 시계의 시간대로 본 것으로 칩니다.
        when = when.replace(tzinfo=now.tzinfo) if when.tzinfo is None else when
        now = now if now.tzinfo else now.replace(tzinfo=when.tzinfo)
    return now - when


def gap(delta: timedelta) -> str:
    """얼마나 지났는지 한국말로. 초 단위는 안 보여줍니다 — 쓸 데가 없습니다."""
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
    """"12분 전". 방금이면 "방금". 못 읽으면 빈 글."""
    delta = since(text, now)
    if delta is None:
        return ""
    said = gap(delta)
    return said if said == "방금" else f"{said} 전"


def span(delta: timedelta) -> str:
    """길이. `gap` 과 달리 **초를 보여줍니다** — 한 칸이 몇 초인지는 자주
    초 단위입니다."""
    total = delta.total_seconds()
    if total < 60:
        return f"{total:.0f}초" if total >= 1 else "1초 미만"
    return gap(delta)


CLOCK: contextvars.ContextVar[datetime | None] = contextvars.ContextVar("clock", default=None)
"""지금 그리는 화면의 시계. `shell()` 을 부르는 쪽이 정하고, 시각을 찍는 곳은
전부 이 시계의 시간대로 옮깁니다 — 화면 한 장에 시간대가 둘이면 안 됩니다."""


def _zoned(when: datetime, now: datetime | None) -> datetime:
    ref = now or CLOCK.get()
    return at_zone(when, ref) if ref is not None else when


def short(text: str | None, now: datetime | None = None) -> str:
    """`11-16 03:12`. 못 읽으면 적힌 그대로 보여줍니다."""
    when = parse(text)
    if when is None:
        return text or ""
    return _zoned(when, now).strftime("%m-%d %H:%M")


def stamp(text: str | None, now: datetime | None = None) -> str:
    """초까지 찍습니다. 같은 분 안에 몇 건이 몰렸는지는 초가 있어야 보입니다."""
    when = parse(text)
    if when is None:
        return text or ""
    return _zoned(when, now).strftime("%m-%d %H:%M:%S")


def zone(now: datetime) -> str:
    """화면이 쓰는 시간대. `UTC+09:00` 처럼 적습니다 — 이름은 서버마다 달라서
    숫자가 덜 헷갈립니다."""
    offset = now.utcoffset()
    if offset is None:
        return "시간대 없음"
    minutes = int(offset.total_seconds() // 60)
    if minutes == 0:
        return "UTC"
    sign = "+" if minutes > 0 else "-"
    hours, mins = divmod(abs(minutes), 60)
    return f"UTC{sign}{hours:02d}:{mins:02d}"


# ── 글 ───────────────────────────────────────────────────────


def n(value: float) -> str:
    """세 자리마다 쉼표. 1043 은 읽다가 멈추고 1,043 은 그냥 읽힙니다."""
    return f"{int(value):,}"


def link(page: str, /, **params) -> str:
    """상대 주소 하나. 비어 있는 값은 뺍니다."""
    parts = [
        f"{key}={quote(str(value), safe='')}"
        for key, value in params.items()
        if value not in (None, "", False)
    ]
    return page + ("?" + "&".join(parts) if parts else "")


def sev_rank(value: str) -> int:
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


def sev_class(value: str) -> str:
    """CSS 에 쓰는 이름. 모르는 값은 회색으로 둡니다."""
    return value if value in SEVERITIES else "unknown"


# ── 부품 ─────────────────────────────────────────────────────


def sev_chip(value: str) -> str:
    """심각도 딱지. **네모**이고 이름이 늘 같이 붙습니다."""
    return (
        f'<span class="sev sev-{sev_class(value)}">{escape(sev_label(value))}</span>'
    )


def verdict_chip(value: str) -> str:
    """판정 딱지. 아는 문제는 채우고, 나머지는 테두리만 둡니다 —
    못 믿는 것이 확정처럼 보이면 안 됩니다."""
    label = VERDICT_LABEL.get(value, value)
    return f'<span class="vd vd-{escape(value)}">{escape(label)}</span>'


def via_chip(source: str, via) -> str:
    """**어디서 받은 것인지** 한 눈에. 소스 이름과 들어온 길을 같이 답니다.

    장애를 들여다보는 사람이 제일 먼저 묻는 게 "이거 어디서 온 숫자냐" 입니다.
    안 적어 두면 화면만 보고는 못 알아내고, 장비에 들어가 수집기 설정을 열어야
    합니다. 길을 모르는 예전 기록은 **모른다고 적습니다** — 지어내지 않습니다.
    """
    from ..store import ROUTE_LABEL

    route = getattr(via, "route", "") or ""
    agent = getattr(via, "agent", "") or ""
    if not source and not route:
        return ""
    label = ROUTE_LABEL.get(route, route) if route else "들어온 길 모름"
    name = escape(source) if source else "소스 모름"
    title = f"{label} · {agent}" if agent else label
    return (f'<span class="via" title="{escape(title)}">'
            f'<span class="via-src">{name}</span>'
            f'<span class="via-way">{escape(label)}</span></span>')


def feed_dot(state: str, text: str | None = None) -> str:
    """수집 현황의 상태. **점**입니다 — 심각도 딱지와 모양으로 갈립니다."""
    label = text if text is not None else FEED_LABEL.get(state, state)
    return f'<span class="st st-{escape(state)}"><i></i>{escape(label)}</span>'


def tile(
    label: str,
    value: str,
    sub: str = "",
    *,
    tone: str = "",
    href: str | None = None,
    unit: str = "",
) -> str:
    """숫자 하나. **색은 왼쪽 띠가 지고 숫자는 글자색 그대로입니다.**

    숫자를 빨갛게 칠하면 어두운 화면에서 안 읽히는 색이 생기고, 색을 못 가리는
    사람에게는 그냥 숫자입니다. 띠가 "급하다"를 말하고 아래 줄이 "왜"를 말합니다.
    """
    tag, tail = ("a", f' href="{escape(href)}"') if href else ("div", "")
    small = f"<small>{escape(unit)}</small>" if unit else ""
    below = f'<span class="u">{sub}</span>' if sub else ""
    return (
        f'<{tag} class="kpi{" " + tone if tone else ""}"{tail}>'
        f'<span class="k">{escape(label)}</span>'
        f'<span class="v">{escape(value)}{small}</span>{below}</{tag}>'
    )


def tiles(*items: str) -> str:
    return f'<div class="kpis">{"".join(items)}</div>'


@dataclass(frozen=True)
class Part:
    """분할 막대의 한 조각."""

    key: str  # CSS 이름 — sev-critical, st-ok, rv-open …
    label: str
    value: int
    href: str | None = None
    detail: tuple[str, ...] = ()
    """마우스를 올리면 보여줄 줄들. 대상과 오류를 짧게."""


def segbar(parts: list[Part], *, tall: bool = False, name: str = "") -> str:
    """한 덩어리를 조각으로 가른 막대.

    **키 큰 것**은 혼자 서는 그림이라 조각마다 수를 적고, **얇은 것**은 옆에
    숫자가 이미 있는 자리(표·목록)에 쓰여서 글자를 안 적습니다. 값이 0인
    조각은 그리지 않습니다. 전부 0이면 빈 궤도만 남습니다 — 그것도 답입니다.

    조각이 너무 좁으면 **수를 안 적습니다.** 잘려서 반만 보이는 숫자는 없는
    것보다 나쁩니다. 그 수는 범례와 "표로 보기" 에 있습니다.
    """
    total = sum(p.value for p in parts)
    kind = "tall" if tall else "thin"
    said = name or "분포"
    if total <= 0:
        return (
            f'<div class="seg {kind} empty" role="img" '
            f'aria-label="{escape(said)}: 0건"></div>'
        )
    summary = ", ".join(f"{p.label} {p.value}" for p in parts if p.value)
    cells = []
    shown = [p for p in parts if p.value > 0]
    for i, p in enumerate(shown):
        share = p.value / total
        text = ""
        if tall and share >= 0.07:
            text = f"<b>{n(p.value)}</b>"
        title = f"{p.label} {n(p.value)}건 · {share:.0%}"
        side = " left" if i == 0 and len(shown) > 1 else (" right" if i == len(shown) - 1 and len(shown) > 1 else "")
        rows = "".join(f'<span class="row">{escape(x)}</span>' for x in p.detail[:8])
        more = f'<span class="row dim">외 {len(p.detail) - 8}건</span>' if len(p.detail) > 8 else ""
        inner = (f'{text}<span class="tip{side}"><b class="h">{escape(title)}</b>{rows}{more}</span>'
                 if p.detail else f'{text}<span class="tip">{escape(title)}</span>')
        style = f"flex:{p.value} 1 0"
        if p.href:
            cells.append(
                f'<a class="p {escape(p.key)} has-tip" style="{style}" '
                f'href="{escape(p.href)}" aria-label="{escape(title)}">{inner}</a>'
            )
        else:
            cells.append(
                f'<span class="p {escape(p.key)} has-tip" style="{style}" '
                f'tabindex="0" aria-label="{escape(title)}">{inner}</span>'
            )
    return (
        f'<div class="seg {kind}" role="img" '
        f'aria-label="{escape(said)}: {escape(summary)}">{"".join(cells)}</div>'
    )


def legend(parts: list[Part], *, zeros: bool = True, counts: bool = True) -> str:
    """범례. 막대에 수가 이미 적혀 있으면 `counts=False` 로 이름만 둡니다."""
    items = []
    for p in parts:
        if not zeros and p.value <= 0:
            continue
        body = f'<i class="sw {escape(p.key)}"></i>{escape(p.label)}' + (f"<b>{n(p.value)}</b>" if counts else "")
        if p.href:
            items.append(f'<a class="lg" href="{escape(p.href)}">{body}</a>')
        else:
            items.append(f'<span class="lg">{body}</span>')
    return f'<div class="legend">{"".join(items)}</div>'


def as_table(head: list[str], rows: list[list[str]], *, summary: str = "표로 보기") -> str:
    """그림의 쌍둥이. **그림만 있으면 값을 못 긁습니다.**

    색을 못 가리는 사람, 화면 낭독기, 보고서에 숫자를 옮겨 적는 사람이
    여기를 폅니다. 값은 이미 escape 된 글로 받습니다.
    """
    if not rows:
        return ""
    th = "".join(f"<th>{escape(h)}</th>" for h in head)
    body = "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows
    )
    return (
        f'<details class="asdata"><summary>{escape(summary)}</summary>'
        f'<table class="plain"><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>'
        "</details>"
    )


@dataclass(frozen=True)
class Column:
    """시간 막대 한 칸."""

    label: str  # 축에 적을 글 — "03시", "11-16". 빈 글이면 안 적습니다
    title: str  # 툴팁 머리 — "11-16 03시"
    parts: list[Part] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(p.value for p in self.parts)


def columns(cols: list[Column], *, name: str, unit: str = "건") -> str:
    """시간에 따른 건수. 쌓은 막대입니다.

    막대는 **가늘게** 두고 손 닿는 자리는 칸 전체입니다. 마우스를 2px 짜리
    막대에 올리게 만들지 않습니다. 0인 칸은 비워 둡니다 — 축에 붙은 점 하나를
    찍어 두면 "1건"으로 읽힙니다.
    """
    top = max((c.total for c in cols), default=0)
    if top <= 0:
        return (
            f'<div class="cols-empty" role="img" aria-label="{escape(name)}: 없음">'
            "이 기간 감지 없음</div>"
        )
    out = []
    count = len(cols)
    for i, col in enumerate(cols):
        side = " left" if i < count * 0.18 else (" right" if i > count * 0.82 else "")
        stack = "".join(
            f'<i class="{escape(p.key)}" style="height:{p.value / top * 100:.2f}%"></i>'
            for p in col.parts
            if p.value > 0
        )
        lines = "".join(
            f'<span class="row"><i class="sw {escape(p.key)}"></i>{escape(p.label)}'
            f"<b>{n(p.value)}</b></span>"
            for p in col.parts
            if p.value > 0
        )
        tip = (
            f'<span class="tip{side}"><b class="h">{escape(col.title)}</b>'
            + (lines or '<span class="row">없음</span>')
            + (f'<span class="row sum">합계<b>{n(col.total)}{escape(unit)}</b></span>' if len([p for p in col.parts if p.value > 0]) > 1 else "")
            + "</span>"
        )
        said = f"{col.title}: {n(col.total)}{unit}"
        out.append(
            f'<div class="col has-tip" tabindex="0" aria-label="{escape(said)}">'
            f'<div class="stack">{stack}</div>{tip}</div>'
        )
    axis = "".join(f"<span>{escape(c.label)}</span>" for c in cols)
    return (
        f'<div class="cols-wrap" role="img" aria-label="{escape(name)}">'
        f'<div class="cols-top"><span>최대 {n(top)}{escape(unit)}</span></div>'
        f'<div class="cols" style="--n:{count}">{"".join(out)}</div>'
        f'<div class="cols-axis" style="--n:{count}">{axis}</div></div>'
    )


def meter(value: int, whole: int, *, key: str = "accent") -> str:
    """전체 중 얼마. 궤도는 같은 색의 옅은 단계입니다."""
    share = 0.0 if whole <= 0 else max(0.0, min(1.0, value / whole))
    return (
        f'<span class="meter {escape(key)}" role="img" '
        f'aria-label="{n(value)} / {n(whole)}">'
        f'<i style="width:{share * 100:.1f}%"></i></span>'
    )


def strip(cells: list[tuple[str, str]], *, name: str = "") -> str:
    """시간 띠. 칸 하나가 한 구간이고 색이 그 구간의 상태입니다.

    (상태, 설명) 의 목록입니다. 상태 이름은 `ok`·`partial`·`down`·`none` —
    못 받은 구간을 **회색으로 남깁니다.** 빈칸을 초록으로 메우면 안 받은
    시간이 받은 시간처럼 보입니다.
    """
    body = "".join(
        f'<i class="{escape(state)}" title="{escape(said)}"></i>' for state, said in cells
    )
    return f'<span class="strip" role="img" aria-label="{escape(name)}">{body}</span>'


def callout(tone: str, title: str, body: str = "", *, href: str | None = None, go: str = "") -> str:
    """눈에 띄어야 하는 한 마디. tone 은 bad·warn·info·ok."""
    more = f'<a class="go" href="{escape(href)}">{escape(go)}</a>' if href and go else ""
    inner = f'<div class="c-body">{body}</div>' if body else ""
    return (
        f'<div class="callout {escape(tone)}"><div class="c-head">'
        f"<strong>{escape(title)}</strong>{more}</div>{inner}</div>"
    )


def nothing(big: str, why: str = "", *, extra: str = "") -> str:
    """비어 있는 자리. **흐리게 두지 않습니다** — 이것도 답입니다."""
    said = f'<p class="why-not">{escape(why)}</p>' if why else ""
    return (
        f'<div class="nothing"><div class="big">{escape(big)}</div>{said}{extra}</div>'
    )


def section(title: str, say: str = "", body: str = "", *, anchor: str = "", aside: str = "") -> str:
    """구역 하나. 머리에 **무엇을 답하는 자리인지** 한 줄을 붙입니다."""
    ident = f' id="{escape(anchor)}"' if anchor else ""
    # 부제·보조 설명은 그리지 않습니다. 제목과 내용만 둡니다.
    told = right = ""
    del say, aside
    return (
        f'<section class="block"{ident}><div class="sect"><h2>{escape(title)}</h2>'
        f"{told}{right}</div>{body}</section>"
    )


def card(body: str, *, title: str = "", say: str = "", cls: str = "") -> str:
    head = ""
    del say
    if title:
        head = f'<div class="card-head"><h3>{escape(title)}</h3></div>'
    return f'<div class="panel{" " + cls if cls else ""}">{head}{body}</div>'


def code(text: str) -> str:
    """붙여 넣을 글. 한 번 누르면 통째로 잡힙니다(`user-select: all`)."""
    return f'<pre class="code">{escape(text)}</pre>'


def dropdown(lead: str, items: list[tuple[str, str, bool, int | None]]) -> str:
    """고르는 칸 하나. 펼치면 목록이 나옵니다(자바스크립트 없이 <details>).

    항목이 많은 필터(호스트 등)를 칩으로 늘어놓으면 줄이 넘칩니다.
    """
    current = next((label for label, _h, on, _c in items if on), items[0][0] if items else "")
    links = "".join(
        f'<a class="{"on" if on else ""}" href="{escape(href)}">{escape(label)}'
        + (f'<span class="num">{n(count)}</span>' if count is not None else "")
        + "</a>"
        for label, href, on, count in items
    )
    return (
        f'<details class="dd"><summary><span class="lead">{escape(lead)}</span>'
        f'<b>{escape(current)}</b></summary><div class="menu">{links}</div></details>'
    )


def modal(ident: str, title: str, body: str) -> str:
    """창 하나. `#ident` 로 열리고 닫기(×)나 바깥을 누르면 닫힙니다(:target).

    자바스크립트 없이 띄웁니다. 여는 쪽은 `<a href="#ident">` 입니다.
    """
    return (
        f'<div class="modal" id="{escape(ident)}" role="dialog" aria-label="{escape(title)}">'
        '<a class="modal-bg" href="#_" aria-label="닫기"></a>'
        f'<div class="modal-box"><div class="modal-head"><h3>{escape(title)}</h3>'
        '<a class="modal-x" href="#_" aria-label="닫기">×</a></div>'
        f'<div class="modal-body">{body}</div></div></div>'
    )


def tabs(name: str, panes: list[tuple[str, str]]) -> str:
    """탭. 라디오 단추와 CSS 로 바꿉니다. (제목, 내용)."""
    if not panes:
        return ""
    heads, bodies = [], []
    for i, (label, body) in enumerate(panes):
        ident = f"{name}-{i}"
        heads.append(
            f'<input type="radio" name="{escape(name)}" id="{escape(ident)}"{" checked" if i == 0 else ""}>'
            f'<label for="{escape(ident)}">{escape(label)}</label>'
        )
        bodies.append(f'<div class="tab-pane">{body}</div>')
    return f'<div class="tabs">{"".join(heads)}<div class="tab-panes">{"".join(bodies)}</div></div>'


def pagetabs(items: list[tuple[str, str, bool, int | None]]) -> str:
    """화면 안 탭. (글, 주소, 골랐는지, 건수). 한 번에 한 가지만 보여 스크롤을 줄입니다."""
    out = "".join(
        f'<a class="{"on" if on else ""}" href="{escape(href)}">{escape(label)}'
        + (f'<span class="num">{n(count)}</span>' if count is not None else "") + "</a>"
        for label, href, on, count in items
    )
    return f'<nav class="pagetabs">{out}</nav>'


def chips(lead: str, items: list[tuple[str, str, bool, int | None]]) -> str:
    """좁히는 줄. (글, 주소, 골랐는지, 건수)."""
    out = []
    for label, href, on, count in items:
        num = f'<span class="num">{n(count)}</span>' if count is not None else ""
        out.append(
            f'<a class="{"on" if on else ""}" href="{escape(href)}">{escape(label)}{num}</a>'
        )
    return (
        f'<span class="pick"><span class="lead">{escape(lead)}</span>'
        f'<span class="seg-pick">{"".join(out)}</span></span>'
    )


# ── 틀 ───────────────────────────────────────────────────────


@dataclass(frozen=True)
class Nav:
    """내비가 들고 다니는 숫자. **어느 화면에 있든 다른 화면의 급한 것이 보입니다.**

    감지 화면만 보고 있으면 수집이 끊긴 걸 모릅니다. 그런데 수집이 끊기면
    감지 화면의 "감지 안됨" 은 믿을 수 없는 말이 됩니다. 그래서 내비가
    늘 같이 들고 있습니다.
    """

    records: int = 0
    packs: int = 0
    hosts: int = 0
    collect_bad: int = 0
    """끊긴 길과 못 보는 레코드가 있는 길."""
    collect_warn: int = 0
    detect_hot: int = 0
    """심각·높음으로 걸린 것."""
    detect_all: int = 0
    review_open: int = 0
    """담당자가 아직 안 본 버전 항목."""


def shell(
    *,
    active: str,
    title: str,
    lede: str,
    body: str,
    now: datetime,
    nav: Nav | None = None,
    auto: int | None = None,
    here: str = "",
    tools: str = "",
) -> str:
    """화면 한 장의 겉. 안쪽(`body`)만 화면마다 다릅니다."""
    nav = nav or Nav()
    marks = {
        "collect": _badge(nav.collect_bad, "bad") or _badge(nav.collect_warn, "warn"),
        "detect": (_badge(nav.detect_hot, "bad",
                          f"심각·높음 {n(nav.detect_hot)}건 · 전체 {n(nav.detect_all)}건")
                   or _badge(nav.detect_all, "plain", f"전체 {n(nav.detect_all)}건")),
        "review": _badge(nav.review_open, "accent"),
    }
    items = []
    for name, href, text, step in PAGES:
        on = ' class="on" aria-current="page"' if name == active else ""
        if name == "report":
            items.append('<span class="rule"></span>')
        items.append(
            f'<a{on} href="{href}"><span class="t">{escape(text)}</span>'
            f"{marks.get(name, '')}</a>"
        )
    refresh = ""
    if auto:
        # 스크립트가 돌면 본문만 갈아 끼웁니다. 꺼져 있을 때만 통째로 다시 읽습니다.
        refresh = f'<noscript><meta http-equiv="refresh" content="{int(auto)}"></noscript>'
    toggle = (
        f'<a class="tool on" href="{escape(_without_auto(here))}">자동 새로고침 {int(auto)}초</a>'
        if auto
        else f'<a class="tool" href="{escape(_with_auto(here))}">자동 새로고침 꺼짐</a>'
    )
    clock = now.strftime("%m-%d %H:%M")
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{refresh}<title>T2 · {escape(title)}</title><style>{CSS}</style></head>
<body class="pg-{escape(active)}" data-auto="{int(auto or 0)}" data-hot="{nav.detect_hot}" data-total="{nav.detect_all}">
<div class="frame">
<aside class="side">
<a class="brand{' on' if active == 'home' else ''}" href="./" title="요약"><span class="logo">T2</span>
<span class="tagline">Known Issue<br>Tracker</span></a>
<nav aria-label="화면">{"".join(items)}</nav>
<div class="foot">레코드 {n(nav.records)}건<br>팩 {n(nav.packs)}개 · 호스트 {n(nav.hosts)}대<br><a href="../">기존 화면</a></div>
</aside>
<div class="main">
<header class="top">
<div class="what"><h1>{escape(title)}</h1></div>
<div class="tools">{tools}<span class="clock" title="화면 시각 기준">{escape(clock)} · {escape(zone(now))}</span>{toggle}<span id="sync" class="sync"></span><button type="button" id="sound" class="tool" data-js hidden>알림음 꺼짐</button></div>
</header>
<main>
{body}
</main>
</div>
</div>
<script>{JS}</script>
</body></html>"""


def _badge(count: int, tone: str, says: str = "") -> str:
    """옆 글씨 옆의 작은 숫자. **무엇을 센 것인지**는 `says` 가 말합니다.

    감지 배지는 급한 것만 셉니다. 그런데 화면 안에는 전체 건수가 적혀
    있어서, 둘을 나란히 본 사람은 하나가 틀렸다고 생각합니다. 숫자가 서로
    안 맞는 화면은 그 순간부터 아무도 안 믿습니다.
    """
    if not count:
        return ""
    title = f' title="{escape(says)}"' if says else ""
    return f'<span class="b {tone}"{title}>{n(count)}</span>'


def _with_auto(here: str, seconds: int = 30) -> str:
    here = here or "./"
    joiner = "&" if "?" in here else "?"
    return f"{here}{joiner}auto={seconds}"


def _without_auto(here: str) -> str:
    here = here or "./"
    if "?" not in here:
        return here
    path, _, query = here.partition("?")
    kept = [p for p in query.split("&") if p and not p.startswith("auto=")]
    return path + ("?" + "&".join(kept) if kept else "") or "./"


# ── 모양 ─────────────────────────────────────────────────────

CSS = """
/* 색은 **토큰으로만** 씁니다. 밝은 화면과 어두운 화면이 같은 자리를 두 벌로
   들고 있으면, 한쪽만 고쳐 놓고 몇 달 뒤에 새벽 당직이 못 읽는 화면을 봅니다. */
:root {
  color-scheme: light dark;
  --bg: #f5f5f7;
  --surface: #ffffff;
  --sunken: #f7f7f9;
  --text: #1d1d1f;
  --muted: #5f5f64;
  --faint: #86868b;
  --hairline: rgba(0, 0, 0, .09);
  --axis: rgba(0, 0, 0, .18);
  --accent: #0068d6;
  --accent-soft: rgba(0, 104, 214, .12);
  /* 심각도. 위 셋은 색이 말하고 아래 둘은 일부러 회색입니다 — 급하지 않은
     것까지 색을 입히면 급한 것이 안 보입니다. */
  --critical: #d03b3b;
  --high: #ec835a;
  --medium: #fab219;
  --low: #8e8e93;
  --info: #c7c7cc;
  /* 수집 현황의 상태 */
  --ok: #0ca30c;
  --warn: #fab219;
  --bad: #d03b3b;
  --none: #d1d1d6;
  --radius: 16px;
  --radius-sm: 10px;
  --pill: 980px;
  --shadow: 0 1px 2px rgba(0, 0, 0, .04), 0 8px 24px rgba(0, 0, 0, .05);
  --shadow-up: 0 2px 6px rgba(0, 0, 0, .06), 0 16px 40px rgba(0, 0, 0, .10);
  --gutter: 1.75rem;
  --mono: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #000000;
    --surface: #1c1c1e;
    --sunken: #141416;
    --text: #f5f5f7;
    --muted: #aeaeb2;
    --faint: #8e8e93;
    --hairline: rgba(255, 255, 255, .11);
    --axis: rgba(255, 255, 255, .22);
    --accent: #3d9bff;
    --accent-soft: rgba(61, 155, 255, .18);
    --low: #8e8e93;
    --info: #5a5a5e;
    --none: #48484a;
    --shadow: 0 1px 2px rgba(0, 0, 0, .5), 0 8px 24px rgba(0, 0, 0, .4);
    --shadow-up: 0 2px 6px rgba(0, 0, 0, .55), 0 16px 40px rgba(0, 0, 0, .55);
  }
}

* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font: 400 15px/1.55 -apple-system, BlinkMacSystemFont, "SF Pro Text",
        "Helvetica Neue", "Segoe UI", "Noto Sans KR", "Apple SD Gothic Neo", sans-serif;
  -webkit-font-smoothing: antialiased;
  -moz-osx-font-smoothing: grayscale;
  letter-spacing: -.01em;
}
a { color: inherit; text-decoration: none; }
h1, h2, h3, h4, p { margin: 0; }
code, .mono { font-family: var(--mono); }
code { font-size: .86em; background: color-mix(in srgb, var(--text) 7%, transparent);
       padding: .08rem .35rem; border-radius: .3rem; }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; border-radius: 4px; }

/* ── 틀 ──────────────────────────────────────────────────
   왼쪽에 동선이 **늘 보입니다.** 감지만 보고 있어도 수집이 끊긴 게 눈에
   들어와야 합니다 — 수집이 끊기면 "감지 안됨" 이 믿을 수 없는 말이 됩니다. */
.frame { display: grid; grid-template-columns: 14.5rem minmax(0, 1fr); min-height: 100vh; }
.side { position: sticky; top: 0; align-self: start; height: 100vh; overflow-y: auto;
        display: flex; flex-direction: column; gap: 1.25rem;
        padding: 1.4rem 1rem 1.2rem; border-right: 1px solid var(--hairline);
        background: color-mix(in srgb, var(--surface) 55%, var(--bg)); }
.brand { display: flex; align-items: center; gap: .7rem; padding: .35rem .5rem; border-radius: var(--radius-sm); }
.brand:hover, .brand.on { background: color-mix(in srgb, var(--text) 6%, transparent); }
.brand .logo { display: grid; place-items: center; width: 2.4rem; height: 2.4rem;
               border-radius: 11px; background: var(--text); color: var(--bg);
               font-weight: 700; font-size: 1.02rem; letter-spacing: -.03em; }
.brand .tagline { font-size: .74rem; line-height: 1.35; color: var(--muted); }
.side nav { display: flex; flex-direction: column; gap: 2px; }
.side nav a { display: flex; align-items: center; gap: .65rem; padding: .5rem .6rem;
              border-radius: var(--radius-sm); color: var(--muted); font-size: .93rem;
              transition: background .15s, color .15s; }
.side nav a:hover { background: color-mix(in srgb, var(--text) 5%, transparent);
                    color: var(--text); }
.side nav a.on { background: var(--surface); color: var(--text); font-weight: 600;
                 box-shadow: var(--shadow); }
.side nav .n { display: grid; place-items: center; flex: none; width: 1.35rem; height: 1.35rem;
               border-radius: 50%; font-size: .72rem; font-weight: 600;
               font-variant-numeric: tabular-nums;
               background: color-mix(in srgb, var(--text) 8%, transparent); color: var(--muted); }
.side nav a.on .n { background: var(--text); color: var(--bg); }
.side nav .n.dot { background: none; }
.side nav .n.dot::before { content: ""; width: 5px; height: 5px; border-radius: 50%;
                           background: var(--faint); }
.side nav .t { flex: 1; }
.side nav .rule { height: 1px; margin: .55rem .6rem; background: var(--hairline); }
.side .b { flex: none; min-width: 1.35rem; padding: .05rem .42rem; border-radius: var(--pill);
           font-size: .72rem; font-weight: 600; text-align: center;
           font-variant-numeric: tabular-nums; }
.side .b.bad { background: var(--bad); color: #fff; }
.side .b.warn { background: var(--warn); color: #1d1d1f; }
.side .b.accent { background: var(--accent); color: #fff; }
.side .b.plain { background: color-mix(in srgb, var(--text) 10%, transparent);
                 color: var(--muted); }
.side .foot { margin-top: auto; padding: 0 .6rem; font-size: .74rem; line-height: 1.6;
              color: var(--faint); }

.main { min-width: 0; padding: 0 var(--gutter) 4rem; container-type: inline-size; container-name: main; }
td.whenbox { line-height: 1.5; }
td.whenbox > span { display: block; }
td.whenbox .hits { font-size: .82rem; }
.top { display: flex; align-items: flex-end; justify-content: space-between; gap: 1.5rem;
       flex-wrap: wrap; padding: 1.6rem 0 1.25rem; }
.top h1 { font-size: 1.7rem; font-weight: 650; letter-spacing: -.03em; line-height: 1.2; }
.top .lede { margin-top: .3rem; font-size: .95rem; color: var(--muted); max-width: 46rem; }
.tools { display: flex; align-items: center; gap: .5rem; flex-wrap: wrap;
         font-size: .8rem; color: var(--faint); }
.tools .clock { font-variant-numeric: tabular-nums; padding: .3rem .1rem; }
.tool, .btn { display: inline-flex; align-items: center; gap: .35rem;
              padding: .34rem .8rem; border-radius: var(--pill); font-size: .8rem;
              background: color-mix(in srgb, var(--text) 7%, transparent);
              color: var(--muted); border: 0; cursor: pointer; font-family: inherit;
              transition: background .15s, color .15s; }
.tool:hover, .btn:hover { color: var(--text);
                          background: color-mix(in srgb, var(--text) 12%, transparent); }
.tool.on { background: var(--accent-soft); color: var(--accent); font-weight: 600; }
main { max-width: 82rem; }

section.block { padding: .5rem 0 1.75rem; }
.sect { display: flex; align-items: baseline; gap: .7rem; flex-wrap: wrap;
        margin: 0 0 .85rem; }
.sect h2 { font-size: 1.2rem; font-weight: 650; letter-spacing: -.02em; }
.sect .say { font-size: .86rem; color: var(--faint); }
.sect .aside { margin-left: auto; font-size: .82rem; color: var(--faint); }

/* ── 숫자 타일 ────────────────────────────────────────────
   표를 읽기 전에 "지금 괜찮은가" 가 끝나야 합니다. */
.kpis { display: grid; gap: .65rem; margin: 0 0 1.4rem;
        grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr)); }
.kpi { position: relative; display: block; padding: .9rem 1.05rem .85rem;
       border-radius: var(--radius-sm); background: var(--surface); box-shadow: var(--shadow);
       overflow: hidden; transition: transform .2s ease, box-shadow .2s ease; }
a.kpi:hover { transform: translateY(-2px); box-shadow: var(--shadow-up); }
.kpi .k { display: flex; align-items: center; justify-content: space-between; gap: .5rem; }
.kpi.bad, .kpi.warn, .kpi.ok, .kpi.accent { --tone: var(--accent); }
.kpi.bad { --tone: var(--bad); } .kpi.warn { --tone: var(--warn); }
.kpi.ok { --tone: var(--ok); } .kpi.accent { --tone: var(--accent); }
.kpi.bad { background: color-mix(in srgb, var(--tone) 8%, var(--surface)); }
.kpi .k { font-size: .76rem; color: var(--muted); }
.kpi .v { display: block; margin-top: .2rem; font-size: 1.75rem; font-weight: 650;
          letter-spacing: -.03em; line-height: 1.15; }
.kpi .v small { margin-left: .18rem; font-size: .9rem; font-weight: 500;
                color: var(--muted); letter-spacing: 0; }
.kpi .u { display: block; margin-top: .25rem; font-size: .76rem; color: var(--faint);
          line-height: 1.4; }
.kpi.calm .v { font-size: 1.25rem; color: var(--muted); }

/* ── 판 ──────────────────────────────────────────────────── */
.panel { background: var(--surface); border-radius: var(--radius); box-shadow: var(--shadow);
         padding: 1.1rem 1.2rem 1.15rem; }
.panel.flush { padding: 0; overflow: hidden; }
.card-head { display: flex; align-items: baseline; gap: .6rem; flex-wrap: wrap;
             margin: 0 0 .9rem; }
.card-head h3 { font-size: .98rem; font-weight: 650; letter-spacing: -.015em; }
.card-head .say { font-size: .8rem; color: var(--faint); }
.grid2 { display: grid; gap: .9rem; grid-template-columns: repeat(2, minmax(0, 1fr)); }
.grid3 { display: grid; gap: .9rem; grid-template-columns: repeat(3, minmax(0, 1fr)); }
.grid-wide { display: grid; gap: .9rem; grid-template-columns: minmax(0, 1.6fr) minmax(0, 1fr); }
.stack-gap > * + * { margin-top: .9rem; }

/* ── 딱지 ────────────────────────────────────────────────
   심각도는 **네모**, 상태는 **점**, 판정은 **테두리**. 색이 같아도 모양이
   다르면 안 섞입니다. */
.sev { display: inline-flex; align-items: center; gap: .35rem; padding: .14rem .5rem .14rem .42rem;
       border-radius: 6px; font-size: .74rem; font-weight: 650; white-space: nowrap;
       background: color-mix(in srgb, var(--c) 16%, transparent); color: var(--text); }
.sev::before { content: ""; width: .5rem; height: .5rem; border-radius: 2px; background: var(--c); }
.sev-critical { --c: var(--critical); }
.sev-high { --c: var(--high); }
.sev-medium { --c: var(--medium); }
.sev-low { --c: var(--low); }
.sev-info { --c: var(--info); }
.sev-unknown { --c: var(--none); }
.vd { display: inline-block; padding: .1rem .5rem; border-radius: var(--pill);
      font-size: .72rem; font-weight: 600; white-space: nowrap; border: 1px solid transparent; }
.vd-known { background: var(--text); color: var(--bg); }
.vd-possible { border-color: var(--axis); border-style: dashed; color: var(--muted); }
.vd-incomplete, .vd-unknown { border-color: var(--hairline); color: var(--faint); }
/* 어디서 받은 것인지. 소스 이름은 진하게, 길은 옅게 붙여 한 덩어리로 읽힙니다. */
.via { display: inline-flex; align-items: stretch; border-radius: var(--pill);
       overflow: hidden; font-size: .72rem; font-weight: 600; white-space: nowrap;
       border: 1px solid var(--hairline); vertical-align: middle; }
.via-src { padding: .1rem .45rem; background: var(--hairline); color: var(--text);
           font-family: var(--mono, monospace); }
.via-way { padding: .1rem .5rem; color: var(--muted); font-weight: 500; }
.st { display: inline-flex; align-items: center; gap: .4rem; font-size: .82rem;
      white-space: nowrap; }
.st i { flex: none; width: .55rem; height: .55rem; border-radius: 50%; background: var(--none); }
.st-ok i, .st-quiet i { background: var(--ok); }
.st-partial i, .st-late i { background: var(--warn); }
.st-down i { background: var(--bad); }
.st-never i { background: transparent; box-shadow: inset 0 0 0 1.5px var(--faint); }
.st-idle i { background: var(--low); }
.tag { display: inline-block; padding: .06rem .45rem; border-radius: var(--pill);
       font-size: .7rem; color: var(--muted);
       background: color-mix(in srgb, var(--text) 8%, transparent); white-space: nowrap; }
.tag.new { background: var(--accent-soft); color: var(--accent); font-weight: 600; }
.tag.flag { background: color-mix(in srgb, var(--warn) 22%, transparent); color: var(--text); }

/* ── 분할 막대 ────────────────────────────────────────────
   조각 사이의 2px 는 테두리가 아니라 **바탕**입니다. 선을 그어 가르면
   자료가 아닌 잉크가 자료만큼 굵어집니다. */
.seg { display: flex; gap: 2px; width: 100%; }
.seg.tall { height: 28px; }
.seg.thin { height: 8px; }
.seg.empty { background: color-mix(in srgb, var(--text) 7%, transparent);
             border-radius: 4px; }
.seg .p { position: relative; min-width: 3px; display: flex; align-items: center;
          padding: 0 .45rem; font-size: .76rem; color: #fff; }
.seg.tall .p { border-radius: 4px; }
.seg.thin .p { padding: 0; }
.seg.thin .p:first-child { border-radius: 4px 0 0 4px; }
.seg.thin .p:last-child { border-radius: 0 4px 4px 0; }
.seg.thin .p:only-child { border-radius: 4px; }
.seg .p b { font-weight: 650; font-variant-numeric: tabular-nums; }
a.p:hover, .seg .p:focus { filter: brightness(1.08); }
.sev-critical.p, i.sev-critical { background: var(--critical); }
.sev-high.p, i.sev-high { background: var(--high); }
.sev-medium.p, i.sev-medium { background: var(--medium); }
.sev-low.p, i.sev-low { background: var(--low); }
.sev-info.p, i.sev-info { background: var(--info); }
.seg .sev-high.p, .seg .sev-medium.p, .seg .sev-info.p { color: #1d1d1f; }
.st-ok.p, i.st-ok { background: var(--ok); }
.st-partial.p, i.st-partial, .st-late.p, i.st-late { background: var(--warn); }
.st-down.p, i.st-down { background: var(--bad); }
.st-never.p, i.st-never { background: var(--none); }
.seg .st-partial.p, .seg .st-late.p, .seg .st-never.p { color: #1d1d1f; }
/* 검토 상태. **미확인만 색을 입습니다** — 사람이 정해야 하는 것이 그것뿐이라서. */
.rv-open.p, i.rv-open { background: var(--accent); }
.rv-needed.p, i.rv-needed { background: color-mix(in srgb, var(--text) 62%, var(--surface)); }
.rv-not_needed.p, i.rv-not_needed { background: color-mix(in srgb, var(--text) 24%, var(--surface)); }
.seg .rv-not_needed.p { color: var(--text); }
.see.p, i.see { background: var(--accent); }
.blind.p, i.blind { background: var(--bad); }
.off.p, i.off { background: var(--none); }
.seg .off.p { color: #1d1d1f; }

.legend { display: flex; flex-wrap: wrap; gap: .35rem 1rem; margin-top: .7rem;
          font-size: .8rem; color: var(--muted); }
.legend .lg { display: inline-flex; align-items: center; gap: .4rem; }
.legend a.lg:hover { color: var(--text); }
.legend b { margin-left: .15rem; color: var(--text); font-weight: 600;
            font-variant-numeric: tabular-nums; }
i.sw { flex: none; display: inline-block; width: .62rem; height: .62rem; border-radius: 2px; }

/* ── 미터 목록 ────────────────────────────────────────────
   이름 · 막대 · 숫자가 한 줄. 막대끼리 왼쪽이 맞아서 눈으로 견줍니다. */
.meters { display: grid; grid-template-columns: minmax(6rem, 13rem) minmax(4rem, 1fr) auto;
          gap: .55rem .9rem; align-items: center; font-size: .86rem; }
.meters .nm { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.meters .nm small { color: var(--faint); margin-left: .3rem; }
.meters .fig { color: var(--muted); font-variant-numeric: tabular-nums; white-space: nowrap;
               text-align: right; font-size: .82rem; }
.meters .fig b { color: var(--text); font-weight: 600; }
.meter { display: block; height: 8px; border-radius: 4px; overflow: hidden;
         background: color-mix(in srgb, var(--m, var(--accent)) 16%, transparent); }
.meter i { display: block; height: 100%; border-radius: 4px; background: var(--m, var(--accent)); }
.meter.bad { --m: var(--bad); } .meter.warn { --m: var(--warn); }
.meter.ok { --m: var(--ok); } .meter.accent { --m: var(--accent); }
.meter.plain { --m: var(--low); }

/* ── 시간 막대 ────────────────────────────────────────────── */
.cols-wrap { position: relative; }
.cols-top { display: flex; justify-content: space-between; font-size: .72rem;
            color: var(--faint); font-variant-numeric: tabular-nums;
            padding-bottom: .25rem; border-bottom: 1px solid var(--hairline); }
.day .cols { height: 6.5rem; }
.cols { display: grid; grid-template-columns: repeat(var(--n), minmax(0, 1fr));
        height: 8.5rem; padding-top: .35rem; border-bottom: 1px solid var(--axis); }
.cols .col { position: relative; display: flex; align-items: flex-end;
             justify-content: center; height: 100%; }
.cols .col:hover, .cols .col:focus { background: color-mix(in srgb, var(--text) 4%, transparent); }
.cols .stack { display: flex; flex-direction: column-reverse; gap: 2px;
               width: min(70%, 22px); height: 100%; justify-content: flex-start; }
.cols .stack i { display: block; flex: none; min-height: 2px; }
.cols .stack i:last-child { border-radius: 3px 3px 0 0; }
.cols-axis { display: grid; grid-template-columns: repeat(var(--n), minmax(0, 1fr));
             margin-top: .3rem; font-size: .7rem; color: var(--faint);
             font-variant-numeric: tabular-nums; }
.cols-axis span { text-align: center; white-space: nowrap; overflow: visible; }
.cols-empty { padding: 2.2rem 0; text-align: center; font-size: .86rem; color: var(--faint);
              border-top: 1px solid var(--hairline); border-bottom: 1px solid var(--axis); }

/* ── 시간 띠 ──────────────────────────────────────────────── */
.strip { display: flex; gap: 1px; height: 16px; min-width: 9rem; }
.strip i { flex: 1 1 0; border-radius: 1.5px; background: var(--none); opacity: .55; }
.strip i.ok { background: var(--ok); opacity: 1; }
.strip i.partial { background: var(--warn); opacity: 1; }
.strip i.down { background: var(--bad); opacity: 1; }
.pulse { display: flex; align-items: center; gap: .6rem; flex-wrap: wrap; margin: .35rem 0 .15rem; }
.pulse .strip { flex: 1 1 12rem; max-width: 22rem; }
.pulse .sub b { color: var(--text); }

/* ── 툴팁 ────────────────────────────────────────────────
   마우스와 **키보드 둘 다**에 뜹니다. 여기 뜨는 값은 전부 다른 데에도
   있습니다 — 툴팁은 얹는 것이지 숨기는 자리가 아닙니다. */
.has-tip { position: relative; }
.tip { display: none; position: absolute; z-index: 40; bottom: calc(100% + 7px); left: 50%;
       transform: translateX(-50%); padding: .45rem .65rem; border-radius: 8px;
       background: var(--text); color: var(--bg); font-size: .76rem; font-weight: 400;
       line-height: 1.5; white-space: nowrap; pointer-events: none;
       box-shadow: var(--shadow-up); text-align: left; }
.tip.left { left: 0; transform: none; }
.tip.right { left: auto; right: 0; transform: none; }
.has-tip:hover > .tip, .has-tip:focus > .tip, .has-tip:focus-within > .tip { display: block; }
.tip .h { display: block; font-weight: 600; margin-bottom: .15rem; }
.tip .row { display: flex; align-items: center; gap: .4rem; }
.tip .row b { margin-left: auto; padding-left: .9rem; font-variant-numeric: tabular-nums; }
.tip .row.dim { opacity: .7; }
.tip .row.sum { margin-top: .2rem; padding-top: .2rem;
                border-top: 1px solid color-mix(in srgb, var(--bg) 25%, transparent); }

/* ── 표 ──────────────────────────────────────────────────── */
table { width: 100%; border-collapse: collapse; font-size: .88rem; }
th { text-align: left; font-weight: 500; font-size: .74rem; color: var(--faint);
     padding: .75rem 1rem .6rem; background: var(--sunken);
     border-bottom: 1px solid var(--hairline); white-space: nowrap; }
td { padding: .8rem 1rem; border-top: 1px solid var(--hairline); vertical-align: top;
     overflow-wrap: anywhere; }
tbody tr:first-child td { border-top: 0; }
table.fixed { table-layout: fixed; }
table.plain th, table.plain td { padding: .4rem .7rem; font-size: .8rem; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.id { font-family: var(--mono); font-size: .82rem; font-weight: 600; letter-spacing: -.01em; }
.title { display: block; color: var(--muted); font-size: .84rem; margin-top: .12rem; }
.sub { color: var(--faint); font-size: .78rem; }
/* 줄은 **접습니다.** 잘라서 숨기면 하필 뒤쪽에 있는 pid 나 주소가 사라지는데,
   그게 어느 장비인지 말해 주는 자리입니다. */
.line { font-family: var(--mono); font-size: .76rem; color: var(--muted); margin-top: .4rem;
        background: var(--sunken); border-radius: 8px; padding: .45rem .6rem; }
.live { color: var(--critical); font-weight: 600; }
.quiet { color: var(--faint); }
.hits { font-variant-numeric: tabular-nums; font-weight: 600; }
.when { font-variant-numeric: tabular-nums; white-space: nowrap; color: var(--muted);
        font-size: .82rem; }
.host-link { font-family: var(--mono); font-size: .82rem; color: var(--accent); }
.host-link:hover { text-decoration: underline; }
.draft { margin-left: .4rem; padding: .06rem .42rem; border-radius: var(--pill);
         font-size: .7rem; color: var(--muted);
         background: color-mix(in srgb, var(--text) 9%, transparent); }

/* ── 접는 것 ──────────────────────────────────────────────── */
details > summary { cursor: pointer; }
details.why { margin-top: .6rem; }
details.why > summary, details.asdata > summary, details.more > summary {
  list-style: none; display: inline-flex; align-items: center; gap: .3rem;
  font-size: .76rem; font-weight: 500; color: var(--accent);
  padding: .22rem .65rem; border-radius: var(--pill);
  background: var(--accent-soft); transition: background .2s; }
details.why > summary::-webkit-details-marker,
details.asdata > summary::-webkit-details-marker,
details.more > summary::-webkit-details-marker { display: none; }
details.why > summary::after, details.asdata > summary::after,
details.more > summary::after { content: "⌄"; font-size: .9em; line-height: 1;
                                transform: translateY(-1px); }
details.why[open] > summary::after, details.asdata[open] > summary::after,
details.more[open] > summary::after { content: "⌃"; transform: translateY(2px); }
details.why[open] > summary, details.more[open] > summary { margin-bottom: .8rem; }
details.asdata { margin-top: .8rem; }
details.asdata[open] > summary { margin-bottom: .5rem; }
details.asdata > summary { background: color-mix(in srgb, var(--text) 6%, transparent);
                           color: var(--muted); }
.why-box { background: var(--sunken); border-radius: var(--radius-sm);
           padding: .85rem 1rem; margin-bottom: .55rem; }
.why-box h4 { margin: 0 0 .45rem; font-size: .7rem; font-weight: 650; color: var(--faint);
              letter-spacing: .04em; }
.why-box p { margin: 0 0 .45rem; font-size: .84rem; white-space: pre-wrap; line-height: 1.55; }
.why-box p:last-of-type { margin-bottom: 0; }
.src { display: block; font-family: var(--mono); font-size: .73rem; color: var(--muted);
       overflow-wrap: anywhere; padding: .1rem 0; }
.moments { list-style: none; margin: 0; padding: 0; font-size: .8rem; }
.moments li { padding: .18rem 0; border-top: 1px solid var(--hairline); }
.moments li:first-child { border-top: 0; }
.moments .t { font-family: var(--mono); font-variant-numeric: tabular-nums; }
.moments .s { color: var(--faint); margin-left: .6rem; font-size: .74rem; }
.moments .l { display: block; font-family: var(--mono); font-size: .74rem; color: var(--faint);
              overflow-wrap: anywhere; }
.more-note { font-size: .76rem; color: var(--faint); margin: .5rem 0 0; }
.spark { display: block; width: 100%; height: 56px; color: var(--spark, var(--critical)); }
.spark-cap { display: flex; justify-content: space-between; gap: .5rem; font-size: .72rem;
             color: var(--faint); margin: .3rem 0 .8rem; font-variant-numeric: tabular-nums; }
.spark-cap .mid { color: var(--muted); }
.burst { font-size: .84rem; margin: 0 0 .6rem; }

/* ── 한 마디 ──────────────────────────────────────────────── */
.callout { position: relative; margin: 0 0 1.1rem; padding: .85rem 1.1rem;
           border-radius: var(--radius-sm); background: var(--surface);
           box-shadow: var(--shadow); overflow: hidden; }
.callout { --tone: var(--accent); background: color-mix(in srgb, var(--tone) 8%, var(--surface)); }
.callout.bad { --tone: var(--bad); } .callout.warn { --tone: var(--warn); } .callout.ok { --tone: var(--ok); }
.callout .c-head { display: flex; align-items: baseline; gap: .8rem; flex-wrap: wrap; }
.callout strong { font-size: .93rem; font-weight: 650; }
.callout .go { margin-left: auto; font-size: .82rem; color: var(--accent); white-space: nowrap; }
.callout .go::after { content: " →"; }
.callout .c-body { margin-top: .35rem; font-size: .85rem; color: var(--muted); line-height: 1.6; }
.nothing { padding: 2.2rem 1.2rem; text-align: center; background: var(--surface);
           border-radius: var(--radius); box-shadow: var(--shadow); }
.nothing .big { font-size: 1.1rem; font-weight: 650; letter-spacing: -.02em; }
.nothing .why-not { margin: .45rem auto 0; max-width: 34rem; font-size: .87rem;
                    color: var(--muted); line-height: 1.55; }
.nothing .code { text-align: left; max-width: 44rem; margin: .9rem auto 0; }
.code { margin: .5rem 0 0; padding: .7rem .85rem; border-radius: 8px; background: var(--sunken);
        border: 1px solid var(--hairline); font-family: var(--mono); font-size: .76rem;
        line-height: 1.6; white-space: pre-wrap; overflow-wrap: anywhere;
        -webkit-user-select: all; user-select: all; }
.note { margin: 0; padding: 1.75rem 0 0; font-size: .8rem; color: var(--faint);
        line-height: 1.75; border-top: 1px solid var(--hairline); max-width: 48rem; }

/* ── 좁히기 ──────────────────────────────────────────────── */
.toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: .6rem 1.1rem;
           margin: 0 0 1.2rem; }
.pick { display: inline-flex; align-items: center; gap: .5rem; }
.pick .lead { font-size: .76rem; color: var(--faint); white-space: nowrap; }
.seg-pick { display: inline-flex; flex-wrap: wrap; gap: 2px; padding: 3px;
            border-radius: var(--pill);
            background: color-mix(in srgb, var(--text) 7%, transparent); }
.seg-pick a { padding: .26rem .8rem; border-radius: var(--pill); font-size: .82rem;
              color: var(--muted); transition: background .2s, color .2s; }
.seg-pick a:hover { color: var(--text); }
.seg-pick a.on { background: var(--surface); color: var(--text); font-weight: 600;
                 box-shadow: 0 1px 3px rgba(0, 0, 0, .14); }
.seg-pick .num { font-variant-numeric: tabular-nums; opacity: .55; margin-left: .28rem; }
.scope-pill { display: inline-flex; align-items: center; gap: .5rem;
              padding: .28rem .4rem .28rem .8rem; border-radius: var(--pill);
              background: var(--surface); box-shadow: var(--shadow); font-size: .8rem; }
.scope-pill .what { font-weight: 600; }
.scope-pill .clear { padding: .16rem .6rem; border-radius: var(--pill); font-size: .76rem;
                     background: color-mix(in srgb, var(--text) 8%, transparent);
                     color: var(--muted); }
.scope-pill .clear:hover { color: var(--text); }

/* ── 폼 ──────────────────────────────────────────────────── */
.btn.primary { background: var(--accent); color: #fff; font-weight: 600; }
.btn.primary:hover { background: color-mix(in srgb, var(--accent) 88%, #000); color: #fff; }
.btn.quiet { background: none; box-shadow: inset 0 0 0 1px var(--hairline); }
input[type=text], input[type=search], select {
  font: inherit; font-size: .82rem; color: var(--text); background: var(--surface);
  border: 1px solid var(--hairline); border-radius: 8px; padding: .34rem .6rem;
  min-width: 0; }
input[type=text]:focus, input[type=search]:focus, select:focus {
  outline: 2px solid var(--accent); outline-offset: 0; border-color: transparent; }
form.inline { display: inline-flex; align-items: center; gap: .35rem; flex-wrap: wrap; }

/* ── 카드 격자 (호스트·팩) ───────────────────────────────── */
.grid { display: grid; gap: .7rem; grid-template-columns: repeat(auto-fill, minmax(15rem, 1fr)); }
.tile { display: block; padding: 1rem 1.1rem; border-radius: var(--radius); background: var(--surface);
        box-shadow: var(--shadow); border: 1px solid transparent;
        transition: transform .2s ease, box-shadow .2s ease, border-color .2s ease; }
a.tile:hover { transform: translateY(-2px); box-shadow: var(--shadow-up); }
.tile.on { border-color: color-mix(in srgb, var(--accent) 55%, transparent); }
.tile.bad { border-color: color-mix(in srgb, var(--critical) 45%, transparent); }
.tile .nm { font-size: 1rem; font-weight: 650; letter-spacing: -.015em; }
.tile .cnt { float: right; font-size: .78rem; color: var(--faint); font-variant-numeric: tabular-nums; }
.tile .desc { display: block; margin-top: .25rem; font-size: .83rem; color: var(--muted); }
.tile .row-of { display: flex; flex-wrap: wrap; gap: .3rem .5rem; margin-top: .65rem; align-items: center; }
.tile .mark-hit { font-size: .8rem; font-weight: 600; }
.tile .mark-none { font-size: .8rem; color: var(--faint); }
.tile .mark-empty { font-size: .8rem; color: var(--muted); }
.tile .seen { display: block; margin-top: .4rem; font-size: .77rem; color: var(--faint); }
.tile .seen.warn { color: var(--text); }
.tile .seen.warn::before { content: "! "; color: var(--warn); font-weight: 700; }
.host .nm { font-family: var(--mono); font-size: .95rem; }
section.block.sevsec { position: relative; }
.sevsec .sev-head h2::before { content: ""; display: inline-block; width: .7rem; height: .7rem; margin-right: .5rem;
  border-radius: 3px; background: var(--c, var(--none)); transform: translateY(-1px); }
.sev-head { display: flex; align-items: baseline; gap: .7rem; flex-wrap: wrap; margin: 0 0 .7rem; }
.sev-head h2 { font-size: 1.15rem; font-weight: 650; letter-spacing: -.02em; }
.sev-head .say { font-size: .84rem; color: var(--faint); }
.folded { display: flex; flex-wrap: wrap; gap: .4rem .9rem; align-items: center; margin: 0 0 1.5rem;
          font-size: .84rem; color: var(--faint); }
table.matrix { width: auto; min-width: 18rem; }
table.matrix th, table.matrix td { padding: .45rem .8rem; }
table.matrix td a { display: block; font-variant-numeric: tabular-nums; font-weight: 600; }
table.matrix td.zero { color: var(--faint); font-weight: 400; }

/* ── T2 가 하는 일 ────────────────────────────────────────
   처음 보는 사람은 동사를 읽고, 운영하는 사람은 숫자를 읽습니다. */
.stages { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: .6rem;
          counter-reset: st; }
.stage { position: relative; display: flex; flex-direction: column; gap: .2rem;
         padding: .95rem 1rem 1rem; border-radius: var(--radius-sm); background: var(--surface);
         box-shadow: var(--shadow); transition: transform .2s ease, box-shadow .2s ease; }
.stage:hover { transform: translateY(-2px); box-shadow: var(--shadow-up); }
.stage:not(:last-child)::after { content: "→"; position: absolute; right: -.62rem; top: 50%;
                                 transform: translateY(-50%); z-index: 2; font-size: .9rem;
                                 color: var(--faint); background: var(--bg); border-radius: 50%;
                                 width: 1.1rem; height: 1.1rem; display: grid; place-items: center; }
.stage .no { font-size: .7rem; color: var(--faint); font-variant-numeric: tabular-nums; }
.stage .verb { font-size: 1.05rem; font-weight: 650; letter-spacing: -.02em; }
.stage .fig { font-size: .84rem; font-weight: 600; }
.stage .sub { font-size: .76rem; line-height: 1.45; }
.stage.bad { box-shadow: var(--shadow), inset 0 3px 0 var(--bad); }
.stage.accent { box-shadow: var(--shadow), inset 0 3px 0 var(--accent); }

/* ── 지금 볼 것 ──────────────────────────────────────────── */
ol.todo { list-style: none; margin: 0; padding: 0; }
ol.todo li { position: relative; display: flex; align-items: center; gap: .8rem;
             padding: .7rem .2rem .7rem 1rem; border-top: 1px solid var(--hairline); }
ol.todo li:first-child { border-top: 0; }
ol.todo li::before { content: ""; position: absolute; left: 0; top: .7rem; bottom: .7rem; width: 3px;
                     border-radius: 2px; background: var(--accent); }
ol.todo li.todo-bad::before { background: var(--bad); }
ol.todo li.todo-warn::before { background: var(--warn); }
ol.todo li.todo-ok::before { background: var(--ok); }
ol.todo .t-main { flex: 1; min-width: 0; }
ol.todo strong { display: block; font-size: .9rem; font-weight: 650; }
ol.todo .sub { display: block; margin-top: .1rem; }
ol.todo .go { flex: none; font-size: .8rem; color: var(--accent); white-space: nowrap; }

.sevrows { margin-top: .8rem; }
.sevrow { display: flex; align-items: center; gap: .7rem; padding: .4rem 0;
          border-top: 1px solid var(--hairline); }
.sevrow:first-child { border-top: 0; }
.sevrow .n { min-width: 2rem; font-weight: 650; font-variant-numeric: tabular-nums; }
.sevrow .sub { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sevrow:hover .n { color: var(--accent); }
ul.recent { list-style: none; margin: 0; padding: 0; }
ul.recent li + li { border-top: 1px solid var(--hairline); }
ul.recent a { display: flex; align-items: center; gap: .6rem; padding: .5rem 0; }
ul.recent a:hover .id { color: var(--accent); }
ul.recent .r-main { flex: 1; min-width: 0; }
ul.recent .r-main .sub { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
ul.recent .r-side { flex: none; display: flex; flex-direction: column; align-items: flex-end;
                    font-size: .78rem; gap: .05rem; }

/* ── 호스트 상태판 ───────────────────────────────────────── */
table.board td { vertical-align: middle; }
table.board td:first-child { white-space: nowrap; }
table.board .mini { margin-top: .3rem; }
table.board .mini .strip { min-width: 6rem; max-width: 9rem; height: 10px; }
table.board td.chips a { display: inline-flex; align-items: center; gap: .2rem; margin: .1rem .3rem .1rem 0; }
table.board .cnt { font-size: .8rem; font-variant-numeric: tabular-nums; }
.warn-num, .acc-num { font-weight: 650; font-variant-numeric: tabular-nums; }
.warn-num { color: var(--text); border-bottom: 2px solid var(--warn); }
.acc-num { color: var(--accent); }

/* ── 수집: 안 오는 지표 카드 ─────────────────────────────── */
.gap-card { border-left: 4px solid var(--none); }
.gap-card.bad { border-left-color: var(--bad); }
.gap-card.warn { border-left-color: var(--warn); }
.gap-card .moments li { display: flex; flex-wrap: wrap; gap: .4rem; align-items: center; padding: .3rem 0; }

.mx-wrap { overflow-x: auto; margin-bottom: 1rem; }
table.mx-table th.rowh { text-align: left; white-space: normal; min-width: 16rem; background: var(--sunken);
                         position: sticky; left: 0; z-index: 1; }
table.mx-table th.h { text-align: center; font-weight: 500; }
table.mx-table .nm { font-size: .8rem; font-weight: 600; }
td.mx { text-align: center; vertical-align: middle; padding: .5rem .6rem; }
td.mx b { display: block; font-size: 1rem; line-height: 1.1; }
td.mx span { font-size: .7rem; color: var(--muted); }
td.mx-ok b { color: var(--ok); }
td.mx-miss { background: color-mix(in srgb, var(--warn) 14%, transparent); }
td.mx-miss b { color: var(--text); }
td.mx-renamed { background: color-mix(in srgb, var(--bad) 12%, transparent); }
td.mx-fixed b, td.mx-off b { color: var(--faint); }

/* ── 버전 검토 ───────────────────────────────────────────── */
.run-head { display: flex; align-items: center; justify-content: space-between; gap: 1rem;
            flex-wrap: wrap; margin-bottom: 1.1rem; }
.run-facts { display: flex; flex-wrap: wrap; gap: .4rem 1.4rem; font-size: .86rem; color: var(--muted); }
.run-facts b { color: var(--text); font-weight: 600; }
.group .g-head { display: flex; justify-content: space-between; gap: 1rem; align-items: flex-start;
                 margin-bottom: .7rem; }
.group h3 { font-size: 1.05rem; font-weight: 650; letter-spacing: -.015em; }
.group .g-count { font-size: .84rem; color: var(--muted); white-space: nowrap; }
.group .g-count b { font-size: 1.2rem; color: var(--text); }
.group .plan { margin: .7rem 0 .2rem; font-size: .88rem; }
form.decide { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; margin-top: .6rem;
              padding: .55rem .7rem; border-radius: var(--radius-sm); background: var(--sunken); }
form.decide input[name=note] { flex: 1 1 14rem; }
form.mini { gap: .25rem; }
form.mini .btn { padding: .22rem .55rem; font-size: .74rem; }
form.mini input { width: 5.5rem; font-size: .74rem; padding: .22rem .4rem; }
.rv { display: inline-block; padding: .12rem .5rem; border-radius: var(--pill); font-size: .74rem;
      font-weight: 650; white-space: nowrap; }
.rv.rv-open { background: var(--accent-soft); color: var(--accent); }
.rv.rv-needed { background: var(--text); color: var(--bg); }
.rv.rv-not_needed { background: color-mix(in srgb, var(--text) 10%, transparent); color: var(--muted); }
details.items { margin-top: .8rem; }
.why-line { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; margin: .7rem 0 0; }
.why-line .sub { margin-right: .2rem; }
.impact { padding: .14rem .55rem; border-radius: var(--pill); font-size: .76rem;
          background: color-mix(in srgb, var(--critical) 12%, transparent); }
.impact b { font-variant-numeric: tabular-nums; }
.inv-row { display: grid; grid-template-columns: 10rem minmax(0, 1fr); gap: .8rem; align-items: center;
           margin-bottom: .55rem; }
.inv-name { font-size: .84rem; font-weight: 600; }
.inv-name small { margin-left: .4rem; color: var(--faint); font-weight: 400; }
.inv-bar { display: flex; gap: 2px; min-height: 2.4rem; }
.inv { position: relative; min-width: 4.5rem; display: flex; flex-direction: column; justify-content: center;
       padding: .25rem .55rem; border-radius: 6px; font-size: .74rem; line-height: 1.3; overflow: visible; }
.inv b { font-size: .8rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.inv span:not(.tip) { color: inherit; opacity: .85; white-space: nowrap; }
.inv-hit, i.inv-hit { background: color-mix(in srgb, var(--accent) 22%, var(--surface)); color: var(--text);
                      box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--accent) 45%, transparent); }
a.inv-hit:hover { background: color-mix(in srgb, var(--accent) 32%, var(--surface)); }
.inv-clean, i.inv-clean { background: color-mix(in srgb, var(--text) 7%, transparent); color: var(--muted); }
.report-head { margin: 0 0 1rem; }
.report-head h2 { font-size: 1.3rem; font-weight: 650; }

/* ── 드롭다운 ──────────────────────────────────────────── */
details.dd { position: relative; display: inline-block; }
details.dd > summary { list-style: none; cursor: pointer; display: inline-flex; align-items: center; gap: .45rem;
                       padding: .34rem .75rem; border-radius: var(--pill); font-size: .84rem;
                       background: color-mix(in srgb, var(--text) 7%, transparent); }
details.dd > summary::-webkit-details-marker { display: none; }
details.dd > summary::after { content: "⌄"; font-size: .85em; color: var(--muted); transform: translateY(-2px); }
details.dd > summary .lead { color: var(--faint); font-size: .76rem; }
details.dd[open] > summary { background: color-mix(in srgb, var(--text) 12%, transparent); }
details.dd .menu { position: absolute; z-index: 50; top: calc(100% + 6px); left: 0; min-width: 12rem;
                   max-height: 22rem; overflow-y: auto; padding: .35rem; border-radius: var(--radius-sm);
                   background: var(--surface); box-shadow: var(--shadow-up); border: 1px solid var(--hairline); }
details.dd .menu a { display: flex; justify-content: space-between; gap: 1rem; padding: .4rem .6rem;
                     border-radius: 8px; font-size: .84rem; color: var(--muted); white-space: nowrap; }
details.dd .menu a:hover { background: color-mix(in srgb, var(--text) 6%, transparent); color: var(--text); }
details.dd .menu a.on { color: var(--text); font-weight: 600; }
details.dd .menu .num { opacity: .55; font-variant-numeric: tabular-nums; }
.filters { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; margin: 0 0 1.2rem; }
[hidden] { display: none !important; }
button.tool { font: inherit; cursor: pointer; }
.sync { font-size: .75rem; color: var(--muted); font-variant-numeric: tabular-nums; }
.sync.bad { color: var(--bad); font-weight: 600; }
form.search { margin-left: auto; display: flex; }
form.search input { font: inherit; font-size: .82rem; padding: .32rem .6rem; width: 12rem;
  border: 1px solid var(--hairline); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); }
form.search input:focus { outline: 2px solid var(--accent-soft); border-color: var(--accent); }

/* ── 창 ───────────────────────────────────────────────── */
.modal { display: none; position: fixed; inset: 0; z-index: 100; }
.modal:target { display: grid; place-items: center; }
.modal-bg { position: absolute; inset: 0; background: rgba(0, 0, 0, .45); }
.modal-box { position: relative; width: min(52rem, calc(100vw - 2rem)); max-height: calc(100vh - 3rem);
             overflow-y: auto; border-radius: var(--radius); background: var(--surface);
             box-shadow: var(--shadow-up); padding: 1.1rem 1.3rem 1.3rem; }
.modal-head { display: flex; align-items: center; justify-content: space-between; gap: 1rem; margin-bottom: .8rem; }
.modal-head h3 { font-size: 1rem; font-weight: 650; font-family: var(--mono); }
.modal-x { font-size: 1.4rem; line-height: 1; color: var(--muted); padding: .1rem .4rem; border-radius: 8px; }
.modal-x:hover { background: color-mix(in srgb, var(--text) 8%, transparent); color: var(--text); }
.modal-body h4 { margin: 1rem 0 .4rem; font-size: .78rem; color: var(--faint); font-weight: 600; }
.modal-body ul { margin: 0; padding: 0; list-style: none; }
.modal-body li { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; padding: .3rem 0;
                 border-top: 1px solid var(--hairline); }
.modal-body li:first-child { border-top: 0; }

/* ── 탭 ──────────────────────────────────────────────── */
.tabs > input { position: absolute; opacity: 0; pointer-events: none; }
.tabs > label { display: inline-block; padding: .3rem .8rem; margin: 0 .2rem .5rem 0; border-radius: var(--pill);
                font-size: .8rem; color: var(--muted); cursor: pointer;
                background: color-mix(in srgb, var(--text) 6%, transparent); }
.tabs > input:checked + label { background: var(--text); color: var(--bg); font-weight: 600; }
.tabs > input:focus-visible + label { outline: 2px solid var(--accent); }
.tab-pane { display: none; }
.tabs > input:nth-of-type(1):checked ~ .tab-panes > .tab-pane:nth-child(1),
.tabs > input:nth-of-type(2):checked ~ .tab-panes > .tab-pane:nth-child(2),
.tabs > input:nth-of-type(3):checked ~ .tab-panes > .tab-pane:nth-child(3),
.tabs > input:nth-of-type(4):checked ~ .tab-panes > .tab-pane:nth-child(4) { display: block; }

.miss-block { margin-bottom: 1.2rem; }
.miss-h { font-size: .86rem; font-weight: 650; color: var(--muted); margin: 0 0 .5rem; }
/* ── 한 줄 목록 · 줄 전체 클릭 ───────────────────────────
   줄을 누르면 창이 뜹니다. 파란 링크 글씨를 찾아 누르지 않게 합니다. */
table.list td { padding: .6rem 1rem; vertical-align: middle; white-space: nowrap; }
table.list td.rec { white-space: normal; width: 100%; max-width: 0; }
table.list td.rec .mono-s { white-space: normal; overflow-wrap: anywhere; }
table.list .mono-s .sub { display: block; font-size: .74rem; }
table.list tbody tr:not(.grp) { position: relative; cursor: pointer; }
table.list tbody tr:not(.grp):hover { background: color-mix(in srgb, var(--text) 4%, transparent); }
a.rowlink { color: inherit; }
a.rowlink::after { content: ""; position: absolute; inset: 0; }
a.rowlink:focus-visible { outline: none; }
a.rowlink:focus-visible::after { outline: 2px solid var(--accent); outline-offset: -2px; border-radius: 6px; }
table.list .title.one { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
                        margin-top: .05rem; }
.mono-s { font-family: var(--mono); font-size: .8rem; white-space: nowrap; }
tr.grp td { padding: .55rem 1rem .4rem; background: var(--sunken); font-size: .82rem;
            border-top: 1px solid var(--hairline); }
tr.grp td b::before { content: ""; display: inline-block; width: .6rem; height: .6rem; margin-right: .45rem;
                      border-radius: 2px; background: var(--c, var(--none)); }
tr.grp .sub { margin-left: .6rem; }
.twin-set { font-size: .74rem; color: var(--muted); margin-left: .35rem; white-space: nowrap; }
.twin-set .twin { font-family: var(--mono); color: var(--accent); margin-left: .25rem; }
.twin-set .twin:hover { text-decoration: underline; }
tr.grp .grp-go { margin-left: .6rem; color: var(--accent); font-weight: 500;
                 border-bottom: 1px solid var(--accent-soft); }
tr.grp .grp-go:hover { border-bottom-color: var(--accent); }
.ev-head { display: flex; gap: .4rem; align-items: center; margin-bottom: .4rem; }
.ev-title { font-weight: 600; margin-bottom: .2rem; }
.modal-body .line { margin: .7rem 0; }
.modal-body .why-box { margin-top: .6rem; }
.modal-body .why-box h4 { margin-top: 0; }
.ov { display: grid; grid-template-columns: minmax(0, 1.4fr) auto; gap: 1.5rem; align-items: start; }
@container main (max-width: 46rem) { .ov { grid-template-columns: minmax(0, 1fr); } }

.runline { display: flex; align-items: center; gap: .8rem; flex-wrap: wrap; margin: -.4rem 0 1rem; }
.runline form { margin-left: auto; }
.modal-body .group .g-head { margin-bottom: .6rem; }
.modal-body .group h3 { display: none; }
td .impact { display: inline-block; margin: .1rem 0; }

/* ── 화면 안 탭 ─────────────────────────────────────────── */
.pagetabs { display: flex; gap: .2rem; margin: 0 0 1.2rem; border-bottom: 1px solid var(--hairline); }
.pagetabs a { padding: .55rem .9rem; margin-bottom: -1px; font-size: .9rem; color: var(--muted);
              border-bottom: 2px solid transparent; }
.pagetabs a:hover { color: var(--text); }
.pagetabs a.on { color: var(--text); font-weight: 650; border-bottom-color: var(--text); }
.pagetabs .num { margin-left: .3rem; font-size: .78rem; color: var(--faint); font-variant-numeric: tabular-nums; }

/* ── 행렬 칸 링크 ───────────────────────────────────── */
td.mx a { display: block; color: inherit; border-radius: 6px; }
td.mx a:hover { background: color-mix(in srgb, var(--text) 8%, transparent); }

/* ── 좁은 화면 ────────────────────────────────────────────
   내비가 위로 올라가고 표가 **접힙니다.** 가로로 미는 표보다 한 건씩 쌓는
   쪽이 낫습니다. */
@media (max-width: 62rem) {
  :root { --gutter: 1rem; }
  /* 줄 높이를 정해 두지 않으면 min-height: 100vh 를 채우려고 내비 줄까지
     늘어나서, 내용이 짧은 화면은 본문이 가운데로 밀려 내려갑니다. */
  .frame { grid-template-columns: minmax(0, 1fr); grid-template-rows: auto 1fr; }
  .side { position: static; height: auto; flex-direction: row; align-items: center;
          gap: .6rem; padding: .6rem var(--gutter); border-right: 0;
          border-bottom: 1px solid var(--hairline); overflow-x: auto; }
  .side .brand .tagline, .side .foot, .side nav .rule { display: none; }
  .side nav { flex-direction: row; }
  .side nav a { white-space: nowrap; padding: .4rem .6rem; }
  .grid3 { grid-template-columns: minmax(0, 1fr); }
  .stages { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .stage:not(:last-child)::after { display: none; }
  .top h1 { font-size: 1.4rem; }
}
@media (max-width: 48rem) {
  table.fold, table.fold tbody, table.fold tr, table.fold td { display: block; width: auto; }
  table.fold thead, table.fold colgroup { display: none; }
  table.fold tbody tr { border-top: 1px solid var(--hairline); padding: .9rem 1rem; }
  table.fold tbody tr:first-child { border-top: 0; }
  table.fold td { border: 0; padding: .12rem 0; }
  table.fold td[data-label]::before { content: attr(data-label) " "; color: var(--faint);
                                      font-size: .74rem; }
  .meters { grid-template-columns: minmax(0, 1fr) auto; }
  .meters .meter { grid-column: 1 / -1; order: 3; }
}
/* 본문 폭으로 접습니다. 화면이 넓어도 패널이 좁으면 접혀야 합니다. */
@container main (max-width: 60rem) {
  .grid3 { grid-template-columns: minmax(0, 1fr); }
  .stages { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .stage:nth-child(3):not(:last-child)::after { display: none; }
}
@container main (max-width: 44rem) {
  .grid-wide, .grid2 { grid-template-columns: minmax(0, 1fr); }
}
@container main (max-width: 46rem) {
  .stages { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .stage:not(:last-child)::after { display: none; }
  table.fold, table.fold tbody, table.fold tr, table.fold td { display: block; width: auto; }
  table.fold thead, table.fold colgroup { display: none; }
  table.fold tbody tr { border-top: 1px solid var(--hairline); padding: .9rem 1rem; }
  table.fold tbody tr:first-child { border-top: 0; }
  table.fold td { border: 0; padding: .12rem 0; }
  table.fold td[data-label]::before { content: attr(data-label) " "; color: var(--faint);
                                      font-size: .74rem; }
  td.whenbox > span { display: inline; margin-right: .6rem; }
  table.fold td.rec { max-width: none; }
  table.mx-table th.rowh { min-width: 8.5rem; }
  table.mx-table th.rowh .sub, table.mx-table th.rowh .sev { display: none; }
  .inv-row { grid-template-columns: minmax(0, 1fr); gap: .3rem; }
  .meters { grid-template-columns: minmax(0, 1fr) auto; }
  .meters .meter, .meters .seg { grid-column: 1 / -1; order: 3; }
  .pick { flex-direction: column; align-items: flex-start; gap: .3rem; }
  .pick.exports { flex-direction: row; flex-wrap: wrap; }
}
.panel:has(> table.matrix), .panel .matrix-wrap { overflow-x: auto; }
@media (prefers-reduced-motion: reduce) {
  * { transition: none !important; }
  a.kpi:hover { transform: none; }
}

/* ── 인쇄 ────────────────────────────────────────────────
   종이에는 내비도 그림자도 없습니다. 색은 밝은 쪽으로 고정합니다 — 어두운
   화면에서 인쇄를 눌러도 검은 종이가 나오면 안 됩니다. */
@media print {
  :root { color-scheme: light; --bg: #fff; --surface: #fff; --sunken: #f4f4f6;
          --text: #000; --muted: #333; --faint: #555; --hairline: #bbb; --axis: #777;
          --shadow: none; --shadow-up: none; --accent: #0050a8;
          --low: #8e8e93; --info: #c7c7cc; --none: #d1d1d6; }
  body { font-size: 10.5pt; }
  .frame { display: block; }
  .side, .tools .tool, .toolbar, .no-print, form { display: none !important; }
  .main { padding: 0; }
  main { max-width: none; }
  .panel, .kpi, .callout, .nothing { box-shadow: none; border: 1px solid var(--hairline);
                                     break-inside: avoid; }
  section.block { break-inside: auto; padding-bottom: 1rem; }
  tr, .why-box { break-inside: avoid; }
  thead { display: table-header-group; }
  * { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  .tip { display: none !important; }
  a { text-decoration: none; }
}
@page { margin: 14mm 12mm; }
"""
