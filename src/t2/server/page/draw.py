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
from .model import Board, Problem, View, finding_verdict, problems

# 근거 칸에 찍는 건수 상한. 넘으면 **넘었다고 적습니다.**
SHOW_MOMENTS = 20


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
    # 세 번째 칸은 **그 숫자를 눌렀을 때 갈 곳**입니다. 숫자만 보여주고
    # 어디서 보는지 안 알려주면, 읽은 사람이 탭을 뒤지며 같은 숫자를 다시
    # 찾습니다. 좁히기는 일부러 다 풉니다 — 상단 바는 전체로 센 수라,
    # 걸려 있던 조건을 들고 가면 눌러서 나온 목록이 그 수보다 적습니다.
    if all_live:
        cls, text = "crit", f"진행중인 장애 {all_live}건"
        title, go = f"({all_live}) T2 · 진행중 {all_live}건", "./?since=live"
    elif all_total:
        cls, text = "warn", f"확인할 항목 {all_total}건"
        title, go = f"T2 · 확인할 항목 {all_total}건", "./"
    elif all_gaps:
        cls, text = "warn", f"수집 경고 {all_gaps}건"
        title, go = "T2 · 수집 경고", "./?tab=collect"
    else:
        cls, text, title, go = "ok", "감지된 장애 없음", "T2 · 감지 안됨", ""
    if not go:
        return f'<span id="status" class="pill {cls}" role="status">{_e(text)}</span>', title
    return (
        f'<a id="status" class="pill {cls}" role="status" href="{_e(go)}" '
        f'title="이 건들만 봅니다">{_e(text)}</a>',
        title,
    )


def header(pill: str) -> str:
    return (
        '<header class="top"><div class="wrap">'
        '<a class="brand" href="./"><b>T2</b></a>'
        f"{pill}"
        '<div id="sync" class="sync" aria-live="polite">'
        '<span class="dot"></span><span id="sync-text" class="txt">'
        f"{words.REFRESH}초마다 갱신</span>"
        '<button id="sound" class="btn js-only" type="button" hidden '
        'title="새 장애가 들어오면 소리로 알립니다">알림음 꺼짐</button>'
        '<button id="sync-now" class="btn js-only" type="button" hidden '
        'title="지금 갱신 (r)">↻</button>'
        "</div></div></header>"
    )


def tabs(b: Board, packs) -> str:
    """화면을 네 칸으로 나눕니다. 숫자는 탭 옆에만 둡니다."""
    v = b.view
    count = {
        None: (b.total, "crit" if b.live else "warn" if b.total else ""),
        "hosts": (len(b.hosts), "warn" if b.hurt_hosts else ""),
        "collect": (len(b.gaps), "warn" if b.gaps else ""),
        "packs": (len(packs), ""),
    }
    items = []
    for key, label in words.TABS:
        n, tone = count[key]
        on = ' aria-current="page" class="on"' if v.tab == key else ""
        badge = f'<span class="n {tone}">{n}</span>' if (n or key is None) else ""
        items.append(f'<a href="{_e(v.link(tab=key))}"{on}>{_e(label)}{badge}</a>')
    return f'<nav id="tabs" class="tabs">{"".join(items)}</nav>'


