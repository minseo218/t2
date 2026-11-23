"""`Board` 를 HTML 로. **계산은 안 합니다** — 무엇을 보여줄지는 model 이
정했고, 여기는 어떻게 보여줄지만 정합니다.

화면 순서는 운영자가 묻는 순서입니다.

    1. 지금 괜찮은가          상단 바의 상태 표시, 요약 한 줄
    2. 무엇이 걸렸나          장애 (판정별) → 점검 필요
    3. 못 보고 있는 게 있나   수집 경고
    4. 어디를 봐야 하나       호스트
    5. 무엇을 보고 있나       감시 범위(팩)
"""

from __future__ import annotations

from datetime import timedelta
from html import escape

from ..store import Episode, Moment
from . import words
from .model import Board, View, finding_verdict

# 근거 칸에 찍는 건수 상한. 넘으면 **넘었다고 적습니다.**
SHOW_MOMENTS = 50


def _e(value) -> str:
    return escape(str(value), quote=True)


def _t(text: str | None, seconds: bool = False) -> str:
    """시각 하나. 서버는 받은 그대로 찍고, 스크립트가 있으면 **보는 사람의
    시간대로** 바꿔 씁니다. 상단 바의 시계와 표의 시각이 서로 다른 시간대면
    "5시간 전"과 "05:32"가 같은 화면에서 어긋나 보입니다."""
    if not text:
        return ""
    shown = words.stamp(text) if seconds else words.short(text)
    if words.parse(text) is None:
        return _e(shown)
    return f'<time datetime="{_e(text)}" data-f="{"s" if seconds else "m"}">{_e(shown)}</time>'


def _search(*texts: str | None) -> str:
    return _e(" ".join(t for t in texts if t).lower())


def _key(e) -> str:
    return "|".join(e.key) if hasattr(e, "key") else f"{e.host}|{e.record_id}|{e.label}"


# ── 상단 ─────────────────────────────────────────────────────


def status(b: Board, all_live: int, all_total: int, all_gaps: int) -> tuple[str, str]:
    """(상단 바의 상태 표시, 창 제목). **좁히기와 상관없이 전체로** 답합니다.

    필터를 걸어 둔 채 다른 장비에 불이 나도 상단 바는 알려야 합니다.
    """
    if all_live:
        cls, text, title = "crit", f"진행중인 장애 {all_live}건", f"({all_live}) T2 · 진행중 {all_live}건"
    elif all_total:
        cls, text, title = "warn", f"확인할 항목 {all_total}건", f"T2 · 확인할 항목 {all_total}건"
    elif all_gaps:
        cls, text, title = "warn", f"수집 경고 {all_gaps}건", "T2 · 수집 경고"
    else:
        cls, text, title = "ok", "감지된 장애 없음", "T2 · 감지 안됨"
    return f'<span id="status" class="pill {cls}" role="status">{_e(text)}</span>', title


def header(pill: str) -> str:
    return (
        '<header class="top"><div class="wrap">'
        '<a class="brand" href="./"><b>T2</b><span>알려진 장애 대조</span></a>'
        f"{pill}"
        '<div id="sync" class="sync" aria-live="polite">'
        '<span class="dot"></span><span id="sync-text" class="txt">'
        f"{words.REFRESH}초마다 자동 갱신</span>"
        '<button id="sync-toggle" class="btn js-only" type="button" hidden>일시정지</button>'
        '<button id="sync-now" class="btn js-only" type="button" hidden '
        'title="지금 갱신 (r)">↻</button>'
        "</div></div></header>"
    )


