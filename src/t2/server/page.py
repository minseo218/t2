"""② 감지 — 실제로 들어온 줄과 지표 중 **레코드에 걸린 것.** 읽기만 합니다.

**심각도별로 나눠 쌓습니다.** 급한 것부터 위에 섭니다. 판정(아는 문제 /
가능성)은 줄마다 딱지로 붙고, 같은 심각도 안에서는 확실한 것이 먼저 옵니다 —
초안 레코드에 걸린 것이 검증된 것 위로 올라오지 않습니다.

버튼이 없습니다. 누르는 순간 T2 가 소유하는 상태가 생기기 때문입니다. 끝났다는
선언은 담당자가 자기 시스템에서 합니다. **"해소" 라는 말도 없습니다** — 줄이 안
들어오는 건 끝난 것일 수도, 로그 길이 끊긴 것일 수도, journald 가 폭주를 억제하고
있는 것일 수도 있습니다.

**링크는 있습니다.** 호스트·팩·판정·심각도로 좁혀 보는 건 상태를 만들지
않습니다 — 주소에 적히고, 새로고침하면 그대로고, 서버에는 아무것도 안 남습니다.

바깥에서 아무것도 안 받아옵니다. 자바스크립트도 없습니다. 좁히는 건 링크,
근거를 펴는 건 <details> 가 합니다. 틀과 모양은 `web/kit.py` 에 있습니다.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from html import escape
from urllib.parse import quote

from ..models import Severity
from .store import Episode, Finding, Moment, Scrape
from .web import kit
from .web.kit import (
    SEVERITIES,
    SEVERITY_SAYS,
    VERDICT_LABEL,
    VERDICT_ORDER,
)

# 마지막 줄이 이보다 최근이면 아직 오는 중으로 봅니다. 팩이 적어 둔 freshness
# (10분)와 같은 크기입니다 — 그보다 길게 잡으면 끝난 걸 진행중으로 보여주고,
# 짧게 잡으면 띄엄띄엄 나는 장애가 매번 새로 시작한 것처럼 보입니다.
LIVE = timedelta(minutes=10)

# 근거 칸에 찍는 건수 상한. 넘으면 **넘었다고 적습니다.**
SHOW_MOMENTS = 50

COLS = (
    "<colgroup>"
    '<col style="width:6rem">'     # 판정
    "<col>"                        # 레코드 — 남는 폭을 전부
    '<col style="width:10rem">'    # 호스트
    '<col style="width:10.5rem">'  # 언제 — 처음 · 마지막 · 건수 · 상태
    "</colgroup>"
)


@dataclass(frozen=True)
class View:
    """지금 무엇으로 좁혀 보고 있는가. **주소에 전부 적혀 있습니다.**

    서버가 기억하는 게 아니라 링크가 들고 다닙니다. 그래서 화면을 그대로
    복사해 붙여 넣으면 상대도 같은 화면을 봅니다 — 새벽에 넘길 때 "거기서
    위에 두 번째 칸 눌러" 가 안 나옵니다.
    """

    host: str | None = None
    pack: str | None = None
    verdict: str | None = None
    severity: str | None = None

    def link(self, **changes) -> str:
        """지금 화면에서 한 가지만 바꾼 주소."""
        now = replace(self, **changes)
        parts = [
            f"{key}={quote(value)}"
            for key, value in (
                ("host", now.host), ("pack", now.pack),
                ("verdict", now.verdict), ("severity", now.severity),
            )
            if value
        ]
        return "detect?" + "&".join(parts) if parts else "detect"

    @property
    def narrowed(self) -> bool:
        return bool(self.host or self.pack or self.verdict or self.severity)


def _parse(text: str) -> datetime | None:
    return kit.parse(text)


def _gap(delta: timedelta) -> str:
    return kit.gap(delta)


def _span(delta: timedelta) -> str:
    return kit.span(delta)


def _state(last_at: str, now: datetime) -> tuple[str, str]:
    """(class, 글). **해소는 없습니다.** 안 들어오는 건 확인 못 한 것입니다."""
    when = _parse(last_at)
    if when is None:
        return "quiet", "시각 모름"
    if when.tzinfo and now.tzinfo is None:
        now = now.astimezone(when.tzinfo)
    if now.tzinfo and when.tzinfo is None:
        when = when.replace(tzinfo=now.tzinfo)
    gap = now - when
    if gap < LIVE:
        return "live", "진행중"
    return "quiet", f"조용함 {_gap(gap)}"


def _desc(text: str) -> tuple:
    """최근 것이 앞에 오도록. 시각을 못 읽으면 맨 뒤로 보냅니다."""
    when = _parse(text)
    return (0, -when.timestamp()) if when else (1, 0.0)


def _severity_rank(value: str) -> int:
    return kit.sev_rank(value)


def _sev_label(value: str) -> str:
    return kit.sev_label(value)


def _finding_verdict(f: Finding) -> str:
    """점검 한 건의 판정. `_verdict_of()` 와 **같은 규칙**입니다 — 검증된
    레코드만 아는 문제이고, 초안은 아무리 잘 맞아도 가능성까지입니다."""
    return "known" if f.status == "verified" else "possible"


def _short(text: str) -> str:
    return kit.short(text)


def _in_pack(record_id: str, pack: str | None, pack_of: dict[str, str]) -> bool:
    return not pack or pack_of.get(record_id) == pack


def render(
    episodes: list[Episode],
    titles: dict[str, str],
    hosts: list[tuple[str, str | None]],
    record_count: int,
    now: datetime | None = None,
    findings: list[Finding] | None = None,
    packs: list | tuple = (),
    pack_of: dict[str, str] | None = None,
    view: View | None = None,
    moments: dict[tuple[str, str, str], list[Moment]] | None = None,
    records: dict | None = None,
    cap: int = 200,
    scrapes: list[Scrape] | None = None,
    *,
    nav: kit.Nav | None = None,
    blind: int = 0,
    auto: int | None = None,
    here: str = "detect",
) -> str:
    """감지 화면 한 장.

    **받는 건 항상 전부입니다.** 좁히는 건 여기서 합니다 — 호스트 칸과 팩
    칸이 "다른 데는 몇 건인지"를 같이 답해야 하는데, 이미 걸러진 것만 받으면
    그 수를 만들어 낼 수가 없습니다. 좁혀 놓고 "전체 0건"이라고 적는 화면이
    제일 위험합니다.
    """
    now = now or datetime.now().astimezone()
    token = kit.CLOCK.set(now)
    try:
        return _render(episodes, titles, hosts, record_count, now, findings, packs, pack_of,
                       view, moments, records, cap, scrapes, nav, blind, auto, here)
    finally:
        kit.CLOCK.reset(token)


def _render(episodes, titles, hosts, record_count, now, findings, packs, pack_of,
            view, moments, records, cap, scrapes, nav, blind, auto, here) -> str:
    view = view or View()
    pack_of = pack_of or {}
    findings = findings or []
    moments = moments or {}
    records = records or {}

    at_host = [e for e in episodes if not view.host or e.host == view.host]
    found_at_host = [f for f in findings if not view.host or f.host == view.host]
    at_pack = [e for e in at_host if _in_pack(e.record_id, view.pack, pack_of)]
    found_at_pack = [f for f in found_at_host if _in_pack(f.record_id, view.pack, pack_of)]
    by_verdict = [e for e in at_pack if not view.verdict or e.verdict == view.verdict]
    found_by_verdict = [
        f for f in found_at_pack if not view.verdict or _finding_verdict(f) == view.verdict
    ]
    shown = [e for e in by_verdict if not view.severity or e.severity == view.severity]
    found = [f for f in found_by_verdict if not view.severity or f.severity == view.severity]

    # **좁히기 전 전체**로 묶습니다. 이력은 "지금 보고 있는 것" 이 아니라
    # "이 레코드가 지금까지" 라서, 호스트로 좁혔다고 과거가 줄어들면 안 됩니다.
    family: dict[str, list[Episode]] = {}
    for one in episodes:
        family.setdefault(one.record_id, []).append(one)

    live = sum(1 for e in shown if _state(e.last_at, now)[0] == "live")
    hot = sum(1 for x in [*shown, *found] if x.severity in {"critical", "high"})
    hurt = {x.host for x in list(episodes) + list(findings)}

    parts = [
        _metrics_note(scrapes or [], blind),
        _kpis(shown, found, hosts, hurt, live, hot),
        _overview(at_pack, found_at_pack, view, by_verdict, moments, now),
        _filters(view, at_pack, found_at_pack, by_verdict, found_by_verdict, episodes, findings,
                 packs, pack_of),
    ]
    if shown or found:
        parts.append(_levels(shown, found, titles, now, view, moments, records, cap, family))
    else:
        parts.append(_nothing(record_count, view))
    parts += [
        _hosts(hosts, episodes, findings, now, view),
        _packs(packs, at_host, view),
        '<p class="note">종료 여부는 표시하지 않습니다. 줄이 끊기는 원인은 장애 종료, '
        "로그 경로 단절, journald 속도 제한일 수 있어 <strong>마지막 수신 시각</strong>만 표시합니다.</p>",
    ]
    nav = nav or kit.Nav(records=record_count, packs=len(packs), hosts=len(hosts),
                         detect_hot=hot, detect_all=len(shown) + len(found))
    return kit.shell(
        active="detect",
        title="감지",
        lede=(
            f"수신한 로그·지표를 레코드 {kit.n(record_count)}건과 대조한 결과입니다. "
            "매칭되지 않은 줄은 저장하지 않습니다."
        ),
        body="\n".join(x for x in parts if x),
        now=now,
        nav=nav,
        auto=auto,
        here=here,
    )


def _metrics_note(scrapes: list[Scrape], blind: int) -> str:
    """지표가 안 오면 **이 화면 맨 위에서** 말합니다.

    볼 숫자가 안 오면 그 레코드는 영영 안 걸리는데, 발생 기록에는 아무것도 안
    남아서 이 화면이 멀쩡해 보입니다. 오탐이 아니라 미탐이라 더 위험합니다.
    """
    lacking = [s for s in scrapes if s.missing]
    if not lacking:
        return ""
    names = sorted({n for s in lacking for n in s.missing})
    where = sorted({s.host for s in lacking})
    more = f" 이 화면에서 감지할 수 없는 레코드 {kit.n(blind)}건." if blind else ""
    body = (
        f"미수집 호스트: {escape(', '.join(where))}.{more}"
        f'<div class="line">{escape(", ".join(names))}</div>'
    )
    return kit.callout(
        "warn", f"지표 미수집 {len(names)}개", body,
        href="collect#gaps", go="원인·설정 보기",
    )


def _kpis(shown, found, hosts, hurt, live, hot) -> str:
    """맨 위 숫자 몇 개. **표를 읽기 전에 끝나야 하는 질문들입니다.**"""
    total = len(shown) + len(found)
    return kit.tiles(
        kit.tile("감지", kit.n(total) if total else "감지 안됨", "묶음 + 상태",
                 unit="건" if total else "", tone="bad" if hot else ("warn" if total else "calm")),
        kit.tile("심각 · 높음", kit.n(hot), "우선 확인", unit="건", tone="bad" if hot else ""),
        kit.tile("진행중", kit.n(live), "최근 10분 내 수신", unit="건", tone="bad" if live else ""),
        kit.tile("풀리지 않는 상태", kit.n(len(found)), "조치 전까지 유지", unit="건",
                 tone="warn" if found else ""),
        kit.tile("이상 호스트", kit.n(len(hurt)), f"전체 {kit.n(len(hosts))}대", unit="대"),
    )


def _day(episodes: list[Episode], moments, now: datetime) -> str:
    """좁힌 그대로의 지난 24시간. **걸린 줄 기준**이고 HTML 막대입니다(SVG 아님)."""
    if not episodes:
        return ""
    base = now.replace(minute=0, second=0, microsecond=0)
    starts = [base - timedelta(hours=23 - i) for i in range(24)]
    counts = [{s: 0 for s in SEVERITIES} for _ in starts]
    for e in episodes:
        sev = e.severity if e.severity in SEVERITIES else "info"
        for m in moments.get(e.key, []):
            when = _parse(m.at)
            if when is None:
                continue
            when = kit.at_zone(when, now) if when.tzinfo else when.replace(tzinfo=now.tzinfo)
            i = int((when - starts[0]).total_seconds() // 3600)
            if 0 <= i < 24:
                counts[i][sev] += 1
    cols = [
        kit.Column(start.strftime("%H시") if i % 4 == 0 else "", start.strftime("%m-%d %H시"),
                   [kit.Part(f"sev-{s}", _sev_label(s), c[s]) for s in SEVERITIES])
        for i, (start, c) in enumerate(zip(starts, counts, strict=True))
    ]
    return ('<div class="day"><div class="sub" style="margin:.9rem 0 .3rem">최근 24시간</div>'
            + kit.columns(cols, name="최근 24시간 감지") + "</div>")


def _filters(view, at_pack, found_at_pack, by_verdict, found_by_verdict, episodes, findings,
             packs, pack_of) -> str:
    """필터 한 줄. 판정은 칩, 심각도·호스트·팩은 드롭다운, 좁혔으면 초기화."""
    bits = [_verdicts(at_pack, found_at_pack, view),
            _severities(by_verdict, found_by_verdict, view),
            _host_chips(episodes, findings, view)]
    names = [p.name for p in packs if p.records]
    if names:
        count: dict[str, int] = {}
        for x in [*episodes, *findings]:
            name = pack_of.get(x.record_id)
            if name:
                count[name] = count.get(name, 0) + 1
        bits.append(kit.dropdown("팩", [("전체", view.link(pack=None), not view.pack, None)] + [
            (n, view.link(pack=n), view.pack == n, count.get(n, 0)) for n in names
        ]))
    if view.narrowed:
        bits.append('<a class="tool" href="detect">초기화</a>')
    return f'<div class="filters">{"".join(b for b in bits if b)}</div>'


def _severities(episodes: list[Episode], findings: list[Finding], view: View) -> str:
    counts = {s: 0 for s in SEVERITIES}
    for x in [*episodes, *findings]:
        counts[x.severity] = counts.get(x.severity, 0) + 1
    if not any(counts.values()):
        return ""
    items = [("전체", view.link(severity=None), not view.severity, sum(counts.values()))]
    items += [(_sev_label(s), view.link(severity=s), view.severity == s, c)
              for s, c in counts.items() if c or view.severity == s]
    return kit.dropdown("심각도", items)


def _host_chips(episodes: list[Episode], findings: list[Finding], view: View) -> str:
    """호스트로 좁히기. 걸린 것이 있는 호스트만, 많은 순으로 여덟 대."""
    count: dict[str, int] = {}
    for x in [*episodes, *findings]:
        count[x.host] = count.get(x.host, 0) + 1
    if not count and not view.host:
        return ""
    top = sorted(count, key=lambda h: (-count[h], h))
    if view.host and view.host not in top:
        top.append(view.host)
    items = [("전체", view.link(host=None), not view.host, None)]
    items += [(h, view.link(host=h), view.host == h, count.get(h, 0)) for h in top]
    return kit.dropdown("호스트", items)


def _overview(episodes: list[Episode], findings: list[Finding], view: View,
              shown: list[Episode] | None = None, moments=None, now: datetime | None = None) -> str:
    """심각도 분포와 심각도 × 판정. **한눈에** 보는 자리입니다."""
    items = [(e.severity, e.verdict) for e in episodes] + [
        (f.severity, _finding_verdict(f)) for f in findings
    ]
    if not items:
        return ""
    count = {s: 0 for s in SEVERITIES}
    for sev, _ in items:
        count[sev] = count.get(sev, 0) + 1
    detail: dict[str, list[str]] = {s: [] for s in SEVERITIES}
    for x in sorted([*episodes, *findings], key=lambda x: x.host):
        if x.severity in detail:
            detail[x.severity].append(f"{x.host} · {x.record_id}")
    parts = [
        kit.Part(f"sev-{kit.sev_class(s)}", _sev_label(s), count.get(s, 0),
                 view.link(severity=None if view.severity == s else s), tuple(detail[s]))
        for s in SEVERITIES
    ]
    bar = kit.segbar(parts, tall=True, name="심각도")
    verdicts = [v for v in VERDICT_ORDER if any(x[1] == v for x in items)]
    head = "".join(f'<th class="num">{escape(VERDICT_LABEL[v])}</th>' for v in verdicts)
    rows = []
    for s in SEVERITIES:
        cells = []
        for v in verdicts:
            k = sum(1 for x in items if x == (s, v))
            if k:
                href = view.link(severity=s, verdict=v)
                cells.append(f'<td class="num"><a href="{escape(href)}">{kit.n(k)}</a></td>')
            else:
                cells.append('<td class="num zero">·</td>')
        rows.append(f"<tr><th>{kit.sev_chip(s)}</th>{''.join(cells)}</tr>")
    matrix = (
        '<table class="matrix"><thead><tr><th>심각도 \\ 판정</th>'
        f"{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>"
    )
    day = _day(shown or [], moments or {}, now) if now else ""
    left = kit.card(
        bar + kit.legend(parts) + day,
        title="심각도",
        say="누르면 해당 심각도만 표시",
    )
    right = kit.card(
        matrix,
        title="심각도 × 판정",
        say="심각도는 긴급도, 판정은 신뢰도",
    )
    return f'<div class="grid-wide" style="margin-bottom:1.2rem">{left}{right}</div>'


def _scope(view: View) -> str:
    """지금 무엇만 보고 있는지 한 줄. **안 적으면 0건이 거짓말이 됩니다.**"""
    bits = []
    if view.host:
        bits.append(f'호스트 <span class="what">{escape(view.host)}</span>')
    if view.pack:
        bits.append(f'팩 <span class="what">{escape(view.pack)}</span>')
    if view.verdict:
        bits.append(f'판정 <span class="what">{escape(VERDICT_LABEL.get(view.verdict, view.verdict))}</span>')
    if view.severity:
        bits.append(f'심각도 <span class="what">{escape(_sev_label(view.severity))}</span>')
    if not bits:
        return ""
    return (
        f'<span class="scope-pill">{" · ".join(bits)} 만'
        '<a class="clear" href="detect">전체 보기</a></span>'
    )


def _verdicts(episodes: list[Episode], findings: list[Finding], view: View) -> str:
    """판정으로 좁히는 줄. 엔진이 가른 그대로입니다."""
    counts: dict[str, int] = {}
    for e in episodes:
        counts[e.verdict] = counts.get(e.verdict, 0) + 1
    for f in findings:
        key = _finding_verdict(f)
        counts[key] = counts.get(key, 0) + 1
    if not counts:
        return ""
    items = [("전체", view.link(verdict=None), not view.verdict, sum(counts.values()))]
    for key in VERDICT_ORDER:
        if key in counts:
            items.append((VERDICT_LABEL[key], view.link(verdict=None if view.verdict == key else key),
                          view.verdict == key, counts[key]))
    return kit.chips("", items)


def _levels(
    episodes: list[Episode],
    findings: list[Finding],
    titles,
    now: datetime,
    view: View,
    moments: dict[tuple[str, str, str], list[Moment]],
    records: dict,
    cap: int,
    family: dict[str, list[Episode]],
) -> str:
    """심각도마다 따로 쌓습니다. 같은 심각도 안에서는 **확실한 것부터** 옵니다.

    걸린 게 없는 심각도는 한 줄로 접습니다 — 빈 표 다섯 개를 넘겨야 보이는
    화면은 안 읽힙니다. 그래도 "없다" 는 적습니다.
    """
    vrank = {v: i for i, v in enumerate(VERDICT_ORDER)}
    blocks, empty = [], []
    known = [s for s in SEVERITIES]
    extra = sorted({x.severity for x in [*episodes, *findings]} - set(known))
    for sev in known + extra:
        group = [e for e in episodes if e.severity == sev]
        states = [f for f in findings if f.severity == sev]
        if not group and not states:
            empty.append(sev)
            continue
        group.sort(key=lambda e: (vrank.get(e.verdict, 9), _desc(e.last_at)))
        states.sort(key=lambda f: (vrank.get(_finding_verdict(f), 9), f.record_id))
        rows = [
            _row(e, titles, now, view, moments.get(e.key, []), records.get(e.record_id), cap,
                 family.get(e.record_id, []))
            for e in group
        ] + [_state_row(f, titles, view, records.get(f.record_id)) for f in states]
        says = SEVERITY_SAYS.get(sev, "")
        blocks.append(
            f'<section class="block sevsec" id="sev-{escape(sev)}" style="--c:var(--{kit.sev_class(sev) if sev in SEVERITIES else "none"})">'
            f'<div class="sev-head"><h2>{escape(_sev_label(sev))} {len(rows)}건</h2>'
            f'<span class="say">{escape(says)}</span></div>'
            f'<div class="panel flush"><table class="fixed fold">{COLS}<thead><tr>'
            "<th>판정</th><th>레코드</th><th>호스트</th><th>언제</th>"
            f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div></section>"
        )
    if empty and not view.severity:
        names = " · ".join(_sev_label(s) for s in empty)
        blocks.append(f'<div class="folded">{escape(names)} · 감지 없음</div>')
    return "".join(blocks)


def _row(
    e: Episode,
    titles: dict[str, str],
    now: datetime,
    view: View,
    moments: list[Moment] | None = None,
    record=None,
    cap: int = 200,
    family: list[Episode] | None = None,
) -> str:
    cls, text = _state(e.last_at, now)
    title = titles.get(e.record_id, "")
    # 호스트 이름은 **누를 수 있습니다.** 표에서 하나를 보고 그 장비 안으로
    # 들어가는 길이 여기 말고는 없습니다.
    where = (
        f'<a class="host-link" href="{escape(view.link(host=e.host))}">{escape(e.host)}</a>'
        + (f'<span class="title">{escape(e.label)}</span>' if e.entity else "")
    )
    action = ""
    if record is not None and record.workaround:
        first = record.workaround.strip().splitlines()[0]
        action = f'<div class="sub" style="margin-top:.35rem">조치 · {escape(first)}</div>'
    # 같은 레코드가 다른 장비에서도 났는지. 한 대면 그 장비, 여러 대면 드라이버·설정 쪽입니다.
    others = sorted({x.host for x in (family or []) if x.host != e.host})
    spread = ""
    if others:
        spread = (f' <span class="tag flag" title="{escape(", ".join(others))}">다른 호스트 {len(others)}대에서도</span>')
    elif family and len([x for x in family if x.host == e.host]) > 1:
        spread = ' <span class="tag">이 호스트의 다른 장치에서도</span>'
    return (
        "<tr>"
        f'<td data-label="판정">{kit.verdict_chip(e.verdict)}</td>'
        f'<td><span class="id">{escape(e.record_id)}</span>{spread}'
        f'<span class="title">{escape(title)}</span>'
        f'<div class="line">{escape(e.sample)}</div>{action}'
        f"{_why(e, moments or [], record, cap, family or [])}</td>"
        f'<td data-label="호스트">{where}</td>'
        f'<td class="whenbox" data-label="언제"><span class="{cls}">{escape(text)}</span>'
        f'<span class="when">처음 {escape(_short(e.first_at))}</span>'
        f'<span class="when">마지막 {escape(_short(e.last_at))}</span>'
        f'<span class="hits">{e.hits}건</span></td>'
        "</tr>"
    )


def _state_row(f: Finding, titles: dict[str, str], view: View, record) -> str:
    """스스로 안 풀리는 조건 한 줄. **진행중도 조용함도 안 붙입니다.**

    사건이 아니라 상태입니다. 시간이 지난다고 달라지지 않아서 "마지막 확인" 만
    적습니다. 초안은 숨기지 않되 확정처럼 보이게 두지도 않습니다.
    """
    action = ""
    if record is not None and record.workaround:
        first = record.workaround.strip().splitlines()[0]
        action = f'<div class="sub" style="margin-top:.35rem">조치 · {escape(first)}</div>'
    return (
        "<tr>"
        f'<td data-label="판정">{kit.verdict_chip(_finding_verdict(f))}</td>'
        f'<td><span class="id">{escape(f.record_id)}</span>'
        + ('<span class="draft">초안</span>' if f.status != "verified" else "")
        + f'<span class="title">{escape(titles.get(f.record_id, ""))}</span>'
        f'<div class="line">{escape(f.sample)}</div>{action}'
        f"{_why_state(record)}</td>"
        f'<td data-label="호스트"><a class="host-link" href="{escape(view.link(host=f.host))}">'
        f"{escape(f.host)}</a>"
        + (f'<span class="title">{escape(f.label)}</span>' if f.entity else "")
        + "</td>"
        '<td class="whenbox" data-label="언제"><span class="sub">풀리지 않는 상태</span>'
        f'<span class="when">처음 {escape(_short(f.first_at))}</span>'
        f'<span class="when">마지막 확인 {escape(_short(f.last_at))}</span></td>'
        "</tr>"
    )


def _nothing(record_count: int, view: View) -> str:
    """**감지 안됨.** 흐린 글씨 한 줄로 두지 않습니다 — 이것도 답입니다.

    다만 "아무 일 없음"이라고는 안 적습니다. 우리가 아는 레코드에 안 걸렸다는
    뜻이지, 장애가 없다는 뜻이 아닙니다.
    """
    where = []
    if view.host:
        where.append(f"호스트 {view.host}")
    if view.pack:
        where.append(f"{view.pack} 팩")
    if view.verdict:
        where.append(VERDICT_LABEL.get(view.verdict, view.verdict))
    if view.severity:
        where.append(f"심각도 {_sev_label(view.severity)}")
    scope = " · ".join(where)
    lead = f"{scope} · 감지 안됨" if scope else "감지 안됨"
    if not record_count:
        why = "대조할 레코드가 없습니다. 팩이 비어 있습니다."
    elif scope:
        why = (
            f"레코드 {record_count}건과 대조. "
            "필터가 걸려 있어 전체에는 결과가 있을 수 있습니다."
        )
    else:
        why = (
            f"레코드 {record_count}건과 대조했고 일치하는 항목이 없습니다. "
            "장애가 없다는 뜻은 아닙니다."
        )
    return f'<section class="block">{kit.nothing(lead, why)}</section>'


def _packs(packs, episodes: list[Episode], view: View) -> str:
    """들고 있는 팩. **걸린 게 없어도 늘 보여줍니다.**

    이 칸이 없으면 빈 화면이 두 가지를 똑같이 그립니다 — 아무 일도 없는 것과
    볼 줄 아는 게 없는 것. 레코드 0건인 팩을 숨기지 않는 것도 같은 이유입니다.
    """
    if not packs:
        return ""
    ids = {p.name: set(p.record_ids) for p in packs}
    hit: dict[str, int] = {}
    for e in episodes:
        for name, members in ids.items():
            if e.record_id in members:
                hit[name] = hit.get(name, 0) + 1
    cards = []
    for pack in packs:
        on = " on" if view.pack == pack.name else ""
        href = view.link(pack=None if view.pack == pack.name else pack.name)
        if pack.records == 0:
            mark = '<span class="mark-empty">레코드 없음</span>'
        elif hit.get(pack.name):
            mark = f'<span class="mark-hit">걸린 것 {hit[pack.name]}건</span>'
        else:
            mark = '<span class="mark-none">감지 안됨</span>'
        cards.append(
            f'<a class="tile pack{on}" href="{escape(href)}">'
            f'<span class="cnt">{pack.records}건</span>'
            f'<span class="nm">{escape(pack.name)}</span>'
            f'<span class="desc">{escape(pack.description)}</span>'
            f'<span class="row-of">{mark}</span></a>'
        )
    return kit.section("팩", "로드된 팩 · 누르면 해당 팩만 표시",
                       f'<div class="grid">{"".join(cards)}</div>')


def _hosts(
    hosts: list[tuple[str, str | None]],
    episodes: list[Episode] | None = None,
    findings: list[Finding] | None = None,
    now: datetime | None = None,
    view: View | None = None,
) -> str:
    """호스트 목록. **건수는 좁히기 전 전체로 셉니다.**

    팩 하나로 좁혀 둔 채 호스트 목록까지 같이 좁히면, 다른 팩에서 걸린 장비가
    목록에서 멀쩡해 보입니다. 여기는 "어디를 봐야 하는가"를 답하는 자리라
    늘 전체를 셉니다.
    """
    now = now or datetime.now().astimezone()
    view = view or View()
    if not hosts:
        return kit.section("호스트", "", kit.nothing(
            "수신 데이터 없음",
            "수신된 로그와 버전 정보가 없습니다."))
    bad: dict[str, list] = {}
    worst: dict[str, int] = {}
    for item in list(episodes or []) + list(findings or []):
        bad.setdefault(item.host, []).append(item)
        worst[item.host] = min(worst.get(item.host, 99), _severity_rank(item.severity))

    # 감지된 호스트만 둡니다. 서버가 많아지면 감지 안된 호스트가 목록을 덮습니다.
    hosts = [h for h in hosts if h[0] in bad]
    if not hosts:
        return ""
    cards = []
    for host, at in sorted(hosts, key=lambda h: (worst.get(h[0], 99), h[0])):
        on = " on" if view.host == host else ""
        items = bad.get(host, [])
        danger = " bad" if worst.get(host, 99) <= Severity.HIGH.rank else ""
        href = view.link(host=None if view.host == host else host)
        if items:
            counts = {s: 0 for s in SEVERITIES}
            for x in items:
                counts[x.severity] = counts.get(x.severity, 0) + 1
            parts = [kit.Part(f"sev-{kit.sev_class(s)}", _sev_label(s), c) for s, c in counts.items()]
            state = (
                f'<span class="mark-hit">걸린 것 {len(items)}건</span>'
                f'<span style="flex:1 1 6rem">{kit.segbar(parts, name=host + " 걸린 것")}</span>'
            )
        else:
            state = '<span class="mark-none">감지 안됨</span>'
        when = _parse(at) if at else None
        if when is None:
            seen = '<span class="seen warn">버전 정보 없음</span>'
        else:
            ref = now.astimezone(when.tzinfo) if when.tzinfo else now
            gap = ref - when
            mark = " warn" if gap > timedelta(days=1) else ""
            seen = f'<span class="seen{mark}">버전 정보 {_gap(gap)} 전</span>'
        cards.append(
            f'<a class="tile host{on}{danger}" href="{escape(href)}">'
            f'<span class="nm">{escape(host)}</span><span class="row-of">{state}</span>{seen}</a>'
        )
    return kit.section(
        "호스트",
        "누르면 해당 호스트만 표시 · 건수는 필터 적용 전 기준",
        f'<div class="grid">{"".join(cards)}</div>',
    )


# ── 근거 ─────────────────────────────────────────────────────


def _why(
    e: Episode,
    moments: list[Moment],
    record,
    cap: int,
    family: list[Episode] | None = None,
) -> str:
    """한 묶음의 근거. **접어 둡니다.**

    표는 "지금 어디가 아픈가"를 답하는 자리라 한 줄이 짧아야 합니다. 그런데
    조치하려면 **왜 이게 걸렸는지**와 **무엇을 하라는 건지**가 같은 화면에
    있어야 합니다 — 레코드 id 를 들고 다른 창에서 찾게 하면 새벽에 그걸
    안 합니다. 그래서 접어서 같이 둡니다.

    <details> 라 자바스크립트가 없습니다. 펴고 접는 건 브라우저가 합니다.
    """
    parts = [_when(e, moments, cap), _before(e, family or [])]
    if record is not None:
        parts += [_matched(record), _action(record), _sources(record)]
    inner = "".join(x for x in parts if x)
    if not inner:
        return ""
    return f'<details class="why"><summary>근거 · 발생 {e.hits}건</summary>{inner}</details>'


def _when(e: Episode, moments: list[Moment], cap: int) -> str:
    """건건이 언제였나. **처음·마지막만으로는 모자랍니다.**

    2건이 1분 안에 난 것과 열 시간에 걸쳐 두 번 난 것은 전혀 다른 장애인데,
    처음과 마지막 두 칸은 둘을 똑같이 적습니다. 건건이 찍고, 2건 이상이면
    시간에 따른 건수를 같이 그립니다.
    """
    if not moments:
        return ""
    newest = list(reversed(moments))  # 저장소는 오래된 것부터 줍니다
    shown, rest = newest[:SHOW_MOMENTS], max(0, len(newest) - SHOW_MOMENTS)
    items = []
    for m in shown:
        # 줄이 묶음 대표와 같으면 다시 안 찍습니다. 다르면 **반드시** 찍습니다 —
        # pid 나 주소가 거기서 갈립니다.
        extra = f'<span class="l">{escape(m.line)}</span>' if m.line != e.sample else ""
        items.append(
            f'<li><span class="t">{escape(_stamp(m.at))}</span>'
            f'<span class="s">{escape(m.source)}</span>{extra}</li>'
        )
    tail = f'<p class="more-note">…외 {rest}건</p>' if rest else ""
    if e.hits > len(moments):
        # 상한에 걸렸습니다. 조용히 자르면 건수와 목록이 안 맞는데, 보는
        # 사람은 그걸 버그로 읽습니다.
        tail += (
            f'<p class="more-note">{e.hits}건 중 최근 {len(moments)}건만 들고 있습니다 '
            f"(묶음당 {cap}건까지).</p>"
        )
    tone = kit.sev_class(e.severity) if e.severity in SEVERITIES else "critical"
    return (
        f'<div class="why-box" style="--spark:var(--{tone})"><h4>언제</h4>'
        f'{_spark([m.at for m in moments])}'
        f'<ul class="moments">{"".join(items)}</ul>{tail}</div>'
    )


def _before(e: Episode, family: list[Episode]) -> str:
    """전에도 났었나. **T2 가 받은 기록 안에서만** 답합니다.

    허브를 세우기 전의 일은 모릅니다. "처음입니다" 라고 적으면 그게 사실인
    것처럼 읽히니, 어디까지가 우리가 본 범위인지 같이 적습니다.

    같은 레코드가 **다른 장비**에서도 났는지가 제일 중요합니다. 한 대만
    그러면 그 장비 문제고, 여러 대면 드라이버나 설정 쪽입니다 — 조치가
    통째로 달라집니다.
    """
    if not family:
        return ""
    others = [x for x in family if x.key != e.key]
    total = sum(x.hits for x in family)
    hosts = {x.host for x in family}
    firsts = [t for t in (_parse(x.first_at) for x in family) if t]
    bits = []
    if e.hits == 1 and not others:
        bits.append("<p>수신 기록상 이번이 처음입니다.</p>")
    else:
        first = kit.short(min(firsts).isoformat()) if firsts else "모름"
        bits.append(
            f"<p>누적 <strong>{total}건</strong> · 호스트 {len(hosts)}대에서 났습니다 · 최초 {escape(first)}</p>"
        )
    if others:
        rows = "".join(
            f'<li><span class="t">{escape(x.host)}</span>'
            + (f'<span class="s">{escape(x.label)}</span>' if x.entity else "")
            + f'<span class="s">{x.hits}건 · 마지막 {escape(_short(x.last_at))}</span></li>'
            for x in sorted(others, key=lambda x: _desc(x.last_at))
        )
        bits.append(f'<ul class="moments">{rows}</ul>')
    bits.append(
        '<p class="more-note">T2 서버가 수신을 시작한 이후 기록 기준입니다.</p>'
    )
    return f'<div class="why-box"><h4>전에도</h4>{"".join(bits)}</div>'


def _stamp(text: str) -> str:
    """초까지 찍습니다. 같은 분 안에 몇 건이 몰렸는지는 초가 있어야 보입니다."""
    return kit.stamp(text)


def _spark(times: list[str], width: int = 640, height: int = 40, buckets: int = 36) -> str:
    """시간에 따른 건수. **인라인 SVG 입니다** — 받아오는 게 없습니다.

    한 건이면 안 그립니다. 점 하나짜리 그래프는 아무 말도 안 하면서 자리만
    차지합니다. 전부 같은 시각이면 그래프 대신 **몰렸다고 적습니다** — 폭이
    0인 축에 막대를 세우면 거짓말이 됩니다.
    """
    good = sorted(x for x in (_parse(t) for t in times) if x)
    if len(good) < 2:
        return ""
    lo, hi = good[0], good[-1]
    span = (hi - lo).total_seconds()
    if span <= 0:
        return (
            f'<p class="burst">{len(good)}건이 <strong>같은 시각</strong>에 '
            "발생했습니다.</p>"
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
        f'role="img" aria-label="시간에 따른 건수">'
        f'<g fill="currentColor">{bars}</g></svg>'
        f'<p class="spark-cap"><span>{escape(_stamp(lo.isoformat()))}</span>'
        f'<span class="mid">한 칸 {escape(_span(each))} · 최대 {top}건</span>'
        f"<span>{escape(_stamp(hi.isoformat()))}</span></p>"
    )


def _matched(record) -> str:
    """왜 걸렸나. **레코드가 무엇을 보고 있는지** 그대로 보여줍니다.

    어느 패턴에 걸렸는지는 안 적습니다 — 저장할 때 안 남겼고, 화면에서
    다시 맞춰 보면 그 사이에 팩이 바뀌었을 때 **없는 근거를 지어냅니다.**
    레코드가 보는 것 전부와 실제 줄을 나란히 두면 사람이 바로 집습니다.
    """
    bits = []
    axes = ", ".join(a.value for a in record.decided_by)
    if axes:
        bits.append(f"<p>판정 축: <code>{escape(axes)}</code></p>")
    for sig in record.every_signature:
        more = f" ×{sig.times}" if sig.times > 1 else ""
        bits.append(
            f"<p><code>{escape(sig.source)}</code> "
            f"<code>{escape(sig.pattern)}</code>{escape(more)}</p>"
        )
    for check in record.metrics:
        bits.append(f"<p><code>{escape(check.name)} {escape(check.condition)}</code></p>")
    if record.details:
        bits.append(f"<p>{escape(record.details.strip())}</p>")
    if not bits:
        return ""
    return f'<div class="why-box"><h4>왜 걸렸나</h4>{"".join(bits)}</div>'


def _action(record) -> str:
    """조치. 레코드가 안 적었으면 **비워 둡니다** — 지어내지 않습니다."""
    bits = []
    if record.workaround:
        bits.append(f"<p>{escape(record.workaround.strip())}</p>")
    if record.alone:
        bits.append(f"<p>단독 발생 시: {escape(record.alone.strip())}</p>")
    if not bits:
        return ""
    return f'<div class="why-box"><h4>조치</h4>{"".join(bits)}</div>'


def _sources(record) -> str:
    """출처. **누를 수 없게 둡니다.**

    폐쇄망에서 뜨는 화면이라 눌러도 안 열립니다. 링크로 두면 눌러 보고
    "깨졌다"고 읽습니다. 주소를 글로 두면 밖에 나가서 찾습니다.
    """
    urls = [r.url for r in record.references if r.url]
    if not urls:
        return ""
    lines = "".join(f'<span class="src">{escape(u)}</span>' for u in urls)
    return f'<div class="why-box"><h4>출처</h4>{lines}</div>'


def _why_state(record) -> str:
    """점검 한 건의 근거. **"언제"가 없습니다** — 사건이 아니라 상태라
    발생 시각이라는 게 없습니다. 조건과 조치만 답합니다."""
    if record is None:
        return ""
    inner = _matched(record) + _action(record) + _sources(record)
    return f'<details class="why"><summary>근거</summary>{inner}</details>' if inner else ""