def filters(b: Board, hosts: list[str], packs) -> str:
    """고르는 칸. form GET 이라 주소에 그대로 적힙니다."""
    v = b.view

    def select(name: str, label: str, current: str | None, options: list[tuple[str, str]]) -> str:
        opts = [f'<option value="">{_e(label)}</option>']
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

    verdicts = [
        (key, f"{words.VERDICT_LABEL[key]} {b.counts.get(key, 0)}")
        for key in words.VERDICT_ORDER
    ]
    keep = f'<input type="hidden" name="pack" value="{_e(v.pack)}">' if v.pack else ""
    return (
        '<div class="filters"><form id="filters" method="get" action="./" role="search">'
        '<div class="search"><label class="sr" for="q">검색</label>'
        f'<input id="q" name="q" type="search" value="{_e(v.q or "")}" autocomplete="off" '
        'placeholder="ID, 제목, 호스트, 로그 검색">'
        "<kbd>/</kbd></div>"
        + select("host", "모든 호스트", v.host, [(h, h) for h in hosts])
        + select("verdict", "모든 판정", v.verdict, verdicts)
        + select("since", "전체 기간", v.since, [(k, t) for k, (t, _) in words.SINCE.items()])
        + when_picker(v)
        + keep
        + (f'<input type="hidden" name="by" value="{_e(v.by)}">' if v.by else "")
        + '<button class="btn primary js-hide" type="submit">적용</button>'
        "</form>"
        + '<div class="bar2">'
        + categories(b, packs)
        + '<div class="seg view">'
        f'<a href="{_e(v.link(by=None))}"{" class=on" if not v.by else ""}>건별</a>'
        f'<a href="{_e(v.link(by="record"))}"{" class=on" if v.by == "record" else ""}>문제별</a>'
        "</div>"
        f'<a class="btn" href="export.csv{_e(v.link(tab=None, by=None).lstrip(".").lstrip("/"))}" '
        'download title="지금 보이는 목록을 CSV 로">CSV</a>'
        "</div>"
        + chips(v)
        + "</div>"
    )


def when_picker(v: View) -> str:
    """구간 고르기. **분까지** 고릅니다.

    멈춤 단추를 없애고 이걸 뒀습니다. 멈추면 화면이 지금을 보여주는 척하며
    과거에 서 있습니다. 구간을 고르면 어디에 서 있는지가 주소와 조건 줄에
    그대로 적히고, 그 주소를 넘기면 상대도 같은 구간을 봅니다.
    """
    on = " set" if (v.start or v.end) else ""
    return (
        f'<label class="sr" for="f-start">구간 시작</label>'
        f'<input id="f-start" class="when{on}" type="datetime-local" name="start" '
        f'value="{_e(v.start or "")}" title="이 시각부터">'
        f'<span class="tilde" aria-hidden="true">~</span>'
        f'<label class="sr" for="f-end">구간 끝</label>'
        f'<input id="f-end" class="when{on}" type="datetime-local" name="end" '
        f'value="{_e(v.end or "")}" title="이 시각까지">'
    )


def categories(b: Board, packs) -> str:
    """분류(팩)로 나누는 줄."""
    v = b.view
    total = sum(b.cat_counts.values())
    items = [
        f'<a href="{_e(v.link(pack=None))}"{" class=on" if not v.pack else ""}>'
        f'전체<span class="c">{total}</span></a>'
    ]
    for pack in packs:
        n = b.cat_counts.get(pack.name, 0)
        on = " class=on" if v.pack == pack.name else ""
        hot = " hot" if n else ""
        items.append(
            f'<a href="{_e(v.link(pack=None if v.pack == pack.name else pack.name))}"{on} '
            f'title="{_e(pack.description or pack.name)}">{_e(words.category(pack.name))}'
            f'<span class="c{hot}">{n}</span></a>'
        )
    return f'<div id="cats" class="seg" role="tablist">{"".join(items)}</div>'


def chips(v: View) -> str:
    """걸려 있는 조건. 안 적으면 0건이 거짓말이 됩니다."""
    bits = [
        f'<span class="chip">{_e(name)} <b>{_e(value)}</b>'
        f'<a class="x" href="{_e(href)}" aria-label="{_e(name)} 해제">×</a></span>'
        for name, value, href in v.scope()
    ]
    if not bits:
        return '<div id="chips" class="chips" hidden></div>'
    return (
        '<div id="chips" class="chips">'
        + "".join(bits)
        + '<a class="reset" href="./">모두 지우기</a></div>'
    )


