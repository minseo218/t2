"""① 수집 — 들어오고 있나 · 무엇을 못 보고 있나 · 왜 · 어떻게 켜나.

**동선의 첫 화면입니다.** 수집이 끊기거나 볼 숫자가 안 오면 감지 화면의
"감지 안됨" 은 믿을 수 없는 말이 됩니다. 그래서 감지보다 먼저 봅니다.

원인은 **이슈**(끊김·빈 글·판 차이)와 **설정**(기본값에서 꺼짐·목록에 없음)과
**제약**(이 판에서 못 켬)으로 가릅니다. 같은 "안 옴" 이어도 할 일이 다릅니다 —
설정이면 켜면 되고, 이슈면 켜는 걸로 안 풀립니다.
"""

from __future__ import annotations

from html import escape

from ..watch import Gap, Host
from . import kit
from .context import Ctx

KIND_TONE = {"이슈": "bad", "설정": "warn", "제약": "plain", "확인 필요": "warn", "모름": "plain"}


def render(ctx: Ctx, *, auto: int | None = None, here: str = "collect",
           view: str | None = None, kind: str | None = None) -> str:
    w = ctx.watch
    feeds = w.metric_feeds
    states = {k: sum(1 for m in feeds if m.state == k) for k in ("ok", "partial", "late", "down", "never")}
    line_feeds = [x for h in w.hosts for x in h.lines]
    never = [h for h in w.hosts if h.standing == "never"]
    body = [
        kit.tiles(
            kit.tile("지표 수집", f"{states['ok']}/{len(feeds)}", "정상 / 전체",
                     tone="bad" if (states["down"] or states["late"]) else ("warn" if states["partial"] else ("ok" if feeds else ""))),
            kit.tile("중단·지연", kit.n(states["down"] + states["late"]), "끊긴 동안 데이터 없음", unit="개",
                     tone="bad" if states["down"] + states["late"] else ""),
            kit.tile("감지 불가", kit.n(len(w.blind_records)), "지표 미수집", unit="건",
                     tone="warn" if w.blind_records else "", href="#gaps"),
            kit.tile("로그 소스", kit.n(len({x.source for x in line_feeds})), f"수신 {kit.n(sum(x.lines for x in line_feeds))}",
                     unit="개"),
            kit.tile("버전 정보 없음", kit.n(len(never)), "버전 대조 불가", unit="대",
                     tone="warn" if never else ""),
        ),
        _split(feeds),
        _feeds(ctx),
        _missing(ctx, view, kind),
        _coverage(ctx),
    ]
    kit.CLOCK.set(ctx.now)
    return kit.shell(
        active="collect",
        title="수집",
        lede="지표·로그·버전 수신 상태, 미수집으로 감지할 수 없는 레코드, 원인(이슈/설정)과 설정 방법",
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
    return kit.card(kit.segbar(parts, tall=True, name="지표 수집 상태") + kit.legend(parts, zeros=False),
                    title="지표 수집 상태", say="호스트 × 소스 단위", cls="no-break") + "<div style='height:1rem'></div>"


def _feeds(ctx: Ctx) -> str:
    w = ctx.watch
    if not w.hosts:
        return kit.section("수집 현황", "", kit.nothing(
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
        "<thead><tr><th>호스트</th><th>버전 정보</th><th>지표</th><th>로그 수신 이력</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )
    return kit.section(
        "수집 현황", "호스트별 최근 수신 · 문제 있는 호스트 우선", table, anchor="feeds",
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
        standing = kit.feed_dot("late", f"지연 · {kit.ago(h.standing_at, now)}") + '<div class="sub">24시간 경과 · 이후 버전 변경 미반영</div>'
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
            detail += ' · <a class="host-link" href="#gaps">미수집 지표 보기</a>'
        strip = ""
        if m.history:
            rate = f"{m.received:.0%}" if m.received is not None else "-"
            strip = (
                f'<div class="pulse">{kit.strip(m.history, name=f"{m.host} {m.source} 지난 24시간")}'
                f'<span class="sub">24시간 수신율 <b>{rate}</b></span></div>'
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
        dot = kit.feed_dot("quiet", "수신") if fresh else kit.feed_dot("idle", "유휴")
        lines.append(
            f'<div style="margin-bottom:.45rem">{dot} <b class="mono" style="font-size:.82rem">{escape(x.source)}</b>'
            f'<div class="sub">마지막 {escape(kit.ago(x.last_at, now))} · 수신 {kit.n(x.lines)} · 매칭 {kit.n(x.hits)}</div></div>'
        )
    if not lines:
        lines.append('<span class="sub">수신 이력 없음</span>')
    return (
        "<tr>"
        f'<td data-label="호스트"><a class="host-link" href="detect?host={escape(h.name)}">{escape(h.name)}</a></td>'
        f'<td data-label="버전 정보">{standing}</td>'
        f'<td data-label="지표">{"".join(metrics)}</td>'
        f'<td data-label="로그 수신 이력">{"".join(lines)}</td>'
        "</tr>"
    )


KINDS = ("설정", "이슈", "제약", "확인 필요", "모름")


def _missing(ctx: Ctx, view: str | None, kind: str | None) -> str:
    """수집 누락 한 구역. 지표 · 로그 · 버전 정보를 유형별로 봅니다.

    지표는 행렬로 보고, 칸을 누르면 창에서 원인 · 대상 레코드 · 설정 방법을
    봅니다. 목록을 아래로 길게 늘어놓지 않습니다.
    """
    w = ctx.watch
    view = view if view in {"metric", "log", "version"} else None
    versions, n_ver = _version_rows(ctx)
    n_metric = len(w.gaps)
    n_log = len(w.unheard)
    if not (n_metric or n_log or n_ver) and not w.metric_feeds:
        return kit.section("수집 누락", "", kit.nothing("지표 수집 없음", "위 수집 방법 중 하나를 연결하세요."), anchor="gaps")
    bar = kit.chips("", [
        ("전체", kit.link("collect", kind=kind) + "#gaps", view is None, n_metric + n_log + n_ver),
        ("지표", kit.link("collect", view="metric", kind=kind) + "#gaps", view == "metric", n_metric),
        ("로그 소스", kit.link("collect", view="log") + "#gaps", view == "log", n_log),
        ("버전 정보", kit.link("collect", view="version") + "#gaps", view == "version", n_ver),
    ])
    if view in (None, "metric") and w.gaps:
        counts = {k: sum(1 for g in w.gaps if g.kind == k) for k in KINDS}
        bar += kit.dropdown("유형", [("전체", kit.link("collect", view=view) + "#gaps", not kind, n_metric)] + [
            (k, kit.link("collect", view=view, kind=k) + "#gaps", kind == k, c) for k, c in counts.items() if c
        ])
    parts = [f'<div class="filters">{bar}</div>']
    if view in (None, "metric"):
        if w.gaps or w.metric_feeds:
            parts.append(_block("지표", _matrix(ctx, kind=kind, links=True) or kit.callout("ok", "지표 누락 없음")))
    if view in (None, "log") and w.unheard:
        parts.append(_block("로그 소스", _unheard(ctx)))
    if view in (None, "version") and versions:
        parts.append(_block("버전 정보", versions))
    parts.append("".join(_gap_modal(ctx, g) for g in w.gaps))
    return kit.section("수집 누락", "", "".join(parts), anchor="gaps")


def _block(title: str, body: str) -> str:
    return f'<div class="miss-block"><h3 class="miss-h">{escape(title)}</h3>{body}</div>'


def _matrix(ctx: Ctx, kind: str | None = None, links: bool = False) -> str:
    """지표 × 호스트. 칸을 누르면 그 지표의 창이 열립니다."""
    w = ctx.watch
    hub = ctx.hub
    gaps = {(g.source, g.name): g for g in w.gaps}
    by_name: dict[str, list] = {}
    for r in hub.records:
        for c in r.metrics:
            by_name.setdefault(c.name, []).append(r)
    out = []
    for source in sorted(hub.wants):
        feeds = sorted((m for m in w.metric_feeds if m.source == source), key=lambda m: m.host)
        if not feeds:
            continue
        names = sorted(hub.wants[source])
        if kind:
            names = [n for n in names if (source, n) in gaps and gaps[(source, n)].kind == kind]
        if not names:
            continue
        guide = (hub.guides.get(source) or {}).get("names") or {}
        head = "".join(f'<th class="h"><span class="mono">{escape(m.host)}</span><br>{kit.feed_dot(m.state)}</th>' for m in feeds)
        rows = []
        for name in names:
            records = sorted(by_name.get(name, []), key=lambda r: r.severity.rank)
            g = gaps.get((source, name))
            tag = f'<span class="tag">{escape(g.kind)}</span> ' if g else ""
            label = (f'{tag}<span class="mono nm">{escape(name.replace("DCGM_FI_DEV_", ""))}</span>'
                     + (f' {kit.sev_chip(records[0].severity.value)} <span class="sub">{escape(", ".join(r.id for r in records))}</span>' if records else ' <span class="sub">레코드 없음</span>'))
            href = f"#gap-{_slug(name)}" if (links and g) else ""

            def cell(cls, mark, word, title=""):
                inner = f"<b>{mark}</b><span>{word}</span>"
                if href and cls != "mx-ok":
                    inner = f'<a href="{href}">{inner}</a>'
                t = f' title="{escape(title)}"' if title else ""
                return f'<td class="mx {cls}"{t}>{inner}</td>'

            cells = []
            for m in feeds:
                if m.state in {"down", "late", "never"}:
                    cells.append(cell("mx-off", "-", "중단"))
                elif name in m.also:
                    cells.append(cell("mx-renamed", "↻", "다른 이름", f"{m.also[name]} 로 수집"))
                elif name in m.missing:
                    fixed = (guide.get(name) or {}).get("why") == "unsupported"
                    cells.append(cell("mx-fixed" if fixed else "mx-miss", "✕", "켤 수 없음" if fixed else "미수집"))
                else:
                    cells.append(cell("mx-ok", "✓", "수집"))
            rows.append(f"<tr><th class='rowh'>{label}</th>{''.join(cells)}</tr>")
        out.append(
            f'<div class="panel flush mx-wrap"><table class="mx-table"><thead><tr><th class="rowh">'
            f'<span class="sub">{escape(source)}</span></th>{head}</tr></thead>'
            f"<tbody>{''.join(rows)}</tbody></table></div>"
        )
    return "".join(out)


def _slug(name: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in name).lower()


def _gap_modal(ctx: Ctx, g: Gap) -> str:
    """지표 하나의 창. 원인 · 대상 · 설정 방법(탭)."""
    hub = ctx.hub
    where = [f"미수집 <b>{escape(', '.join(g.hosts))}</b>"]
    if g.fine:
        where.append(f"수집 {escape(', '.join(g.fine))}")
    if g.stalled:
        where.append(f"수집 중단 {escape(', '.join(g.stalled))}")
    records = "".join(
        f'<li>{kit.sev_chip(r.severity.value)} <span class="id">{escape(r.id)}</span>'
        f'<span class="sub">{escape(r.title)}</span>'
        + ('<span class="draft">초안</span>' if r.status.value != "verified" else "") + "</li>"
        for r in g.records
    ) or '<li class="sub">이 지표를 쓰는 레코드 없음</li>'
    notes = []
    if g.says:
        notes.append(f"<p>{escape(g.says)}</p>")
    if g.arrived_as:
        pairs = ", ".join(f"{h}: {n}" for h, n in sorted(g.arrived_as.items()))
        notes.append(f'<p>다른 이름으로 수집 중 <code>{escape(pairs)}</code>. exporter 버전 차이라 설정 변경으로는 해결되지 않습니다.</p>')
    if g.cause == "empty":
        notes.append("<p>exporter 응답에 지표가 없습니다. exporter 로그에서 장치 초기화 실패 여부를 확인하세요.</p>")
    panes = []
    guide = hub.guides.get(g.source) or {}
    if g.line and g.cause in {"default-off", "not-listed", "unverified"}:
        warn = ("# 확인 필요: 추가 후 exporter 로그에 \"unknown ExporterCounter field\" 가 나오면 제거\n"
                if g.cause == "unverified" else "")
        panes.append(("추가할 줄", kit.code(warn + g.line)))
        for e in guide.get("enable") or []:
            panes.append((str(e.get("where", "")), kit.code(str(e.get("text", "")).rstrip())))
    if g.ref:
        panes.append(("근거", f'<span class="src">{escape(g.ref)}</span>'))
    fix = f"<h4>설정 방법</h4>{kit.tabs('t-' + _slug(g.name), panes)}" if panes else ""
    body = (
        f'<p><span class="tag flag">{escape(g.kind)}</span> {escape(g.headline)}</p>'
        f'<p class="sub">{" · ".join(where)}</p>'
        f"<h4>감지 불가 레코드</h4><ul>{records}</ul>"
        + (f"<h4>설명</h4>{''.join(notes)}" if notes else "")
        + fix
    )
    return kit.modal(f"gap-{_slug(g.name)}", g.name, body)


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
    return ('<div class="panel flush"><table><thead><tr><th>미수집 소스</th><th class="num">감지 불가 레코드</th>'
            f"<th>심각도</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>")


def _version_rows(ctx: Ctx) -> tuple[str, int]:
    """(표, 미수집 구성 요소 수)."""
    run = ctx.runs[0] if ctx.runs else None
    if not run or not run["unchecked"]:
        return "", 0
    grouped: dict[str, dict] = {}
    for item in run["unchecked"]:
        for need in item.get("needs") or ["수집 누락"]:
            g = grouped.setdefault(need, {"hosts": set(), "records": set()})
            g["hosts"].add(item["host"])
            g["records"].add(item["record_id"])
    rows = "".join(
        f"<tr><td>{escape(need.replace(' 버전이 수집되지 않았습니다', ''))}</td><td class='num'>{len(g['records'])}</td>"
        f"<td class='mono sub'>{escape(', '.join(sorted(g['hosts'])))}</td></tr>"
        for need, g in sorted(grouped.items(), key=lambda kv: -len(kv[1]["records"]))
    )
    return ('<div class="panel flush"><table><thead><tr><th>미수집 구성 요소</th><th class="num">확인 불가 레코드</th>'
            f"<th>호스트</th></tr></thead><tbody>{rows}</tbody></table></div>"), len(grouped)


def _coverage(ctx: Ctx) -> str:
    rows = []
    for name, on, total, why in ctx.watch.coverage:
        key = "ok" if total and on == total else ("warn" if on else "bad")
        rows.append(
            f'<span class="nm">{escape(name)}</span>{kit.meter(on, total, key=key if total else "plain")}'
            f'<span class="fig"><b>{kit.n(on)}</b> / {kit.n(total)}</span>'
        )
    return kit.section("감지 가능 레코드", "",
                       kit.card(f'<div class="meters">{"".join(rows)}</div>'))
