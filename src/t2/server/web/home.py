"""요약 — 전체 현황 한 장. 숫자와 그림만 둡니다."""

from __future__ import annotations

from datetime import timedelta
from html import escape

from . import kit
from .context import Ctx
from .kit import SEVERITIES


def render(ctx: Ctx, *, span: str = "24h", auto: int | None = None, here: str = "./",
           verdict: str | None = None) -> str:
    body = [
        _kpis(ctx),
        '<div class="grid-wide" style="margin-bottom:1rem">',
        _severity(ctx, verdict, span),
        _review(ctx),
        "</div>",
        '<div class="grid-wide">',
        _timeline(ctx, span),
        _recent(ctx),
        "</div>",
    ]
    if not ctx.hosts:
        body.insert(1, kit.callout("info", "수신된 데이터 없음", "", href="collect", go="수집 설정"))
    return kit.shell(active="home", title="요약", lede="", body="\n".join(body),
                     now=ctx.now, nav=ctx.nav, auto=auto, here=here)


def _live(ctx: Ctx, last_at: str) -> bool:
    d = kit.since(last_at, ctx.now)
    return d is not None and d < timedelta(minutes=10)


def open_groups(ctx: Ctx) -> int:
    """미검토 판 수. 버전 검토는 판 단위로 정합니다."""
    return len({(r["component"], r["installed"]) for r in ctx.active if r["state"] == "open"})


def _kpis(ctx: Ctx) -> str:
    w = ctx.watch
    total = len(ctx.episodes) + len(ctx.findings)
    feeds = w.metric_feeds
    bad_feeds = sum(1 for m in feeds if m.state in {"down", "late"})
    groups = open_groups(ctx)
    return kit.tiles(
        # 급한 것과 전체를 **한 칸에** 적습니다. 왼쪽 배지는 급한 것만 세는데
        # 여기서 전체만 보이면, 둘을 나란히 본 사람이 하나를 틀렸다고 읽습니다.
        kit.tile("감지", kit.n(total), f"심각·높음 {kit.n(ctx.hot)}건" if ctx.hot else "",
                 unit="건", tone="bad" if ctx.hot else ("warn" if total else ""), href="detect"),
        kit.tile("수집 이상", f"{bad_feeds}/{len(feeds)}", tone="bad" if bad_feeds else "", href="collect"),
        kit.tile("패치 미검토", kit.n(groups), unit="개 판", tone="accent" if groups else "",
                 href="review?state=open"),
        kit.tile("호스트", kit.n(len(ctx.hosts)), unit="대", href="hosts"),
    )


def _verdict_of(x) -> str:
    if hasattr(x, "verdict"):
        return x.verdict
    return "known" if x.status == "verified" else "possible"


def _severity(ctx: Ctx, verdict: str | None = None, span: str = "24h") -> str:
    """심각도. 조각에 마우스를 올리면 대상과 오류가 나옵니다.

    기본은 Known 과 Possible 을 같이 셉니다. Possible 은 초안 레코드라도 실제로
    맞은 것이라 숨기면 놓칩니다. Known 만 보려면 고릅니다.
    """
    titles = ctx.hub.titles()
    everything = [*ctx.episodes, *ctx.findings]
    verdict = verdict if verdict in {"known", "possible"} else None
    pool = [x for x in everything if not verdict or _verdict_of(x) == verdict]
    span_q = None if span == "24h" else span
    toggle = kit.chips("", [
        ("전체", kit.link("./", span=span_q), verdict is None, None),
        ("Known", kit.link("./", v="known", span=span_q), verdict == "known",
         sum(1 for x in everything if _verdict_of(x) == "known")),
        ("Possible", kit.link("./", v="possible", span=span_q), verdict == "possible",
         sum(1 for x in everything if _verdict_of(x) == "possible")),
    ])
    items: dict[str, list[str]] = {s: [] for s in SEVERITIES}
    for x in sorted(pool, key=lambda x: x.host):
        sev = x.severity if x.severity in items else "info"
        name = titles.get(x.record_id, "")
        name = name if len(name) <= 30 else name[:29] + "…"
        items[sev].append(f"{x.host} · {x.record_id} {name}")
    parts = [
        kit.Part(f"sev-{s}", kit.sev_label(s), len(items[s]), kit.link("detect", severity=s, verdict=verdict),
                 tuple(items[s]))
        for s in SEVERITIES
    ]
    head = f'<div style="margin:-.3rem 0 .8rem">{toggle}</div>'
    if not any(p.value for p in parts):
        return kit.card(head + kit.nothing("감지 안됨", f"레코드 {kit.n(ctx.hub.record_count)}건과 대조"), title="심각도")
    return kit.card(
        head + kit.segbar(parts, tall=True, name="심각도") + kit.legend(parts, zeros=False, counts=False),
        title="심각도",
    )