def banner(b: Board) -> str:
    """장애 탭 위의 한 줄. 지표가 빠져 있으면 감지 못 하는 게 있습니다."""
    if not b.gaps:
        return ""
    n = sum(len(s.missing) for s in b.gaps)
    return (
        f'<a class="banner" href="{_e(b.view.link(tab="collect"))}">'
        f"지표 {n}개 누락 · 일부 레코드 감지 불가<span>수집 상태 →</span></a>"
    )


def strays(count: int) -> str:
    """미분류가 있으면 한 줄. 목록은 감지 화면(`/second/detect`)에 있습니다."""
    if not count:
        return ""
    return (
        '<a class="banner" href="second/detect?verdict=unknown#unknown">'
        f"미분류 {count}건 · 레코드에 없는 오류<span>감지 화면 →</span></a>"
    )


# ── 장애 ─────────────────────────────────────────────────────


def nothing(b: Board) -> str:
    """감지 안됨. 몇 건과 대조했는지는 같이 적습니다."""
    narrow = b.view.narrowed
    if not b.record_count:
        sub = "대조할 레코드 없음"
    elif narrow:
        sub = f'필터 적용 중 · <a href="./">전체 보기</a>'
    else:
        sub = f"레코드 {b.record_count}건 대조"
    cls = " narrow" if narrow or not b.record_count else ""
    mark = "–" if cls else "✓"
    return (
        f'<section class="block"><div class="card empty{cls}">'
        f'<span class="ico" aria-hidden="true">{mark}</span>'
        f"<div><b>감지 안됨</b><p>{sub}</p></div></div></section>"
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
            f'<h2 title="{_e(words.VERDICT_NOTE[key])}">{_e(words.VERDICT_LABEL[key])}</h2>'
            f'<span class="n {tone}">{len(group)}{extra}</span></div>'
            f'<div class="card"><table>{INCIDENT_COLS}<thead><tr>'
            "<th>심각도</th><th>문제</th><th>호스트</th>"
            '<th>마지막 발생</th><th class="num">건수</th><th>상태</th>'
            f"</tr></thead><tbody>{rows}</tbody></table></div></section>"
        )
    return "".join(blocks)


def by_problem(b: Board, titles, records) -> str:
    """문제별 보기. 레코드 하나를 호스트 여러 대에 걸쳐 한 줄로 묶습니다.

    한 대만 그러면 그 장비 문제고, 여러 대면 드라이버나 설정 쪽입니다 —
    그 차이가 이 보기에서 한눈에 보입니다.
    """
    blocks = []
    for key in words.VERDICT_ORDER:
        group = [p for p in problems(b.shown, b.now) if p.verdict == key]
        if not group:
            continue
        group.sort(key=lambda p: (words.severity_rank(p.severity), not p.live,
                                  -len(p.hosts), words.newest_first(p.last_at)))
        live = sum(1 for p in group if p.live)
        rows = "\n".join(_problem_row(p, titles, b, records.get(p.record_id)) for p in group)
        tone = "crit" if live else "warn" if key == "known" else ""
        extra = f" · 진행중 {live}" if live else ""
        blocks.append(
            f'<section class="block" id="v-{key}"><div class="head">'
            f'<h2 title="{_e(words.VERDICT_NOTE[key])}">{_e(words.VERDICT_LABEL[key])}</h2>'
            f'<span class="n {tone}">{len(group)}{extra}</span></div>'
            f'<div class="card"><table>{INCIDENT_COLS}<thead><tr>'
            "<th>심각도</th><th>문제</th><th>호스트</th>"
            '<th>마지막 발생</th><th class="num">건수</th><th>상태</th>'
            f"</tr></thead><tbody>{rows}</tbody></table></div></section>"
        )
    return "".join(blocks)


