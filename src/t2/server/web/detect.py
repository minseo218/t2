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

from ..store import Episode, Finding, Moment, Scrape
from . import kit
from . import notes as notes_box
from . import unknowns as unknown_box
from .kit import (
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
OTHERS = 5  # 과거 이력에 늘어놓는 다른 호스트 수. 넘치면 문제별 보기로 보냅니다.

TOGETHER = timedelta(minutes=30)
"""같이 난 것으로 묶는 간격. 앞 것이 끝나고 **이만큼 안에** 다음 것이 시작하면
한 묶음입니다.

30분은 재 본 값이 아니라 고른 값입니다. 디스크가 죽을 때 커널이 I/O 오류를
내고 kubelet 이 노드를 비우기 시작하기까지가 분 단위라 넉넉히 잡았습니다.
좁히면 한 장애가 둘로 갈리고, 넓히면 아침에 난 일과 점심에 난 일이 붙습니다.
"""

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
    q: str | None = None
    by: str | None = None
    """None: 같이 난 것(기본), "flat": 한꺼번에, "record": 문제별.

    기본을 묶음으로 둡니다. 새벽에 이 화면을 처음 여는 사람에게 제일 먼저
    보여야 하는 건 **몇 건인가**가 아니라 **무슨 일이 났는가**입니다.
    """

    def pairs(self) -> list[tuple[str, str]]:
        return [
            (key, value)
            for key, value in (
                ("by", self.by), ("host", self.host), ("pack", self.pack),
                ("verdict", self.verdict), ("severity", self.severity), ("q", self.q),
            )
            if value
        ]

    def link(self, page: str = "detect", **changes) -> str:
        """지금 화면에서 한 가지만 바꾼 주소."""
        now = replace(self, **changes)
        parts = [f"{key}={quote(value)}" for key, value in now.pairs()]
        return page + "?" + "&".join(parts) if parts else page

    @property
    def narrowed(self) -> bool:
        return bool(self.host or self.pack or self.verdict or self.severity or self.q)


def _hit(x, titles: dict[str, str], q: str | None) -> bool:
    """검색어. 띄어 쓴 낱말이 **전부** 레코드·제목·호스트·대상 어딘가에 있어야 합니다."""
    if not q:
        return True
    hay = _hay(x, titles)
    return all(w in hay for w in q.lower().split())


def _hay(x, titles: dict[str, str]) -> str:
    return " ".join((x.record_id, titles.get(x.record_id, ""), x.host, x.label if x.entity else "")).lower()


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
    return "quiet", f"마지막 발생 {_gap(gap)} 전"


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
    notes: dict[str, list[dict]] | None = None,
    who: str = "",
    unknowns: list | None = None,
) -> str:
    """감지 화면 한 장.

    **받는 건 항상 전부입니다.** 좁히는 건 여기서 합니다 — 호스트 칸과 팩
    칸이 "다른 데는 몇 건인지"를 같이 답해야 하는데, 이미 걸러진 것만 받으면
    그 수를 만들어 낼 수가 없습니다. 좁혀 놓고 "전체 0건"이라고 적는 화면이
    제일 위험합니다.
    """
    now = now or datetime.now().astimezone()
    token = kit.CLOCK.set(now)
    marks = notes_box.PAGE.set((notes, who, here) if notes is not None else None)
    try:
        return _render(episodes, titles, hosts, record_count, now, findings, packs, pack_of,
                       view, moments, records, cap, scrapes, nav, blind, auto, here, unknowns)
    finally:
        notes_box.PAGE.reset(marks)
        kit.CLOCK.reset(token)