def summary(b: Board) -> str:
    """숫자 다섯 개 한 줄. **누르면 그 조건으로 좁혀집니다.**"""
    v = b.view
    quiet = len(b.shown) - b.live

    def cell(label: str, value: int, unit: str, tone: str, href: str | None, hint: str) -> str:
        tone = tone if value else "zero"
        inner = (
            f'<span class="k">{_e(label)}</span>'
            f'<span class="v">{value}<small>{_e(unit)}</small></span>'
        )
        if href:
            return f'<a class="stat {tone}" href="{_e(href)}" title="{_e(hint)}">{inner}</a>'
        return f'<div class="stat {tone}" title="{_e(hint)}">{inner}</div>'

    hosts = len(b.hosts)
    cells = [
        cell("진행중", b.live, "건", "crit", v.link(since="live"),
             "최근 10분 안에 로그가 계속 들어온 장애"),
        cell("조용한 장애", quiet, "건", "warn", None,
             "10분 넘게 새 로그가 없는 장애. 끝났다는 뜻은 아닙니다"),
        cell("점검 필요", len(b.found), "건", "warn", "#checks",
             "설정·상태 문제. 조치하기 전까지 계속 표시됩니다"),
        f'<a class="stat {"warn" if b.hurt_hosts else "zero"}" href="#hosts" '
        f'title="문제가 걸린 호스트 / 전체 호스트">'
        f'<span class="k">문제 호스트</span><span class="v">{b.hurt_hosts}'
        f"<small>/ {hosts}대</small></span></a>",
        cell("수집 경고", len(b.gaps), "건", "warn", "#collect" if b.gaps else None,
             "필요한 지표가 안 들어와서 감지할 수 없는 레코드가 있습니다"),
    ]
    return f'<section id="summary" class="summary" aria-label="요약">{"".join(cells)}</section>'


def filters(b: Board, hosts: list[str], packs) -> str:
    """고르는 칸. **form GET 입니다** — 주소에 그대로 적혀서 복사해 넘기면
    같은 화면입니다. 자바스크립트가 있으면 고르는 즉시 적용합니다."""
    v = b.view

    def select(name: str, label: str, current: str | None, options: list[tuple[str, str]]) -> str:
        opts = [f'<option value="">{_e(label)}: 전체</option>']
        values = {value for value, _ in options}
        if current and current not in values:
            options = options + [(current, current)]
        for value, text in options:
            sel = " selected" if value == current else ""
            opts.append(f'<option value="{_e(value)}"{sel}>{_e(text)}</option>')
        cls = ' class="set"' if current else ""
        return (
            f'<label class="sr" for="f-{name}">{_e(label)}</label>'
            f'<select id="f-{name}" name="{name}"{cls}>{"".join(opts)}</select>'
        )

    total = sum(b.counts.values())
    verdicts = [
        (key, f"{words.VERDICT_LABEL[key]} ({b.counts.get(key, 0)})")
        for key in words.VERDICT_ORDER
    ]
    return (
        '<div class="filters"><form id="filters" method="get" action="./" role="search">'
        '<div class="search"><label class="sr" for="q">검색</label>'
        f'<input id="q" name="q" type="search" value="{_e(v.q or "")}" autocomplete="off" '
        'placeholder="레코드 ID, 제목, 호스트, 로그 내용으로 검색">'
        "<kbd>/</kbd></div>"
        + select("host", "호스트", v.host, [(h, h) for h in hosts])
        + select("pack", "팩", v.pack, [(p.name, p.name) for p in packs])
        + select("verdict", f"판정 {total}건", v.verdict, verdicts)
        + select("since", "기간", v.since, [(k, t) for k, (t, _) in words.SINCE.items()])
        + '<button class="btn primary js-hide" type="submit">적용</button>'
        "</form>"
        + chips(v)
        + "</div>"
    )


def chips(v: View) -> str:
    """걸려 있는 조건. **안 적으면 0건이 거짓말이 됩니다.**"""
    bits = [
        f'<span class="chip">{_e(name)} <b>{_e(value)}</b>'
        f'<a class="x" href="{_e(href)}" aria-label="{_e(name)} 조건 풀기">×</a></span>'
        for name, value, href in v.scope()
    ]
    if not bits:
        return '<div id="chips" class="chips" hidden></div>'
    return (
        '<div id="chips" class="chips"><span>적용된 조건</span>'
        + "".join(bits)
        + '<a class="reset" href="./">모두 지우기</a></div>'
    )


# ── 장애 ─────────────────────────────────────────────────────