def _problem_row(p: Problem, titles, b: Board, record) -> str:
    title = titles.get(p.record_id, "")
    hosts = p.hosts
    shown = "".join(
        f'<a class="host-link hl" href="{_e(b.view.link(host=h, by=None))}">{_e(h)}</a>'
        for h in hosts[:3]
    )
    more = f'<span class="sub">외 {len(hosts) - 3}대</span>' if len(hosts) > 3 else ""
    each = "".join(
        f"<tr><td>{_e(e.host)}" + (f'<span class="sub">{_e(e.label)}</span>' if e.entity else "")
        + f'</td><td class="num">{e.hits}</td><td class="when">{_e(words.ago(e.last_at, b.now))}</td>'
        f'<td><span class="badge {words.state(e.last_at, b.now)[0]}">'
        f"{_e(words.state(e.last_at, b.now)[1])}</span></td></tr>"
        for e in p.episodes
    )
    inner = (
        (_action(record) if record is not None else "")
        + '<div class="why-box"><h4>호스트별</h4><table class="mini"><tbody>'
        + each + "</tbody></table></div>"
        + ((_matched(record) + _sources(record)) if record is not None else "")
    )
    if p.live:
        st = f'<span class="badge live">진행중 {p.live}</span>'
    else:
        st = f'<span class="badge quiet">{_e(words.state(p.last_at, b.now)[1])}</span>'
    return (
        f'<tr class="row-{_e(p.severity)}" data-row="rec|{_e(p.record_id)}" data-hits="{p.hits}" '
        f'data-search="{_search(p.record_id, title, *hosts)}">'
        f'<td><span class="sev sev-{_e(p.severity)}">{_e(words.sev_label(p.severity))}</span></td>'
        f'<td><span class="id">{_e(p.record_id)}</span><span class="title">{_e(title)}</span>'
        f'<details class="why" data-k="rec|{_e(p.record_id)}"><summary>상세</summary>'
        f'<div class="why-grid">{inner}</div></details></td>'
        f'<td data-label="호스트"><b>{len(hosts)}대</b><span class="sub">{shown}</span>{more}</td>'
        f'<td class="when" data-label="마지막" title="{_e(words.stamp(p.last_at))}">'
        f'{_e(words.ago(p.last_at, b.now))}<span class="sub">처음 {_t(p.first_at)}</span></td>'
        f'<td class="num" data-label="건수"><b>{p.hits}</b></td>'
        f'<td data-label="상태">{st}</td></tr>'
    )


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
        f"{_why(e, moments, record, cap, b.family.get(e.record_id, []), b.view.link(by='record', host=None, q=e.record_id))}</td>"
        f'<td data-label="호스트">{where}</td>'
        f'<td class="when" data-label="마지막" title="{_e(words.stamp(e.last_at))}">'
        f"{_e(words.ago(e.last_at, b.now))}"
        f'<span class="sub">처음 {_t(e.first_at)}</span></td>'
        f'<td class="num" data-label="건수"><b>{e.hits}</b></td>'
        f'<td data-label="상태"><span class="badge {cls}">{_e(text)}</span></td>'
        "</tr>"
    )


# ── 근거 ─────────────────────────────────────────────────────


def _why(e: Episode, moments: list[Moment], record, cap: int, family: list[Episode],
         link: str = "") -> str:
    """한 건의 근거. **접어 둡니다.**

    조치하려면 왜 걸렸는지와 무엇을 하라는 건지가 같은 화면에 있어야 합니다 —
    레코드 id 를 들고 다른 창에서 찾게 하면 새벽에 그걸 안 합니다.
    """
    parts = []
    if record is not None:
        parts.append(_action(record))
    parts += [_when(e, moments, cap), _before(e, family, link)]
    if record is not None:
        parts += [_matched(record), _sources(record)]
    inner = "".join(x for x in parts if x)
    if not inner:
        return ""
    return (
        f'<details class="why" data-k="{_e(_key(e))}"><summary>상세</summary>'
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
            f'<p class="more">최근 {len(moments)}건만 보관 (전체 {e.hits}건)</p>'
        )
    return (
        f'<div class="why-box"><h4>발생 {e.hits}건</h4>'
        f"{_spark([m.at for m in moments])}"
        f'<ul class="moments">{"".join(items)}</ul>{tail}</div>'
    )


