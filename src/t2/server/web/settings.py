"""④ 설정 — 등록된 호스트 · 긁는 대상 · 팩 · 레코드 · 서버. **읽기만 합니다.**

설정을 여기서 고치지 않습니다. 고치는 곳은 파일(scrape-targets.yaml, 팩)과
명령(`t2 collect --standing`)입니다 — 화면에서 고치면 파일과 화면이 어긋나고,
어긋난 쪽을 아무도 모릅니다. 이 화면은 "지금 서버가 무엇을 들고 있나" 를 답합니다.
"""

from __future__ import annotations

import os
from html import escape

import yaml

from ...models import Axis
from ..watch import plain_error
from . import kit
from .context import Ctx
from .kit import SEVERITIES

TABS = (("hosts", "호스트"), ("targets", "수집 대상"), ("packs", "팩"), ("records", "레코드"), ("server", "서버"))
PAGE = 50


def render(ctx: Ctx, *, tab: str = "hosts", query: dict | None = None, auto: int | None = None, here: str = "settings") -> str:
    query = query or {}
    tab = tab if tab in dict(TABS) else "hosts"
    bar = kit.chips("", [(label, f"settings?tab={key}", key == tab, None) for key, label in TABS])
    body = {
        "hosts": _hosts, "targets": _targets, "packs": _packs, "records": _records, "server": _server,
    }[tab](ctx, query)
    kit.CLOCK.set(ctx.now)
    return kit.shell(
        active="settings",
        title="설정",
        lede="현재 서버 구성 (읽기 전용) · 변경은 설정 파일과 명령으로",
        body=f'<div class="toolbar">{bar}</div>{body}',
        now=ctx.now,
        nav=ctx.nav,
        auto=auto,
        here=here,
    )