def nothing(b: Board) -> str:
    """**감지 안됨.** 다만 "아무 일 없음"이라고는 안 적습니다 — 우리가 아는
    레코드에 안 걸렸다는 뜻이지, 장애가 없다는 뜻이 아닙니다."""
    scope = " · ".join(f"{name} {value}" for name, value, _ in b.view.scope())
    lead = f"{scope} — 감지 안됨" if scope else "감지 안됨 — 걸린 장애가 없습니다"
    if not b.record_count:
        why = "대조할 레코드가 없습니다. 팩이 비어 있어서 아무것도 감지할 수 없습니다."
    elif scope:
        why = (
            f"레코드 {b.record_count}건과 대조했습니다. "
            "조건을 좁혀 둔 것이 있으니 전체에는 걸린 것이 있을 수 있습니다."
        )
    else:
        why = (
            f"레코드 {b.record_count}건과 대조했습니다. "
            "알려진 패턴에 맞는 로그가 없다는 뜻이지, 장애가 없다는 보장은 아닙니다."
        )
    narrow = " narrow" if scope or not b.record_count else ""
    mark = "–" if narrow else "✓"
    return (
        f'<section class="block"><div class="card empty{narrow}">'
        f'<span class="ico" aria-hidden="true">{mark}</span>'
        f"<div><b>{_e(lead)}</b><p>{_e(why)}</p></div></div></section>"
    )


INCIDENT_COLS = (
    "<colgroup>"
    '<col style="width:5.5rem">'  # 심각도
    "<col>"  # 문제
    '<col style="width:11rem">'  # 호스트
    '<col style="width:8.5rem">'  # 언제
    '<col style="width:4.5rem">'  # 건수
    '<col style="width:7.5rem">'  # 상태
    "</colgroup>"
)


def incidents(b: Board, titles, moments, records, cap: int) -> str:
    """판정마다 따로 쌓습니다. **한 표에 섞지 않습니다.**

    알려진 문제와 추정을 같은 표에 두면 심각도 순으로 섞여서, 초안 레코드에
    걸린 심각 한 건이 검증된 높음 위에 옵니다. 믿을 수 있는 것부터 쌓고,
    그 안에서 급한 것부터, 진행중인 것부터 올립니다.
    """
    blocks = []
    for key in words.VERDICT_ORDER:
        group = [e for e in b.shown if e.verdict == key]
        if not group:
            continue
        group.sort(key=lambda e: (
            words.severity_rank(e.severity),
            not words.is_live(e.last_at, b.now),
            words.newest_first(e.last_at),
        ))
        live = sum(1 for e in group if words.is_live(e.last_at, b.now))
        rows = "\n".join(
            _row(e, titles, b, moments.get(e.key, []), records.get(e.record_id), cap)
            for e in group
        )
        tone = "crit" if live else "warn" if key == "known" else ""
        extra = f" · 진행중 {live}" if live else ""
        blocks.append(
            f'<section class="block" id="v-{key}"><div class="head">'
            f"<h2>{_e(words.VERDICT_LABEL[key])}</h2>"
            f'<span class="n {tone}">{len(group)}건{extra}</span>'
            f'<span class="say">{_e(words.VERDICT_NOTE[key])}</span></div>'
            f'<div class="card"><table>{INCIDENT_COLS}<thead><tr>'
            "<th>심각도</th><th>문제</th><th>호스트</th>"
            '<th>마지막 발생</th><th class="num">건수</th><th>상태</th>'
            f"</tr></thead><tbody>{rows}</tbody></table></div></section>"
        )
    return "".join(blocks)


def _row(e: Episode, titles, b: Board, moments: list[Moment], record, cap: int) -> str:
    cls, text = words.state(e.last_at, b.now)
    title = titles.get(e.record_id, "")
    # 호스트 이름은 **누를 수 있습니다.** 표에서 하나를 보고 그 장비 안으로
    # 들어가는 길입니다.
    where = (
        f'<a class="host-link" href="{_e(b.view.link(host=e.host))}" '
        f'title="{_e(e.host)}만 보기">{_e(e.host)}</a>'
        + (f'<span class="sub">{_e(e.label)}</span>' if e.entity else "")
    )
    return (
        f'<tr class="row-{_e(e.severity)}" data-row="{_e(_key(e))}" data-hits="{e.hits}" '
        f'data-search="{_search(e.record_id, title, e.host, e.label, e.sample)}">'
        f'<td><span class="sev sev-{_e(e.severity)}">{_e(words.sev_label(e.severity))}</span></td>'
        f'<td><span class="id">{_e(e.record_id)}</span>'
        f'<span class="title">{_e(title)}</span>'
        f'<div class="line">{_e(e.sample)}</div>'
        f"{_why(e, moments, record, cap, b.family.get(e.record_id, []))}</td>"
        f'<td data-label="호스트">{where}</td>'
        f'<td class="when" data-label="마지막" title="{_e(words.stamp(e.last_at))}">'
        f"{_e(words.ago(e.last_at, b.now))}"
        f'<span class="sub">처음 {_t(e.first_at)}</span></td>'
        f'<td class="num" data-label="건수"><b>{e.hits}</b></td>'
        f'<td data-label="상태"><span class="badge {cls}">{_e(text)}</span></td>'
        "</tr>"
    )


