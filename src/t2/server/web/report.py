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
from . import source as source_page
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
        f'<div class="toolbar no-print">{switch}'
        f'<a class="btn" href="report.md?days={days}" download>원문 (Markdown)</a>'
        f'<a class="btn" href="report.json?days={days}" download>원문 (JSON)</a>'
        f'<span class="sub">인쇄(⌘P)로 PDF. 원문은 이 표의 재료를 가공 전 상태로 내보냅니다.</span></div>',
        f'<div class="report-head"><h2>T2 운영 보고서</h2><p class="sub">'
        f'{escape(since.strftime("%Y-%m-%d %H:%M"))} ~ {escape(now.strftime("%Y-%m-%d %H:%M"))} ({escape(kit.zone(now))}) · '
        f'레코드 {kit.n(ctx.hub.record_count)}건 · 팩 {len(ctx.hub.packs)}개 · 호스트 {len(ctx.hosts)}대</p></div>',
        kit.tiles(
            # 다른 화면의 "감지" 는 지금까지 전부입니다. 여기 숫자는 고른
            # 기간 안의 것이라, 이름이 같으면 둘 중 하나가 틀려 보입니다.
            kit.tile("이 기간 감지", kit.n(len(items)),
                     f"심각 {count['critical']} · 높음 {count['high']}", unit="건"),
            kit.tile("감지 불가", kit.n(len(w.blind_records)), "지표가 안 옴", unit="건"),
            kit.tile("수집 중단", kit.n(w.bad), f"전체 {len(w.metric_feeds)}길", unit="개"),
            kit.tile("패치 미검토", kit.n(len(opened)), f"전체 {len(active)}건", unit="건"),
        ),
    ]

    from .collect import _matrix
    from .hosts import board

    body.append(kit.section("0. 호스트", "", board(ctx)))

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

    # 2. 장애별 처리
    body.append(kit.section("2. 장애별 처리", "", _incidents(source_page.as_json(ctx, days=days), now)))

    # 3. 수집
    gap_rows = "".join(
        f"<tr><td class='mono'>{escape(g.name)}</td><td>{escape(g.kind)} · {escape(g.headline)}</td>"
        f"<td class='mono'>{escape(', '.join(g.hosts))}</td>"
        f"<td>{escape(', '.join(r.id for r in g.records) or '-')}</td></tr>"
        for g in w.gaps
    )
    feed_rows = "".join(
        f"<tr><td class='mono'>{escape(m.host)}</td><td class='mono'>{escape(m.source)}</td>"
        f"<td>{escape(kit.FEED_LABEL.get(m.state, m.state))}</td><td class='sub'>{escape(m.why)}</td></tr>"
        for m in w.metric_feeds
    )
    body.append(kit.section(
        "3. 수집 누락", "미수집 지표, 감지 불가 레코드, 지표 수집 상태",
        _matrix(ctx) + ('<div class="panel flush"><table><thead><tr><th>미수집 지표</th><th>원인</th><th>호스트</th><th>감지 불가 레코드</th></tr></thead>'
         f"<tbody>{gap_rows}</tbody></table></div>" if gap_rows else kit.callout("ok", "팩 지표 모두 수신" if w.metric_feeds else "지표 수집 없음"))
        + ('<div class="panel flush" style="margin-top:.8rem"><table><thead><tr><th>호스트</th><th>소스</th><th>상태</th><th>설명</th></tr></thead>'
           f"<tbody>{feed_rows}</tbody></table></div>" if feed_rows else "")))

    # 4. 버전 검토
    sections = []
    for g in sorted(groups(active, ctx.hub.by_id), key=lambda g: (g["component"], g["installed"])):
        lines = "".join(
            f"<tr><td>{kit.sev_chip(ctx.severity_of(r['record_id']))}</td><td class='id'>{escape(r['record_id'])}</td>"
            f"<td class='mono'>{escape(', '.join(fixed_in(ctx.hub.by_id[r['record_id']], r['component'], r['installed'])) if r['record_id'] in ctx.hub.by_id else '-')}</td>"
            f"<td>{escape(STATE_LABEL[r['state']])}</td><td class='sub'>{escape((r['decided_by'] or '') + (' · ' + kit.short(r['decided_at']) if r['decided_at'] else ''))}</td></tr>"
            for r in sorted(g["items"], key=lambda r: (kit.sev_rank(ctx.severity_of(r["record_id"])), r["record_id"]))
        )
        up = g["upgrade"]
        plan = f" · {up.to} 이상이면 {up.of}건 중 {up.resolves}건 범위 밖" if up else ""
        sections.append(
            f"<h3 style='margin:1rem 0 .4rem;font-size:.95rem'>{escape(g['component'])} {escape(g['installed'])} · "
            f"{len(g['items'])}건 · 호스트 {escape(', '.join(g['hosts']))}{escape(plan)}</h3>"
            '<div class="panel flush"><table><thead><tr><th>심각도</th><th>레코드</th><th>이 판 이상</th><th>상태</th><th>결정</th></tr></thead>'
            f"<tbody>{lines}</tbody></table></div>"
        )
    logs = [x for x in ctx.hub.store.review_logs(200) if recent(x["at"])]
    log_rows = "".join(
        f"<tr><td class='when'>{escape(kit.short(x['at'], now))}</td><td>{escape(x['who'] or '-')}</td>"
        f"<td class='mono sub'>{escape(x['key'])}</td><td>{escape(STATE_LABEL.get(x['after'], x['after']))}</td>"
        f"<td class='sub'>{escape(x['note'] or '')}</td></tr>"
        for x in logs
    )
    body.append(kit.section(
        "4. 버전 검토", "환경에 해당하는 결함·취약점과 담당자 결정",
        ("".join(sections) or kit.nothing("해당 항목 없음"))
        + (f'<h3 style="margin:1.2rem 0 .4rem;font-size:.95rem">기간 안의 결정 {len(logs)}건</h3>'
           '<div class="panel flush"><table><thead><tr><th>때</th><th>누가</th><th>항목</th><th>결정</th><th>메모</th></tr></thead>'
           f"<tbody>{log_rows}</tbody></table></div>" if log_rows else "")))

    # 5. 판정 근거
    body.append(kit.section(
        "5. 판정 근거", "이 판정이 어느 팩 판의 어느 레코드로 났는지와 그 레코드의 출처",
        _origin(ctx, [x for _, x in items])))

    body.append('<p class="note">"마지막" 은 마지막 수신 시각입니다. 종료 여부는 표시하지 않습니다. 판정은 규칙 기반입니다.</p>')
    kit.CLOCK.set(ctx.now)
    return kit.shell(
        active="report",
        title="보고서",
        lede="인쇄용 보고서 · 감지, 장애별 처리, 수집 누락, 버전 검토 순",
        body="\n".join(body),
        now=now,
        nav=ctx.nav,
        here=here,
    )


