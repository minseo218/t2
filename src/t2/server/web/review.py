"""③ 버전 검토 — 우리 환경이 해당하는 결함·취약점을 담당자가 정합니다.

매일(그리고 상시 사실이 올라올 때마다) `t2 scan` 과 같은 규칙으로 호스트를
점검해 체크리스트로 남깁니다. 담당자는 **패치 필요 / 패치 불필요** 를 정합니다.

**사람이 움직이는 단위는 레코드가 아니라 판입니다.** 그래서 (구성 요소, 깔린 판)
으로 묶고, 묶음마다 "이 판으로 올리면 몇 건 중 몇 건이 범위 밖" 을 같이
적습니다 — 같은 비교를 후보 판으로 다시 돌린 결과라 추측이 아닙니다.

자바스크립트가 없어서 결정은 `<form method="post">` 입니다. 저장하고 나면 그
묶음 자리로 돌아옵니다(#g-…).
"""

from __future__ import annotations

import json
from html import escape
from urllib.parse import quote

from ..review import STATE_LABEL, fixed_in, groups
from . import kit
from .context import Ctx
from .kit import SEVERITIES

STATE_TONE = {"open": "rv-open", "needed": "rv-needed", "not_needed": "rv-not_needed"}


def _anchor(component: str, installed: str) -> str:
    raw = f"{component}-{installed}"
    return "g-" + "".join(c if c.isalnum() else "-" for c in raw)


def render(
    ctx: Ctx,
    *,
    state: str | None = "open",
    severity: str | None = None,
    host: str | None = None,
    saved: int | None = None,
    auto: int | None = None,
    here: str = "review",
    saved_as: str | None = None,
) -> str:
    hub = ctx.hub
    reviewer = ctx.reviewer
    runs = ctx.runs
    run = runs[0] if runs else None
    active = ctx.active
    body: list[str] = []

    if saved is not None:
        label = STATE_LABEL.get(saved_as or "", "")
        what = f"{saved}건을 ‘{label}’ 으로 저장했습니다" if label else f"{saved}건을 저장했습니다"
        body.append(kit.callout(
            "ok", what, "결정 이력에 기록했습니다. 잘못 선택했다면 해당 목록에서 ‘미검토로’ 를 누르세요.",
            href=_link(saved_as, None, None) if label else "#log", go=f"{label} 목록 보기" if label else "결정 기록"))
    if reviewer.error:
        body.append(kit.callout("bad", "점검 실패", escape(reviewer.error)))

    standings = hub.store.standings()
    if not standings:
        body.append(kit.nothing(
            "버전 정보가 있는 호스트 없음",
            "버전 검토에는 호스트별 구성 요소 버전이 필요합니다. 아래 cron 을 등록하세요.",
            extra=kit.code("17 7 * * * /opt/t2/venv/bin/t2 collect --standing --out /tmp/standing.yaml && "
                           "curl -sfT /tmp/standing.yaml http://t2:8420/standing/$(hostname)")))
        return _shell(ctx, body, auto, here)

    version_records = sum(1 for r in hub.records if "version" in [a.value for a in r.decided_by])
    head = (
        f'<div class="panel run-head"><div class="run-facts">'
        f"<span>마지막 점검 <b>{escape(kit.short(run['at'], ctx.now)) if run else '아직 없음'}</b>"
        f"{' · ' + escape(kit.ago(run['at'], ctx.now)) if run else ''}</span>"
        f"<span>다음 예정 <b>{escape(kit.short(reviewer.next_at, ctx.now)) if reviewer.next_at else f'{reviewer.every / 3600:g}시간마다'}</b></span>"
        f"<span>호스트 <b>{len(standings)}대</b></span>"
        f"<span>버전 레코드 <b>{kit.n(version_records)}건</b></span>"
        "</div>"
        '<form method="post" action="review/scan" class="inline">'
        '<button class="btn primary" type="submit">지금 다시 점검</button></form></div>'
    )
    body.append(head)

    if run and (run["added"] or run["changed"]):
        touched = {r["record_id"] for r in active}
        hit_added = [i for i in run["added"] if i in touched]
        hit_changed = [i for i in run["changed"] if i in touched]
        body.append(kit.callout(
            "info",
            f"팩 갱신: 새 레코드 {len(run['added'])}건 · 변경 {len(run['changed'])}건",
            f"환경 해당: 신규 {len(hit_added)}건 · 변경 {len(hit_changed)}건"
            + (f' <span class="mono">{escape(", ".join((hit_added + hit_changed)[:8]))}</span>' if hit_added or hit_changed else ""),
        ))
    if ctx.first_run and run and run["at"] == ctx.first_run:
        body.append(kit.callout("info", "첫 점검",
                                "이번 결과가 기준선이 됩니다. \"신규\" 은 다음 점검부터 집계합니다."))

    opened = [r for r in active if r["state"] == "open"]
    new = [r for r in active if ctx.is_new(r)]
    gone7 = [r for r in ctx.reviews if r["gone_at"] and (kit.since(r["gone_at"], ctx.now) or kit.timedelta(days=99)).days < 7]
    unchecked = run["unchecked"] if run else []
    gkey = lambda r: (r["component"], r["installed"])  # noqa: E731
    g_state: dict[tuple[str, str], str] = {}
    for r in active:
        k = gkey(r)
        if r["state"] == "open":
            g_state[k] = "open"
        elif g_state.get(k) != "open":
            g_state[k] = "needed" if "needed" in (r["state"], g_state.get(k)) else r["state"]
    g_open = [k for k, v in g_state.items() if v == "open"]
    g_need = [k for k, v in g_state.items() if v == "needed"]
    g_skip = [k for k, v in g_state.items() if v == "not_needed"]
    body.append(kit.tiles(
        kit.tile("미검토", kit.n(len(g_open)), f"CVE·결함 {kit.n(len(opened))}건", unit="개 판",
                 tone="accent" if g_open else "", href="review?state=open"),
        kit.tile("패치 필요", kit.n(len(g_need)), unit="개 판", href="review?state=needed"),
        kit.tile("불필요", kit.n(len(g_skip)), unit="개 판", href="review?state=not_needed"),
        kit.tile("신규", kit.n(len(new)), "기준선 이후", unit="건", tone="accent" if new else ""),
        kit.tile("범위 이탈", kit.n(len(gone7)), "최근 7일", unit="건", href="#gone"),
        kit.tile("버전 정보 없음", kit.n(len({n for u in unchecked for n in (u.get('needs') or [])})),
                 f"호스트 {len({u['host'] for u in unchecked})}대", unit="종", href="#unchecked"),
    ))

    def gnames(keys):
        return tuple(f"{c} {v}" for c, v in sorted(keys))

    parts = [
        kit.Part("rv-open", "미검토", len(g_open), "review?state=open", gnames(g_open)),
        kit.Part("rv-needed", "패치 필요", len(g_need), "review?state=needed", gnames(g_need)),
        kit.Part("rv-not_needed", "불필요", len(g_skip), "review?state=not_needed", gnames(g_skip)),
    ]
    sev_detail = {s: [] for s in SEVERITIES}
    for r in opened:
        sev = ctx.severity_of(r["record_id"])
        if sev in sev_detail:
            sev_detail[sev].append(f"{r['component']} {r['installed']} · {r['record_id']}")
    sev_parts = [
        kit.Part(f"sev-{s}", kit.sev_label(s), len(sev_detail[s]), _link(state, s, host), tuple(sev_detail[s]))
        for s in SEVERITIES
    ]
    body.append(
        '<div class="grid2" style="margin-bottom:1.2rem">'
        + kit.card(kit.segbar(parts, tall=True, name="검토 진행") + kit.legend(parts), title="검토 진행 (판 단위)")
        + kit.card(kit.segbar(sev_parts, tall=True, name="미검토 심각도") + kit.legend(sev_parts),
                   title="미검토 CVE·결함 심각도")
        + "</div>"
    )
    body.append(_inventory(ctx))

    # 좁히기 — 상태는 칩, 심각도·호스트는 드롭다운
    states = [("미검토", _link("open", severity, host), state == "open", len(g_open)),
              ("패치 필요", _link("needed", severity, host), state == "needed", len(g_need)),
              ("불필요", _link("not_needed", severity, host), state == "not_needed", len(g_skip)),
              ("전체", _link("all", severity, host), state in (None, "all"), len(g_state))]
    hosts = sorted({h for r in active for h in r["hosts"]})
    host_items = [("전체", _link(state, severity, None), not host, None)] + [
        (h, _link(state, severity, h), host == h, None) for h in hosts
    ]
    sev_items = [("전체", _link(state, None, host), not severity, None)] + [
        (kit.sev_label(s), _link(state, s, host), severity == s, None) for s in SEVERITIES
    ]
    body.append(
        '<div class="filters">' + kit.chips("", states)
        + kit.dropdown("심각도", sev_items) + kit.dropdown("호스트", host_items) + "</div>"
    )

    shown = [
        r for r in active
        if (state in (None, "all") or r["state"] == state)
        and (not severity or ctx.severity_of(r["record_id"]) == severity)
        and (not host or host in r["hosts"])
    ]
    if not shown:
        body.append(kit.nothing("해당 항목 없음",
                                "미검토 0건이면 오늘 검토 완료. 필터가 걸려 있다면 전체에는 남아 있을 수 있습니다."))
    else:
        cards = []
        all_groups = groups(shown, hub.by_id)
        all_groups.sort(key=lambda g: (
            min(kit.sev_rank(ctx.severity_of(r["record_id"])) for r in g["items"]),
            -len(g["items"]), g["component"]))
        for g in all_groups:
            cards.append(_group(ctx, g, here_link=_link(state, severity, host)))
        body.append(kit.section("판별 검토", "구성 요소·설치 버전별 · 묶음 또는 항목 단위로 결정",
                                f'<div class="stack-gap">{"".join(cards)}</div>'))

    body.append(_gone(ctx))
    body.append(_unchecked(ctx, unchecked))
    body.append(_log(ctx))
    return _shell(ctx, body, auto, here)