# ── 근거 ─────────────────────────────────────────────────────


def _why(e: Episode, moments: list[Moment], record, cap: int, family: list[Episode]) -> str:
    """한 건의 근거. **접어 둡니다.**

    조치하려면 왜 걸렸는지와 무엇을 하라는 건지가 같은 화면에 있어야 합니다 —
    레코드 id 를 들고 다른 창에서 찾게 하면 새벽에 그걸 안 합니다.
    """
    parts = []
    if record is not None:
        parts.append(_action(record))
    parts += [_when(e, moments, cap), _before(e, family)]
    if record is not None:
        parts += [_matched(record), _sources(record)]
    inner = "".join(x for x in parts if x)
    if not inner:
        return ""
    return (
        f'<details class="why" data-k="{_e(_key(e))}"><summary>조치와 근거 보기</summary>'
        f'<div class="why-grid">{inner}</div></details>'
    )


def _when(e: Episode, moments: list[Moment], cap: int) -> str:
    """건건이 언제였나. 2건이 1분 안에 난 것과 열 시간에 걸쳐 두 번 난 것은
    전혀 다른 장애인데, 처음·마지막 두 칸은 둘을 똑같이 적습니다."""
    if not moments:
        return ""
    newest = list(reversed(moments))  # 저장소는 오래된 것부터 줍니다
    shown, rest = newest[:SHOW_MOMENTS], max(0, len(newest) - SHOW_MOMENTS)
    items = []
    for m in shown:
        # 줄이 대표 줄과 다르면 **반드시** 찍습니다 — pid 나 주소가 거기서 갈립니다.
        extra = f'<span class="l">{_e(m.line)}</span>' if m.line != e.sample else ""
        items.append(
            f'<li><span class="t">{_t(m.at, seconds=True)}</span>'
            f'<span class="s">{_e(m.source)}</span>{extra}</li>'
        )
    tail = f'<p class="more">…외 {rest}건</p>' if rest else ""
    if e.hits > len(moments):
        tail += (
            f'<p class="more">{e.hits}건 중 최근 {len(moments)}건만 보관합니다 '
            f"(한 묶음당 {cap}건까지).</p>"
        )
    return (
        f'<div class="why-box"><h4>발생 기록 · {e.hits}건</h4>'
        f"{_spark([m.at for m in moments])}"
        f'<ul class="moments">{"".join(items)}</ul>{tail}</div>'
    )


def _before(e: Episode, family: list[Episode]) -> str:
    """전에도 났었나. **T2 가 받은 기록 안에서만** 답합니다.

    같은 레코드가 **다른 장비**에서도 났는지가 제일 중요합니다. 한 대만
    그러면 그 장비 문제고, 여러 대면 드라이버나 설정 쪽입니다.
    """
    if not family:
        return ""
    others = [x for x in family if x.key != e.key]
    total = sum(x.hits for x in family)
    hosts = {x.host for x in family}
    firsts = [t for t in (words.parse(x.first_at) for x in family) if t]
    bits = []
    if e.hits == 1 and not others:
        bits.append("<p>T2 가 받은 기록 안에서는 이번이 처음입니다.</p>")
    else:
        first = _t(min(firsts).isoformat()) if firsts else "모름"
        bits.append(
            f"<p>이 문제는 지금까지 <strong>{total}건</strong>, "
            f"호스트 {len(hosts)}대에서 났습니다. 처음 본 것은 {first} 입니다.</p>"
        )
        if len(hosts) > 1:
            bits.append("<p>여러 장비에서 났다면 장비 한 대보다 드라이버·설정 쪽을 먼저 의심하십시오.</p>")
    if others:
        rows = "".join(
            f'<li><span class="t">{_e(x.host)}</span>'
            + (f'<span class="s">{_e(x.label)}</span>' if x.entity else "")
            + f'<span class="s">{x.hits}건 · 마지막 {_t(x.last_at)}</span></li>'
            for x in sorted(others, key=lambda x: words.newest_first(x.last_at))
        )
        bits.append(f'<ul class="moments">{rows}</ul>')
    bits.append('<p class="more">T2 가 기록을 받기 시작한 뒤만 봅니다. 그 전 일은 T2 가 모릅니다.</p>')
    return f'<div class="why-box"><h4>전에도 났나</h4>{"".join(bits)}</div>'