def _review(ctx: Ctx) -> str:
    """패치 검토 현황. **판 단위**입니다. 판 안에 미검토가 하나라도 있으면 미검토."""
    states: dict[tuple[str, str], str] = {}
    for r in ctx.active:
        k = (r["component"], r["installed"])
        if r["state"] == "open":
            states[k] = "open"
        elif states.get(k) != "open":
            states[k] = "needed" if "needed" in (r["state"], states.get(k)) else r["state"]
    if not states:
        return kit.card(kit.nothing("해당 없음"), title="패치 검토")

    def names(state):
        return tuple(f"{c} {v}" for (c, v), s in sorted(states.items()) if s == state)

    parts = [
        kit.Part("rv-open", "미검토", len(names("open")), "review?state=open", names("open")),
        kit.Part("rv-needed", "패치 필요", len(names("needed")), "review?state=needed", names("needed")),
        kit.Part("rv-not_needed", "불필요", len(names("not_needed")), "review?state=not_needed", names("not_needed")),
    ]
    run = ctx.runs[0] if ctx.runs else None
    when = f'<p class="more-note">마지막 점검 {escape(kit.short(run["at"], ctx.now))}</p>' if run else ""
    return kit.card(kit.segbar(parts, tall=True, name="패치 검토") + kit.legend(parts, counts=False) + when,
                    title="패치 검토 (판 단위)")


def _timeline(ctx: Ctx, span: str) -> str:
    now = ctx.now
    days = span == "7d"
    count = 7 if days else 24
    step = timedelta(days=1) if days else timedelta(hours=1)
    base = now.replace(minute=0, second=0, microsecond=0)
    if days:
        base = base.replace(hour=0)
    starts = [base - step * (count - 1 - i) for i in range(count)]
    end = starts[-1] + step
    buckets = [{s: 0 for s in SEVERITIES} for _ in starts]
    for at, sev, _host in ctx.hub.store.hits_over_time():
        when = kit.parse(at)
        if when is None:
            continue
        when = kit.at_zone(when, now) if when.tzinfo else when.replace(tzinfo=now.tzinfo)
        if when < starts[0] or when >= end:
            continue
        index = int((when - starts[0]) / step)
        if 0 <= index < count:
            buckets[index][sev if sev in SEVERITIES else "info"] += 1
    cols = []
    for i, (start, b) in enumerate(zip(starts, buckets, strict=True)):
        if days:
            label = title = start.strftime("%m-%d")
        else:
            label = start.strftime("%H시") if i % 3 == 0 else ""
            title = start.strftime("%m-%d %H시")
        cols.append(kit.Column(label, title, [kit.Part(f"sev-{s}", kit.sev_label(s), b[s]) for s in SEVERITIES]))
    switch = kit.chips("", [("24시간", "./?span=24h", not days, None), ("7일", "./?span=7d", days, None)])
    legend = kit.legend([kit.Part(f"sev-{s}", kit.sev_label(s), sum(b[s] for b in buckets)) for s in SEVERITIES])
    return kit.card(
        f'<div class="no-print" style="margin:-.3rem 0 .7rem">{switch}</div>'
        + f'<div class="day">{kit.columns(cols, name="감지 추이")}</div>' + legend,
        title="감지 추이",
    )


SHOW = 5
"""첫 화면에 늘어놓을 묶음 수. 더 보려면 감지 화면입니다."""


def _recent(ctx: Ctx) -> str:
    """**최근에 난 일** 몇 건. 낱건이 아니라 묶음입니다.

    예전에는 제일 최근 감지 여섯 줄이었습니다. 한 장애가 열 줄로 나는
    바람에 그 여섯 줄이 전부 같은 일이었고, 그 앞에 난 다른 장애는 첫
    화면에 아예 안 올라왔습니다.

    묶는 규칙은 감지 화면과 **같은 것**을 씁니다. 두 화면이 다르게 묶으면
    둘 중 하나가 틀린 겁니다.
    """
    from .detect import bursts

    groups = bursts(list(ctx.episodes), list(ctx.findings))
    if not groups:
        return ""
    titles = ctx.hub.titles()
    groups.sort(key=lambda g: max((x.last_at or "") for x in g), reverse=True)
    rows = []
    for group in groups[:SHOW]:
        head = sorted(group, key=lambda x: kit.sev_rank(x.severity))[0]
        last = max((x.last_at or "") for x in group)
        state = ('<span class="live">진행중</span>' if _live(ctx, last)
                 else f'<span class="quiet">{escape(kit.ago(last, ctx.now))}</span>')
        more = (f'<span class="sub"> 외 {len(group) - 1}건</span>' if len(group) > 1 else "")
        rows.append(
            f'<li><a href="{escape(kit.link("detect", host=head.host))}">'
            f'{kit.sev_chip(head.severity)}<span class="r-main">'
            f'<b class="id">{escape(head.record_id)}</b>{more}'
            f'<span class="sub">{escape(titles.get(head.record_id, ""))}</span></span>'
            f'<span class="r-side"><span class="mono">{escape(head.host)}</span>{state}</span></a></li>'
        )
    return kit.card(f'<ul class="recent">{"".join(rows)}</ul>', title="최근에 난 일")