def _shell(ctx, body, auto, here) -> str:
    kit.CLOCK.set(ctx.now)
    return kit.shell(
        active="review",
        title="버전 검토",
        lede="매일 버전 점검으로 환경에 해당하는 결함·취약점을 찾고, 담당자가 패치 필요 여부를 결정합니다.",
        body="\n".join(x for x in body if x),
        now=ctx.now,
        nav=ctx.nav,
        auto=auto,
        here=here,
    )


def _link(state, severity, host) -> str:
    return kit.link("review", state=state, severity=severity, host=host)


def _group(ctx: Ctx, g: dict, here_link: str) -> str:
    hub = ctx.hub
    anchor = _anchor(g["component"], g["installed"])
    items = sorted(g["items"], key=lambda r: (kit.sev_rank(ctx.severity_of(r["record_id"])), r["record_id"]))
    counts = {s: 0 for s in SEVERITIES}
    for r in items:
        s = ctx.severity_of(r["record_id"])
        counts[s if s in counts else "info"] += 1
    parts = [kit.Part(f"sev-{s}", kit.sev_label(s), c) for s, c in counts.items()]
    up = g["upgrade"]
    if up:
        plan = (f"<b>{escape(up.to)}</b> 이상으로 올리면 {up.of}건 중 <b>{up.resolves}건</b> 해당 없음"
                + (f" (나머지 {len(items) - up.of}건은 다른 구성 요소 조건이 있어 항목별 조치 참고)" if len(items) > up.of else ""))
    elif len(items) == 1:
        record = hub.by_id.get(items[0]["record_id"])
        bounds = fixed_in(record, g["component"], g["installed"]) if record else []
        plan = (f"<b>{escape(', '.join(bounds))}</b> 이상이면 해당 없음" if bounds else "레코드 조치 참고")
    else:
        plan = "한 버전으로 모두 해결되는 후보 없음 · 항목별 조치 참고"
    keys = [r["key"] for r in items]
    rows = "".join(_item(ctx, r, anchor) for r in items)
    open_n = sum(1 for r in items if r["state"] == "open")
    why = _why(ctx, items)
    return (
        f'<div class="panel group" id="{anchor}">'
        f'<div class="g-head"><div><h3><span class="mono">{escape(g["component"])}</span> {escape(g["installed"])}</h3>'
        f'<div class="sub">호스트 {len(g["hosts"])}대 · <span class="mono">{escape(", ".join(g["hosts"]))}</span></div></div>'
        f'<div class="g-count"><b>{len(items)}</b>건 · 미검토 {open_n}</div></div>'
        f'{kit.segbar(parts, name=g["component"] + " 심각도")}{kit.legend(parts, zeros=False)}'
        f'{why}<p class="plan">조치 · {plan}</p>'
        f'{_decide_form(keys, anchor, "묶음 전체", here_link, ctx.who)}'
        f'{_ticket(ctx, g, items)}'
        f'<details class="more items"{" open" if len(items) <= 6 else ""}><summary>항목 {len(items)}건 · 개별 결정</summary>'
        '<div class="panel flush" style="box-shadow:none;border:1px solid var(--hairline)">'
        '<table class="fold"><thead><tr><th>상태</th><th>레코드</th><th>영향 범위</th><th>이 판 이상</th>'
        f'<th>최초 감지</th><th class="no-print">정하기</th></tr></thead><tbody>{rows}</tbody></table></div>'
        "</details></div>"
    )