def _spark(times: list[str], width: int = 640, height: int = 40, buckets: int = 36) -> str:
    """시간에 따른 건수. **인라인 SVG 입니다** — 받아오는 게 없습니다.

    한 건이면 안 그립니다. 전부 같은 시각이면 그래프 대신 **몰렸다고
    적습니다** — 폭이 0인 축에 막대를 세우면 거짓말이 됩니다.
    """
    good = sorted(x for x in (words.parse(t) for t in times) if x)
    if len(good) < 2:
        return ""
    lo, hi = good[0], good[-1]
    span = (hi - lo).total_seconds()
    if span <= 0:
        return (
            f'<p class="burst">{len(good)}건이 <strong>같은 시각</strong>에 '
            "몰렸습니다. 한 번에 쏟아진 것입니다.</p>"
        )
    counts = [0] * buckets
    for one in good:
        counts[int((one - lo).total_seconds() / span * (buckets - 1))] += 1
    top = max(counts)
    step = width / buckets
    bars = "".join(
        f'<rect x="{i * step:.1f}" y="{height - max(3.0, height * c / top):.1f}" '
        f'width="{step * 0.72:.1f}" height="{max(3.0, height * c / top):.1f}" rx="1"/>'
        for i, c in enumerate(counts)
        if c
    )
    each = timedelta(seconds=span / buckets)
    return (
        f'<svg class="spark" viewBox="0 0 {width} {height}" preserveAspectRatio="none" '
        'role="img" aria-label="시간에 따른 건수">'
        f'<g fill="currentColor">{bars}</g></svg>'
        f'<p class="spark-cap"><span>{_t(lo.isoformat(), seconds=True)}</span>'
        f"<span>막대 하나 {_e(words.span(each))} · 최대 {top}건</span>"
        f"<span>{_t(hi.isoformat(), seconds=True)}</span></p>"
    )


def _matched(record) -> str:
    """왜 걸렸나. **레코드가 무엇을 보고 있는지** 그대로 보여줍니다.

    어느 패턴에 걸렸는지는 안 적습니다 — 저장할 때 안 남겼고, 화면에서
    다시 맞춰 보면 그 사이에 팩이 바뀌었을 때 **없는 근거를 지어냅니다.**
    """
    bits = []
    axes = ", ".join(a.value for a in record.decided_by)
    if axes:
        bits.append(f"<p>판단 기준: <code>{_e(axes)}</code></p>")
    for sig in record.every_signature:
        more = f" ×{sig.times}" if sig.times > 1 else ""
        bits.append(f"<p><code>{_e(sig.source)}</code> <code>{_e(sig.pattern)}</code>{_e(more)}</p>")
    for check in record.metrics:
        bits.append(f"<p><code>{_e(check.name)} {_e(check.condition)}</code></p>")
    if record.details:
        bits.append(f"<p>{_e(record.details.strip())}</p>")
    if not bits:
        return ""
    return f'<div class="why-box"><h4>왜 걸렸나</h4>{"".join(bits)}</div>'


def _action(record) -> str:
    """조치. 레코드가 안 적었으면 **비워 둡니다** — 지어내지 않습니다."""
    bits = []
    if record.workaround:
        bits.append(f"<p>{_e(record.workaround.strip())}</p>")
    if record.alone:
        bits.append(f"<p>이것만 걸렸을 때: {_e(record.alone.strip())}</p>")
    if not bits:
        return ""
    return f'<div class="why-box act"><h4>조치</h4>{"".join(bits)}</div>'


def _sources(record) -> str:
    """출처. **누를 수 없게 둡니다.** 폐쇄망에서 눌러도 안 열리고, 그러면
    화면이 깨진 것으로 읽힙니다. 주소를 글로 두면 밖에 나가서 찾습니다."""
    urls = [r.url for r in record.references if r.url]
    if not urls:
        return ""
    lines = "".join(f'<span class="src">{_e(u)}</span>' for u in urls)
    return f'<div class="why-box"><h4>출처</h4>{lines}</div>'


