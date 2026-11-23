"""개요 — 지금 괜찮은가, 무엇부터 봐야 하나, T2 가 무엇을 하고 있나.

**T2 가 하는 일을 숫자로 보여줍니다.** 처음 보는 사람은 "받는다 → 가린다 →
대조한다 → 판정한다 → 조치를 낸다" 를 읽고, 운영하는 사람은 같은 자리에서
지금 숫자를 읽습니다. 설명과 상태가 같은 줄입니다.
"""

from __future__ import annotations

from datetime import timedelta
from html import escape

from ...models import Axis
from . import kit
from .context import Ctx
from .kit import SEVERITIES


def render(ctx: Ctx, *, span: str = "24h", auto: int | None = None, here: str = "./") -> str:
    hub, w = ctx.hub, ctx.watch
    body = [
        _purpose(ctx),
        _kpis(ctx),
        '<div class="grid-wide" style="margin-bottom:1.4rem">',
        _todo(ctx),
        '<div class="stack-gap">',
        _severity(ctx),
        _review(ctx),
        "</div>",
        "</div>",
        _board(ctx),
        '<div class="grid-wide">',
        _timeline(ctx, span),
        '<div class="stack-gap">',
        _recent(ctx),
        _coverage(ctx),
        "</div>",
        "</div>",
        '<p class="note">T2 는 이상 탐지 도구가 아닙니다. 수신한 로그·지표·버전을 '
        "<strong>알려진 문제 레코드</strong>와 대조해 근거와 조치를 제시합니다. "
        "판정은 규칙 기반(LLM 미사용)이며, 종료 여부 대신 마지막 수신 시각을 표시합니다.</p>",
    ]
    del hub, w
    kit.CLOCK.set(ctx.now)
    return kit.shell(
        active="home",
        title="개요",
        lede="알려진 문제(Known Issue) 대조 현황 · 수집 → 감지 → 버전 검토 순으로 확인합니다.",
        body="\n".join(body),
        now=ctx.now,
        nav=ctx.nav,
        auto=auto,
        here=here,
    )


# ── T2 가 하는 일 ────────────────────────────────────────────


def _purpose(ctx: Ctx) -> str:
    hub, w = ctx.hub, ctx.watch
    feeds = w.metric_feeds
    line_sources = sorted({x.source for h in w.hosts for x in h.lines})
    axes = {"signature": 0, "metric": 0, "version": 0}
    for r in hub.records:
        for a in r.decided_by:
            axes[a.value] = axes.get(a.value, 0) + 1
    known = sum(1 for x in [*ctx.episodes, *ctx.findings] if getattr(x, "verdict", None) == "known"
                or (not hasattr(x, "verdict") and x.status == "verified"))
    possible = len(ctx.episodes) + len(ctx.findings) - known
    with_action = sum(1 for r in hub.records if r.workaround)
    open_items = sum(1 for r in ctx.active if r["state"] == "open")
    bad_feeds = sum(1 for m in feeds if m.state in {"down", "late", "partial"})
    stages = [
        ("1", "수집", "collect",
         f"호스트 {kit.n(len(ctx.hosts))}대 · 줄 소스 {kit.n(len(line_sources))} · 지표 {kit.n(len(feeds))}길",
         f"이상 {bad_feeds}길" if bad_feeds else "대상 서버 설치 없음", "bad" if bad_feeds else ""),
        ("2", "마스킹", "settings?tab=packs",
         f"마스크 {kit.n(len(hub.masks))}개",
         "PCI 주소·UUID 등 장비별 값 마스킹", ""),
        ("3", "대조", "settings?tab=records",
         f"레코드 {kit.n(hub.record_count)}건",
         f"로그 {kit.n(axes['signature'])} · 지표 {kit.n(axes['metric'])} · 버전 {kit.n(axes['version'])}", ""),
        ("4", "판정", "detect",
         f"아는 문제 {kit.n(known)} · 가능성 {kit.n(possible)}",
         "규칙 기반 · LLM 미사용", "bad" if ctx.hot else ""),
        ("5", "조치", "review",
         f"검토 미확인 {kit.n(open_items)}건",
         f"조치가 적힌 레코드 {kit.n(with_action)}건", "accent" if open_items else ""),
    ]
    cells = "".join(
        f'<a class="stage {tone}" href="{escape(href)}"><span class="no">{no}</span>'
        f'<span class="verb">{escape(verb)}</span><span class="fig">{escape(fig)}</span>'
        f'<span class="sub">{escape(sub)}</span></a>'
        for no, verb, href, fig, sub, tone in stages
    )
    return (
        '<section class="block purpose"><div class="sect"><h2>T2 가 하는 일</h2>'
        '<span class="say">대상 서버에 에이전트 없이 수신한 데이터만 대조</span></div>'
        f'<div class="stages">{cells}</div></section>'
    )