IMPACTS = (
    ("code execution", "코드 실행"),
    ("escalation of privileges", "권한 상승"),
    ("privilege escalation", "권한 상승"),
    ("denial of service", "서비스 거부"),
    ("information disclosure", "정보 노출"),
    ("data tampering", "데이터 변조"),
)


def impacts(record) -> list[str]:
    """공지가 적은 영향. 레코드 details 의 영문 문구를 그대로 찾아 옮깁니다."""
    text = (record.details or "").lower() if record else ""
    out: list[str] = []
    for needle, word in IMPACTS:
        if needle in text and word not in out:
            out.append(word)
    return out


def _why(ctx: Ctx, items: list[dict]) -> str:
    """패치가 왜 필요한가. 영향별 건수와 가장 급한 항목."""
    count: dict[str, int] = {}
    for r in items:
        for word in impacts(ctx.hub.by_id.get(r["record_id"])):
            count[word] = count.get(word, 0) + 1
    if not count:
        return ""
    chips = "".join(
        f'<span class="impact">{escape(w)} <b>{c}</b></span>'
        for w, c in sorted(count.items(), key=lambda kv: -kv[1])
    )
    return f'<div class="why-line"><span class="sub">영향</span>{chips}</div>'


def _item(ctx: Ctx, r: dict, anchor: str) -> str:
    record = ctx.hub.by_id.get(r["record_id"])
    sev = ctx.severity_of(r["record_id"])
    title = record.title if record else ""
    cves = [a for a in (record.aliases if record else []) if a.startswith("CVE-")]
    ranges = []
    if record:
        for a in [*record.affected, *record.affected_all]:
            if a.component == r["component"] and a.versions:
                ranges.append(a.versions)
    bounds = fixed_in(record, r["component"], r["installed"]) if record else []
    tags = ""
    if ctx.is_new(r):
        tags += '<span class="tag new">신규</span> '
    if r.get("flag"):
        tags += f'<span class="tag flag">{escape(r["flag"])}</span> '
    if record and record.status.value != "verified":
        tags += '<span class="draft">초안</span>'
    decided = ""
    if r["state"] != "open":
        who = escape(r["decided_by"] or "이름 없음")
        decided = f'<div class="sub">{who} · {escape(kit.short(r["decided_at"], ctx.now))}</div>'
    if r.get("note"):
        decided += f'<div class="sub">메모 · {escape(r["note"])}</div>'
    action = ""
    hits = impacts(record)
    if hits:
        action = f'<div class="sub" style="margin-top:.3rem">영향 · {escape(", ".join(hits))}</div>'
    return (
        "<tr>"
        f'<td data-label="상태"><span class="rv {STATE_TONE[r["state"]]}">{escape(STATE_LABEL[r["state"]])}</span>{decided}</td>'
        f'<td data-label="레코드">{kit.sev_chip(sev)} <span class="id">{escape(r["record_id"])}</span> {tags}'
        f'<span class="title">{escape(title)}</span>'
        + (f'<span class="sub mono">{escape(", ".join(cves))}</span>' if cves and cves[0] not in r["record_id"] else "")
        + f"{action}</td>"
        f'<td data-label="영향 범위" class="mono sub">{escape(" | ".join(ranges) or "-")}</td>'
        f'<td data-label="이 판 이상" class="mono">{escape(", ".join(bounds) or "-")}</td>'
        f'<td data-label="최초 감지" class="when">{escape(kit.short(r["first_at"], ctx.now))}</td>'
        f'<td class="no-print">{_mini_form(r["key"], r["state"], anchor, ctx.who)}</td>'
        "</tr>"
    )


