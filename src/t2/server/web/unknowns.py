"""감지 화면의 **미분류** 칸. 어느 레코드에도 안 걸렸지만 오류 신호가 있던 줄.

원문은 없습니다. 서버가 가린 모양만 들고 있습니다(`t2.unknown.shape_of`).

    레코드 없는 번호   팩이 아는 줄 모양인데 그 번호의 레코드가 없음(Xid 999)
    처음 보는 오류     보낸 쪽이 err 이상으로 찍었고 이 호스트에서 늘 나던 모양이 아님
    실패라고 적힌 줄   등급은 낮거나 없는데 팩이 정한 실패 낱말이 있음. 뒤에 세웁니다
    평소에도 나는 오류 위 둘과 같은데 지난 7일 중 3일 이상 나옴. 접어 둡니다

버튼이 없습니다. 감지 화면과 같은 이유입니다 — 누르는 순간 T2 가 소유하는 상태가
생깁니다. 레코드를 만들면 이미 쌓인 줄도 다시 대 보고 여기서 뺍니다(`Hub.unknowns`).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from html import escape

from ...unknown import ROUTINE_DAYS, ROUTINE_WINDOW_DAYS, Seen, level_name
from . import kit

SHOW = 100
"""한 갈래에 그리는 줄 수 상한. 넘으면 넘었다고 적습니다."""

CSS = (
    ".unk tbody tr { cursor: default; } .unk .tags { display: inline-flex; gap: .3rem; margin-left: .4rem; } "
    ".unk .rec .mono-s { display: block; }"
)


def together(seen: list[Seen], episodes: list, window: timedelta) -> list[Seen]:
    """같은 호스트에서 **같은 시간대에 난 레코드**를 붙입니다.

    미분류 줄이 아는 장애 바로 앞뒤에 났다면, 그 장애의 앞단이거나 곁가지일 수
    있습니다. 그런 줄부터 보라고 표시합니다. 간격은 감지 화면의 "같이 난 것" 과 같습니다.
    """
    out = []
    for s in seen:
        start, end = kit.parse(s.first_at), kit.parse(s.last_at)
        hits: list[str] = []
        if start is not None and end is not None:
            for e in episodes:
                if e.host != s.host:
                    continue
                a, b = kit.parse(e.first_at), kit.parse(e.last_at)
                if a is None or b is None:
                    continue
                try:
                    near = a <= end + window and b >= start - window
                except TypeError:  # 한쪽만 시간대가 있으면 견주지 않습니다
                    continue
                if near and e.record_id not in hits:
                    hits.append(e.record_id)
        out.append(replace(s, together=hits))
    return out


def shown(seen: list[Seen], view) -> list[Seen]:
    """감지 화면의 좁히기를 따릅니다.

    호스트·검색은 그대로 겁니다. 팩·심각도·Known/Possible 로 좁혔으면 미분류는
    안 보입니다 — 미분류에는 팩도 심각도도 없습니다.
    """
    if view.pack or view.severity or (view.verdict and view.verdict != "unknown"):
        return []
    out = [s for s in seen if not view.host or s.host == view.host]
    if view.q:
        q = view.q.casefold()
        out = [s for s in out if q in f"{s.host} {s.source} {s.family} {s.code} {s.shape}".casefold()]
    return out


def count(seen: list[Seen]) -> int:
    """판정 칩에 붙이는 수. 평소에도 나는 오류는 안 셉니다."""
    return sum(1 for s in seen if not s.routine)


def section(seen: list[Seen], now: datetime) -> str:
    if not seen:
        return ""
    # 레코드 없는 번호 → 같은 시간대에 장애가 있던 것 → 등급 오류 → 실패라고 적힌 줄.
    # 같은 자리 안에서는 최근 것이 위.
    fresh = sorted((s for s in seen if not s.routine), key=lambda s: s.last_at, reverse=True)
    fresh = sorted(fresh, key=lambda s: (s.kind != "family", not s.together, s.kind == "wording"))
    usual = sorted((s for s in seen if s.routine), key=lambda s: s.last_at, reverse=True)

    families = sum(1 for s in fresh if s.kind == "family")
    worded = sum(1 for s in fresh if s.kind == "wording")
    first_seen = len(fresh) - families - worded
    summary = " · ".join(x for x in [
        f"레코드 없는 번호 {kit.n(families)}" if families else "",
        f"처음 보는 오류 {kit.n(first_seen)}" if first_seen else "",
        f"실패라고 적힌 줄 {kit.n(worded)}" if worded else "",
        f"평소에도 나는 오류 {kit.n(len(usual))}" if usual else "",
    ] if x)
    parts = [f'<p class="sub">{escape(summary)}</p>']
    if fresh:
        parts.append(_table(fresh, now))
    else:
        parts.append(kit.nothing("새 미분류 없음", "평소에도 나는 오류만 있습니다."))
    if usual:
        parts.append(
            f'<details class="asdata"><summary>평소에도 나는 오류 {kit.n(len(usual))} · '
            f'지난 {ROUTINE_WINDOW_DAYS}일 중 {ROUTINE_DAYS}일 이상</summary>{_table(usual, now)}</details>'
        )
    return f"<style>{CSS}</style>" + kit.section("미분류", body="".join(parts), anchor="unknown")


def _table(seen: list[Seen], now: datetime) -> str:
    rows = [_row(s, now) for s in seen[:SHOW]]
    more = ""
    if len(seen) > SHOW:
        more = f'<p class="sub">상위 {SHOW}건만 표시 · 전체 {kit.n(len(seen))}건</p>'
    return (
        '<div class="panel flush unk"><table class="list"><thead><tr>'
        "<th>갈래</th><th>모양</th><th>호스트</th><th>처음</th><th>마지막</th>"
        '<th class="num">건수</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>{more}"
    )


def _row(s: Seen, now: datetime) -> str:
    if s.kind == "family":
        kind = "레코드 없는 번호"
        name = f"{s.family} {s.code}".strip()
    elif s.routine:
        kind = "평소에도 나는 오류"
        name = level_name(s.level) or ("등급 없음" if s.kind == "wording" else "오류")
    elif s.kind == "wording":
        kind = "실패라고 적힌 줄"
        name = level_name(s.level) or "등급 없음"
    else:
        kind = "처음 보는 오류"
        name = level_name(s.level) or "오류"
    tags = []
    if s.repeated:
        tags.append(f'<span class="tag flag">하루 {kit.n(s.today)}회</span>')
    if s.together:
        shown_ids = ", ".join(s.together[:3]) + (f" 외 {len(s.together) - 3}" if len(s.together) > 3 else "")
        tags.append(f'<span class="tag new">같은 시간대 {escape(shown_ids)}</span>')
    if s.days > 1:
        tags.append(f'<span class="tag">{ROUTINE_WINDOW_DAYS}일 중 {s.days}일</span>')
    tag_html = f'<span class="tags">{"".join(tags)}</span>' if tags else ""
    return (
        f'<tr data-search="{escape(s.host + " " + s.shape)}">'
        f'<td data-label="갈래"><span class="tag">{escape(kind)}</span></td>'
        f'<td class="rec"><span class="id">{escape(name)}</span>{tag_html}'
        f'<span class="mono-s">{escape(s.shape)}</span></td>'
        f'<td data-label="호스트" class="mono-s">{escape(s.host)}<span class="sub">{escape(s.source)}</span></td>'
        f'<td data-label="처음" class="when">{escape(kit.short(s.first_at, now))}</td>'
        f'<td data-label="마지막" class="when">{escape(kit.short(s.last_at, now))}</td>'
        f'<td data-label="건수" class="num hits">{kit.n(s.count)}</td>'
        "</tr>"
    )