# ── 지금 볼 것 ──────────────────────────────────────────────


def _todo(ctx: Ctx) -> str:
    """규칙으로 고른 순서. **수집이 맨 위입니다** — 수집이 끊기면 아래 숫자가
    전부 믿을 수 없는 숫자가 됩니다."""
    w = ctx.watch
    items: list[str] = []
    down = [m for m in w.metric_feeds if m.state in {"down", "late"}]
    if down:
        where = ", ".join(sorted({f"{m.host}·{m.source}" for m in down}))
        items.append(_row("bad", f"지표 수집 끊김·지연 {len(down)}건",
                                 f"{escape(where)} · 끊긴 동안 데이터 없음",
                                 href="collect#feeds", go="수집 보기"))
    if w.blind_records:
        items.append(_row(
            "warn", f"감지 불가 레코드 {len(w.blind_records)}건",
            "필요한 지표가 들어오지 않아 해당 레코드는 감지되지 않습니다.",
            href="collect#gaps", go="왜 안 오는지 · 켜는 법"))
    live = [e for e in ctx.episodes if e.severity in {"critical", "high"}
            and (kit.since(e.last_at, ctx.now) or timedelta(days=9)) < timedelta(minutes=10)]
    if live:
        first = live[0]
        items.append(_row(
            "bad", f"심각·높음 진행중 {len(live)}건",
            f"{escape(first.record_id)} · {escape(first.host)} 외",
            href="detect?severity=" + first.severity, go="감지 보기"))
    elif ctx.hot:
        items.append(_row("warn", f"심각·높음 {ctx.hot}건",
                                 "최근 10분 신규 없음 · 종료 여부는 알 수 없음",
                                 href="detect", go="감지 보기"))
    new = [r for r in ctx.active if r["state"] == "open" and ctx.is_new(r)]
    opened = [r for r in ctx.active if r["state"] == "open"]
    if new:
        items.append(_row("info", f"버전 검토 신규 {len(new)}건",
                                 "팩 갱신 또는 호스트 버전 변경",
                                 href="review?state=open", go="검토하기"))
    elif opened:
        items.append(_row("info", f"버전 검토 미확인 {len(opened)}건",
                                 "패치 여부 결정 필요",
                                 href="review?state=open", go="검토하기"))
    never = [h.name for h in w.hosts if h.standing == "never"]
    if never:
        items.append(_row(
            "warn", f"상시 사실 없는 호스트 {len(never)}대",
            f"{escape(', '.join(never[:6]))}{' 외' if len(never) > 6 else ''} · 버전 기반 대조 불가",
            href="collect#feeds", go="올리는 법"))
    if not ctx.hosts:
        return kit.card(kit.nothing(
            "수신된 데이터 없음",
            "로그·지표·상시 사실 모두 미수신. 아래 중 하나부터 연결하세요.",
            extra=kit.code(
                "# 하루 한 번: 버전·하드웨어\n"
                "t2 collect --standing --out /tmp/standing.yaml && curl -sfT /tmp/standing.yaml http://t2:8420/standing/$(hostname)\n\n"
                "# 상시: 커널 로그\n"
                "journalctl -k -f -o short-iso | t2 send --server http://t2:8420 --host $(hostname) --source dmesg\n\n"
                "# 지표: T2 서버가 exporter 수집\n"
                "t2 serve --bind 0.0.0.0 --scrape /etc/t2/scrape-targets.yaml")), title="지금 볼 것")
    if not items:
        items.append(_row("ok", "확인할 항목 없음",
                                 f"레코드 {kit.n(ctx.hub.record_count)}건 대조 중 · 수집 이상과 미확인 항목 없음"))
    return kit.card(f'<ol class="todo">{"".join(items[:6])}</ol>', title="지금 볼 것",
                    say="우선순위순 · 수집 이상이 가장 먼저")