def _render(episodes, titles, hosts, record_count, now, findings, packs, pack_of,
            view, moments, records, cap, scrapes, nav, blind, auto, here, unknowns=None) -> str:
    view = view or View()
    # 미분류는 좁히기 전 전체로 "같은 시간대" 를 붙입니다. 호스트로 좁혀도 그 호스트의
    # 장애는 그대로 보이니 결과가 같고, 좁힌 뒤에 붙이면 검색어가 장애를 지웁니다.
    strays = unknown_box.together(unknowns or [], episodes, TOGETHER)
    stray_all = unknown_box.shown(strays, replace(view, verdict=None))
    strays = unknown_box.shown(strays, view)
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
    shown = [e for e in by_verdict if (not view.severity or e.severity == view.severity)
             and _hit(e, titles, view.q)]
    found = [f for f in found_by_verdict if (not view.severity or f.severity == view.severity)
             and _hit(f, titles, view.q)]

    # **좁히기 전 전체**로 묶습니다. 이력은 "지금 보고 있는 것" 이 아니라
    # "이 레코드가 지금까지" 라서, 호스트로 좁혔다고 과거가 줄어들면 안 됩니다.
    family: dict[str, list[Episode]] = {}
    for one in episodes:
        family.setdefault(one.record_id, []).append(one)

    hot = sum(1 for x in [*shown, *found] if x.severity in {"critical", "high"})

    parts = [
        _metrics_note(scrapes or [], blind),
        _overview(at_pack, found_at_pack, view),
        _filters(view, at_pack, found_at_pack, by_verdict, found_by_verdict, episodes, findings,
                 packs, pack_of, unknown_box.count(stray_all)),
    ]
    if shown or found:
        if view.by == "record":
            parts.append(_problems(shown, found, titles, now, records))
        elif view.by == "flat":
            parts.append(_levels(shown, found, titles, now, view, moments, records, cap, family))
        else:
            parts.append(_bursts(shown, found, titles, now, moments, records, cap, family))
    elif not (view.verdict == "unknown" and strays):
        parts.append(_nothing(record_count, view))
    parts.append(unknown_box.section(strays, now))
    nav = nav or kit.Nav(records=record_count, packs=len(packs), hosts=len(hosts),
                         detect_hot=hot, detect_all=len(shown) + len(found))
    if notes_box.PAGE.get() is not None:
        parts.append(f"<style>{notes_box.CSS}</style>")
    return kit.shell(
        active="detect",
        title="감지",
        lede=(
            f"수신한 로그·지표를 레코드 {kit.n(record_count)}건과 대조한 결과입니다. "
            "매칭되지 않은 줄은 원문을 저장하지 않습니다."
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
    more = f" · 감지 불가 레코드 {kit.n(blind)}건" if blind else ""
    body = (f'<span title="{escape(", ".join(names))}">호스트 {len(where)}대{more}</span>')
    return kit.callout(
        "warn", f"지표 미수집 {len(names)}개", body,
        href="collect?tab=gaps", go="수집 누락 보기",
    )


def _filters(view, at_pack, found_at_pack, by_verdict, found_by_verdict, episodes, findings,
             packs, pack_of, unknown: int = 0) -> str:
    """필터 한 줄. 판정은 칩, 심각도·호스트·팩은 드롭다운, 좁혔으면 초기화."""
    bits = [kit.chips("", [("같이 난 것", view.link(by=None), not view.by, None),
                           ("한꺼번에", view.link(by="flat"), view.by == "flat", None),
                           ("문제별", view.link(by="record"), view.by == "record", None)]),
            _verdicts(at_pack, found_at_pack, view, unknown),
            _severities(by_verdict, found_by_verdict, view),
            _host_chips(episodes, findings, view)]
    names = [p.name for p in packs]
    if names:
        count: dict[str, int] = {}
        for x in [*episodes, *findings]:
            name = pack_of.get(x.record_id)
            if name:
                count[name] = count.get(name, 0) + 1
        bits.append(kit.dropdown("팩", [("전체", view.link(pack=None), not view.pack, None)] + [
            (n if any(p.name == n and p.records for p in packs) else f"{n} · 레코드 없음",
             view.link(pack=n), view.pack == n, count.get(n, 0)) for n in names
        ]))
    if view.narrowed:
        bits.append(f'<a class="tool" href="{escape(View(by=view.by).link())}">초기화</a>')
    bits.append(_search(view))
    bits.append(f'<a class="tool" href="{escape(view.link("export.csv", by=None))}">CSV</a>')
    return f'<div class="filters">{"".join(b for b in bits if b)}</div>'


def _search(view: View) -> str:
    """검색 칸. 자바스크립트가 없어도 Enter 로 돕니다. `/` 로 바로 갑니다."""
    keep = "".join(
        f'<input type="hidden" name="{k}" value="{escape(v)}">' for k, v in view.pairs() if k != "q"
    )
    return (
        '<form class="search" action="detect" method="get" role="search">'
        f'{keep}<input id="q" type="search" name="q" value="{escape(view.q or "")}" '
        'placeholder="검색  /" aria-label="검색" autocomplete="off"></form>'
    )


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


def _overview(episodes: list[Episode], findings: list[Finding], view: View) -> str:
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
    return kit.card(bar + kit.legend(parts, zeros=False, counts=False), title="심각도") + '<div style="height:1rem"></div>'


def _verdicts(episodes: list[Episode], findings: list[Finding], view: View, unknown: int = 0) -> str:
    """판정으로 좁히는 줄. 엔진이 가른 그대로입니다. Unknown 은 미분류 칸의 수입니다."""
    counts: dict[str, int] = {}
    for e in episodes:
        counts[e.verdict] = counts.get(e.verdict, 0) + 1
    for f in findings:
        key = _finding_verdict(f)
        counts[key] = counts.get(key, 0) + 1
    if unknown:
        counts["unknown"] = counts.get("unknown", 0) + unknown
    if not counts:
        return ""
    items = [("전체", view.link(verdict=None), not view.verdict, sum(counts.values()))]
    for key in VERDICT_ORDER:
        if key in counts:
            items.append((VERDICT_LABEL[key], view.link(verdict=None if view.verdict == key else key),
                          view.verdict == key, counts[key]))
    return kit.chips("", items)


def bursts(episodes: list[Episode], findings: list[Finding]) -> list[list]:
    """**같은 호스트에서 잇따라 난 것**을 한 묶음으로.

    디스크 하나가 죽으면 화면에 여덟 줄이 뜹니다 — I/O 오류, 저널 중단, 태스크
    멈춤, 디스크 압박, 파드 축출. 한 줄기인데 심각도로 줄을 세우면 원인과 결과가
    서로 다른 칸에 들어가서, 위에서부터 읽는 사람은 같은 일이라는 걸 모릅니다.
    새벽에 그걸 종이에 옮겨 적는 일을 사람이 하고 있습니다.

    **무엇이 무엇을 불렀는지는 안 적습니다.** 여기서 말하는 건 "같은 장비에서
    이 시간대에 같이 났다" 까지입니다. 원인은 사람이 타임라인을 보고 정합니다 —
    시각이 앞선다고 원인인 게 아니고, 우리는 그걸 알 방법이 없습니다.

    묶는 법은 단순합니다. 호스트마다 시작 시각으로 줄을 세우고, 앞 묶음의
    **마지막 시각**에서 `TOGETHER` 안에 시작하는 것을 같은 묶음에 넣습니다.
    그래서 조금씩 이어지면 길게 하나로 붙습니다 — 장애가 실제로 그렇습니다.

    시각을 못 읽은 것은 **혼자 둡니다.** 모르는 것을 아무 데나 붙이면 없는
    인과를 만듭니다.
    """
    out: list[list] = []
    by_host: dict[str, list] = {}
    for x in [*episodes, *findings]:
        when = _parse(x.first_at)
        if when is None:
            out.append([x])
            continue
        by_host.setdefault(x.host, []).append((when, x))
    for host in sorted(by_host):
        group: list = []
        edge: datetime | None = None
        for when, x in sorted(by_host[host], key=lambda pair: pair[0]):
            end = _parse(x.last_at) or when
            if group and edge is not None and when - edge > TOGETHER:
                out.append(group)
                group, edge = [], None
            group.append(x)
            edge = end if edge is None else max(edge, end)
        if group:
            out.append(group)
    return out


def gauge_span(width: timedelta) -> str:
    """이만큼을 담을 수 있는 **제일 좁은** 범위. 좁을수록 자세히 보입니다."""
    for key, limit in (("1h", timedelta(minutes=40)), ("6h", timedelta(hours=4)),
                       ("24h", timedelta(hours=16))):
        if width <= limit:
            return key
    return "7d"


def gauge_link(host: str, first_at: str, last_at: str | None = None) -> str:
    """**그 시각 지표로 가는 길.**

    장애를 보다가 제일 먼저 하는 말이 "그때 온도가 어땠는데" 입니다. 이게
    없으면 지표 화면에 가서 7일을 켜고 눈으로 그 지점을 찾아야 했습니다.
    시각을 못 읽으면 길을 안 냅니다 — 엉뚱한 때를 열어 주느니 없는 게 낫습니다.
    """
    lo = _parse(first_at)
    if lo is None:
        return ""
    hi = _parse(last_at or first_at) or lo
    return kit.link("metrics", span=gauge_span(hi - lo), host=host, at=lo.isoformat())


def _gauge_button(host: str, first_at: str, last_at: str | None = None) -> str:
    where = gauge_link(host, first_at, last_at)
    return f'<p><a class="btn" href="{escape(where)}">그때 지표 보기</a></p>' if where else ""


def same_line(group: list) -> list[tuple]:
    """**한 줄이 두 번 선 것**을 접습니다.

    커널이 Xid 48 을 한 줄 뱉으면 카탈로그(`GPU-XID-048`)와 규칙표
    (`GPU-XPA-20`)가 **둘 다** 맞습니다. 둘 다 맞는 판정이라 지울 건 아닌데,
    목록은 그냥 두 배가 됩니다. 새벽에 읽는 사람 눈에는 장애가 두 개입니다.

    같은 호스트에서 **같은 줄**이면 같은 것으로 봅니다. 줄 글자가 열쇠입니다 —
    레코드 사이에 "이 둘은 한 짝" 이라고 적어 둔 데가 없고, 있다 해도 팩마다
    따로 관리하면 금방 틀어집니다. 커널 한 줄이 글자까지 똑같이 겹칠 일은
    사실상 없습니다.

    머리는 **제일 급한 것**입니다. 같으면 건수, 그것도 같으면 이름 순입니다.
    접힌 것도 지우지 않고 딱지로 남겨, 눌러서 그대로 열립니다.

    돌려주는 것은 (머리, 접힌 것들) 짝의 목록이고 **들어온 순서 그대로**입니다.
    """
    kin: dict[tuple[str, str], list] = {}
    for x in group:
        if x.sample:
            kin.setdefault((x.host, x.sample), []).append(x)
    head: dict[int, list] = {}
    for same in kin.values():
        same.sort(key=lambda x: (_severity_rank(x.severity), -getattr(x, "hits", 0), x.record_id))
        head[id(same[0])] = same[1:]
    # 들어온 순서 그대로. 접힌 것은 제 자리에서 빠집니다.
    return [(x, head.get(id(x), [])) for x in group if not x.sample or id(x) in head]


def _twin_tag(folded: list, where: dict) -> str:
    """접힌 것들을 머리 줄에 적습니다. 눌러서 그대로 열립니다."""
    if not folded:
        return ""
    links = " ".join(
        f'<a class="twin" href="#{where[id(x)]}">{escape(x.record_id)}</a>' for x in folded
    )
    return f' <span class="twin-set" title="같은 줄에 걸린 레코드">같은 줄 {links}</span>'


def _burst_rank(group: list) -> tuple:
    """묶음의 자리. **제일 급한 것**과 **제일 최근**으로 세웁니다."""
    worst = min(_severity_rank(x.severity) for x in group)
    last = max((x.last_at or "") for x in group)
    return (worst, _desc(last))


def _burst_head(group: list, now: datetime, ident: str) -> str:
    """묶음 머리줄. 장비 하나와 시간 폭, 그리고 몇 건인지."""
    worst = sorted(group, key=lambda x: _severity_rank(x.severity))[0].severity
    tone = kit.sev_class(worst) if worst in SEVERITIES else "none"
    starts = [t for t in (_parse(x.first_at) for x in group) if t]
    ends = [t for t in (_parse(x.last_at) for x in group) if t]
    when = ""
    if starts and ends:
        lo, hi = min(starts), max(ends)
        when = escape(_short(lo.isoformat()))
        if hi - lo >= timedelta(minutes=1):
            # 끝 시각도 **같은 시간대로** 옮겨 적습니다. 한쪽만 바꾸면
            # 한 줄 안에서 시작이 끝보다 늦어 보입니다.
            when += " ~ " + escape(_short(hi.isoformat()).split(" ", 1)[-1])
            when += f' <span class="sub">{escape(_span(hi - lo))} 동안</span>'
    live = [x for x in group if _state(x.last_at, now)[0] == "live"]
    flag = f' <span class="tag flag">진행중 {len(live)}건</span>' if live else ""
    # 접은 수를 같이 적습니다. 안 적으면 "7건" 아래 네 줄만 보여서 셋이
    # 사라진 걸로 읽습니다.
    twins = sum(len(rest) for _, rest in same_line(group))
    folded = f'<span class="sub"> · 같은 줄 {twins}</span>' if twins else ""
    gauges = ""
    if starts and ends:
        where = gauge_link(group[0].host, min(starts).isoformat(), max(ends).isoformat())
        if where:
            gauges = f' <a class="grp-go" href="{escape(where)}">그때 지표</a>'
    return (
        f'<tr class="grp" id="{ident}" style="--c:var(--{tone})"><td colspan="6">'
        f'<b>{escape(group[0].host)}</b> <span class="sub">{when}</span>'
        f'<span class="sub"> · {len(group)}건</span>{folded}{flag}{gauges}</td></tr>'
    )


def _bursts(
    episodes: list[Episode],
    findings: list[Finding],
    titles,
    now: datetime,
    moments: dict[tuple[str, str, str], list[Moment]],
    records: dict,
    cap: int,
    family: dict[str, list[Episode]],
) -> str:
    """같이 난 것 보기. 묶음 안은 **시각순**입니다 — 심각도순이 아닙니다.

    묶음 안에서까지 급한 것부터 놓으면 타임라인이 깨집니다. 무엇이 먼저
    났는지가 이 화면의 전부라서, 안에서는 시각이 이깁니다.
    """
    groups = sorted(bursts(episodes, findings), key=_burst_rank)
    rows, modals = [], []
    # 접힌 것도 창은 그립니다 — 딱지를 누르면 그대로 열려야 합니다.
    where = {id(x): f"ev-{i}" for i, x in enumerate(
        (x for group in groups for x in group), 1)}

    def draw(x, folded=()) -> None:
        ident = where[id(x)]
        if isinstance(x, Episode):
            rows.append(_row(x, titles, now, ident, family.get(x.record_id, []), first=True,
                             twins=_twin_tag(list(folded), where)))
            modals.append(_episode_modal(x, titles, now, ident, moments.get(x.key, []),
                                         records.get(x.record_id), cap,
                                         family.get(x.record_id, [])))
        else:
            rows.append(_state_row(x, titles, ident, first=True,
                                   twins=_twin_tag(list(folded), where)))
            modals.append(_state_modal(x, titles, ident, records.get(x.record_id)))

    for g, group in enumerate(groups, 1):
        rows.append(_burst_head(group, now, f"burst-{g}"))
        in_order = sorted(group, key=lambda x: (x.first_at or "", x.record_id))
        for x, folded in same_line(in_order):
            draw(x, folded)
            for one in folded:  # 줄은 안 서도 **열리기는 해야** 합니다
                modals.append(_only_modal(one, titles, now, where[id(one)], moments, records,
                                          cap, family))
    return (
        '<div class="panel flush"><table class="list fold"><thead><tr>'
        "<th>판정</th><th>레코드</th><th>호스트</th><th>상태</th><th>처음</th>"
        '<th class="num">건수</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>" + "".join(modals)
    )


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
    """한 표에 심각도 순으로. 같은 심각도 안에서는 **확실한 것부터** 옵니다.

    줄은 한 줄로 짧게 두고, 줄을 누르면 근거·조치·이력이 창으로 뜹니다.
    """
    vrank = {v: i for i, v in enumerate(VERDICT_ORDER)}
    rows, modals = [], []
    extra = sorted({x.severity for x in [*episodes, *findings]} - set(SEVERITIES))
    k = 0
    for sev in list(SEVERITIES) + extra:
        group = sorted((e for e in episodes if e.severity == sev),
                       key=lambda e: (vrank.get(e.verdict, 9), _desc(e.last_at)))
        states = sorted((f for f in findings if f.severity == sev),
                        key=lambda f: (vrank.get(_finding_verdict(f), 9), f.record_id))
        if not group and not states:
            continue
        tone = kit.sev_class(sev) if sev in SEVERITIES else "none"
        rows.append(
            f'<tr class="grp" id="sev-{escape(sev)}" style="--c:var(--{tone})"><td colspan="6">'
            f'<b>{escape(_sev_label(sev))}</b>'
            f'<span class="sub">{escape(SEVERITY_SAYS.get(sev, ""))}</span></td></tr>'
        )
        for e in group:
            k += 1
            rows.append(_row(e, titles, now, f"ev-{k}", family.get(e.record_id, [])))
            modals.append(_episode_modal(e, titles, now, f"ev-{k}", moments.get(e.key, []),
                                         records.get(e.record_id), cap, family.get(e.record_id, [])))
        for f in states:
            k += 1
            rows.append(_state_row(f, titles, f"ev-{k}"))
            modals.append(_state_modal(f, titles, f"ev-{k}", records.get(f.record_id)))
    return (
        '<div class="panel flush"><table class="list fold"><thead><tr>'
        "<th>판정</th><th>레코드</th><th>호스트</th><th>상태</th><th>마지막</th>"
        '<th class="num">건수</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>" + "".join(modals)
    )


def _rec_id(record_id: str) -> str:
    return "rec-" + "".join(c if c.isalnum() or c in "-_" else "-" for c in record_id)


def _problems(episodes: list[Episode], findings: list[Finding], titles, now: datetime,
              records: dict) -> str:
    """문제별 보기. 같은 레코드는 호스트가 몇 대든 **한 줄**입니다.

    서른 대에서 같은 드라이버 버그가 나면 호스트별로는 서른 줄이라 다른 문제가
    밀려 내려갑니다. 줄을 누르면 호스트별 표가 창으로 뜹니다.
    """
    vrank = {v: i for i, v in enumerate(VERDICT_ORDER)}
    groups: dict[str, list] = {}
    for x in [*episodes, *findings]:
        groups.setdefault(x.record_id, []).append(x)

    def verdict(x) -> str:
        return x.verdict if isinstance(x, Episode) else _finding_verdict(x)

    def key(rid):
        xs = groups[rid]
        return (min(_severity_rank(x.severity) for x in xs),
                min(vrank.get(verdict(x), 9) for x in xs), -len({x.host for x in xs}), rid)

    rows, modals = [], []
    for rid in sorted(groups, key=key):
        xs = groups[rid]
        sev = min((x.severity for x in xs), key=_severity_rank)
        best = min((verdict(x) for x in xs), key=lambda v: vrank.get(v, 9))
        hosts = sorted({x.host for x in xs})
        eps = [x for x in xs if isinstance(x, Episode)]
        live = sum(1 for x in eps if _state(x.last_at, now)[0] == "live")
        last = max((x.last_at for x in xs), key=lambda t: _parse(t) or now)
        hits = sum(x.hits for x in eps)
        if live:
            state = f'<td data-label="상태" class="live">진행중 {live}곳</td>'
        elif eps:
            cls, text = _state(last, now)
            state = f'<td data-label="상태" class="{cls}">{escape(text)}</td>'
        else:
            state = '<td data-label="상태" class="sub">지속 중</td>'
        ident = _rec_id(rid)
        hay = " ".join([rid, titles.get(rid, ""), *hosts]).lower()
        rows.append(
            f'<tr data-search="{escape(hay)}">'
            f'<td data-label="심각도">{kit.sev_chip(sev)}</td>'
            f'<td data-label="판정">{kit.verdict_chip(best)}</td>'
            f'<td class="rec"><a class="rowlink" href="#{ident}"><span class="id">{escape(rid)}</span></a>'
            f'<span class="title one">{escape(titles.get(rid, ""))}</span></td>'
            f'<td data-label="호스트" class="num">{len(hosts)}대</td>'
            f"{state}"
            f'<td data-label="마지막" class="when">{escape(_short(last))}</td>'
            f'<td data-label="건수" class="num hits">{hits or "-"}</td>'
            "</tr>"
        )
        modals.append(_problem_modal(rid, xs, sev, best, titles, now, records.get(rid)))
    return (
        '<div class="panel flush"><table class="list fold"><thead><tr>'
        "<th>심각도</th><th>판정</th><th>레코드</th><th class=\"num\">호스트</th><th>상태</th><th>마지막</th>"
        '<th class="num">건수</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>" + "".join(modals)
    )


def _problem_modal(rid, xs, sev, best, titles, now, record) -> str:
    lines = []
    for x in sorted(xs, key=lambda x: (x.host, _desc(x.last_at))):
        if isinstance(x, Episode):
            cls, text = _state(x.last_at, now)
            hits = str(x.hits)
        else:
            cls, text, hits = "sub", "지속 중", "-"
        lines.append(
            f"<tr><td class=\"mono-s\">{escape(x.host)}</td>"
            f'<td class="sub">{escape(x.label) if x.entity else ""}</td>'
            f'<td class="{cls}">{escape(text)}</td>'
            f'<td class="when">{escape(_short(x.last_at))}</td><td class="num">{hits}</td></tr>'
        )
    table = (
        f'<div class="why-box"><h4>호스트 {len({x.host for x in xs})}대</h4>'
        '<table class="list"><thead><tr><th>호스트</th><th>대상</th><th>상태</th><th>마지막</th>'
        f'<th class="num">건수</th></tr></thead><tbody>{"".join(lines)}</tbody></table></div>'
    )
    parts = [_head(kit.sev_chip(sev) + " " + kit.verdict_chip(best), titles.get(rid, ""), ""),
             f'<div class="line">{escape(xs[0].sample)}</div>']
    if record is not None:
        parts.append(_action(record))
    parts.append(table)
    if record is not None:
        parts += [_matched(record), _sources(record)]
    return kit.modal(_rec_id(rid), rid, "".join(x for x in parts if x))


def export_csv(episodes, findings, titles, view: View, pack_of: dict[str, str]) -> str:
    """지금 화면과 **같은 조건**으로 표 하나. 엑셀이 한글을 읽게 BOM 을 붙입니다."""
    import csv
    import io

    pack_of = pack_of or {}

    def keep(x, verdict):
        return ((not view.host or x.host == view.host) and _in_pack(x.record_id, view.pack, pack_of)
                and (not view.verdict or verdict == view.verdict)
                and (not view.severity or x.severity == view.severity) and _hit(x, titles, view.q))

    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["심각도", "판정", "레코드", "제목", "호스트", "대상", "첫 발생", "마지막 발생", "건수", "샘플"])
    rows = [(e, e.verdict, e.hits) for e in episodes if keep(e, e.verdict)]
    rows += [(f, _finding_verdict(f), "") for f in findings if keep(f, _finding_verdict(f))]
    rows.sort(key=lambda r: (_severity_rank(r[0].severity), r[0].record_id, r[0].host))
    for x, verdict, hits in rows:
        w.writerow([_sev_label(x.severity), VERDICT_LABEL.get(verdict, verdict), x.record_id,
                    titles.get(x.record_id, ""), x.host, x.label if x.entity else "",
                    x.first_at, x.last_at, hits, x.sample])
    return "\ufeff" + out.getvalue()


def _spread(e: Episode, family: list[Episode]) -> str:
    """같은 레코드가 다른 장비에서도 났는지. 한 대면 그 장비, 여러 대면 드라이버·설정 쪽."""
    others = sorted({x.host for x in family if x.host != e.host})
    if others:
        return f' <span class="tag flag" title="{escape(", ".join(others))}">다른 호스트 {len(others)}대</span>'
    return ""


def _only_modal(x, titles, now, ident, moments, records, cap, family) -> str:
    """접힌 줄의 창. 줄은 안 서도 **열리기는 해야** 합니다."""
    if isinstance(x, Episode):
        return _episode_modal(x, titles, now, ident, moments.get(x.key, []),
                              records.get(x.record_id), cap, family.get(x.record_id, []))
    return _state_modal(x, titles, ident, records.get(x.record_id))


def _row(e: Episode, titles: dict[str, str], now: datetime, ident: str,
         family: list[Episode] | None = None, first: bool = False, twins: str = "") -> str:
    cls, text = _state(e.last_at, now)
    title = titles.get(e.record_id, "")
    where = escape(e.host) + (f'<span class="sub">{escape(e.label)}</span>' if e.entity else "")
    return (
        f'<tr data-search="{escape(_hay(e, titles))}">'
        f'<td data-label="판정">{kit.verdict_chip(e.verdict)}</td>'
        f'<td class="rec"><a class="rowlink" href="#{ident}"><span class="id">{escape(e.record_id)}</span></a>'
        f'{_spread(e, family or [])}{_handled(e, cls)}{twins}'
        f'<span class="title one">{escape(title)}</span></td>'
        f'<td data-label="호스트" class="mono-s">{where}</td>'
        f'<td data-label="상태" class="{cls}">{escape(text)}</td>'
        f'<td data-label="{"처음" if first else "마지막"}" class="when">'
        f'{escape(_short(e.first_at if first else e.last_at))}</td>'
        f'<td data-label="건수" class="num hits">{e.hits}</td>'
        "</tr>"
    )


def _state_row(f: Finding, titles: dict[str, str], ident: str, first: bool = False,
               twins: str = "") -> str:
    """스스로 안 풀리는 조건 한 줄. 진행중·조용함 대신 '유지' 입니다."""
    where = escape(f.host) + (f'<span class="sub">{escape(f.label)}</span>' if f.entity else "")
    return (
        f'<tr data-search="{escape(_hay(f, titles))}">'
        f'<td data-label="판정">{kit.verdict_chip(_finding_verdict(f))}</td>'
        f'<td class="rec"><a class="rowlink" href="#{ident}"><span class="id">{escape(f.record_id)}</span></a>'
        + ('<span class="draft">초안</span>' if f.status != "verified" else "")
        + _handled(f, "") + twins
        + f'<span class="title one">{escape(titles.get(f.record_id, ""))}</span></td>'
        f'<td data-label="호스트" class="mono-s">{where}</td>'
        '<td data-label="상태" class="sub">지속 중</td>'
        f'<td data-label="{"처음" if first else "마지막 확인"}" class="when">'
        f'{escape(_short(f.first_at if first else f.last_at))}</td>'
        '<td data-label="건수" class="num sub">-</td>'
        "</tr>"
    )


def _head(chips: str, title: str, where: str) -> str:
    return (f'<div class="ev-head">{chips}</div><p class="ev-title">{escape(title)}</p>'
            f'<p class="sub">{where}</p>')


def _episode_modal(e: Episode, titles, now, ident, moments, record, cap, family) -> str:
    cls, text = _state(e.last_at, now)
    where = (escape(e.host) + (f" · {escape(e.label)}" if e.entity else "")
             + f' · <span class="{cls}">{escape(text)}</span>')
    parts = [_head(kit.sev_chip(e.severity) + " " + kit.verdict_chip(e.verdict)
                   + " " + kit.via_chip(e.source, e.via),
                   titles.get(e.record_id, ""), where),
             f'<div class="line">{escape(e.sample)}</div>']
    parts.append(_gauge_button(e.host, e.first_at, e.last_at))
    if record is not None:
        parts.append(_action(record))
    parts.append(_notes(e, now, ident))
    parts += [_when(e, moments, cap), _before(e, family)]
    if record is not None:
        parts += [_matched(record), _sources(record)]
    return kit.modal(ident, e.record_id, "".join(x for x in parts if x))


def _state_modal(f: Finding, titles, ident, record) -> str:
    where = (escape(f.host) + (f" · {escape(f.label)}" if f.entity else "")
             + f" · 지속 상태 · 최초 감지 {escape(_short(f.first_at))} · 최근 확인 {escape(_short(f.last_at))}")
    chips = kit.sev_chip(f.severity) + " " + kit.verdict_chip(_finding_verdict(f))
    chips += " " + kit.via_chip(f.source, f.via)
    if f.status != "verified":
        chips += ' <span class="draft">초안</span>'
    parts = [_head(chips, titles.get(f.record_id, ""), where), f'<div class="line">{escape(f.sample)}</div>']
    parts.append(_gauge_button(f.host, f.first_at, f.last_at))
    if record is not None:
        parts.append(_action(record))
    parts.append(_notes(f, None, ident))
    if record is not None:
        parts += [_matched(record), _sources(record)]
    return kit.modal(ident, f.record_id, "".join(x for x in parts if x))


def _handled(x, cls: str) -> str:
    """목록 줄의 처리 표시. 아무도 안 본 진행중 장애가 눈에 띄게 합니다.

    종료를 적은 뒤에 같은 장치에서 다시 났으면 그 종료는 지난 일입니다(`notes.current`).
    그때는 `재발` 을 붙이고, 그 뒤에 적은 것만 봅니다. 아무도 안 적었으면 눈에 띄게 둡니다.
    """
    page = notes_box.PAGE.get()
    if page is None:
        return ""
    rows, reopened = notes_box.current(page[0].get(notes_box.key_of(x), []), x.last_at)
    kinds = [r["kind"] for r in rows]
    head = (_again(x) + " · ") if reopened else ""
    if "closed" in kinds:
        return ' <span class="tag">종료</span>'
    if "action" in kinds:
        return f' <span class="tag">{head}조치 {kinds.count("action")}</span>'
    if "ack" in kinds:
        who = next(r["who"] for r in rows if r["kind"] == "ack")
        return f' <span class="tag">{head}확인 · {escape(who)}</span>'
    if cls == "live":
        return f' <span class="tag flag">{head}확인 전</span>'
    if reopened:
        return f' <span class="tag flag">{_again(x)}</span>'
    return ""


def _again(x) -> str:
    """종료 뒤에 다시 걸린 것을 부르는 말. 상태로 걸린 것은 사라진 적 없이 이어진 것입니다."""
    return "재발" if isinstance(x, Episode) else "종료 뒤 지속"


def _notes(x, now: datetime | None, ident: str) -> str:
    """처리 기록 칸. 저장소를 안 넘긴 화면(테스트 등)에서는 안 그립니다."""
    page = notes_box.PAGE.get()
    if page is None:
        return ""
    book, who, here = page
    key = notes_box.key_of(x)
    state = _state(x.last_at, now) if now is not None else ("sub", "지속 중")
    back = here.split("#", 1)[0] + f"#{ident}"
    again = "종료 뒤 재발" if isinstance(x, Episode) else "종료 뒤 지속"
    return notes_box.box(key, book.get(key, []), first_at=x.first_at, state=state, who=who, back=back,
                         last_at=x.last_at, again=again)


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
        f'<div class="why-box" style="--spark:var(--{tone})"><h4>발생 시각</h4>'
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
        bits.append("<p>첫 발생</p>")
    else:
        first = kit.short(min(firsts).isoformat()) if firsts else "모름"
        bits.append(
            f"<p>누적 <strong>{total}건</strong> · 발생 호스트 {len(hosts)}대 · 최초 감지 {escape(first)}</p>"
        )
    if others:
        ordered = sorted(others, key=lambda x: _desc(x.last_at))
        rows = "".join(
            f'<li><span class="t">{escape(x.host)}</span>'
            + (f'<span class="s">{escape(x.label)}</span>' if x.entity else "")
            + f'<span class="s">{x.hits}건 · 마지막 {escape(_short(x.last_at))}</span></li>'
            for x in ordered[:OTHERS]
        )
        bits.append(f'<ul class="moments">{rows}</ul>')
        if len(ordered) > OTHERS:
            bits.append(
                f'<p class="more-note"><a href="{escape(View(by="record").link())}#{_rec_id(e.record_id)}">'
                f"외 {len(ordered) - OTHERS}곳 · 문제별 보기</a></p>"
            )
    bits.append(
        '<p class="more-note">T2 수집 시작 이후 기준</p>'
    )
    return f'<div class="why-box"><h4>과거 이력</h4>{"".join(bits)}</div>'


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
            f'<p class="burst">{len(good)}건 <strong>동시 발생</strong></p>'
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
        f'<span class="mid">구간 {escape(_span(each))} · 최대 {top}건</span>'
        f"<span>{escape(_stamp(hi.isoformat()))}</span></p>"
    )


def _matched(record) -> str:
    """왜 걸렸나. **레코드가 무엇을 보고 있는지** 그대로 보여줍니다.

    어느 패턴에 걸렸는지는 안 적습니다 — 저장할 때 안 남겼고, 화면에서
    다시 맞춰 보면 그 사이에 팩이 바뀌었을 때 **없는 근거를 지어냅니다.**
    레코드가 보는 것 전부와 실제 줄을 나란히 두면 사람이 바로 집습니다.
    """
    bits = []
    word = {"signature": "로그 패턴", "version": "버전", "metric": "지표"}
    axes = ", ".join(word.get(a.value, a.value) for a in record.decided_by)
    if axes:
        bits.append(f"<p>판정 방식: {escape(axes)}</p>")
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
    return f'<div class="why-box"><h4>판정 기준</h4>{"".join(bits)}</div>'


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


