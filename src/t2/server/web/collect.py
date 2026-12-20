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
           view: str | None = None, kind: str | None = None, tab: str | None = None) -> str:
    w = ctx.watch
    _versions, n_ver = _version_rows(ctx)
    n_gaps = len(w.gaps) + len(w.unheard) + n_ver
    tab = "gaps" if tab == "gaps" else "status"
    body = [
        kit.pagetabs([
            ("수집 현황", "collect", tab == "status", len(w.hosts)),
            ("수집 누락", "collect?tab=gaps", tab == "gaps", n_gaps),
        ]),
        _feeds(ctx) if tab == "status" else _missing(ctx, view, kind),
    ]
    kit.CLOCK.set(ctx.now)
    return kit.shell(active="collect", title="수집", lede="", body="\n".join(x for x in body if x),
                     now=ctx.now, nav=ctx.nav, auto=auto, here=here)


def _feeds(ctx: Ctx) -> str:
    w = ctx.watch
    if not w.hosts:
        return kit.nothing(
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
                "t2 collect --standing --out /tmp/standing.yaml && curl -sfT /tmp/standing.yaml http://t2:8420/standing/$(hostname)"))
    hosts = sorted(w.hosts, key=_host_order)
    rows = "".join(_host_row(ctx, h, f"h-{i}") for i, h in enumerate(hosts))
    modals = "".join(_host_modal(ctx, h, f"h-{i}") for i, h in enumerate(hosts))
    return (
        '<div class="panel flush"><table class="list fold"><thead><tr>'
        "<th>호스트</th><th>지표</th><th>최근 24시간</th><th>로그 수신 이력</th><th>버전 정보</th>"
        f"</tr></thead><tbody>{rows}</tbody></table></div>{modals}"
    )


def _host_order(h: Host) -> tuple:
    order = {"down": 0, "late": 1, "partial": 2, "never": 3, "ok": 4}
    return (order.get(h.worst, 5) if h.metrics else 6, 0 if h.standing == "never" else 1, h.name)


def quiet_tag(ctx, h) -> str:
    """**오다가 멎은 로그 소스**를 호스트 줄에 적습니다.

    제일 최근 소스만 보고 "마지막 수신 20분 전" 이라고 쓰면, 사흘째 안 오는
    소스가 그 뒤에 숨습니다. 새벽에 그 호스트를 멀쩡하다고 넘깁니다.
    """
    gone = h.quiet_logs(ctx.now)
    if not gone:
        return ""
    says = " · ".join(f"{x.source} {kit.ago(x.last_at, ctx.now)}" for x in gone)
    return f' <span class="tag flag" title="{escape(says)}">끊김 {len(gone)}</span>'


def _line_state(ctx: Ctx, h: Host) -> str:
    if not h.lines:
        return '<span class="sub">없음</span>'
    last = max(h.lines, key=lambda x: x.last_at)
    delta = kit.since(last.last_at, ctx.now)
    fresh = delta is not None and delta.total_seconds() < 3600
    return (kit.feed_dot("quiet" if fresh else "idle", f"마지막 수신 {kit.ago(last.last_at, ctx.now)}")
            + quiet_tag(ctx, h))


def _standing_state(ctx: Ctx, h: Host) -> str:
    if h.standing == "never":
        return kit.feed_dot("never", "없음")
    if h.standing == "late":
        return kit.feed_dot("late", kit.ago(h.standing_at, ctx.now))
    return kit.feed_dot("ok", kit.ago(h.standing_at, ctx.now))


def _host_row(ctx: Ctx, h: Host, ident: str) -> str:
    order = {"down": 0, "late": 1, "partial": 2, "never": 3, "ok": 4}
    if h.metrics:
        m = sorted(h.metrics, key=lambda m: order.get(m.state, 5))[0]
        metric = kit.feed_dot(m.state) + (f' <span class="sub">{escape(m.source)}</span>' if len(h.metrics) == 1 else "")
        rate = f"{m.received:.0%}" if m.received is not None else ""
        strip = (f'<div class="pulse">{kit.strip(m.history, name=h.name + " 지난 24시간")}'
                 f'<span class="sub">{rate}</span></div>') if m.history else ""
    else:
        metric, strip = '<span class="sub">없음</span>', ""
    return (
        "<tr>"
        f'<td data-label="호스트" class="rec"><a class="rowlink" href="#{ident}"><span class="mono-s">{escape(h.name)}</span></a></td>'
        f'<td data-label="지표">{metric}</td>'
        f'<td data-label="최근 24시간">{strip}</td>'
        f'<td data-label="로그 수신 이력">{_line_state(ctx, h)}</td>'
        f'<td data-label="버전 정보">{_standing_state(ctx, h)}</td>'
        "</tr>"
    )