# 판정 때 적어 둔 해시와 지금 파일의 해시를 댄 결과.
SAME = "그대로"
MOVED = "그 뒤 바뀜"
GONE = "팩에서 빠짐"
BLANK = "안 적힘"


def _origin(ctx: Ctx, found: list) -> str:
    """감지된 레코드마다 **무엇으로 그 판정이 났는지.**

    보고서가 "11/16 에 Xid 48 이 났다" 까지만 말하면, 한 달 뒤에 같은 결론이
    다시 나오는지를 아무도 확인 못 합니다. 레코드는 팩 갱신으로 바뀌니까
    지금 파일을 읽는 것으로는 그때를 못 되짚습니다. 그래서 판정이 설 때
    적어 둔 해시를 지금 파일과 대 보고, 달라졌으면 달라졌다고 적습니다.
    """
    if not found:
        return kit.nothing("감지 안됨", "댈 판정이 없습니다.")
    now_sha = getattr(ctx.hub, "record_sha", {})
    seen: dict[str, tuple] = {}
    for x in found:
        rid = x.record_id
        kept = seen.get(rid)
        turns = max(getattr(x, "packs", 1), kept[1] if kept else 1)
        seen[rid] = (getattr(x, "sha", "") or (kept[0] if kept else ""), turns,
                     getattr(x, "pack", "") or (kept[2] if kept else ""))
    rows = []
    for rid in sorted(seen):
        sha, turns, pack = seen[rid]
        here = now_sha.get(rid)
        if not sha:
            state, loud = BLANK, False
        elif here is None:
            state, loud = GONE, True
        elif here == sha:
            state, loud = SAME, False
        else:
            state, loud = MOVED, True
        if turns > 1:
            state += f" · 기간 중 {turns}판"
        # 색이 아니라 굵기로 가릅니다. 보고서는 흑백으로 뽑힙니다.
        shown = f"<strong>{escape(state)}</strong>" if loud else f'<span class="sub">{escape(state)}</span>' 
        record = ctx.hub.by_id.get(rid)
        links = "".join(
            f'<div class="mono sub">{escape(r.url)}</div>'
            for r in (record.references if record else [])
        ) or '<span class="sub">없음</span>'
        rows.append(
            f"<tr><td><span class='id'>{escape(rid)}</span></td>"
            f"<td>{escape(pack or ctx.hub.pack_of.get(rid, '') or '-')}</td>"
            f"<td class='mono'>{escape(sha[:12] if sha else '-')}</td>"
            f"<td>{shown}</td>"
            f"<td>{links}</td></tr>"
        )
    return (
        '<div class="panel flush"><table><thead><tr><th>레코드</th><th>팩</th>'
        '<th>판정 때 레코드</th><th>지금</th><th>원문</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>"
        f'<p class="note">해시는 레코드 파일 sha256 의 앞 12자입니다. '
        f'"{BLANK}" 은 근거를 적기 전에 쌓인 기록입니다.</p>'
    )