def _row(tone: str, title: str, body: str = "", *, href: str | None = None, go: str = "") -> str:
    """지금 볼 것 한 줄. 색 띠 + 제목 + 한 줄 설명 + 가는 곳."""
    more = f'<a class="go" href="{escape(href)}">{escape(go)} →</a>' if href and go else ""
    return (
        f'<li class="todo-{escape(tone)}"><div class="t-main"><strong>{escape(title)}</strong>'
        f'<span class="sub">{body}</span></div>{more}</li>'
    )


def _board(ctx: Ctx) -> str:
    """호스트 상태판. **한 줄에 한 대**, 동선의 네 칸이 옆으로 섭니다.

    어느 장비가 어느 단계에서 막혔는지가 한 장에 보입니다 — 수집이 끊긴
    장비, 걸린 게 있는 장비, 판이 오래된 장비가 서로 다른 장비인지 같은
    장비인지.
    """
    w = ctx.watch
    if not w.hosts:
        return ""
    hits: dict[str, dict[str, int]] = {}
    for x in [*ctx.episodes, *ctx.findings]:
        hits.setdefault(x.host, {}).setdefault(x.severity, 0)
        hits[x.host][x.severity] += 1
    opened: dict[str, int] = {}
    for r in ctx.active:
        if r["state"] == "open":
            for h in r["hosts"]:
                opened[h] = opened.get(h, 0) + 1

    def worst(name):
        sev = hits.get(name, {})
        return min((kit.sev_rank(s) for s in sev), default=9)

    order = {"down": 0, "late": 1, "partial": 2, "never": 3, "ok": 4}
    rows = []
    for h in sorted(w.hosts, key=lambda h: (worst(h.name), order.get(h.worst, 5) if h.metrics else 6, h.name)):
        if h.standing == "never":
            standing = kit.feed_dot("never", "없음")
        elif h.standing == "late":
            standing = kit.feed_dot("late", kit.ago(h.standing_at, ctx.now))
        else:
            standing = kit.feed_dot("ok", kit.ago(h.standing_at, ctx.now))
        if h.metrics:
            m = sorted(h.metrics, key=lambda m: order.get(m.state, 5))[0]
            metric = (f'{kit.feed_dot(m.state)}'
                      + (f'<div class="mini">{kit.strip(m.history[-24:], name=h.name + " 12시간")}</div>' if m.history else ""))
        else:
            metric = '<span class="sub">길 없음</span>'
        if h.lines:
            last = max(h.lines, key=lambda x: x.last_at)
            d = kit.since(last.last_at, ctx.now)
            state = "quiet" if d is not None and d.total_seconds() < 3600 else "idle"
            lines = kit.feed_dot(state, kit.ago(last.last_at, ctx.now)) + f'<div class="sub">{kit.n(sum(x.lines for x in h.lines))}줄</div>'
        else:
            lines = '<span class="sub">없음</span>'
        sev = hits.get(h.name, {})
        if sev:
            chips = " ".join(
                f'<a href="{escape(kit.link("detect", host=h.name, severity=s))}">{kit.sev_chip(s)}<b class="cnt">{sev[s]}</b></a>'
                for s in kit.SEVERITIES if sev.get(s)
            )
        else:
            chips = '<span class="sub">감지 안됨</span>'
        blind = len(w.blind.get(h.name, ()))
        blind_txt = f'<a class="warn-num" href="collect#gaps">{blind}건</a>' if blind else '<span class="sub">0</span>'
        op = opened.get(h.name, 0)
        op_txt = f'<a class="acc-num" href="{escape(kit.link("review", state="open", host=h.name))}">{op}건</a>' if op else '<span class="sub">0</span>'
        rows.append(
            "<tr>"
            f'<td data-label="호스트"><a class="host-link" href="{escape(kit.link("detect", host=h.name))}">{escape(h.name)}</a></td>'
            f'<td data-label="① 지표">{metric}</td>'
            f'<td data-label="① 줄">{lines}</td>'
            f'<td data-label="① 버전">{standing}</td>'
            f'<td data-label="② 걸린 것" class="chips">{chips}</td>'
            f'<td data-label="못 보는 레코드" class="num">{blind_txt}</td>'
            f'<td data-label="③ 미확인" class="num">{op_txt}</td>'
            "</tr>"
        )
    table = (
        '<div class="panel flush"><table class="fold board"><thead><tr>'
        "<th>호스트</th><th>① 지표</th><th>① 줄</th><th>① 버전(상시 사실)</th>"
        '<th>② 걸린 것</th><th class="num">못 보는 레코드</th><th class="num">③ 검토 미확인</th>'
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )
    return kit.section("호스트 상태판", "호스트별 단계 상태 · 문제 있는 호스트 우선", table)


