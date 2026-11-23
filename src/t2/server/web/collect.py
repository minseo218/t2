"""① 수집 — 들어오고 있나 · 무엇을 못 보고 있나 · 왜 · 어떻게 켜나.

**동선의 첫 화면입니다.** 수집이 끊기거나 볼 숫자가 안 오면 감지 화면의
"감지 안됨" 은 믿을 수 없는 말이 됩니다. 그래서 감지보다 먼저 봅니다.

원인은 **이슈**(끊김·빈 글·판 차이)와 **설정**(기본값에서 꺼짐·목록에 없음)과
**제약**(이 판에서 못 켬)으로 가릅니다. 같은 "안 옴" 이어도 할 일이 다릅니다 —
설정이면 켜면 되고, 이슈면 켜는 걸로 안 풀립니다.
"""

from __future__ import annotations

from html import escape

from ..watch import CAUSE, Gap, Host
from . import kit
from .context import Ctx

KIND_TONE = {"이슈": "bad", "설정": "warn", "제약": "plain", "확인 필요": "warn", "모름": "plain"}


def render(ctx: Ctx, *, auto: int | None = None, here: str = "collect") -> str:
    w = ctx.watch
    feeds = w.metric_feeds
    states = {k: sum(1 for m in feeds if m.state == k) for k in ("ok", "partial", "late", "down", "never")}
    line_feeds = [x for h in w.hosts for x in h.lines]
    never = [h for h in w.hosts if h.standing == "never"]
    body = [
        kit.tiles(
            kit.tile("지표 길", f"{states['ok']}/{len(feeds)}", "정상 / 전체",
                     tone="bad" if (states["down"] or states["late"]) else ("warn" if states["partial"] else ("ok" if feeds else ""))),
            kit.tile("끊김 · 묵음", kit.n(states["down"] + states["late"]), "끊긴 동안 데이터 없음", unit="길",
                     tone="bad" if states["down"] + states["late"] else ""),
            kit.tile("못 보는 레코드", kit.n(len(w.blind_records)), "지표 미수신", unit="건",
                     tone="warn" if w.blind_records else "", href="#gaps"),
            kit.tile("줄 소스", kit.n(len({x.source for x in line_feeds})), f"받은 줄 {kit.n(sum(x.lines for x in line_feeds))}",
                     unit="개"),
            kit.tile("상시 사실 없음", kit.n(len(never)), "버전 대조 불가", unit="대",
                     tone="warn" if never else ""),
        ),
        _split(feeds),
        _feeds(ctx),
        _gaps(ctx),
        _enable(ctx),
        _unheard(ctx),
        _version_needs(ctx),
        _coverage(ctx),
    ]
    kit.CLOCK.set(ctx.now)
    return kit.shell(
        active="collect",
        title="수집",
        lede="지표·로그·버전 수신 상태, 미수신으로 감지할 수 없는 레코드, 원인(이슈/설정)과 설정 방법",
        body="\n".join(x for x in body if x),
        now=ctx.now,
        nav=ctx.nav,
        auto=auto,
        here=here,
    )


def _split(feeds) -> str:
    if not feeds:
        return ""
    parts = [
        kit.Part(f"st-{k}", kit.FEED_LABEL[k], sum(1 for m in feeds if m.state == k))
        for k in ("ok", "partial", "late", "down", "never")
    ]
    return kit.card(kit.segbar(parts, tall=True, name="지표 길의 상태") + kit.legend(parts, zeros=False),
                    title="지표 길 — 상태", say="호스트 × 소스 단위", cls="no-break") + "<div style='height:1rem'></div>"