def _action(ctx: Ctx, record_id: str) -> str:
    record = ctx.hub.by_id.get(record_id)
    if record is None or not record.workaround:
        return ""
    return record.workaround.strip().splitlines()[0]


# 사람이 처리 기록 창에서 적은 칸에 붙입니다. T2 가 확인한 사실과 같은 줄에
# 서 있어도 종이에서 구별돼야 합니다(source.LIMITS).
PERSON = '<span class="tag">사람 기록</span>'
EMPTY = '<span class="sub">미기록</span>'
NOW_LABEL = {"live": "진행중", "unknown": "모름"}


def _incidents(data: dict, now) -> str:
    """장애마다 원인 · 영향도 · 조치 방법 · 조치한 시각.

    재료는 report.json 과 **같은 덩어리**(source.as_json)입니다. 화면용으로 따로
    모으면 인쇄한 종이와 내려받은 원문이 다른 말을 할 수 있습니다. 빈 칸은
    채우지 않고 "미기록" 으로 둡니다.
    """
    if not data["장애"]:
        return kit.nothing("감지 안됨", f"레코드 {kit.n(data['대조한_것']['레코드'])}건과 대조했습니다.")
    blocks = []
    for i, x in enumerate(data["장애"], 1):
        rows = [
            ("원인", _cause(x["원인"])),
            ("영향도", _impact(x["영향도"], now)),
            ("조치 방법", _fix(x["조치_방법"])),
            ("조치한 시각", _done(x, now)),
        ]
        where = escape(x["host"]) + (f" · {escape(x['device'])}" if x["device"] else "")
        blocks.append(
            '<div class="panel flush inc">'
            f'<div class="inc-head"><span class="inc-no">{i}</span>{kit.sev_chip(x["severity"])}'
            f'<strong>{escape(x["title"] or x["record_id"])}</strong>'
            f'<span class="id">{escape(x["record_id"])}</span><span class="mono sub">{where}</span></div>'
            "<table><tbody>"
            + "".join(f'<tr><th scope="row">{label}</th><td>{cell}</td></tr>' for label, cell in rows)
            + "</tbody></table></div>"
        )
    return (
        f"<style>{INC_CSS}</style>" + "".join(blocks)
        + '<p class="note">"사람 기록" 은 감지 화면의 처리 기록 창에서 입력한 내용. '
        '"미기록" 은 입력 없음. 종료 여부는 사람 기록으로만 표시.</p>'
    )


def _text(value: str | None) -> str:
    """여러 줄 글. 줄바꿈은 살립니다. 레코드의 조치는 순서가 있는 단계입니다."""
    return "<br>".join(escape(line) for line in str(value or "").strip().splitlines())


def _cause(cause: dict) -> str:
    out = []
    if cause["설명"]:
        out.append(f"<div>{_text(cause['설명'])}</div>")
    if cause["무엇을_보고"]:
        out.append(f'<div class="sub">판정 근거 · {escape(" · ".join(cause["무엇을_보고"]))}</div>')
    if cause["실제로_들어온_줄"]:
        out.append(f'<code class="inc-line">{escape(cause["실제로_들어온_줄"])}</code>')
    return "".join(out) or EMPTY


