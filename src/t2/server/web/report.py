"""보고서 — 인쇄해서 넘기는 한 벌.

**접힌 것에 기대지 않습니다.** `<details>` 는 브라우저마다 인쇄할 때 안 펴질 수
있어서, 보고서는 처음부터 펼친 표로 그립니다. 그림도 값이 글자로 같이 있어서
흑백으로 뽑아도 읽힙니다.
"""

from __future__ import annotations

from datetime import timedelta
from html import escape

from ..review import STATE_LABEL, fixed_in, groups
from . import kit
from .context import Ctx
from .kit import SEVERITIES


def render(ctx: Ctx, *, days: int = 7, here: str = "report") -> str:
    days = days if days in (1, 7, 30) else 7
    now = ctx.now
    since = now - timedelta(days=days)
    w = ctx.watch

    def recent(text):
        when = kit.parse(text)
        if when is None:
            return False
        if when.tzinfo is None:
            when = when.replace(tzinfo=now.tzinfo)
        return when >= since

    eps = [e for e in ctx.episodes if recent(e.last_at)]
    found = ctx.findings
    items = [(x.severity, x) for x in [*eps, *found]]
    count = {s: sum(1 for k, _ in items if k == s) for s in SEVERITIES}
    active = ctx.active
    opened = [r for r in active if r["state"] == "open"]

    switch = kit.chips("기간", [(f"{d}일", f"report?days={d}", d == days, None) for d in (1, 7, 30)])
    body = [
        f'<div class="toolbar no-print">{switch}<span class="sub">브라우저의 인쇄(⌘P)로 PDF 를 만듭니다.</span></div>',
        f'<div class="report-head"><h2>T2 운영 보고서</h2><p class="sub">'
        f'{escape(since.strftime("%Y-%m-%d %H:%M"))} ~ {escape(now.strftime("%Y-%m-%d %H:%M"))} ({escape(kit.zone(now))}) · '
        f'레코드 {kit.n(ctx.hub.record_count)}건 · 팩 {len(ctx.hub.packs)}개 · 호스트 {len(ctx.hosts)}대</p></div>',
        kit.tiles(
            kit.tile("걸린 것", kit.n(len(items)), f"심각 {count['critical']} · 높음 {count['high']}", unit="건"),
            kit.tile("못 보는 레코드", kit.n(len(w.blind_records)), "지표가 안 옴", unit="건"),
            kit.tile("끊긴 지표 길", kit.n(w.bad), f"전체 {len(w.metric_feeds)}길", unit="길"),
            kit.tile("버전 미확인", kit.n(len(opened)), f"전체 {len(active)}건", unit="건"),
        ),
    ]

    from .collect import _matrix
    from .home import _board

    body.append(_board(ctx).replace("<h2>호스트 상태판</h2>", "<h2>0. 호스트 상태</h2>", 1))

    # 1. 감지
    rows = []
    for sev, x in sorted(items, key=lambda kx: (kit.sev_rank(kx[0]), kx[1].record_id)):
        is_ep = hasattr(x, "hits")
        rows.append(
            f"<tr><td>{kit.sev_chip(sev)}</td><td><span class='id'>{escape(x.record_id)}</span>"
            f"<span class='title'>{escape(ctx.hub.titles().get(x.record_id, ''))}</span></td>"
            f"<td class='mono'>{escape(x.host)}{(' · ' + escape(x.label)) if x.entity else ''}</td>"
            f"<td class='when'>{escape(kit.short(x.first_at))}</td><td class='when'>{escape(kit.short(x.last_at))}</td>"
            f"<td class='num'>{x.hits if is_ep else '상태'}</td>"
            f"<td class='sub'>{escape(_action(ctx, x.record_id))}</td></tr>"
        )
    parts = [kit.Part(f"sev-{s}", kit.sev_label(s), count[s]) for s in SEVERITIES]
    body.append(kit.section(
        "1. 감지된 레코드", "기간 내 마지막 수신이 있는 묶음과 현재 유지 중인 상태",
        kit.segbar(parts, tall=True, name="심각도") + kit.legend(parts)
        + ('<div class="panel flush" style="margin-top:.8rem"><table><thead><tr><th>심각도</th><th>레코드</th><th>호스트 · 장치</th>'
           '<th>처음</th><th>마지막</th><th class="num">건수</th><th>조치</th></tr></thead>'
           f"<tbody>{''.join(rows)}</tbody></table></div>" if rows else kit.nothing("감지 안됨", f"레코드 {ctx.hub.record_count}건과 대조했습니다."))))

    # 2. 수집
    gap_rows = "".join(
        f"<tr><td class='mono'>{escape(g.name)}</td><td>{escape(g.kind)} · {escape(g.headline)}</td>"
        f"<td class='mono'>{escape(', '.join(g.hosts))}</td>"
        f"<td>{escape(', '.join(r.id for r in g.records) or '—')}</td></tr>"
        for g in w.gaps
    )
    feed_rows = "".join(
        f"<tr><td class='mono'>{escape(m.host)}</td><td class='mono'>{escape(m.source)}</td>"
        f"<td>{escape(kit.FEED_LABEL.get(m.state, m.state))}</td><td class='sub'>{escape(m.why)}</td></tr>"
        for m in w.metric_feeds
    )
    body.append(kit.section(
        "2. 수집 누락", "미수신 지표, 감지 불가 레코드, 지표 수집 상태",
        _matrix(ctx) + ('<div class="panel flush"><table><thead><tr><th>안 오는 지표</th><th>원인</th><th>호스트</th><th>못 보는 레코드</th></tr></thead>'
         f"<tbody>{gap_rows}</tbody></table></div>" if gap_rows else kit.callout("ok", "팩 지표 모두 수신" if w.metric_feeds else "지표 수집 없음"))
        + ('<div class="panel flush" style="margin-top:.8rem"><table><thead><tr><th>호스트</th><th>소스</th><th>상태</th><th>설명</th></tr></thead>'
           f"<tbody>{feed_rows}</tbody></table></div>" if feed_rows else "")))

    # 3. 버전 검토
    sections = []
    for g in sorted(groups(active, ctx.hub.by_id), key=lambda g: (g["component"], g["installed"])):
        lines = "".join(
            f"<tr><td>{kit.sev_chip(ctx.severity_of(r['record_id']))}</td><td class='id'>{escape(r['record_id'])}</td>"
            f"<td class='mono'>{escape(', '.join(fixed_in(ctx.hub.by_id[r['record_id']], r['component'], r['installed'])) if r['record_id'] in ctx.hub.by_id else '—')}</td>"
            f"<td>{escape(STATE_LABEL[r['state']])}</td><td class='sub'>{escape((r['decided_by'] or '') + (' · ' + kit.short(r['decided_at']) if r['decided_at'] else ''))}</td></tr>"
            for r in sorted(g["items"], key=lambda r: (kit.sev_rank(ctx.severity_of(r["record_id"])), r["record_id"]))
        )
        up = g["upgrade"]
        plan = f" · {up.to} 이상이면 {up.of}건 중 {up.resolves}건 범위 밖" if up else ""
        sections.append(
            f"<h3 style='margin:1rem 0 .4rem;font-size:.95rem'>{escape(g['component'])} {escape(g['installed'])} — "
            f"{len(g['items'])}건 · 호스트 {escape(', '.join(g['hosts']))}{escape(plan)}</h3>"
            '<div class="panel flush"><table><thead><tr><th>심각도</th><th>레코드</th><th>이 판 이상</th><th>상태</th><th>결정</th></tr></thead>'
            f"<tbody>{lines}</tbody></table></div>"
        )
    logs = [x for x in ctx.hub.store.review_logs(200) if recent(x["at"])]
    log_rows = "".join(
        f"<tr><td class='when'>{escape(kit.short(x['at'], now))}</td><td>{escape(x['who'] or '—')}</td>"
        f"<td class='mono sub'>{escape(x['key'])}</td><td>{escape(STATE_LABEL.get(x['after'], x['after']))}</td>"
        f"<td class='sub'>{escape(x['note'] or '')}</td></tr>"
        for x in logs
    )
    body.append(kit.section(
        "3. 버전 검토", "환경에 해당하는 결함·취약점과 담당자 결정",
        ("".join(sections) or kit.nothing("해당 항목 없음"))
        + (f'<h3 style="margin:1.2rem 0 .4rem;font-size:.95rem">기간 안의 결정 {len(logs)}건</h3>'
           '<div class="panel flush"><table><thead><tr><th>때</th><th>누가</th><th>항목</th><th>결정</th><th>메모</th></tr></thead>'
           f"<tbody>{log_rows}</tbody></table></div>" if log_rows else "")))

    body.append('<p class="note">"마지막" 은 마지막 수신 시각입니다. 종료 여부는 표시하지 않습니다. 판정은 규칙 기반입니다.</p>')
    kit.CLOCK.set(ctx.now)
    return kit.shell(
        active="report",
        title="보고서",
        lede="인쇄용 보고서 · 감지, 수집 누락, 버전 검토 순",
        body="\n".join(body),
        now=now,
        nav=ctx.nav,
        here=here,
    )


def _action(ctx: Ctx, record_id: str) -> str:
    record = ctx.hub.by_id.get(record_id)
    if record is None or not record.workaround:
        return ""
    return record.workaround.strip().splitlines()[0]
