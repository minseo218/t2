"""호스트 — 한 줄에 한 대. 수집 · 감지 · 버전 검토 상태를 옆으로 세웁니다."""

from __future__ import annotations

from html import escape

from . import kit
from .context import Ctx

ORDER = {"down": 0, "late": 1, "partial": 2, "never": 3, "ok": 4}


def render(ctx: Ctx, *, auto: int | None = None, here: str = "hosts") -> str:
    w = ctx.watch
    hits: dict[str, dict[str, int]] = {}
    for x in [*ctx.episodes, *ctx.findings]:
        hits.setdefault(x.host, {}).setdefault(x.severity, 0)
        hits[x.host][x.severity] += 1
    # 버전 검토는 **판 단위**로 셉니다. 호스트 한 대에 CVE 60건이 걸려도
    # 정할 것은 "드라이버를 올릴지" 하나입니다.
    groups: dict[str, set[tuple[str, str]]] = {}
    for r in ctx.active:
        if r["state"] == "open":
            for h in r["hosts"]:
                groups.setdefault(h, set()).add((r["component"], r["installed"]))

    def worst(name):
        return min((kit.sev_rank(s) for s in hits.get(name, {})), default=9)

    bad = sum(1 for h in w.hosts if hits.get(h.name) or (h.metrics and h.worst in {"down", "late"}))
    body = [kit.tiles(
        kit.tile("호스트", kit.n(len(w.hosts)), unit="대"),
        kit.tile("이상", kit.n(bad), unit="대", tone="bad" if bad else ""),
        kit.tile("수집 중단·지연", kit.n(sum(1 for h in w.hosts if h.metrics and h.worst in {"down", "late"})),
                 unit="대", tone="bad" if any(h.metrics and h.worst in {"down", "late"} for h in w.hosts) else ""),
        kit.tile("버전 정보 없음", kit.n(sum(1 for h in w.hosts if h.standing == "never")), unit="대",
                 tone="warn" if any(h.standing == "never" for h in w.hosts) else ""),
    )]
    if not w.hosts:
        body.append(kit.nothing("등록된 호스트 없음", "로그·지표·버전 정보 중 하나가 들어오면 그 이름으로 생깁니다."))
        return _shell(ctx, body, auto, here)

    body.append(board(ctx))
    return _shell(ctx, body, auto, here)


def _shell(ctx, body, auto, here) -> str:
    return kit.shell(active="hosts", title="호스트", lede="", body="\n".join(body),
                     now=ctx.now, nav=ctx.nav, auto=auto, here=here)


def board(ctx: Ctx) -> str:
    """상태판 표. 보고서도 같은 표를 씁니다."""
    w = ctx.watch
    hits: dict[str, dict[str, int]] = {}
    for x in [*ctx.episodes, *ctx.findings]:
        hits.setdefault(x.host, {}).setdefault(x.severity, 0)
        hits[x.host][x.severity] += 1
    groups: dict[str, set[tuple[str, str]]] = {}
    for r in ctx.active:
        if r["state"] == "open":
            for h in r["hosts"]:
                groups.setdefault(h, set()).add((r["component"], r["installed"]))

    def worst(name):
        return min((kit.sev_rank(s) for s in hits.get(name, {})), default=9)

    if not w.hosts:
        return ""
    rows = []
    for h in sorted(w.hosts, key=lambda h: (worst(h.name), ORDER.get(h.worst, 5) if h.metrics else 6, h.name)):
        if h.standing == "never":
            standing = kit.feed_dot("never", "없음")
        elif h.standing == "late":
            standing = kit.feed_dot("late", kit.ago(h.standing_at, ctx.now))
        else:
            standing = kit.feed_dot("ok", kit.ago(h.standing_at, ctx.now))
        if h.metrics:
            m = sorted(h.metrics, key=lambda m: ORDER.get(m.state, 5))[0]
            metric = kit.feed_dot(m.state) + (
                f'<div class="mini">{kit.strip(m.history[-24:], name=h.name + " 12시간")}</div>' if m.history else "")
        else:
            metric = '<span class="sub">없음</span>'
        if h.lines:
            last = max(h.lines, key=lambda x: x.last_at)
            d = kit.since(last.last_at, ctx.now)
            state = "quiet" if d is not None and d.total_seconds() < 3600 else "idle"
            lines = kit.feed_dot(state, kit.ago(last.last_at, ctx.now)) + f'<div class="sub">{kit.n(sum(x.lines for x in h.lines))}줄</div>'
        else:
            lines = '<span class="sub">없음</span>'
        sev = hits.get(h.name, {})
        chips = " ".join(
            f'<a href="{escape(kit.link("detect", host=h.name, severity=s))}">{kit.sev_chip(s)}<b class="cnt">{sev[s]}</b></a>'
            for s in kit.SEVERITIES if sev.get(s)
        ) or '<span class="sub">없음</span>'
        blind = len(w.blind.get(h.name, ()))
        blind_txt = f'<a class="warn-num" href="collect#gaps">{blind}</a>' if blind else '<span class="sub">0</span>'
        op = len(groups.get(h.name, ()))
        op_txt = (f'<a class="acc-num" href="{escape(kit.link("review", state="open", host=h.name))}">{op}</a>'
                  if op else '<span class="sub">0</span>')
        rows.append(
            "<tr>"
            f'<td data-label="호스트"><a class="host-link" href="{escape(kit.link("detect", host=h.name))}">{escape(h.name)}</a></td>'
            f'<td data-label="지표">{metric}</td>'
            f'<td data-label="로그">{lines}</td>'
            f'<td data-label="버전 정보">{standing}</td>'
            f'<td data-label="감지" class="chips">{chips}</td>'
            f'<td data-label="감지 불가" class="num">{blind_txt}</td>'
            f'<td data-label="미검토 판" class="num">{op_txt}</td>'
            "</tr>"
        )
    return (
        '<div class="panel flush"><table class="fold board"><thead><tr>'
        "<th>호스트</th><th>지표</th><th>로그</th><th>버전 정보</th>"
        '<th>감지</th><th class="num">감지 불가</th><th class="num">미검토 판</th>'
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )
