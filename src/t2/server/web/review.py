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
    tab: str | None = None,
) -> str:
    hub = ctx.hub
    reviewer = ctx.reviewer
    run = ctx.runs[0] if ctx.runs else None
    active = ctx.active
    body: list[str] = []

    if saved is not None:
        label = STATE_LABEL.get(saved_as or "", "")
        what = f"{saved}건을 ‘{label}’ 으로 저장" if label else f"{saved}건 저장"
        body.append(kit.callout("ok", what, href=_link(saved_as, None, None) if label else "review?tab=log",
                                go=f"{label} 목록" if label else "결정 이력"))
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

    # 판 단위 상태: 판 안에 미검토가 하나라도 있으면 미검토
    g_state: dict[tuple[str, str], str] = {}
    for r in active:
        k = (r["component"], r["installed"])
        if r["state"] == "open":
            g_state[k] = "open"
        elif g_state.get(k) != "open":
            g_state[k] = "needed" if "needed" in (r["state"], g_state.get(k)) else r["state"]
    g_open = [k for k, v in g_state.items() if v == "open"]
    g_need = [k for k, v in g_state.items() if v == "needed"]
    g_skip = [k for k, v in g_state.items() if v == "not_needed"]
    new = [r for r in active if ctx.is_new(r)]
    gone = [r for r in ctx.reviews if r["gone_at"]]
    unchecked = run["unchecked"] if run else []
    n_unchecked = len({n for u in unchecked for n in (u.get("needs") or [])})
    logs = hub.store.review_logs(30)

    when = (f"마지막 점검 {escape(kit.short(run['at'], ctx.now))} · " if run else "") + (
        f"다음 {escape(kit.short(reviewer.next_at, ctx.now))}" if reviewer.next_at
        else f"{reviewer.every / 3600:g}시간마다")
    refresh = ""
    if run and (run["added"] or run["changed"]):
        touched = {r["record_id"] for r in active}
        hit = [i for i in run["added"] + run["changed"] if i in touched]
        refresh = (f'<span class="tag new" title="{escape(", ".join(hit))}">팩 갱신 · 새 레코드 {len(run["added"])} · '
                   f'변경 {len(run["changed"])} · 환경 해당 {len(hit)}</span>')
    body.append(
        f'<div class="runline"><span class="sub">{when} · 호스트 {len(standings)}대</span>'
        + (f'<span class="tag new">신규 {len(new)}건</span>' if new else "") + f'{refresh}'
        '<form method="post" action="review/scan" class="inline">'
        '<button class="btn" type="submit">지금 다시 점검</button></form></div>'
    )
    tab = tab if tab in {"gone", "unchecked", "log"} else "groups"
    body.append(kit.pagetabs([
        ("판별 검토", "review", tab == "groups", None),
        ("범위 이탈", "review?tab=gone", tab == "gone", len(gone)),
        ("버전 정보 없음", "review?tab=unchecked", tab == "unchecked", n_unchecked),
        ("결정 이력", "review?tab=log", tab == "log", len(logs)),
    ]))
    if tab == "gone":
        body.append(_gone(ctx) or kit.nothing("범위 이탈 없음"))
        return _shell(ctx, body, auto, here)
    if tab == "unchecked":
        body.append(_unchecked(ctx, unchecked) or kit.nothing("버전 정보 누락 없음"))
        return _shell(ctx, body, auto, here)
    if tab == "log":
        body.append(_log(ctx) or kit.nothing("결정 이력 없음"))
        return _shell(ctx, body, auto, here)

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
    body.append('<div class="filters">' + kit.chips("", states)
                + kit.dropdown("심각도", sev_items) + kit.dropdown("호스트", host_items) + "</div>")

    shown = [
        r for r in active
        if (state in (None, "all") or g_state.get((r["component"], r["installed"])) == state)
        and (not severity or ctx.severity_of(r["record_id"]) == severity)
        and (not host or host in r["hosts"])
    ]
    if not shown:
        body.append(kit.nothing("해당 항목 없음", "미검토 0건이면 오늘 검토 완료입니다."))
        return _shell(ctx, body, auto, here)
    groups_ = groups(shown, hub.by_id)
    groups_.sort(key=lambda g: (
        {"open": 0, "needed": 1, "not_needed": 2}.get(g_state.get((g["component"], g["installed"])), 3),
        min(kit.sev_rank(ctx.severity_of(r["record_id"])) for r in g["items"]),
        -len(g["items"]), g["component"]))
    back = _link(state, severity, host)
    rows = "".join(_group_row(ctx, g, g_state.get((g["component"], g["installed"]), "open")) for g in groups_)
    modals = "".join(kit.modal("m-" + _anchor(g["component"], g["installed"]),
                               f'{g["component"]} {g["installed"]}', _group(ctx, g, back))
                     for g in groups_)
    body.append(
        '<div class="panel flush"><table class="list fold"><thead><tr>'
        '<th>판</th><th>호스트</th><th>심각도</th><th>영향</th><th>조치</th><th>상태</th>'
        f"</tr></thead><tbody>{rows}</tbody></table></div>{modals}"
    )
    return _shell(ctx, body, auto, here)


def _group_row(ctx: Ctx, g: dict, state: str) -> str:
    items = g["items"]
    anchor = _anchor(g["component"], g["installed"])
    counts = {s: 0 for s in SEVERITIES}
    for r in items:
        s = ctx.severity_of(r["record_id"])
        counts[s if s in counts else "info"] += 1
    parts = [kit.Part(f"sev-{s}", kit.sev_label(s), c) for s, c in counts.items()]
    impact: dict[str, int] = {}
    for r in items:
        for word in impacts(ctx.hub.by_id.get(r["record_id"])):
            impact[word] = impact.get(word, 0) + 1
    top = sorted(impact.items(), key=lambda kv: -kv[1])[:2]
    chips = "".join(f'<span class="impact">{escape(w)} <b>{c}</b></span> ' for w, c in top) or '<span class="sub">-</span>'
    up = g["upgrade"]
    plan = f"{escape(up.to)} 이상" if up else "항목별"
    return (
        f'<tr id="{anchor}">'
        f'<td data-label="판" class="rec"><a class="rowlink" href="#m-{anchor}">'
        f'<span class="mono-s"><b>{escape(g["component"])}</b> {escape(g["installed"])}</span></a>'
        f'<span class="sub one"> {len(items)}건</span></td>'
        f'<td data-label="호스트" class="mono-s">{len(g["hosts"])}대</td>'
        f'<td data-label="심각도" style="min-width:8rem">{kit.segbar(parts, name="심각도")}</td>'
        f'<td data-label="영향">{chips}</td>'
        f'<td data-label="조치" class="mono-s">{plan}</td>'
        f'<td data-label="상태"><span class="rv {STATE_TONE[state]}">{escape(STATE_LABEL[state])}</span></td>'
        "</tr>"
    )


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
        '<div class="group">'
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
    return ('<div class="panel flush"><table class="list"><thead><tr><th>레코드</th><th>판</th><th>마지막 결정</th><th>이탈</th></tr></thead>'
            f"<tbody>{rows}</tbody></table></div>")


def _unchecked(ctx: Ctx, unchecked: list[dict]) -> str:
    if not unchecked:
        return ""
    grouped: dict[str, set] = {}
    for u in unchecked:
        for need in u.get("needs") or ["수집 누락"]:
            grouped.setdefault(need, set()).add((u["host"], u["record_id"]))
    rows = "".join(
        f"<tr><td>{escape(need.replace(' 버전이 수집되지 않았습니다', ''))}</td><td class='num'>{len(v)}</td>"
        f"<td class='mono sub'>{escape(', '.join(sorted({h for h, _ in v})))}</td></tr>"
        for need, v in sorted(grouped.items(), key=lambda kv: -len(kv[1]))
    )
    return ('<div class="panel flush"><table class="list"><thead><tr><th>미수집 구성 요소</th><th class="num">호스트×레코드</th><th>호스트</th></tr></thead>'
            f"<tbody>{rows}</tbody></table></div>")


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
    return ('<div class="panel flush"><table class="list">'
            "<thead><tr><th>때</th><th>누가</th><th>항목</th><th>바뀜</th><th>메모</th></tr></thead>"
            f"<tbody>{rows}</tbody></table></div>")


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