def _came_from(route: str, url: str | None, every: int | None, agent: str) -> str:
    """**어느 길로 들어온 것인지** 한 줄.

    예전에는 긁어 온 게 아니면 전부 "푸시 수신 (POST /metrics)" 이라고 적었는데,
    OTLP 로 온 것까지 그렇게 적혀서 **틀린 주소**를 보여 줬습니다. 끊겼을 때
    손댈 곳이 수집기냐 대상 주소냐가 갈리니, 길은 길대로 적습니다.

    보낸 쪽 이름(`User-Agent`)은 그쪽이 적은 말이라 괄호에 둡니다.
    """
    from ...server.store import ROUTE_LABEL

    said = f" · {escape(agent)}" if agent and route != "scrape" else ""
    if route == "scrape" or (not route and url):
        return f"{escape(url or '')}{f' · {every}초마다' if every else ''} · T2 가 긁어옴"
    if route:
        return escape(ROUTE_LABEL.get(route, route)) + said
    return "들어온 길 모름"


def _host_modal(ctx: Ctx, h: Host, ident: str) -> str:
    now = ctx.now
    parts = []
    for m in h.metrics:
        where = _came_from(m.route, m.url, m.every, m.agent)
        when = f" · 마지막 수집 {escape(kit.ago(m.at, now))}" if m.at else ""
        rate = f" · 24시간 수집율 {m.received:.0%}" if m.received is not None else ""
        extra = ""
        if m.missing and m.state in {"ok", "partial"}:
            extra = f'<p class="sub">미수집 {escape(", ".join(x.replace("DCGM_FI_DEV_", "") for x in m.missing))}</p>'
        parts.append(
            f"<h4>지표 · {escape(m.source)}</h4>"
            f'<p>{kit.feed_dot(m.state)} {escape(m.why)}{escape(when)}{escape(rate)}</p>'
            + (f'<div class="pulse">{kit.strip(m.history, name="지난 24시간")}</div>' if m.history else "")
            + f'<p class="sub mono">{where}</p>{extra}'
        )
    if h.lines:
        items = "".join(
            f'<li><b class="mono-s">{escape(x.source)}</b>'
            f'<span class="sub">{_came_from(x.route, None, None, x.agent)}'
            f" · 마지막 {escape(kit.ago(x.last_at, now))}"
            f" · 수신 {kit.n(x.lines)}줄 · 매칭 {kit.n(x.hits)}</span></li>"
            for x in h.lines
        )
        parts.append(f"<h4>로그 수신 이력</h4><ul>{items}</ul>")
    else:
        parts.append("<h4>로그 수신 이력</h4><p class='sub'>없음</p>")
    parts.append(
        "<h4>버전 정보</h4>"
        + (f"<p>{_standing_state(ctx, h)} <span class='sub'>{escape(kit.short(h.standing_at, now))}</span></p>"
           if h.standing_at else "<p class='sub'>없음 · 버전 기반 대조 불가</p>")
    )
    parts.append(f'<p style="margin-top:1rem"><a class="tool" href="{escape(kit.link("detect", host=h.name))}">감지 보기</a></p>')
    return kit.modal(ident, h.name, "".join(parts))


KINDS = ("설정", "이슈", "제약", "확인 필요", "모름")


def _missing(ctx: Ctx, view: str | None, kind: str | None) -> str:
    """수집 누락 한 구역. 지표 · 로그 · 버전 정보를 유형별로 봅니다.

    지표는 행렬로 보고, 칸을 누르면 창에서 원인 · 대상 레코드 · 설정 방법을
    봅니다. 목록을 아래로 길게 늘어놓지 않습니다.
    """
    w = ctx.watch
    view = view if view in {"metric", "log", "version"} else "metric"
    versions, n_ver = _version_rows(ctx)
    n_metric = len(w.gaps)
    n_log = len(w.unheard)
    if not (n_metric or n_log or n_ver) and not w.metric_feeds:
        return kit.nothing("지표 수집 없음", "수집 현황의 방법 중 하나를 연결하세요.")
    bar = kit.chips("", [
        ("지표", kit.link("collect", tab="gaps"), view == "metric", n_metric),
        ("로그 소스", kit.link("collect", tab="gaps", view="log"), view == "log", n_log),
        ("버전 정보", kit.link("collect", tab="gaps", view="version"), view == "version", n_ver),
    ])
    if view == "metric" and w.gaps:
        counts = {k: sum(1 for g in w.gaps if g.kind == k) for k in KINDS}
        bar += kit.dropdown("유형", [("전체", kit.link("collect", tab="gaps"), not kind, n_metric)] + [
            (k, kit.link("collect", tab="gaps", kind=k), kind == k, c) for k, c in counts.items() if c
        ])
    parts = [f'<div class="filters">{bar}</div>']
    if view == "metric":
        parts.append(_matrix(ctx, kind=kind, links=True) or kit.callout("ok", "지표 누락 없음"))
        parts.append("".join(_gap_modal(ctx, g) for g in w.gaps))
    elif view == "log":
        parts.append(_unheard(ctx) or kit.callout("ok", "로그 소스 누락 없음"))
    else:
        parts.append(versions or kit.callout("ok", "버전 정보 누락 없음"))
    return "".join(parts)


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