# ── 점검 ─────────────────────────────────────────────────────


def checks(b: Board, titles, records) -> str:
    """점검 필요. **진행중도 조용함도 안 붙입니다.**

    여기 있는 건 사건이 아니라 상태입니다. 시간이 지난다고 달라지지 않아서
    "마지막 확인" 만 적습니다.
    """
    if not b.found:
        return ""
    rows = []
    for f in sorted(b.found, key=lambda f: (words.severity_rank(f.severity), f.record_id)):
        title = titles.get(f.record_id, "")
        record = records.get(f.record_id)
        inner = (_action(record) + _matched(record) + _sources(record)) if record else ""
        why = (
            f'<details class="why" data-k="{_e(_key(f))}"><summary>조치와 근거 보기</summary>'
            f'<div class="why-grid">{inner}</div></details>'
            if inner else ""
        )
        rows.append(
            f'<tr class="row-{_e(f.severity)}" data-row="{_e(_key(f))}" data-hits="0" '
            f'data-search="{_search(f.record_id, title, f.host, f.label, f.sample)}">'
            f'<td><span class="sev sev-{_e(f.severity)}">{_e(words.sev_label(f.severity))}</span></td>'
            f'<td><span class="id">{_e(f.record_id)}</span>'
            # 초안은 숨기지 않습니다. 다만 확정처럼 보이게 두지도 않습니다.
            + ('<span class="draft" title="검토 전 레코드입니다">초안</span>'
               if finding_verdict(f) != "known" else "")
            + f'<span class="title">{_e(title)}</span>'
            f'<div class="line">{_e(f.sample)}</div>{why}</td>'
            f'<td data-label="호스트"><a class="host-link" href="{_e(b.view.link(host=f.host))}">'
            f"{_e(f.host)}</a>"
            + (f'<span class="sub">{_e(f.label)}</span>' if f.entity else "")
            + "</td>"
            f'<td class="when" data-label="처음 확인">{_t(f.first_at)}</td>'
            f'<td class="when" data-label="마지막 확인" title="{_e(words.stamp(f.last_at))}">'
            f"{_e(words.ago(f.last_at, b.now))}</td>"
            "</tr>"
        )
    return (
        '<section class="block" id="checks"><div class="head"><h2>점검 필요</h2>'
        f'<span class="n warn">{len(b.found)}건</span>'
        '<span class="say">설정이나 장비 상태 문제입니다. 저절로 바뀌지 않으니, '
        "조치하기 전까지 계속 표시됩니다.</span></div>"
        '<div class="card"><table><colgroup><col style="width:5.5rem"><col>'
        '<col style="width:11rem"><col style="width:7rem"><col style="width:7rem"></colgroup>'
        "<thead><tr><th>심각도</th><th>문제</th><th>호스트</th>"
        "<th>처음 확인</th><th>마지막 확인</th></tr></thead>"
        f'<tbody>{"".join(rows)}</tbody></table></div></section>'
    )


# ── 수집 경고 ─────────────────────────────────────────────────


def _fix(source: str) -> str:
    if source == "dcgm":
        return (
            "dcgm-exporter 의 수집 항목(counters CSV)에서 아래 필드를 켜고 exporter 를 "
            "다시 시작하십시오. 기본 설정은 이 필드들이 꺼져 있습니다. GPU Operator 를 "
            "쓰면 deploy/k8s/gpu-operator-counters.yaml 을 적용하면 됩니다."
        )
    return f"{source} exporter 설정에서 아래 지표를 내보내도록 켜십시오."