def _before(e: Episode, family: list[Episode], link: str = "") -> str:
    """전에도 났었나. T2 가 받은 기록 안에서만 답합니다.

    다른 장비 목록은 여기 펼치지 않습니다 — 행마다 같은 목록이 반복돼 화면이
    무거워집니다. 문제별 보기로 가는 링크를 둡니다.
    """
    if not family:
        return ""
    others = [x for x in family if x.key != e.key]
    total = sum(x.hits for x in family)
    hosts = {x.host for x in family}
    firsts = [t for t in (words.parse(x.first_at) for x in family) if t]
    if e.hits == 1 and not others:
        body = "<p>처음입니다 (수집 시작 이후 기준).</p>"
    else:
        first = _t(min(firsts).isoformat()) if firsts else "모름"
        body = f"<p><strong>{total}건</strong> · 호스트 {len(hosts)}대에서 났습니다 · 최초 {first}</p>"
        if others and link:
            body += f'<p><a class="link" href="{_e(link)}">호스트별로 보기 →</a></p>'
    return f'<div class="why-box"><h4 title="수집 시작 이후 기준">이전 발생</h4>{body}</div>'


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
            f'<p class="burst">{len(good)}건 모두 <strong>같은 시각</strong></p>'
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
        bits.append(f"<p>기준 <code>{_e(axes)}</code></p>")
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
        bits.append(f"<p>단독 발생 시: {_e(record.alone.strip())}</p>")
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
            f'<details class="why" data-k="{_e(_key(f))}"><summary>상세</summary>'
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
        '<section class="block" id="checks"><div class="head">'
        '<h2 title="설정·장비 상태 문제. 조치 전까지 계속 표시됩니다">점검 필요</h2>'
        f'<span class="n warn">{len(b.found)}</span></div>'
        '<div class="card"><table><colgroup><col style="width:5.5rem"><col>'
        '<col style="width:11rem"><col style="width:7rem"><col style="width:7rem"></colgroup>'
        "<thead><tr><th>심각도</th><th>문제</th><th>호스트</th>"
        "<th>처음 확인</th><th>마지막 확인</th></tr></thead>"
        f'<tbody>{"".join(rows)}</tbody></table></div></section>'
    )


# ── 수집 경고 ─────────────────────────────────────────────────


def _fix(source: str) -> str:
    if source == "dcgm":
        return "dcgm-exporter counters CSV 에서 활성화 (GPU Operator: deploy/k8s/gpu-operator-counters.yaml)"
    return f"{source} exporter 설정에서 활성화"


_ROUTE = {"otlp": "OpenTelemetry", "": "t2 send"}


def _line_row(b: Board, x: dict) -> str:
    """밖에서 보내 주는 줄 소스 한 줄. 줄은 일이 있을 때만 오므로 조용해도 끊긴 게 아닙니다."""
    when = words.parse(x["last_at"])
    recent = when is not None and words.since(when, b.now) <= words.LIVE
    st = ('<span class="badge ok">수신 중</span>' if recent
          else '<span class="badge">최근 줄 없음</span>')
    route = _ROUTE.get(x.get("route") or "", x.get("route") or "")
    detail = f'<p class="quiet">{_e(route)} · 누적 {x["lines"]}줄 · 판정 {x["hits"]}건</p>'
    return (
        f'<tr data-search="{_search(x["host"], x["source"], route)}">'
        f'<td><a class="host-link" href="{_e(b.view.link(tab=None, host=x["host"]))}">{_e(x["host"])}</a></td>'
        f'<td data-label="소스">{_e(x["source"])}</td>'
        f'<td data-label="상태">{st}{detail}</td>'
        f'<td class="when" data-label="수신">{_e(words.ago(x["last_at"], b.now))}</td>'
        "</tr>"
    )