def _hosts(ctx: Ctx, query: dict) -> str:
    standings = ctx.hub.store.standings()
    w = ctx.watch
    per_hits: dict[str, int] = {}
    for x in [*ctx.episodes, *ctx.findings]:
        per_hits[x.host] = per_hits.get(x.host, 0) + 1
    per_review: dict[str, int] = {}
    for r in ctx.active:
        for h in r["hosts"]:
            per_review[h] = per_review.get(h, 0) + 1
    if not w.hosts:
        return kit.nothing("등록된 호스트가 없습니다",
                           "호스트는 따로 등록하지 않습니다. 로그·지표·버전 정보 중 하나가 들어오면 그 이름으로 생깁니다.")
    rows = []
    for h in w.hosts:
        raw = standings.get(h.name)
        comps, hw = {}, {}
        if raw:
            try:
                data = yaml.safe_load(raw[0]) or {}
                comps = data.get("components") or {}
                hw = data.get("hardware") or {}
            except yaml.YAMLError:
                pass
        comp_txt = "<br>".join(f"<span class='mono'>{escape(str(k))}</span> {escape(str(v))}" for k, v in comps.items()) or '<span class="sub">없음</span>'
        hw_txt = "<br>".join(f"{escape(str(k))}: {escape(str(v))}" for k, v in hw.items())
        sources = sorted({m.source for m in h.metrics} | {x.source for x in h.lines})
        rows.append(
            "<tr>"
            f'<td data-label="호스트"><a class="host-link" href="detect?host={escape(h.name)}">{escape(h.name)}</a></td>'
            f'<td data-label="버전 정보">{kit.feed_dot(h.standing, "올라온 적 없음" if h.standing == "never" else kit.ago(h.standing_at, ctx.now))}</td>'
            f'<td data-label="구성 요소">{comp_txt}{("<div class=sub>" + hw_txt + "</div>") if hw_txt else ""}</td>'
            f'<td data-label="받는 소스" class="mono sub">{escape(", ".join(sources) or "-")}</td>'
            f'<td data-label="걸린 것" class="num"><a href="detect?host={escape(h.name)}">{per_hits.get(h.name, 0)}</a></td>'
            f'<td data-label="버전 항목" class="num"><a href="review?state=all&host={escape(h.name)}">{per_review.get(h.name, 0)}</a></td>'
            "</tr>"
        )
    return (
        '<div class="panel flush"><table class="fold"><thead><tr><th>호스트</th><th>버전 정보</th>'
        '<th>구성 요소 · 하드웨어</th><th>수신 소스</th><th class="num">감지</th><th class="num">버전 항목</th>'
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


def _targets(ctx: Ctx, query: dict) -> str:
    rows = []
    stored = {t["url"]: t for t in ctx.hub.store.targets()}
    configured = list(getattr(ctx.hub, "targets", []) or [])
    urls = [t.url for t in configured] + [u for u in stored if u not in {t.url for t in configured}]
    if not urls:
        return kit.nothing(
            "수집 대상 없음",
            "T2 서버가 exporter 를 수집하려면 대상 파일을 지정해 실행합니다. 푸시 수신(POST /metrics)만 써도 됩니다.",
            extra=kit.code("t2 serve --bind 0.0.0.0 --scrape /etc/t2/scrape-targets.yaml\n\n"
                           "# /etc/t2/scrape-targets.yaml\nschema: 1\nevery: 60\ntargets:\n"
                           "  - url: http://10.0.0.11:9400/metrics\n    host: gpu-07\n    source: dcgm"))
    by_url = {t.url: t for t in configured}
    for url in urls:
        t = stored.get(url, {})
        conf = by_url.get(url)
        host = conf.host if conf else t.get("host")
        source = conf.source if conf else t.get("source")
        every = conf.every if conf else t.get("every")
        state = "down" if t.get("error") else ("ok" if t.get("last_ok") else "never")
        rows.append(
            "<tr>"
            f'<td class="mono" data-label="주소">{escape(url)}</td>'
            f'<td data-label="호스트" class="mono">{escape(str(host))}</td>'
            f'<td data-label="소스" class="mono">{escape(str(source))}</td>'
            f'<td data-label="주기" class="num">{escape(str(every))}초</td>'
            f'<td data-label="상태">{kit.feed_dot(state)}'
            + (f'<div class="sub" title="{escape(str(t.get("error")))}">{escape(plain_error(str(t.get("error")), raw=False))}</div>'
               if state == "down" else "")
            + f'<div class="sub">마지막 성공 {escape(kit.ago(t.get("last_ok"), ctx.now) or "없음")}'
            + (f' · 연속 실패 {t.get("fails")}회' if t.get("fails") else "") + "</div></td>"
            "</tr>"
        )
    return (
        '<div class="panel flush"><table class="fold"><thead><tr><th>주소</th><th>호스트</th><th>소스</th>'
        f'<th class="num">주기</th><th>상태</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
        '<p class="note">대상은 파일로 고칩니다. 고치고 나면 서버를 다시 띄워야 읽습니다(<code>systemctl restart t2</code>).</p>'
    )


def _packs(ctx: Ctx, query: dict) -> str:
    hub = ctx.hub
    cards = []
    for pack in hub.packs:
        records = [hub.by_id[i] for i in pack.record_ids if i in hub.by_id]
        sev = [kit.Part(f"sev-{s}", kit.sev_label(s), sum(1 for r in records if r.severity.value == s)) for s in SEVERITIES]
        axes = {a.value: sum(1 for r in records if a in r.decided_by) for a in Axis}
        declared = hub.declared.get(pack.name, {})
        sources = sorted({o.get("source") for o in declared.get("observations", []) if o.get("source")})
        metrics = sorted({n for m in declared.get("metrics", []) for n in m.get("names", [])})
        fresh = declared.get("freshness") or {}
        drafts = sum(1 for r in records if r.status.value != "verified")
        body = (
            f'<p class="sub">{escape(pack.description)}</p>'
            + (kit.segbar(sev, name=pack.name + " 심각도") + kit.legend(sev, zeros=False) if records else '<p class="mark-empty">레코드 없음</p>')
            + '<table class="plain" style="margin-top:.8rem"><tbody>'
            f"<tr><th>판정 방식</th><td>로그 {axes['signature']} · 지표 {axes['metric']} · 버전 {axes['version']}</td></tr>"
            f"<tr><th>검증</th><td>검증됨 {len(records) - drafts} · 초안 {drafts}</td></tr>"
            f"<tr><th>보는 줄</th><td class='mono'>{escape(', '.join(sources) or '-')}</td></tr>"
            f"<tr><th>보는 지표</th><td class='mono'>{escape(', '.join(metrics) or '-')}</td></tr>"
            f"<tr><th>지연 기준</th><td class='mono'>{escape(', '.join(f'{k} {v}' for k, v in fresh.items()) or '-')}</td></tr>"
            "</tbody></table>"
            f'<p class="more-note"><a class="host-link" href="settings?tab=records&pack={escape(pack.name)}">레코드 보기</a> · '
            f'<a class="host-link" href="detect?pack={escape(pack.name)}">감지 보기</a></p>'
        )
        cards.append(kit.card(body, title=f"{pack.name} · {pack.records}건"))
    return f'<div class="grid2">{"".join(cards)}</div>'


def _records(ctx: Ctx, query: dict) -> str:
    hub = ctx.hub
    q = (query.get("q") or "").strip().lower()
    pack = query.get("pack") or ""
    sev = query.get("severity") or ""
    axis = query.get("axis") or ""
    status = query.get("status") or ""
    try:
        page = max(1, int(query.get("page") or 1))
    except ValueError:
        page = 1
    found = []
    for r in hub.records:
        if pack and hub.pack_of.get(r.id) != pack:
            continue
        if sev and r.severity.value != sev:
            continue
        if axis and axis not in [a.value for a in r.decided_by]:
            continue
        if status and r.status.value != status:
            continue
        if q and q not in (r.id + " " + r.title + " " + " ".join(r.aliases)).lower():
            continue
        found.append(r)
    found.sort(key=lambda r: (r.severity.rank, r.id))
    pages = max(1, (len(found) + PAGE - 1) // PAGE)
    page = min(page, pages)
    shown = found[(page - 1) * PAGE: page * PAGE]

    def opts(name, values, now):
        return f'<select name="{name}"><option value="">{escape(values[0][1])}</option>' + "".join(
            f'<option value="{escape(v)}"{" selected" if v == now else ""}>{escape(t)}</option>' for v, t in values[1:]
        ) + "</select>"

    form = (
        '<form method="get" action="settings" class="inline" style="margin-bottom:1rem">'
        '<input type="hidden" name="tab" value="records">'
        f'<input type="search" name="q" value="{escape(q)}" placeholder="id · 제목 · CVE" size="22">'
        + opts("pack", [("", "팩 전체")] + [(p.name, p.name) for p in hub.packs], pack)
        + opts("severity", [("", "심각도 전체")] + [(s, kit.sev_label(s)) for s in SEVERITIES], sev)
        + opts("axis", [("", "축 전체"), ("signature", "로그"), ("metric", "지표"), ("version", "버전")], axis)
        + opts("status", [("", "검증 전체"), ("verified", "검증됨"), ("draft", "초안")], status)
        + '<button class="btn primary" type="submit">찾기</button></form>'
    )
    live: dict[str, set[str]] = {}
    for x in [*ctx.episodes, *ctx.findings]:
        live.setdefault(x.record_id, set()).add(x.host)
    rows = []
    for r in shown:
        on = live.get(r.id)
        hit = (f'<a class="tag flag" href="{escape(kit.link("detect", pack=hub.pack_of.get(r.id)))}">감지 중 · {len(on)}대</a>'
               if on else "")
        axes = ", ".join({"signature": "로그", "metric": "지표", "version": "버전"}[a.value] for a in r.decided_by)
        looks = [f"{s.source}: {s.pattern}" for s in r.every_signature][:2] + [f"{m.name} {m.condition}" for m in r.metrics]
        looks += [f"{a.component} {a.versions}" for a in [*r.affected, *r.affected_all] if a.versions][:2]
        rows.append(
            "<tr>"
            f'<td data-label="심각도">{kit.sev_chip(r.severity.value)}</td>'
            f'<td data-label="레코드"><span class="id">{escape(r.id)}</span>'
            + ('<span class="draft">초안</span>' if r.status.value != "verified" else "")
            + (" " + hit if hit else "")
            + f'<span class="title">{escape(r.title)}</span>'
            + "".join(f'<div class="line">{escape(x)}</div>' for x in looks[:3])
            + (f'<div class="sub" style="margin-top:.3rem">조치 · {escape(r.workaround.strip().splitlines()[0])}</div>' if r.workaround else "")
            + "</td>"
            f'<td data-label="팩" class="mono sub">{escape(hub.pack_of.get(r.id, ""))}</td>'
            f'<td data-label="축">{escape(axes)}</td>'
            f'<td data-label="출처" class="sub">{escape(r.source or "손으로 씀")}</td>'
            "</tr>"
        )
    nav = ""
    if pages > 1:
        def at(p):
            return kit.link("settings", tab="records", q=q, pack=pack, severity=sev, axis=axis, status=status, page=p)
        prev = f'<a class="tool" href="{escape(at(page - 1))}">이전</a>' if page > 1 else ""
        nxt = f'<a class="tool" href="{escape(at(page + 1))}">다음</a>' if page < pages else ""
        nav = f'<div class="toolbar" style="margin-top:1rem">{prev}<span class="sub">{page} / {pages}쪽</span>{nxt}</div>'
    table = (
        '<div class="panel flush"><table class="fold fixed"><colgroup><col style="width:6rem"><col>'
        '<col style="width:7rem"><col style="width:6rem"><col style="width:10rem"></colgroup>'
        "<thead><tr><th>심각도</th><th>레코드 · 무엇을 보나</th><th>팩</th><th>축</th><th>출처</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div>"
        if rows else kit.nothing("찾는 레코드가 없습니다", "조건을 줄여 보세요.")
    )
    return form + f'<p class="sub" style="margin-bottom:.6rem">{kit.n(len(found))}건 · 전체 {kit.n(hub.record_count)}건</p>' + table + nav


def _server(ctx: Ctx, query: dict) -> str:
    hub = ctx.hub
    path = hub.db_path
    size = ""
    try:
        size = f"{os.path.getsize(path) / 1024:.0f} KB"
    except OSError:
        size = "모름"
    reviewer = ctx.reviewer
    rows = [
        ("팩 경로", str(hub.packs_dir)),
        ("발생 기록", f"{path} · {size}"),
        ("시작한 때", kit.short(hub.started_at, ctx.now) if hub.started_at else "-"),
        ("레코드", f"{kit.n(hub.record_count)}건 · 팩 {len(hub.packs)}개 · 마스크 {len(hub.masks)}개"),
        ("버전 점검 주기", f"{reviewer.every / 3600:g}시간"),
        ("수집 대상", f"{len(getattr(hub, 'targets', []) or [])}곳"),
        ("수신 API", "POST /lines · POST /metrics · PUT /standing/<호스트>"),
        ("조회 API", "GET /episodes · /findings · /intake · /review.json · /review.md · /health"),
    ]
    table = "".join(f"<tr><th>{escape(k)}</th><td class='mono'>{escape(v)}</td></tr>" for k, v in rows)
    return (
        kit.card(f'<table class="plain"><tbody>{table}</tbody></table>', title="서버")
        + '<p class="note">인증 없음 · 기본 바인드 127.0.0.1. 외부에 열 경우 앞단에 인증 프록시를 두고 '
        "<code>--bind</code> 로 지정하세요. 열려 있으면 누구나 발생 기록을 넣고 검토 결정을 바꿀 수 있습니다.</p>"
    )