def gaps(b: Board) -> str:
    """지표가 안 오는 곳. **무엇이 문제인지, 그래서 무엇을 못 보는지, 어떻게
    고치는지**를 같이 적습니다.

    레코드가 거는 지표가 애초에 안 오면 그 레코드는 영영 안 걸립니다. 그런데
    발생 기록에는 아무것도 안 남으니 화면이 멀쩡해 보입니다 — 오탐이 아니라
    미탐이고, 조용해서 더 위험합니다.
    """
    if not b.gaps:
        return ""
    items = []
    for one in b.gaps:
        blind = sorted({rid for name in one.missing for rid in b.needs.get(name, [])})
        shown = ", ".join(blind[:6]) + (f" 외 {len(blind) - 6}건" if len(blind) > 6 else "")
        impact = (
            f"<p>이 지표로 판단하는 레코드 <b>{len(blind)}건</b>({_e(shown)})은 "
            "지금 이 호스트에서 감지될 수 없습니다. 걸린 게 없어 보여도 못 보고 있는 것입니다.</p>"
            if blind else
            "<p>팩이 보겠다고 선언한 지표인데 들어오지 않습니다.</p>"
        )
        names = "".join(f"<code>{_e(n)}</code>" for n in one.missing)
        items.append(
            '<div class="gap">'
            f'<div class="what"><span class="mono">{_e(one.host)}</span> · {_e(one.source)} — '
            f"필요한 지표 {len(one.missing)}개가 안 옵니다"
            f' <span class="sub" style="display:inline">({_e(words.ago(one.at, b.now))} 수신)</span></div>'
            f"{impact}<p><b>해결:</b> {_e(_fix(one.source))}</p>"
            f'<div class="names">{names}</div></div>'
        )
    return (
        '<section class="block" id="collect"><div class="head"><h2>수집 경고</h2>'
        f'<span class="n warn">{len(b.gaps)}건</span>'
        '<span class="say">들어와야 할 지표가 빠져 있어 일부 문제를 감지하지 못하는 상태입니다.</span></div>'
        f'<div class="card">{"".join(items)}</div></section>'
    )


# ── 호스트 ───────────────────────────────────────────────────


def hosts(b: Board) -> str:
    """호스트 표. **건수는 좁히기 전 전체로 셉니다.** 여기는 "어디를 봐야
    하는가"를 답하는 자리라, 팩 하나로 좁혔다고 다른 장비가 멀쩡해 보이면
    안 됩니다. 지표만 보낸 호스트도 여기 섭니다."""
    head = '<div class="head"><h2>호스트</h2>'
    if not b.hosts:
        return (
            f'<section class="block" id="hosts">{head}<span class="n">0대</span></div>'
            '<div class="card empty narrow"><span class="ico" aria-hidden="true">–</span>'
            "<div><b>아직 데이터를 보낸 호스트가 없습니다</b>"
            "<p>호스트에서 로그나 지표를 보내기 시작하면 여기에 나타납니다. "
            "설치 방법은 deploy/README.md 를 보십시오.</p></div></div></section>"
        )
    rows = []
    for h in b.hosts:
        if h.live:
            st = f'<span class="badge live">진행중 {h.live}건</span>'
        elif h.issues:
            st = f'<span class="badge warn-t">문제 {h.issues}건</span>'
        else:
            st = '<span class="badge ok">감지 안됨</span>'
        if h.issues and h.live and h.issues > h.live:
            st += f'<span class="sub">전체 {h.issues}건</span>'
        last = (
            f'{_e(words.ago(h.last_event, b.now))}<span class="sub">{_t(h.last_event)}</span>'
            if h.last_event else '<span class="quiet">—</span>'
        )
        if h.standing_at:
            when = words.parse(h.standing_at)
            # 하루 넘으면 경고합니다. 드라이버를 올린 직후가 제일 위험한데
            # 장비 정보가 그 전 것이면 버전으로 판단하는 레코드가 어제 기준으로 답합니다.
            old = when is not None and words.since(when, b.now) > timedelta(days=1)
            info = (
                f'<span class="{"warn-t" if old else ""}">{_e(words.ago(h.standing_at, b.now))}</span>'
                + ('<span class="sub">하루 넘게 갱신 안 됨</span>' if old else "")
            )
        else:
            info = (
                '<span class="warn-t">없음</span><span class="sub">드라이버·펌웨어 버전으로 '
                "판단하는 레코드는 이 호스트에 적용되지 않습니다</span>"
            )
        if h.scrapes:
            newest = min(h.scrapes, key=lambda s: words.newest_first(s.at))
            srcs = ", ".join(s.source for s in h.scrapes)
            metric = (
                f'<a class="warn-t" href="#collect">{h.missing}개 빠짐</a>'
                if h.missing else f'<span class="ok">정상</span>'
            ) + f'<span class="sub">{_e(srcs)} · {_e(words.ago(newest.at, b.now))}</span>'
        else:
            metric = '<span class="quiet">받은 적 없음</span>'
        on = b.view.host == h.name
        href = b.view.link(host=None if on else h.name)
        rows.append(
            f'<tr data-search="{_search(h.name)}">'
            f'<td><a class="host-link" href="{_e(href)}" title="{"전체 보기" if on else "이 호스트만 보기"}">'
            f'{"<b>" if on else ""}{_e(h.name)}{"</b>" if on else ""}</a></td>'
            f'<td data-label="상태">{st}</td>'
            f'<td class="when" data-label="마지막 발생">{last}</td>'
            f'<td data-label="장비 정보">{info}</td>'
            f'<td data-label="지표">{metric}</td>'
            "</tr>"
        )
    hurt = b.hurt_hosts
    return (
        f'<section class="block" id="hosts">{head}'
        f'<span class="n {"warn" if hurt else ""}">{len(b.hosts)}대{f" · 문제 {hurt}대" if hurt else ""}</span>'
        '<span class="say">이름을 누르면 그 호스트만 봅니다. 건수는 필터와 관계없이 전체 기준입니다.</span></div>'
        '<div class="card"><table><colgroup><col style="width:14rem"><col style="width:9rem">'
        '<col style="width:8rem"><col><col style="width:12rem"></colgroup>'
        "<thead><tr><th>호스트</th><th>상태</th><th>마지막 발생</th>"
        "<th>장비 정보(버전·하드웨어)</th><th>지표 수신</th></tr></thead>"
        f'<tbody>{"".join(rows)}</tbody></table></div></section>'
    )