def collect(b: Board) -> str:
    """수집 상태. 지표가 빠진 곳이 먼저, 그다음 정상인 곳, 그다음 밖에서 보내 주는 줄 소스."""
    if not b.scrapes and not b.lines:
        return (
            '<section class="block"><div class="card empty narrow">'
            '<span class="ico" aria-hidden="true">–</span>'
            "<div><b>받은 지표 없음</b><p>exporter 연결 전</p></div></div></section>"
        )
    rows = []
    for one in sorted(b.scrapes, key=lambda s: (not s.missing, s.host, s.source)):
        if one.missing:
            blind = sorted({rid for name in one.missing for rid in b.needs.get(name, [])})
            names = "".join(f"<code>{_e(n)}</code>" for n in one.missing)
            detail = (
                f'<div class="names">{names}</div>'
                + (f'<p>감지 불가 레코드 {len(blind)}건: {_e(", ".join(blind[:8]))}'
                   f'{" …" if len(blind) > 8 else ""}</p>' if blind else "")
                + f'<p class="fix">해결: {_e(_fix(one.source))}</p>'
            )
            st = f'<span class="badge warn-t">{len(one.missing)}개 누락</span>'
        else:
            detail = ""
            st = '<span class="badge ok">정상</span>'
        rows.append(
            f'<tr data-search="{_search(one.host, one.source)}">'
            f'<td><a class="host-link" href="{_e(b.view.link(tab=None, host=one.host))}">{_e(one.host)}</a></td>'
            f'<td data-label="소스">{_e(one.source)}</td>'
            f'<td data-label="상태">{st}{detail}</td>'
            f'<td class="when" data-label="수신">{_e(words.ago(one.at, b.now))}</td>'
            "</tr>"
        )
    rows += [_line_row(b, x) for x in sorted(b.lines, key=lambda x: (x["host"], x["source"]))]
    return (
        '<section class="block"><div class="card"><table><colgroup><col style="width:14rem">'
        '<col style="width:7rem"><col><col style="width:7rem"></colgroup>'
        "<thead><tr><th>호스트</th><th>소스</th><th>상태</th><th>수신</th></tr></thead>"
        f'<tbody>{"".join(rows)}</tbody></table></div></section>'
    )


# ── 호스트 ───────────────────────────────────────────────────


def hosts(b: Board) -> str:
    """호스트 표. 건수는 필터와 관계없이 전체입니다. 지표만 보낸 호스트도 섭니다."""
    if not b.hosts:
        return (
            '<section class="block"><div class="card empty narrow">'
            '<span class="ico" aria-hidden="true">–</span>'
            "<div><b>연결된 호스트 없음</b><p>설치: deploy/README.md</p></div></div></section>"
        )
    rows = []
    for h in b.hosts:
        if h.live:
            st = f'<span class="badge live">진행중 {h.live}</span>'
        elif h.issues:
            st = f'<span class="badge warn-t">문제 {h.issues}</span>'
        else:
            st = '<span class="badge ok">정상</span>'
        last = (
            f'{_e(words.ago(h.last_event, b.now))}' if h.last_event else '<span class="quiet">—</span>'
        )
        if h.standing_at:
            when = words.parse(h.standing_at)
            old = when is not None and words.since(when, b.now) > timedelta(days=1)
            info = f'<span class="{"warn-t" if old else ""}">{_e(words.ago(h.standing_at, b.now))}</span>'
        else:
            info = (
                '<span class="quiet" title="없으면 버전 기준 레코드가 적용되지 않습니다">없음</span>'
            )
        if h.scrapes:
            newest = min(h.scrapes, key=lambda s: words.newest_first(s.at))
            metric = (
                f'<a class="warn-t" href="{_e(b.view.link(tab="collect"))}">{h.missing}개 누락</a>'
                if h.missing else f'<span class="ok">{_e(words.ago(newest.at, b.now))}</span>'
            )
        else:
            metric = '<span class="quiet">—</span>'
        rows.append(
            f'<tr data-search="{_search(h.name)}">'
            f'<td><a class="host-link" href="{_e(b.view.link(host=h.name))}">{_e(h.name)}</a></td>'
            f'<td data-label="상태">{st}</td>'
            f'<td class="when" data-label="마지막 발생">{last}</td>'
            f'<td class="when" data-label="장비 정보">{info}</td>'
            f'<td class="when" data-label="지표">{metric}</td>'
            "</tr>"
        )
    return (
        '<section class="block"><div class="card"><table><colgroup><col>'
        '<col style="width:9rem"><col style="width:9rem"><col style="width:9rem">'
        '<col style="width:9rem"></colgroup>'
        "<thead><tr><th>호스트</th><th>상태</th><th>마지막 발생</th>"
        '<th title="버전·하드웨어 정보 수신 시각">장비 정보</th><th>지표</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></div></section>'
    )