def _inventory(ctx: Ctx) -> str:
    """구성 요소마다 **어느 판에 몇 대**가 있고 그 판에 몇 건이 걸렸는지.

    "드라이버 판이 셋으로 갈려 있고, 그중 535 쪽 세 대에만 29건" 이 한 줄에
    보입니다. 판을 맞추는 것 자체가 조치인 경우가 많습니다.
    """
    import yaml

    per: dict[str, dict[str, set[str]]] = {}
    for host, (text, _at) in ctx.hub.store.standings().items():
        try:
            comps = (yaml.safe_load(text) or {}).get("components") or {}
        except yaml.YAMLError:
            continue
        if not isinstance(comps, dict):
            continue
        for comp, ver in comps.items():
            per.setdefault(str(comp), {}).setdefault(str(ver), set()).add(host)
    hits: dict[tuple[str, str], int] = {}
    opened: dict[tuple[str, str], int] = {}
    for r in ctx.active:
        k = (r["component"], r["installed"])
        hits[k] = hits.get(k, 0) + 1
        if r["state"] == "open":
            opened[k] = opened.get(k, 0) + 1
    comps = sorted(c for c in per if any((c, v) in hits for v in per[c]))
    if not comps:
        return ""
    rows = []
    for comp in comps:
        versions = sorted(per[comp], key=lambda v: (-hits.get((comp, v), 0), v))
        segs = []
        total = sum(len(h) for h in per[comp].values())
        for v in versions:
            n_hosts = len(per[comp][v])
            n_hit = hits.get((comp, v), 0)
            tone = "inv-hit" if n_hit else "inv-clean"
            tip = f"{comp} {v} · {n_hosts}대 · 해당 {n_hit}건 · 미검토 {opened.get((comp, v), 0)}건"
            href = "#" + _anchor(comp, v) if n_hit else ""
            inner = (f'<b class="mono">{escape(v)}</b><span>{n_hosts}대 · {n_hit}건</span>'
                     f'<span class="tip">{escape(tip)}</span>')
            tag = "a" if href else "span"
            attr = f' href="{escape(href)}"' if href else ' tabindex="0"'
            segs.append(f'<{tag} class="inv {tone} has-tip" style="flex:{n_hosts} 1 0"{attr}>{inner}</{tag}>')
        rows.append(
            f'<div class="inv-row"><span class="inv-name mono">{escape(comp)}<small>{total}대</small></span>'
            f'<div class="inv-bar">{"".join(segs)}</div></div>'
        )
    return kit.card(
        "".join(rows) + '<div class="legend"><span class="lg"><i class="sw inv-hit"></i>해당 있음</span>'
        '<span class="lg"><i class="sw inv-clean"></i>해당 없음</span></div>',
        title="판 분포", say="구성 요소별 설치 버전 분포 · 누르면 해당 묶음으로 이동",
        cls="inventory",
    ) + "<div style='height:1.2rem'></div>"


def _hidden(keys: list[str], anchor: str, back: str = "") -> str:
    inputs = "".join(f'<input type="hidden" name="key" value="{escape(k)}">' for k in keys)
    inputs += f'<input type="hidden" name="back" value="{escape(anchor)}">'
    if back:
        inputs += f'<input type="hidden" name="page" value="{escape(back)}">'
    return inputs


def _decide_form(keys: list[str], anchor: str, what: str, back: str, who: str = "") -> str:
    return (
        f'<form method="post" action="review" class="decide">{_hidden(keys, anchor, back)}'
        f'<span class="sub">{escape(what)} {len(keys)}건을</span>'
        f'<input type="text" name="who" placeholder="담당자" maxlength="40" required value="{escape(who)}">'
        '<input type="text" name="note" placeholder="메모 (선택) 예: 다음 정기 점검 때" maxlength="200">'
        '<button class="btn primary" name="state" value="needed" type="submit">패치 필요</button>'
        '<button class="btn" name="state" value="not_needed" type="submit">패치 불필요</button>'
        '<button class="btn quiet" name="state" value="open" type="submit">미검토로</button>'
        "</form>"
    )