# ── 감시 범위 ─────────────────────────────────────────────────


def packs(b: Board, packs) -> str:
    """들고 있는 팩. **걸린 게 없어도 늘 보여줍니다.**

    이 칸이 없으면 빈 화면이 두 가지를 똑같이 그립니다 — 아무 일도 없는 것과
    볼 줄 아는 게 없는 것. 레코드 0건인 팩을 숨기지 않는 것도 같은 이유입니다.
    """
    if not packs:
        return ""
    rows = []
    for pack in packs:
        on = b.view.pack == pack.name
        href = b.view.link(pack=None if on else pack.name)
        hit = b.pack_hits.get(pack.name, 0)
        if pack.records == 0:
            mark = '<span class="warn-t">레코드 없음 — 아직 감지할 수 있는 것이 없습니다</span>'
        elif hit:
            mark = f'<span class="badge live">걸린 것 {hit}건</span>'
        else:
            mark = '<span class="badge ok">감지 안됨</span>'
        rows.append(
            f'<tr><td><a class="host-link pack-name" href="{_e(href)}">'
            f'{"<b>" if on else ""}{_e(pack.name)}{"</b>" if on else ""}</a></td>'
            f'<td data-label="설명">{_e(pack.description)}</td>'
            f'<td class="num" data-label="레코드">{pack.records}</td>'
            f'<td data-label="상태">{mark}</td></tr>'
        )
    return (
        '<section class="block" id="packs"><div class="head"><h2>감시 범위</h2>'
        f'<span class="n">팩 {len(packs)}개 · 레코드 {b.record_count}건</span>'
        '<span class="say">T2 가 알아보는 문제의 목록입니다. 여기 없는 문제는 감지하지 못합니다.</span></div>'
        '<div class="card"><table><colgroup><col style="width:12rem"><col>'
        '<col style="width:6rem"><col style="width:16rem"></colgroup>'
        '<thead><tr><th>팩</th><th>설명</th><th class="num">레코드</th><th>상태</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></div></section>'
    )


FOOT = (
    '<footer class="foot">T2 는 장애가 <b>끝났다고 표시하지 않습니다.</b> 로그가 멈춘 것은 '
    "문제가 풀린 것일 수도, 수집이 끊긴 것일 수도, journald 가 폭주를 억제하는 중일 수도 "
    "있어서, 마지막으로 본 시각까지만 알려 드립니다. 끝났다는 판단은 담당자가 합니다."
    '<br>단축키: <kbd>/</kbd> 검색 · <kbd>r</kbd> 지금 갱신 · <kbd>Esc</kbd> 검색 지우기</footer>'
)