def host_detail(b: Board, name: str, standing: tuple[str, str] | None, titles) -> str:
    """호스트 하나. 장비 정보(버전·하드웨어), 지표 수신, 걸린 것."""
    import yaml

    row = next((h for h in b.hosts if h.name == name), None)
    back = f'<a class="link" href="{_e(b.view.link(host=None))}">← 호스트 목록</a>'
    if row is None:
        return (
            f'<section class="block">{back}<div class="card empty narrow" style="margin-top:.6rem">'
            '<span class="ico" aria-hidden="true">–</span>'
            f"<div><b>{_e(name)}</b><p>이 호스트에서 받은 것이 없습니다</p></div></div></section>"
        )
    if row.live:
        st = f'<span class="badge live">진행중 {row.live}</span>'
    elif row.issues:
        st = f'<span class="badge warn-t">문제 {row.issues}</span>'
    else:
        st = '<span class="badge ok">정상</span>'

    facts = []
    if standing:
        try:
            raw = yaml.safe_load(standing[0]) or {}
        except yaml.YAMLError:
            raw = {}
        for section, label in (("components", "구성 요소"), ("resource", "리소스"),
                               ("hardware", "하드웨어")):
            items = raw.get(section) if isinstance(raw, dict) else None
            if isinstance(items, dict) and items:
                facts.append(
                    f'<div class="why-box"><h4>{label}</h4><table class="mini"><tbody>'
                    + "".join(f'<tr><td class="mono">{_e(k)}</td><td class="mono">{_e(v)}</td></tr>'
                              for k, v in items.items())
                    + "</tbody></table></div>"
                )
        when = f"{_e(words.ago(standing[1], b.now))} 수신"
    else:
        when = "수신 안 됨"
    if not facts:
        facts.append(
            '<div class="why-box"><h4>장비 정보</h4>'
            '<p class="quiet">없음 — 버전 기준 레코드가 이 호스트에 적용되지 않습니다</p></div>'
        )
    metrics = "".join(
        f'<tr><td class="mono">{_e(sc.source)}</td><td>'
        + (f'<span class="warn-t">{len(sc.missing)}개 누락</span>' if sc.missing
           else '<span class="ok">정상</span>')
        + f'</td><td class="when">{_e(words.ago(sc.at, b.now))}</td></tr>'
        for sc in row.scrapes
    ) or '<tr><td class="quiet">받은 지표 없음</td></tr>'

    mine = [e for e in b.family_all if e.host == name]
    found = [f for f in b.found_all if f.host == name]
    items = sorted(
        [(e.severity, e.record_id, words.state(e.last_at, b.now), e.hits, e.label if e.entity else "",
          e.last_at) for e in mine]
        + [(f.severity, f.record_id, ("quiet", "점검 필요"), 0, f.label if f.entity else "",
            f.last_at) for f in found],
        key=lambda x: (x[2][0] != "live", words.severity_rank(x[0]), words.newest_first(x[5])),
    )
    rows = "".join(
        f'<tr class="row-{_e(sev)}"><td><span class="sev sev-{_e(sev)}">{_e(words.sev_label(sev))}</span></td>'
        f'<td><span class="id">{_e(rid)}</span><span class="title">{_e(titles.get(rid, ""))}</span>'
        + (f'<span class="sub">{_e(label)}</span>' if label else "")
        + f'</td><td class="num" data-label="건수">{hits or "—"}</td>'
        f'<td class="when" data-label="마지막">{_e(words.ago(last, b.now))}</td>'
        f'<td data-label="상태"><span class="badge {st[0]}">{_e(st[1])}</span></td></tr>'
        for sev, rid, st, hits, label, last in items
    )
    history = (
        '<div class="card"><table><colgroup><col style="width:5.5rem"><col>'
        '<col style="width:5rem"><col style="width:7rem"><col style="width:8rem"></colgroup>'
        '<thead><tr><th>심각도</th><th>문제</th><th class="num">건수</th><th>마지막</th><th>상태</th>'
        f"</tr></thead><tbody>{rows}</tbody></table></div>"
        if rows else
        '<div class="card empty"><span class="ico" aria-hidden="true">✓</span>'
        "<div><b>감지 안됨</b></div></div>"
    )
    return (
        f'<section class="block">{back}'
        f'<div class="head" style="margin-top:.6rem"><h2 class="mono">{_e(name)}</h2>{st}'
        f'<span class="sub" style="display:inline">장비 정보 {when}</span>'
        f'<a class="link" href="{_e(b.view.link(tab=None))}">장애 탭에서 보기 →</a></div>'
        f'<div class="why-grid">{"".join(facts)}'
        f'<div class="why-box"><h4>지표</h4><table class="mini"><tbody>{metrics}'
        "</tbody></table></div></div></section>"
        f'<section class="block"><div class="head"><h2>장애 이력</h2>'
        f'<span class="n">{len(items)}</span></div>{history}</section>'
    )


