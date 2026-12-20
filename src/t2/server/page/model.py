"""화면에 올릴 것을 **계산만** 합니다. HTML 은 한 글자도 없습니다.

받는 건 항상 전부입니다. 좁히는 건 여기서 합니다 — 판정 칸과 호스트 칸이
"다른 데는 몇 건인지"를 같이 답해야 하는데, 이미 걸러진 것만 받으면 그 수를
만들어 낼 수가 없습니다. 좁혀 놓고 "전체 0건"이라고 적는 화면이 제일
위험합니다.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from urllib.parse import quote

from ..store import Episode, Finding, Scrape
from . import words


@dataclass(frozen=True)
class View:
    """지금 무엇으로 좁혀 보고 있는가. **주소에 전부 적혀 있습니다.**

    서버가 기억하는 게 아니라 링크가 들고 다닙니다. 그래서 주소를 그대로
    복사해 넘기면 상대도 같은 화면을 봅니다.
    """

    host: str | None = None
    pack: str | None = None
    verdict: str | None = None
    since: str | None = None
    start: str | None = None
    """구간의 시작(`2026-12-12T09:30`). 분까지 고릅니다."""
    end: str | None = None
    """구간의 끝. 둘 중 하나만 적어도 됩니다."""
    q: str | None = None
    tab: str | None = None
    by: str | None = None
    """None 이면 건별(호스트·장치마다 한 줄), "record" 면 문제별(레코드마다 한 줄)."""

    KEYS = ("tab", "by", "host", "pack", "verdict", "since", "start", "end", "q")
    SHAPE = ("tab", "by")  # 무엇을 보느냐가 아니라 어떻게 보느냐

    def link(self, **changes) -> str:
        """지금 화면에서 한 가지만 바꾼 주소."""
        now = replace(self, **changes)
        parts = [
            f"{key}={quote(value)}"
            for key in self.KEYS
            if (value := getattr(now, key))
        ]
        return "?" + "&".join(parts) if parts else "./"

    @property
    def narrowed(self) -> bool:
        return any(getattr(self, key) for key in self.KEYS if key not in self.SHAPE)

    def scope(self) -> list[tuple[str, str, str]]:
        """(이름, 값, 이것만 푸는 주소). 지금 걸려 있는 조건들."""
        out = []
        if self.host:
            out.append(("호스트", self.host, self.link(host=None)))
        if self.pack:
            out.append(("분류", words.category(self.pack), self.link(pack=None)))
        if self.verdict:
            out.append(("판정", words.VERDICT_LABEL.get(self.verdict, self.verdict),
                        self.link(verdict=None)))
        if self.start or self.end:
            # 구간을 고르면 기간 고르기는 무시됩니다. 둘 다 적어 놓고 한쪽만
            # 듣는 화면은 0건이 왜 0건인지 못 읽게 만듭니다.
            out.append(("구간", words.picked(self.start, self.end),
                        self.link(start=None, end=None)))
        elif self.since:
            out.append(("기간", words.SINCE.get(self.since, (self.since,))[0],
                        self.link(since=None)))
        if self.q:
            out.append(("검색", self.q, self.link(q=None)))
        return out


def finding_verdict(f: Finding) -> str:
    """점검 한 건의 판정. 엔진과 **같은 규칙**입니다 — 검증된 레코드만 알려진
    문제이고, 초안은 아무리 잘 맞아도 추정까지입니다."""
    return "known" if f.status == "verified" else "possible"


@dataclass
class Problem:
    """문제별 보기의 한 줄 — 레코드 하나가 여러 호스트·장치에서 난 것."""

    record_id: str
    verdict: str
    severity: str
    episodes: list[Episode]
    live: int
    hits: int
    first_at: str
    last_at: str

    @property
    def hosts(self) -> list[str]:
        return sorted({e.host for e in self.episodes})


def problems(shown: list[Episode], now: datetime) -> list[Problem]:
    groups: dict[str, list[Episode]] = {}
    for e in shown:
        groups.setdefault(e.record_id, []).append(e)
    out = []
    for rid, eps in groups.items():
        eps.sort(key=lambda e: words.newest_first(e.last_at))
        firsts = sorted((e.first_at for e in eps), key=lambda t: -words.newest_first(t)[1])
        out.append(Problem(
            record_id=rid,
            verdict=min((e.verdict for e in eps), key=lambda v: words.VERDICT_ORDER.index(v)
                        if v in words.VERDICT_ORDER else 99),
            severity=min((e.severity for e in eps), key=words.severity_rank),
            episodes=eps,
            live=sum(1 for e in eps if words.is_live(e.last_at, now)),
            hits=sum(e.hits for e in eps),
            first_at=firsts[0] if firsts else eps[-1].first_at,
            last_at=eps[0].last_at,
        ))
    return out


@dataclass
class HostRow:
    """호스트 표의 한 줄. **지표만 보낸 호스트도 호스트입니다.**"""

    name: str
    standing_at: str | None = None
    issues: int = 0
    live: int = 0
    worst: int = 99
    last_event: str | None = None
    scrapes: list[Scrape] = field(default_factory=list)
    sends_lines: bool = False

    @property
    def missing(self) -> int:
        return sum(len(s.missing) for s in self.scrapes)


@dataclass
class Board:
    view: View
    now: datetime
    record_count: int
    shown: list[Episode]
    found: list[Finding]
    counts: dict[str, int]
    """판정별 건수 — 판정만 빼고 나머지 조건으로 좁힌 것."""
    family: dict[str, list[Episode]]
    hosts: list[HostRow]
    scrapes: list[Scrape]
    needs: dict[str, list[str]]
    """지표 이름 → 그 지표를 보는 레코드 id."""
    pack_hits: dict[str, int]
    cat_counts: dict[str, int]
    """분류(팩)별 건수 — 분류만 빼고 나머지 조건으로 좁힌 것."""
    live: int
    family_all: list[Episode] = field(default_factory=list)
    found_all: list[Finding] = field(default_factory=list)
    lines: list[dict] = field(default_factory=list)
    """밖에서 보내 주는 줄 소스(otel, t2 send). store.heards() 그대로."""

    @property
    def total(self) -> int:
        return len(self.shown) + len(self.found)

    @property
    def hurt_hosts(self) -> int:
        return sum(1 for h in self.hosts if h.issues)

    @property
    def gaps(self) -> list[Scrape]:
        return [s for s in self.scrapes if s.missing]


def _match(q: str, *texts: str | None) -> bool:
    hay = " ".join(t for t in texts if t).lower()
    return all(word in hay for word in q.lower().split())


def build(
    episodes: list[Episode],
    titles: dict[str, str],
    hosts: list[tuple[str, str | None]],
    record_count: int,
    now: datetime,
    findings: list[Finding],
    pack_of: dict[str, str],
    view: View,
    records: dict,
    scrapes: list[Scrape],
    packs,
    lines: list[dict] | None = None,
) -> Board:
    def in_pack(record_id: str) -> bool:
        return not view.pack or pack_of.get(record_id) == view.pack

    def in_host(host: str) -> bool:
        return not view.host or host == view.host

    window = words.SINCE.get(view.since or "", (None, None))[1]
    start = words.moment(view.start, now)
    end = words.moment(view.end, now)

    def in_time(e: Episode) -> bool:
        when = words.parse(e.last_at)
        if start or end:
            # 고른 구간이 이기고, 기간 고르기는 안 봅니다.
            if when is None:
                return False
            if when.tzinfo is None:
                when = when.replace(tzinfo=now.tzinfo)
            return not (start and when < start) and not (end and when > end)
        if window is None:
            return True
        return when is not None and words.since(when, now) < window

    def in_text_e(e: Episode) -> bool:
        return not view.q or _match(
            view.q, e.record_id, titles.get(e.record_id), e.host, e.label,
            e.sample, pack_of.get(e.record_id),
        )

    def in_text_f(f: Finding) -> bool:
        return not view.q or _match(
            view.q, f.record_id, titles.get(f.record_id), f.host, f.label,
            f.sample, pack_of.get(f.record_id),
        )

    # 판정만 빼고 다 좁힌 것. 판정 고르기 칸의 건수는 이걸로 셉니다 —
    # 하나를 고른 상태에서 다른 판정이 전부 0건으로 보이면 고를 이유가 없어집니다.
    pre = [
        e for e in episodes
        if in_host(e.host) and in_pack(e.record_id) and in_time(e) and in_text_e(e)
    ]
    # 점검은 사건이 아니라 상태라 **기간으로 안 거릅니다.** 오래전에 시작된
    # 상태도 지금 그대로일 수 있습니다.
    pre_f = [
        f for f in findings
        if in_host(f.host) and in_pack(f.record_id) and in_text_f(f)
    ]
    counts: dict[str, int] = {}
    for e in pre:
        counts[e.verdict] = counts.get(e.verdict, 0) + 1
    for f in pre_f:
        key = finding_verdict(f)
        counts[key] = counts.get(key, 0) + 1

    shown = [e for e in pre if not view.verdict or e.verdict == view.verdict]
    found = [f for f in pre_f if not view.verdict or finding_verdict(f) == view.verdict]

    # **좁히기 전 전체**로 묶습니다. 이력은 "이 레코드가 지금까지" 라서,
    # 호스트로 좁혔다고 과거가 줄어들면 안 됩니다.
    family: dict[str, list[Episode]] = {}
    for one in episodes:
        family.setdefault(one.record_id, []).append(one)

    # 호스트 표는 **좁히기 전 전체로** 셉니다. 여기는 "어디를 봐야 하는가"를
    # 답하는 자리라, 팩 하나로 좁혔다고 다른 장비가 멀쩡해 보이면 안 됩니다.
    rows: dict[str, HostRow] = {}

    def row(name: str) -> HostRow:
        return rows.setdefault(name, HostRow(name=name))

    for name, at in hosts:
        row(name).standing_at = at
    for e in episodes:
        r = row(e.host)
        r.sends_lines = True
        r.issues += 1
        r.worst = min(r.worst, words.severity_rank(e.severity))
        if words.is_live(e.last_at, now):
            r.live += 1
        if r.last_event is None or words.newest_first(e.last_at) < words.newest_first(r.last_event):
            r.last_event = e.last_at
    for f in findings:
        r = row(f.host)
        r.issues += 1
        r.worst = min(r.worst, words.severity_rank(f.severity))
    for s in scrapes:
        row(s.host).scrapes.append(s)
    host_rows = sorted(
        rows.values(), key=lambda h: (-h.live, h.worst, -h.issues, -h.missing, h.name)
    )

    needs: dict[str, list[str]] = {}
    for rid, record in records.items():
        for check in getattr(record, "metrics", ()) or ():
            needs.setdefault(check.name, []).append(rid)

    ids = {p.name: set(p.record_ids) for p in packs}
    at_host = [e for e in episodes if in_host(e.host)] + [f for f in findings if in_host(f.host)]
    pack_hits = {
        name: sum(1 for x in at_host if x.record_id in members)
        for name, members in ids.items()
    }

    cat_counts: dict[str, int] = {}
    for e in episodes:
        if in_host(e.host) and in_time(e) and in_text_e(e) and (not view.verdict or e.verdict == view.verdict):
            name = pack_of.get(e.record_id, "")
            cat_counts[name] = cat_counts.get(name, 0) + 1
    for f in findings:
        if in_host(f.host) and in_text_f(f) and (not view.verdict or finding_verdict(f) == view.verdict):
            name = pack_of.get(f.record_id, "")
            cat_counts[name] = cat_counts.get(name, 0) + 1

    return Board(
        view=view,
        now=now,
        record_count=record_count,
        shown=shown,
        found=found,
        counts=counts,
        family=family,
        hosts=host_rows,
        scrapes=[s for s in scrapes if in_host(s.host)],
        needs=needs,
        pack_hits=pack_hits,
        cat_counts=cat_counts,
        family_all=list(episodes),
        found_all=list(findings),
        lines=[x for x in lines or [] if in_host(x["host"])],
        live=sum(1 for e in shown if words.is_live(e.last_at, now)),
    )