def _mini_form(key: str, state: str, anchor: str, who: str = "") -> str:
    buttons = []
    for value, label in (("needed", "필요"), ("not_needed", "불필요"), ("open", "미검토")):
        if value == state:
            continue
        cls = "btn primary" if value == "needed" else ("btn quiet" if value == "open" else "btn")
        buttons.append(f'<button class="{cls}" name="state" value="{value}" type="submit">{label}</button>')
    return (
        f'<form method="post" action="review" class="inline mini">{_hidden([key], anchor)}'
        f'<input type="text" name="who" placeholder="담당자" maxlength="40" required size="6" value="{escape(who)}">'
        f'{"".join(buttons)}</form>'
    )


def ticket_text(ctx: Ctx, g: dict, items: list[dict]) -> str:
    """붙여 넣을 티켓 글. **대시보드 없이도 읽혀야 합니다.**"""
    hub = ctx.hub
    up = g["upgrade"]
    lines = [
        f"[T2] {g['component']} {g['installed']} · 알려진 결함·취약점 {len(items)}건",
        "",
        f"- 대상 호스트 ({len(g['hosts'])}대): {', '.join(g['hosts'])}",
        f"- 깔린 판: {g['component']} {g['installed']}",
    ]
    if up:
        lines.append(f"- 제안: {up.to} 이상으로 올리면 {up.of}건 중 {up.resolves}건이 범위 밖")
    lines += ["", "| 심각도 | 레코드 | CVE | 이 판 이상 | 상태 |", "|---|---|---|---|---|"]
    refs: list[str] = []
    for r in items:
        record = hub.by_id.get(r["record_id"])
        cves = ", ".join(a for a in (record.aliases if record else []) if a.startswith("CVE-"))
        bounds = ", ".join(fixed_in(record, r["component"], r["installed"])) if record else ""
        lines.append(
            f"| {kit.sev_label(ctx.severity_of(r['record_id']))} | {r['record_id']} | {cves or '-'} | "
            f"{bounds or '-'} | {STATE_LABEL[r['state']]} |"
        )
        for ref in (record.references if record else [])[:1]:
            if ref.url not in refs:
                refs.append(ref.url)
    if refs:
        lines += ["", "출처:"] + [f"- {u}" for u in refs[:10]]
    lines += ["", f"생성: T2 점검 {kit.short(ctx.runs[0]['at'], ctx.now) if ctx.runs else ''} · 키: "
              + ", ".join(r["key"] for r in items[:3]) + (" …" if len(items) > 3 else "")]
    return "\n".join(lines)


def _ticket(ctx: Ctx, g: dict, items: list[dict]) -> str:
    return (
        '<details class="more no-print" style="margin-top:.6rem"><summary>티켓 초안</summary>'
        f"{kit.code(ticket_text(ctx, g, items))}</details>"
    )


def _gone(ctx: Ctx) -> str:
    gone = sorted((r for r in ctx.reviews if r["gone_at"]), key=lambda r: r["gone_at"], reverse=True)
    if not gone:
        return ""
    rows = "".join(
        f"<tr><td>{kit.sev_chip(ctx.severity_of(r['record_id']))} <span class='id'>{escape(r['record_id'])}</span></td>"
        f"<td class='mono'>{escape(r['component'])} {escape(r['installed'])}</td>"
        f"<td>{escape(STATE_LABEL.get(r['state'], r['state']))}</td>"
        f"<td class='when'>{escape(kit.short(r['gone_at'], ctx.now))}</td></tr>"
        for r in gone[:50]
    )
    return kit.section(
        "범위 이탈", "버전 변경 또는 호스트 제외로 더 이상 해당하지 않는 항목 · 다시 해당되면 미검토로 복귀",
        '<details class="more"><summary>펼치기 · ' + str(len(gone)) + "건</summary>"
        '<div class="panel flush"><table><thead><tr><th>레코드</th><th>판</th><th>마지막 결정</th><th>나간 때</th></tr></thead>'
        f"<tbody>{rows}</tbody></table></div></details>",
        anchor="gone",
    )