# ── 감시 범위 ─────────────────────────────────────────────────


def packs(b: Board, packs) -> str:
    """들고 있는 팩. 레코드 0건인 팩도 숨기지 않습니다."""
    if not packs:
        return ""
    rows = []
    for pack in packs:
        hit = b.pack_hits.get(pack.name, 0)
        if pack.records == 0:
            mark = '<span class="warn-t">레코드 없음</span>'
        elif hit:
            mark = f'<span class="badge live">{hit}건</span>'
        else:
            mark = '<span class="badge ok">감지 안됨</span>'
        rows.append(
            f'<tr><td><a class="host-link pack-name" href="{_e(b.view.link(tab=None, pack=pack.name))}">'
            f"{_e(words.category(pack.name))}</a>"
            f'<span class="sub mono">{_e(pack.name)}</span></td>'
            f'<td data-label="설명">{_e(pack.description)}</td>'
            f'<td class="num" data-label="레코드">{pack.records}</td>'
            f'<td data-label="상태">{mark}</td></tr>'
        )
    return (
        '<section class="block"><div class="head">'
        f'<span class="n">레코드 {b.record_count}건</span></div>'
        '<div class="card"><table><colgroup><col style="width:12rem"><col>'
        '<col style="width:6rem"><col style="width:9rem"></colgroup>'
        '<thead><tr><th>분류</th><th>설명</th><th class="num">레코드</th><th>상태</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></div></section>'
    )


FOOT = (
    '<footer class="foot"><span></span><span><kbd>/</kbd> 검색 <kbd>r</kbd> 갱신 <kbd>Esc</kbd> 지우기</span></footer>'
)