def _impact(imp: dict, now) -> str:
    hits = imp["건수"]
    state = NOW_LABEL.get(imp["지금"]) or (
        f"마지막 발생 {imp['조용해진_지']} 전" if imp["조용해진_지"] else "모름")
    span = imp["이어진_시간"] or "모름"
    lines = [
        f"{kit.sev_label(imp['심각도'])} · 현재 {escape(state)}",
        f"처음 <span class='when'>{escape(kit.short(imp['처음'], now))}</span> · "
        f"마지막 <span class='when'>{escape(kit.short(imp['마지막'], now))}</span> · "
        + ("단발" if span == "한 번" else f"지속 {escape(span)}"),
        f"건수 {kit.n(hits) if hits is not None else '상태'} · "
        f"같은 문제 호스트 {imp['같은_레코드가_걸린_호스트_수']}대",
        "사업 영향 · " + (f"{escape(imp['사업_영향'])} {PERSON}" if imp["사업_영향"] else EMPTY),
    ]
    return "".join(f"<div>{line}</div>" for line in lines)


def _fix(fix: dict) -> str:
    out = []
    if fix["레코드가_적어_둔_것"]:
        out.append(f"<div>{_text(fix['레코드가_적어_둔_것'])}</div>")
    if fix["이것만_걸렸을_때"]:
        out.append(f'<div class="sub">단독 발생 시 · {_text(fix["이것만_걸렸을_때"])}</div>')
    return "".join(out) or '<span class="sub">레코드에 조치 없음</span>'


def _done(x: dict, now) -> str:
    """사람이 적은 것만. 아무도 안 적었으면 비워 두고 적을 곳을 가리킵니다."""
    people = x["사람이_적은_것"]
    lines = []
    if people["인지"]:
        a = people["인지"]
        lines.append(f"확인 <span class='when'>{escape(kit.short(a['시각'], now))}</span> · {escape(a['누가'] or '')}")
    for a in people["조치"]:
        lines.append(f"조치 <span class='when'>{escape(kit.short(a['시각'], now))}</span> · "
                     f"{escape(a['적은_사람'] or '')} · {escape(a['한_일'] or '')}")
    if people["종료"]:
        c = people["종료"]
        lines.append(f"종료 <span class='when'>{escape(kit.short(c['시각'], now))}</span> · {escape(c['누가'] or '')}"
                     + (f" · {escape(c['메모'])}" if c["메모"] else ""))
        if x["영향도"].get("종료_뒤_다시_남"):  # 종료 뒤에도 같은 장치에서 줄이 옴 (notes.current)
            lines.append(f'<span class="tag flag">종료 뒤 재발</span> 마지막 발생 '
                         f"<span class='when'>{escape(kit.short(x['영향도']['마지막'], now))}</span>")
    if lines:
        return "".join(f"<div>{line}</div>" for line in lines) + f"<div>{PERSON}</div>"
    go = kit.link("detect", host=x["host"], q=x["record_id"])
    return f'{EMPTY} <a class="no-print" href="{escape(go)}">감지 화면에서 기록</a>'


INC_CSS = """
.inc { margin: 0 0 .9rem; }
.inc-head { display: flex; gap: .6rem; align-items: baseline; flex-wrap: wrap;
            padding: .75rem 1rem; border-bottom: 1px solid var(--hairline); }
.inc-head .inc-no { color: var(--faint); font-variant-numeric: tabular-nums; min-width: 1.2rem; }
.inc table { table-layout: fixed; }
.inc th { width: 6.5rem; padding: .7rem 1rem; font-size: .8rem; color: var(--muted);
          border-bottom: 0; border-top: 1px solid var(--hairline); vertical-align: top; }
.inc tr:first-child th { border-top: 0; }
.inc td { padding: .7rem 1rem; line-height: 1.6; }
.inc td > div + div { margin-top: .15rem; }
.inc-line { display: block; margin-top: .35rem; padding: .35rem .5rem; border-radius: 6px;
            background: var(--sunken); font-size: .76rem; white-space: pre-wrap; overflow-wrap: anywhere; }
"""