def _kpis(ctx: Ctx) -> str:
    w = ctx.watch
    live = sum(1 for e in ctx.episodes
               if (kit.since(e.last_at, ctx.now) or timedelta(days=9)) < timedelta(minutes=10))
    total = len(ctx.episodes) + len(ctx.findings)
    open_items = sum(1 for r in ctx.active if r["state"] == "open")
    feeds = w.metric_feeds
    ok = sum(1 for m in feeds if m.state == "ok")
    return kit.tiles(
        kit.tile("진행중", kit.n(live), "최근 10분 내 수신", unit="건",
                 tone="bad" if live else "", href="detect"),
        kit.tile("걸린 것", kit.n(total), f"심각·높음 {ctx.hot}건", unit="건",
                 tone="bad" if ctx.hot else ("warn" if total else ""), href="detect"),
        kit.tile("못 보는 레코드", kit.n(len(w.blind_records)), "지표 미수신으로 감지 불가",
                 unit="건", tone="warn" if w.blind_records else "", href="collect#gaps"),
        kit.tile("지표 길", f"{ok}/{len(feeds)}", "정상 / 전체", tone="bad" if w.bad else ("warn" if w.warn else ("ok" if feeds else "")),
                 href="collect#feeds"),
        kit.tile("검토 미확인", kit.n(open_items), "패치 여부 결정 필요", unit="건",
                 tone="accent" if open_items else "", href="review?state=open"),
        kit.tile("호스트", kit.n(len(ctx.hosts)), f"상시 사실 없음 {sum(1 for h in w.hosts if h.standing == 'never')}대",
                 unit="대", href="settings"),
    )


# ── 그림 ─────────────────────────────────────────────────────


def _severity(ctx: Ctx) -> str:
    items = [x.severity for x in [*ctx.episodes, *ctx.findings]]
    parts = [
        kit.Part(f"sev-{s}", kit.sev_label(s), items.count(s), f"detect?severity={s}")
        for s in SEVERITIES
    ]
    rows = [[kit.sev_chip(p.key[4:]), f'<span class="mono">{kit.n(p.value)}</span>'] for p in parts]
    body = (
        kit.segbar(parts, tall=True, name="걸린 것의 심각도")
        + kit.legend(parts)
        + kit.as_table(["심각도", "건수"], rows)
    )
    return kit.card(body, title="걸린 것 — 심각도", say="묶음 + 풀리지 않는 상태")


def _timeline(ctx: Ctx, span: str) -> str:
    """시간에 따른 발생. **걸린 줄 기준**입니다 — 안 걸린 줄은 안 남아서 셀 수 없습니다."""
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
    for at, sev, _host in ctx.hub.store.recent():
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
            label, title = start.strftime("%m-%d"), start.strftime("%m-%d (%a)")
        else:
            label = start.strftime("%H시") if i % 3 == 0 else ""
            title = start.strftime("%m-%d %H시")
        cols.append(kit.Column(label, title, [kit.Part(f"sev-{s}", kit.sev_label(s), b[s]) for s in SEVERITIES]))
    rows = [[escape(c.title)] + [kit.n(p.value) for p in c.parts] + [kit.n(c.total)] for c in cols if c.total]
    switch = kit.chips("", [("24시간", "./?span=24h", not days, None), ("7일", "./?span=7d", days, None)])
    legend = kit.legend([kit.Part(f"sev-{s}", kit.sev_label(s), sum(b[s] for b in buckets)) for s in SEVERITIES])
    body = (
        kit.columns(cols, name="시간에 따른 발생")
        + legend
        + kit.as_table(["구간", *[kit.sev_label(s) for s in SEVERITIES], "합계"], rows)
    )
    title = "7일 발생" if days else "24시간 발생"
    return kit.card(f'<div class="no-print" style="margin:-.3rem 0 .7rem">{switch}</div>{body}',
                    title=title, say=f"걸린 줄 건수 · 시각은 {escape(kit.zone(now))}")