def _feeds(ctx: Ctx) -> str:
    w = ctx.watch
    if not w.hosts:
        return kit.section("들어오는 길", "", kit.nothing(
            "수신된 데이터 없음",
            "T2 는 장비에 접속하지 않고 기존 로그 경로와 exporter 에서 데이터를 받습니다.",
            extra=kit.code(
                "# 지표: T2 서버가 exporter /metrics 수집 (노드 설치 불필요)\n"
                "t2 serve --bind 0.0.0.0 --scrape /etc/t2/scrape-targets.yaml\n\n"
                "# 또는 직접 전송\n"
                "curl -s http://node:9400/metrics | curl -sfXPOST --data-binary @- \"http://t2:8420/metrics?host=$(hostname)&source=dcgm\"\n\n"
                "# 로그: 커널\n"
                "journalctl -k -f -o short-iso | t2 send --server http://t2:8420 --host $(hostname) --source dmesg\n\n"
                "# 버전: 하루 한 번\n"
                "t2 collect --standing --out /tmp/standing.yaml && curl -sfT /tmp/standing.yaml http://t2:8420/standing/$(hostname)")),
            anchor="feeds")
    rows = [_host_row(ctx, h) for h in sorted(w.hosts, key=_host_order)]
    table = (
        '<div class="panel flush"><table class="fold">'
        '<colgroup><col style="width:12rem"><col style="width:14rem"><col><col></colgroup>'
        "<thead><tr><th>호스트</th><th>상시 사실 (버전)</th><th>지표</th><th>줄</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )
    return kit.section(
        "들어오는 길", "호스트별 최근 수신 · 문제 있는 호스트 우선", table, anchor="feeds",
        aside="로그는 조용한 게 정상일 수 있어 경과 시간으로 경고하지 않음",
    )


def _host_order(h: Host) -> tuple:
    order = {"down": 0, "late": 1, "partial": 2, "never": 3, "ok": 4}
    return (order.get(h.worst, 5) if h.metrics else 6, 0 if h.standing == "never" else 1, h.name)


def _host_row(ctx: Ctx, h: Host) -> str:
    now = ctx.now
    if h.standing == "never":
        standing = kit.feed_dot("never", "올라온 적 없음") + '<div class="sub">버전 기반 대조 불가</div>'
    elif h.standing == "late":
        standing = kit.feed_dot("late", f"묵음 · {kit.ago(h.standing_at, now)}") + '<div class="sub">24시간 경과 · 이후 버전 변경 미반영</div>'
    else:
        standing = kit.feed_dot("ok", f"{kit.ago(h.standing_at, now)}") + f'<div class="sub">{escape(kit.short(h.standing_at, now))}</div>'
    metrics = []
    for m in h.metrics:
        where = f'<div class="sub mono">{escape(m.url)} · {m.every}초마다</div>' if m.url else '<div class="sub">푸시 수신 (POST /metrics)</div>'
        when = f" · {kit.ago(m.at, now)}" if m.at else ""
        detail = escape(m.why)
        if m.state == "down" and m.last_try:
            detail += f" · 마지막 시도 {escape(kit.ago(m.last_try, now))}"
        if m.missing and m.state in {"ok", "partial"}:
            detail += ' · <a class="host-link" href="#gaps">안 오는 이름 보기</a>'
        strip = ""
        if m.history:
            rate = f"{m.received:.0%}" if m.received is not None else "—"
            strip = (
                f'<div class="pulse">{kit.strip(m.history, name=f"{m.host} {m.source} 지난 24시간")}'
                f'<span class="sub">24시간 중 받은 비율 <b>{rate}</b></span></div>'
            )
        metrics.append(
            f'<div style="margin-bottom:.6rem">{kit.feed_dot(m.state)} <b class="mono" style="font-size:.82rem">{escape(m.source)}</b>'
            f'<span class="sub">{escape(when)}</span>{strip}<div class="sub">{detail}</div>{where}</div>'
        )
    if not metrics:
        metrics.append('<span class="sub">지표 수집 없음</span>')
    lines = []
    for x in h.lines:
        delta = kit.since(x.last_at, now)
        fresh = delta is not None and delta.total_seconds() < 3600
        dot = kit.feed_dot("quiet", "받는 중") if fresh else kit.feed_dot("idle", "조용함")
        lines.append(
            f'<div style="margin-bottom:.45rem">{dot} <b class="mono" style="font-size:.82rem">{escape(x.source)}</b>'
            f'<div class="sub">마지막 {escape(kit.ago(x.last_at, now))} · 받은 줄 {kit.n(x.lines)} · 걸린 줄 {kit.n(x.hits)}</div></div>'
        )
    if not lines:
        lines.append('<span class="sub">수신 이력 없음</span>')
    return (
        "<tr>"
        f'<td data-label="호스트"><a class="host-link" href="detect?host={escape(h.name)}">{escape(h.name)}</a></td>'
        f'<td data-label="상시 사실">{standing}</td>'
        f'<td data-label="지표">{"".join(metrics)}</td>'
        f'<td data-label="줄">{"".join(lines)}</td>'
        "</tr>"
    )


def _gaps(ctx: Ctx) -> str:
    w = ctx.watch
    if not w.gaps:
        if w.metric_feeds:
            body = kit.callout("ok", "팩 지표 모두 수신",
                               "지표 기반 레코드 모두 감지 가능")
        else:
            body = kit.nothing("지표 수집 없음",
                               "지표 기반 레코드는 현재 감지할 수 없습니다. 위 수집 방법 중 하나를 연결하세요.")
        return kit.section("미수신 지표와 감지 불가 레코드", "", body, anchor="gaps")
    with_records = [g for g in w.gaps if g.records]
    idle = [g for g in w.gaps if not g.records]
    cards = [_gap(ctx, g) for g in with_records]
    if idle:
        names = " · ".join(f"{g.name} ({g.kind})" for g in idle)
        cards.append(
            '<div class="folded" style="margin:0">레코드에 쓰이지 않는 미수신 지표: '
            f'<span class="mono">{escape(names)}</span> (수집만 선언)</div>'
        )
    count = {k: sum(1 for g in w.gaps if g.kind == k) for k in ("이슈", "설정", "제약", "확인 필요", "모름")}
    summary = " · ".join(f"{k} {v}" for k, v in count.items() if v)
    return kit.section(
        "미수신 지표와 감지 불가 레코드",
        f"필요한 지표가 안 오면 해당 레코드는 감지되지 않습니다(미탐). {escape(summary)}",
        _matrix(ctx) + f'<div class="stack-gap">{"".join(cards)}</div>',
        anchor="gaps",
    )


def _matrix(ctx: Ctx) -> str:
    """지표 × 호스트. **어느 이름이 어느 장비에서 안 오는지** 한 장으로 봅니다.

    줄이 이름, 칸이 호스트입니다. 칸마다 기호와 글이 같이 있어서 색을 못
    가려도 읽힙니다.
    """
    w = ctx.watch
    hub = ctx.hub
    out = []
    for source in sorted(hub.wants):
        feeds = sorted((m for m in w.metric_feeds if m.source == source), key=lambda m: m.host)
        if not feeds:
            continue
        names = sorted(hub.wants[source])
        by_name = {}
        for r in hub.records:
            for c in r.metrics:
                by_name.setdefault(c.name, []).append(r)
        guide = (hub.guides.get(source) or {}).get("names") or {}
        head = "".join(f'<th class="h"><span class="mono">{escape(m.host)}</span><br>{kit.feed_dot(m.state)}</th>' for m in feeds)
        rows = []
        for name in names:
            records = sorted(by_name.get(name, []), key=lambda r: r.severity.rank)
            label = (f'<span class="mono nm">{escape(name.replace("DCGM_FI_DEV_", ""))}</span>'
                     + (f' {kit.sev_chip(records[0].severity.value)} <span class="sub">{escape(", ".join(r.id for r in records))}</span>' if records else ' <span class="sub">보는 레코드 없음</span>'))
            cells = []
            for m in feeds:
                if m.state in {"down", "late", "never"}:
                    cells.append('<td class="mx mx-off" title="수집 끊김"><b>—</b><span>길 끊김</span></td>')
                elif name in m.also:
                    cells.append(f'<td class="mx mx-renamed" title="{escape(m.also[name])} 로 옵니다"><b>↻</b><span>다른 이름</span></td>')
                elif name in m.missing:
                    why = (guide.get(name) or {}).get("why")
                    word = "켤 수 없음" if why == "unsupported" else "안 옴"
                    cls = "mx-fixed" if why == "unsupported" else "mx-miss"
                    cells.append(f'<td class="mx {cls}"><b>✕</b><span>{word}</span></td>')
                else:
                    cells.append('<td class="mx mx-ok"><b>✓</b><span>옴</span></td>')
            rows.append(f"<tr><th class='rowh'>{label}</th>{''.join(cells)}</tr>")
        out.append(
            f'<div class="panel flush mx-wrap"><table class="mx-table"><thead><tr><th class="rowh">'
            f'<span class="sub">{escape(source)} · 팩이 보는 이름</span></th>{head}</tr></thead>'
            f"<tbody>{''.join(rows)}</tbody></table></div>"
        )
    return "".join(out)


def _gap(ctx: Ctx, g: Gap) -> str:
    tone = KIND_TONE.get(g.kind, "plain")
    records = "".join(
        f'<li>{kit.sev_chip(r.severity.value)} <span class="id">{escape(r.id)}</span> '
        f'<span class="sub">{escape(r.title)}</span>'
        + ('<span class="draft">초안</span>' if r.status.value != "verified" else "")
        + "</li>"
        for r in g.records
    ) or '<li class="sub">이 지표를 쓰는 레코드 없음 (수집만 선언)</li>'
    where = f"안 오는 호스트 <b>{escape(', '.join(g.hosts))}</b>"
    if g.fine:
        where += f" · 오는 호스트 {escape(', '.join(g.fine))}"
    if g.stalled:
        where += f" · 수집 끊김 {escape(', '.join(g.stalled))}"
    renamed = ""
    if g.arrived_as:
        pairs = ", ".join(f"{h} → {n}" for h, n in sorted(g.arrived_as.items()))
        renamed = (
            f'<p style="margin-top:.5rem">다른 이름으로 수신 중: <code>{escape(pairs)}</code>. '
            "exporter 버전 차이로 이름이 바뀐 경우라 설정 변경으로는 해결되지 않습니다. "
            "팩의 지표 이름을 실행 중인 버전에 맞추거나 exporter 버전을 맞춥니다.</p>"
        )
    says = f'<p style="margin-top:.5rem">{escape(g.says)}</p>' if g.says else ""
    action = ""
    if g.cause in {"default-off", "not-listed", "unverified"} and g.line:
        action = (
            '<div style="margin-top:.7rem"><span class="sub">exporter counters csv 에 넣을 줄</span>'
            f"{kit.code(g.line)}"
            '<span class="sub"><a class="host-link" href="#enable">켜는 법 전체 보기</a></span></div>'
        )
    elif g.cause == "down":
        action = '<p class="sub" style="margin-top:.5rem">위 "들어오는 길" 에서 긁기 실패 사유를 확인하세요. T2 서버에서 노드 exporter 포트로 접근 가능해야 합니다.</p>'
    elif g.cause == "empty":
        action = '<p class="sub" style="margin-top:.5rem">exporter 는 응답하지만 지표가 비어 있습니다. exporter 로그에서 장치 초기화 실패 여부를 확인하세요(GPU·드라이버 없는 노드에서 흔함).</p>'
    elif g.cause == "unsupported":
        action = '<p class="sub" style="margin-top:.5rem">현재 exporter 버전에서는 설정으로 켤 수 없습니다. 레코드는 유지되고 이 목록에 계속 표시됩니다.</p>'
    ref = f'<span class="src">근거 · {escape(g.ref)}</span>' if g.ref else ""
    blind_n = len(g.records) * (len(g.hosts) + len(g.stalled))
    head = (
        f'<div class="card-head"><span class="tag {"flag" if tone in {"bad", "warn"} else ""}">{escape(g.kind)}</span>'
        f'<h3 class="mono" style="font-size:.9rem">{escape(g.name)}</h3>'
        f'<span class="say">{escape(g.source)} · {escape(g.headline)}</span>'
        f'<span class="say" style="margin-left:auto">못 보는 (레코드×호스트) {blind_n}</span></div>'
    )
    return (
        f'<div class="panel gap-card {tone}">{head}'
        f'<div class="sub">{where}</div>'
        f'<ul class="moments" style="margin-top:.6rem">{records}</ul>'
        f"{says}{renamed}{action}{ref}</div>"
    )


def _enable(ctx: Ctx) -> str:
    """켜는 법. **팩이 적은 그대로**입니다 — 엔진은 무엇이 꺼져 있는지 모릅니다."""
    guides = ctx.watch.enable
    if not guides or not ctx.watch.gaps:
        return ""
    blocks = []
    for source, guide in sorted(guides.items()):
        names = guide.get("names") or {}
        safe = [g for g in ctx.watch.gaps if g.source == source and g.line and g.cause in {"default-off", "not-listed"}]
        risky = [g for g in ctx.watch.gaps if g.source == source and g.line and g.cause == "unverified"]
        lines = "\n".join(g.line for g in safe)
        if risky:
            lines += ("\n\n" if lines else "") + "# 확인 필요: 추가 후 exporter 로그에 \"unknown ExporterCounter field\" 가 나오면 이 줄 제거\n" + "\n".join(g.line for g in risky)
        steps = "".join(
            f'<div style="margin-top:.8rem"><b style="font-size:.86rem">{escape(e.get("where", ""))}</b>{kit.code(str(e.get("text", "")).rstrip())}</div>'
            for e in guide.get("enable") or []
        )
        table_rows = "".join(
            f"<tr><td class='mono'>{escape(name)}</td><td>{escape(CAUSE.get(info.get('why'), CAUSE['unknown'])[1])}</td>"
            f"<td>{escape(str(info.get('says', '')).strip())}</td></tr>"
            for name, info in sorted(names.items())
        )
        blocks.append(kit.card(
            (f'<span class="sub">추가할 줄 (현재 미수신 중 켤 수 있는 것)</span>{kit.code(lines)}' if lines else "")
            + steps
            + f'<details class="asdata"><summary>이 팩이 보는 이름 전부</summary><table class="plain"><thead><tr><th>이름</th><th>기본값</th><th>설명</th></tr></thead><tbody>{table_rows}</tbody></table></details>',
            title=f"{guide.get('exporter') or source} 추가 설정",
            say="출처: 팩 components.yaml (when_missing)",
        ))
    return kit.section("켜는 법", "", "".join(blocks), anchor="enable")


def _unheard(ctx: Ctx) -> str:
    rows = []
    for u in ctx.watch.unheard:
        parts = [kit.Part(f"sev-{s}", kit.sev_label(s), u.severities.get(s, 0)) for s in kit.SEVERITIES]
        rows.append(
            f"<tr><td class='mono'>{escape(u.source)}</td><td class='num'>{kit.n(u.records)}</td>"
            f"<td>{kit.segbar(parts, name=u.source)}</td></tr>"
        )
    if not rows:
        return ""
    return kit.section(
        "이 서버로 안 들어오는 줄 소스",
        "레코드에 쓰이지만 서버로 수신된 적 없는 소스입니다. 해당 레코드는 서버에서 감지되지 않습니다 "
        "(<code>t2 collect</code> → <code>t2 judge</code> 로는 확인 가능).",
        '<div class="panel flush"><table><thead><tr><th>소스</th><th class="num">레코드</th><th>심각도</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>",
    )


def _version_needs(ctx: Ctx) -> str:
    run = ctx.runs[0] if ctx.runs else None
    if not run or not run["unchecked"]:
        return ""
    grouped: dict[str, dict] = {}
    for item in run["unchecked"]:
        for need in item.get("needs") or ["수집되지 않은 것이 있습니다"]:
            g = grouped.setdefault(need, {"hosts": set(), "records": set()})
            g["hosts"].add(item["host"])
            g["records"].add(item["record_id"])
    rows = "".join(
        f"<tr><td>{escape(need)}</td><td class='num'>{len(g['records'])}</td>"
        f"<td class='mono sub'>{escape(', '.join(sorted(g['hosts'])))}</td></tr>"
        for need, g in sorted(grouped.items(), key=lambda kv: -len(kv[1]["records"]))
    )
    return kit.section(
        "버전 — 상시 사실에 없는 것",
        "구성 요소 버전이 없어 \"확인 못 함\" 상태인 레코드. <code>t2 collect --standing</code> 으로 버전을 올리면 확인됩니다.",
        '<div class="panel flush"><table><thead><tr><th>무엇이 없나</th><th class="num">레코드</th><th>호스트</th></tr></thead>'
        f"<tbody>{rows}</tbody></table></div>",
    )


def _coverage(ctx: Ctx) -> str:
    rows = []
    for name, on, total, why in ctx.watch.coverage:
        key = "ok" if total and on == total else ("warn" if on else "bad")
        rows.append(
            f'<span class="nm">{escape(name)}</span>{kit.meter(on, total, key=key if total else "plain")}'
            f'<span class="fig"><b>{kit.n(on)}</b> / {kit.n(total)} · {escape(why)}</span>'
        )
    return kit.section("지금 감지 가능한 레코드", "판정 축별",
                       kit.card(f'<div class="meters">{"".join(rows)}</div>'))