def _unchecked(ctx: Ctx, unchecked: list[dict]) -> str:
    if not unchecked:
        return ""
    grouped: dict[str, set] = {}
    for u in unchecked:
        for need in u.get("needs") or ["수집 누락"]:
            grouped.setdefault(need, set()).add((u["host"], u["record_id"]))
    rows = "".join(
        f"<tr><td>{escape(need)}</td><td class='num'>{len(v)}</td>"
        f"<td class='mono sub'>{escape(', '.join(sorted({h for h, _ in v})))}</td></tr>"
        for need, v in sorted(grouped.items(), key=lambda kv: -len(kv[1]))
    )
    return kit.section(
        "확인 못 함", anchor="unchecked", say="구성 요소 버전이 없어 판단하지 못한 항목 · 버전을 수집하면 판단됩니다",
        body='<details class="more"><summary>펼치기</summary><div class="panel flush"><table><thead><tr><th>무엇이 없나</th><th class="num">호스트×레코드</th><th>호스트</th></tr></thead>'
        f"<tbody>{rows}</tbody></table></div></details>",
    )


def _log(ctx: Ctx) -> str:
    logs = ctx.hub.store.review_logs(30)
    if not logs:
        return ""
    rows = "".join(
        f"<tr><td class='when'>{escape(kit.short(x['at'], ctx.now))}</td><td>{escape(x['who'] or '-')}</td>"
        f"<td class='mono sub'>{escape(x['key'])}</td>"
        f"<td>{escape(STATE_LABEL.get(x['before'] or '', x['before'] or '-'))} → <b>{escape(STATE_LABEL.get(x['after'], x['after']))}</b></td>"
        f"<td class='sub'>{escape(x['note'] or '')}</td></tr>"
        for x in logs
    )
    return kit.section(
        "결정 기록", "결정 이력 (삭제 불가)", anchor="log", body=
        '<details class="more"><summary>최근 30건</summary><div class="panel flush"><table>'
        "<thead><tr><th>때</th><th>누가</th><th>항목</th><th>바뀜</th><th>메모</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div></details>",
    )


# ── 내보내기 ──────────────────────────────────────────────────


def as_json(ctx: Ctx) -> dict:
    """티켓 시스템이 읽을 것. **키가 안정적이어야** 중복을 거릅니다."""
    hub = ctx.hub
    items = []
    for r in ctx.active:
        record = hub.by_id.get(r["record_id"])
        items.append({
            "key": r["key"],
            "record_id": r["record_id"],
            "title": record.title if record else None,
            "severity": ctx.severity_of(r["record_id"]),
            "status": record.status.value if record else None,
            "aliases": record.aliases if record else [],
            "component": r["component"],
            "installed": r["installed"],
            "fixed_in": fixed_in(record, r["component"], r["installed"]) if record else [],
            "hosts": r["hosts"],
            "state": r["state"],
            "new": ctx.is_new(r),
            "first_at": r["first_at"],
            "last_at": r["last_at"],
            "decided_at": r["decided_at"],
            "decided_by": r["decided_by"],
            "note": r["note"],
            "flag": r["flag"],
            "references": [x.url for x in record.references] if record else [],
        })
    return {"schema": 1, "checked_at": ctx.runs[0]["at"] if ctx.runs else None, "items": items}


def as_markdown(ctx: Ctx) -> str:
    out = [f"# T2 버전 검토 ({ctx.now.strftime('%Y-%m-%d %H:%M')} {kit.zone(ctx.now)})", ""]
    for g in sorted(groups(ctx.active, ctx.hub.by_id), key=lambda g: (g["component"], g["installed"])):
        out.append(ticket_text(ctx, g, g["items"]))
        out += ["", "---", ""]
    if len(out) == 2:
        out.append("해당 항목 없음")
    return "\n".join(out)


def json_text(ctx: Ctx) -> str:
    return json.dumps(as_json(ctx), ensure_ascii=False, indent=2)


def back_link(page: str | None, anchor: str | None, saved: int, state: str | None = None) -> str:
    """저장한 뒤 돌아갈 곳. **우리가 만든 주소만** 받습니다 — 받은 글을 그대로
    Location 에 넣으면 남의 사이트로 보내는 데 쓰일 수 있습니다."""
    base = "review"
    if page and page.startswith("review") and "\n" not in page and "\r" not in page and "//" not in page:
        base = page
    joiner = "&" if "?" in base else "?"
    target = f"{base}{joiner}saved={saved}"
    if state in STATE_LABEL:
        target += f"&as={state}"
    if anchor and all(c.isalnum() or c in "-_" for c in anchor):
        target += "#" + quote(anchor)
    return target