def _per_host(ctx: Ctx) -> str:
    per: dict[str, dict[str, int]] = {}
    for x in [*ctx.episodes, *ctx.findings]:
        per.setdefault(x.host, {s: 0 for s in SEVERITIES})[x.severity if x.severity in SEVERITIES else "info"] += 1
    if not per:
        return kit.card(kit.nothing("감지 안됨", f"레코드 {kit.n(ctx.hub.record_count)}건과 대조했습니다."),
                        title="호스트별 걸린 것")
    order = sorted(per, key=lambda h: (min(kit.sev_rank(s) for s, c in per[h].items() if c), -sum(per[h].values()), h))
    rows = []
    for host in order[:12]:
        counts = per[host]
        parts = [kit.Part(f"sev-{s}", kit.sev_label(s), c) for s, c in counts.items()]
        rows.append(
            f'<a class="nm mono" href="detect?host={escape(host)}">{escape(host)}</a>'
            f"{kit.segbar(parts, name=host)}"
            f'<span class="fig"><b>{kit.n(sum(counts.values()))}</b>건</span>'
        )
    more = f'<p class="more-note">외 {len(order) - 12}대는 감지 화면에 있습니다.</p>' if len(order) > 12 else ""
    return kit.card(f'<div class="meters">{"".join(rows)}</div>{more}', title="호스트별 걸린 것",
                    say="급한 것이 있는 호스트부터")


def _recent(ctx: Ctx) -> str:
    """방금 들어온 것. **마지막 줄이 최근인 묶음**부터 여섯 개."""
    eps = sorted(ctx.episodes, key=lambda e: kit.parse(e.last_at) or ctx.now, reverse=True)[:6]
    if not eps:
        return ""
    titles = ctx.hub.titles()
    rows = []
    for e in eps:
        delta = kit.since(e.last_at, ctx.now)
        live = delta is not None and delta < timedelta(minutes=10)
        state = '<span class="live">진행중</span>' if live else f'<span class="quiet">{escape(kit.ago(e.last_at, ctx.now))}</span>'
        rows.append(
            f'<li><a href="{escape(kit.link("detect", host=e.host))}">'
            f'{kit.sev_chip(e.severity)}<span class="r-main"><b class="id">{escape(e.record_id)}</b>'
            f'<span class="sub">{escape(titles.get(e.record_id, ""))}</span></span>'
            f'<span class="r-side"><span class="mono">{escape(e.host)}</span>{state}</span></a></li>'
        )
    return kit.card(f'<ul class="recent">{"".join(rows)}</ul>', title="방금 들어온 것",
                    say="최근 수신 순")


def _coverage(ctx: Ctx) -> str:
    rows = []
    for name, on, total, why in ctx.watch.coverage:
        key = "ok" if total and on == total else ("warn" if on else "bad")
        rows.append(
            f'<span class="nm" title="{escape(why)}">{escape(name)}</span>'
            f"{kit.meter(on, total, key=key if total else 'plain')}"
            f'<span class="fig"><b>{kit.n(on)}</b> / {kit.n(total)}</span>'
        )
    return kit.card(
        f'<div class="meters">{"".join(rows)}</div>'
        '<p class="more-note">감지 가능한 레코드 수(걸린 수 아님)</p>',
        title="지금 볼 수 있는 레코드", say="판정 축마다",
    )


def _review(ctx: Ctx) -> str:
    active = ctx.active
    parts = [
        kit.Part("rv-open", "미확인", sum(1 for r in active if r["state"] == "open"), "review?state=open"),
        kit.Part("rv-needed", "패치 필요", sum(1 for r in active if r["state"] == "needed"), "review?state=needed"),
        kit.Part("rv-not_needed", "패치 불필요", sum(1 for r in active if r["state"] == "not_needed"), "review?state=not_needed"),
    ]
    run = ctx.runs[0] if ctx.runs else None
    when = f"마지막 점검 {kit.short(run['at'], ctx.now)} ({kit.ago(run['at'], ctx.now)})" if run else "점검 전"
    if not active:
        body = kit.nothing("걸린 버전 항목 없음", when)
    else:
        body = kit.segbar(parts, tall=True, name="버전 검토 진행") + kit.legend(parts) + f'<p class="more-note">{escape(when)}</p>'
    return kit.card(body, title="버전 검토", say="환경에 해당하는 결함·취약점")


def records_by_axis(hub) -> dict[str, int]:
    out = {a.value: 0 for a in Axis}
    for r in hub.records:
        for a in r.decided_by:
            out[a.value] += 1
    return out
