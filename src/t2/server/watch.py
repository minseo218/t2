"""들어오고 있나 · 무엇을 못 보고 있나. **판정은 안 합니다** — 저장소를 읽어 셉니다.

레코드가 거는 지표가 애초에 안 오면 그 레코드는 영영 안 걸립니다. 그런데
발생 기록에는 아무것도 안 남아서 화면이 멀쩡해 보입니다. 오탐이 아니라
**미탐**이고, 조용해서 더 위험합니다. 이 파일은 그 침묵을 숫자로 바꿉니다.

**원인을 가립니다.** 같은 "안 옴" 이어도 할 일이 전혀 다릅니다.

    끊김           긁으러 갔는데 못 받음          → 망·exporter 를 봅니다 (이슈)
    빈 글          받았는데 이름이 하나도 없음      → exporter 가 비었습니다 (이슈)
    이름이 다름    다른 이름으로 와 있음          → exporter 판 차이 (이슈)
    기본값에서 꺼짐 / 기본 목록에 없음            → 설정으로 켭니다
    이 판에서 못 켬                               → 제약입니다
    확인 안 됨     exporter 가 아는 이름인지 모름   → 넣어 보고 로그를 봅니다
    안내 없음      팩이 아무 말도 안 했음

무엇이 왜 꺼져 있는지는 **팩이 말합니다**(components.yaml 의 when_missing).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..freshness import parse_duration
from ..models import Axis

CAUSE = {
    "down": ("이슈", "수집 실패"),
    "empty": ("이슈", "응답은 있으나 지표 없음"),
    "renamed": ("이슈", "다른 이름으로 수신 (exporter 버전 차이)"),
    "default-off": ("설정", "exporter 기본 설정에서 비활성"),
    "not-listed": ("설정", "exporter 기본 목록에 없음"),
    "unsupported": ("제약", "현재 exporter 버전에서 지원 안 함"),
    "unverified": ("확인 필요", "exporter 지원 여부 미확인"),
    "unknown": ("모름", "팩에 안내 없음"),
}


def _parse(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None


def _age(text: str | None, now: datetime) -> timedelta | None:
    when = _parse(text)
    if when is None:
        return None
    if when.tzinfo is None and now.tzinfo is not None:
        when = when.replace(tzinfo=now.tzinfo)
    if now.tzinfo is None and when.tzinfo is not None:
        now = now.replace(tzinfo=when.tzinfo)
    return now - when


@dataclass
class Metric:
    """호스트 하나의 지표 길 하나."""

    host: str
    source: str
    state: str  # ok · partial · late · down · never
    why: str
    at: str | None = None
    seen: int = 0
    names: int = 0
    missing: list[str] = field(default_factory=list)
    also: dict[str, str] = field(default_factory=dict)
    url: str | None = None
    every: int | None = None
    error: str | None = None
    last_try: str | None = None
    history: list[tuple[str, str]] = field(default_factory=list)
    """지난 24시간, 30분 칸 48개. (상태, 설명). 상태는 ok · partial · down · none."""
    received: float | None = None
    """지난 24시간 중 받은 칸의 비율. 처음 받은 뒤부터 셉니다."""
    route: str = ""
    """lines · otlp · push · scrape. 빈 값이면 이 칸을 적기 전에 쌓인 기록입니다."""
    agent: str = ""
    """보낸 쪽이 `User-Agent` 에 적어 보낸 이름."""


@dataclass
class Line:
    host: str
    source: str
    first_at: str
    last_at: str
    lines: int
    hits: int
    route: str = ""
    agent: str = ""


LOG_QUIET = timedelta(hours=24)
"""로그 소스가 **이만큼** 아무것도 안 보내면 끊긴 것으로 봅니다.

하루는 넉넉한 값입니다. dmesg 는 조용한 게 정상이라 몇 시간 비는 걸로
놀라면 안 되고, k8s 이벤트가 하루를 통째로 안 오면 그건 멎은 겁니다.
"""


@dataclass
class Host:
    name: str
    standing_at: str | None
    standing: str  # ok · late · never
    metrics: list[Metric] = field(default_factory=list)
    lines: list[Line] = field(default_factory=list)

    def quiet_logs(self, now: datetime) -> list[Line]:
        """**오다가 멎은** 로그 소스들.

        한 호스트에서 dmesg 는 1분 전, k8s 이벤트는 사흘 전일 수 있습니다.
        화면은 제일 최근 것만 적어서 "마지막 수신 1분 전" 으로 보입니다 —
        멎은 쪽은 아무 데도 안 나옵니다. 안 오는 걸 알려주는 게 T2 를 쓰는
        이유인데 가장 최근 소스가 그걸 가립니다.

        한 번도 안 온 소스는 여기 없습니다. 그건 수집 누락 쪽 이야기이고,
        여기 있는 것은 오던 게 멎은 것뿐입니다 — 손댈 곳이 다릅니다.
        """
        out = [one for one in self.lines
               if (age := _age(one.last_at, now)) is not None and age > LOG_QUIET]
        return sorted(out, key=lambda x: x.last_at)

    @property
    def worst(self) -> str:
        order = ["down", "late", "partial", "never", "ok"]
        states = [m.state for m in self.metrics]
        for one in order:
            if one in states:
                return one
        return "ok" if self.metrics else "never"


@dataclass
class Gap:
    """안 오는 이름 하나와 그 때문에 못 보는 레코드들."""

    source: str
    name: str
    hosts: list[str]
    fine: list[str]
    records: list  # IssueRecord
    cause: str
    says: str = ""
    line: str = ""
    ref: str = ""
    arrived_as: dict[str, str] = field(default_factory=dict)  # 호스트 -> 다른 이름
    stalled: list[str] = field(default_factory=list)
    """끊기거나 멎은 길의 호스트. 거기서도 이 이름을 못 보지만 원인은 이름이 아니라 길입니다."""

    @property
    def kind(self) -> str:
        return CAUSE.get(self.cause, CAUSE["unknown"])[0]

    @property
    def headline(self) -> str:
        return CAUSE.get(self.cause, CAUSE["unknown"])[1]


@dataclass
class Unheard:
    """레코드가 보는데 이 서버로 한 번도 안 들어온 줄 소스."""

    source: str
    records: int
    severities: dict[str, int]


@dataclass
class Watch:
    hosts: list[Host]
    gaps: list[Gap]
    unheard: list[Unheard]
    blind: dict[str, set[str]]
    """호스트 → 그 호스트에서 **못 보는** 레코드 id."""
    blind_records: set[str]
    """어느 호스트에서든 못 보는 레코드."""
    coverage: list[tuple[str, int, int, str]]
    """(이름, 보는 중, 전체, 설명)."""
    enable: dict[str, dict]
    """소스 → 팩이 적은 켜는 법."""

    @property
    def metric_feeds(self) -> list[Metric]:
        return [m for h in self.hosts for m in h.metrics]

    @property
    def bad(self) -> int:
        return sum(1 for m in self.metric_feeds if m.state in {"down", "late"})

    @property
    def warn(self) -> int:
        return sum(1 for m in self.metric_feeds if m.state == "partial")


def watch(hub, now: datetime) -> Watch:
    store = hub.store
    scrapes = {(s.host, s.source): s for s in store.scrapes()}
    targets = {(t["host"], t["source"]): t for t in store.targets()}
    for t in getattr(hub, "targets", []) or []:
        targets.setdefault(
            (t.host, t.source),
            {"url": t.url, "host": t.host, "source": t.source, "every": t.every,
             "last_try": None, "last_ok": None, "error": None, "fails": 0},
        )
    standings = store.standings()
    heard = store.heards()
    now_slot = int(now.timestamp() // 600)
    pulses = store.pulses(now_slot - 144)
    names = {name for (_h, _s), s in scrapes.items() for name in s.missing}  # noqa: F841

    host_names = sorted(
        {h for h, _ in scrapes} | {h for h, _ in targets} | set(standings)
        | {x["host"] for x in heard} | {h for h, _ in store.hosts()}
    )

    hosts: list[Host] = []
    for name in host_names:
        at = standings.get(name, (None, None))[1]
        age = _age(at, now)
        state = "never" if at is None else ("late" if age and age > timedelta(days=1) else "ok")
        host = Host(name=name, standing_at=at, standing=state)
        for source in sorted({s for h, s in scrapes if h == name} | {s for h, s in targets if h == name}):
            m = _metric(hub, name, source, scrapes.get((name, source)),
                        targets.get((name, source)), now)
            m.history, m.received = _history(pulses.get((name, source), {}), now_slot, now)
            host.metrics.append(m)
        host.lines = [
            Line(x["host"], x["source"], x["first_at"], x["last_at"], x["lines"], x["hits"],
                 x.get("route") or "", x.get("agent") or "")
            for x in heard
            if x["host"] == name
        ]
        hosts.append(host)

    # ── 안 오는 이름 → 못 보는 레코드 ─────────────────────────
    watched = [r for r in hub.records if r.metrics and not r.withdrawn]
    by_name: dict[str, list] = {}
    for record in watched:
        for check in record.metrics:
            by_name.setdefault(check.name, []).append(record)

    blind: dict[str, set[str]] = {}
    missing_at: dict[tuple[str, str], list[str]] = {}
    fine_at: dict[tuple[str, str], list[str]] = {}
    arrived: dict[tuple[str, str], dict[str, str]] = {}
    down_at: dict[str, list[str]] = {}
    for host in hosts:
        for m in host.metrics:
            wants = sorted(hub.wants.get(m.source, set()))
            if m.state in {"down", "late", "never"}:
                # 끊겼거나 묵었으면 **전부** 못 봅니다. 마지막에 받은 글이 다 있었더라도
                # 지금 값은 모릅니다. 다만 이름마다 "안 온다" 로 적지는 않습니다 —
                # 이름이 아니라 길이 문제라서, 길의 상태로 한 번만 말합니다.
                down_at.setdefault(m.source, []).append(host.name)
                for want in wants:
                    for record in by_name.get(want, []):
                        blind.setdefault(host.name, set()).add(record.id)
                continue
            for want in wants:
                if want in m.missing:
                    missing_at.setdefault((m.source, want), []).append(host.name)
                    if want in m.also:
                        arrived.setdefault((m.source, want), {})[host.name] = m.also[want]
                    for record in by_name.get(want, []):
                        blind.setdefault(host.name, set()).add(record.id)
                else:
                    fine_at.setdefault((m.source, want), []).append(host.name)

    gaps: list[Gap] = []
    for (source, want), where in sorted(missing_at.items()):
        guide = ((hub.guides.get(source) or {}).get("names") or {}).get(want) or {}
        empty = [
            m.host for m in (x for h in hosts for x in h.metrics)
            if m.source == source and m.host in where and m.state not in {"down", "late"} and m.names == 0
        ]
        if empty and set(where) <= set(empty):
            cause = "empty"
        elif arrived.get((source, want)) and set(arrived[(source, want)]) >= set(where):
            cause = "renamed"
        else:
            cause = guide.get("why") if guide.get("why") in CAUSE else "unknown"
            if cause == "renamed":
                # 다른 이름으로도 안 왔습니다. 판 차이가 아니라 그냥 안 온 것입니다.
                cause = "unknown" if not guide.get("line") else "default-off"
        gaps.append(
            Gap(
                source=source,
                name=want,
                hosts=sorted(set(where)),
                fine=sorted(set(fine_at.get((source, want), []))),
                records=sorted(by_name.get(want, []), key=lambda r: (r.severity.rank, r.id)),
                cause=cause,
                says=str(guide.get("says") or "").strip(),
                line=str(guide.get("line") or "").strip(),
                ref=str(guide.get("ref") or "").strip(),
                arrived_as=arrived.get((source, want), {}),
                stalled=sorted(set(down_at.get(source, []))),
            )
        )
    # 레코드가 걸린 것부터, 그다음 급한 것부터.
    gaps.sort(key=lambda g: (0 if g.records else 1,
                             min((r.severity.rank for r in g.records), default=9), g.name))

    # ── 서버로 안 들어오는 줄 소스 ────────────────────────────
    heard_sources = {x["source"] for x in heard} | {
        o for o in _occurrence_sources(store)
    }
    per_source: dict[str, list] = {}
    for record in hub.records:
        if record.withdrawn or Axis.SIGNATURE not in record.decided_by:
            continue
        for source in {s.source for s in record.every_signature}:
            per_source.setdefault(source, []).append(record)
    unheard = []
    for source, records in per_source.items():
        if source in heard_sources:
            continue
        sev: dict[str, int] = {}
        for r in records:
            sev[r.severity.value] = sev.get(r.severity.value, 0) + 1
        unheard.append(Unheard(source, len(records), sev))
    unheard.sort(key=lambda u: -u.records)

    blind_records = set().union(*blind.values()) if blind else set()

    # ── 지금 볼 수 있는 레코드 ────────────────────────────────
    sig = [r for r in hub.records if Axis.SIGNATURE in r.decided_by and not r.withdrawn]
    sig_on = [r for r in sig if any(s.source in heard_sources for s in r.every_signature)]
    met = watched
    feeds = [m for h in hosts for m in h.metrics]
    met_on = [
        r for r in met
        if any(
            m.state in {"ok", "partial"} and all(c.name not in m.missing for c in r.metrics)
            for m in feeds
        )
    ]
    ver = [r for r in hub.records if Axis.VERSION in r.decided_by and not r.withdrawn]
    comps = set()
    for yaml_text, _ in standings.values():
        comps |= _components(yaml_text)
    ver_on = [
        r for r in ver
        if any(a.component in comps for a in [*r.affected, *r.affected_all])
    ]
    # 어느 길에서도 지금 볼 수 없는 지표 레코드도 못 보는 레코드입니다. 지표 길이
    # 하나도 없는 설치에서 "못 보는 레코드 0건" 이라고 하면 거짓말이 됩니다.
    seen_ids = {r.id for r in met_on}
    blind_records |= {r.id for r in met if r.id not in seen_ids}
    coverage = [
        ("로그 줄", len(sig_on), len(sig), "해당 소스 로그 수신 이력 있음"),
        ("지표", len(met_on), len(met), "해당 지표 수신 중"),
        ("버전", len(ver_on), len(ver), "해당 구성 요소 버전 수집됨"),
    ]
    enable = {
        source: guide for source, guide in hub.guides.items() if isinstance(guide, dict)
    }
    return Watch(hosts, gaps, unheard, blind, blind_records, coverage, enable)


def _metric(hub, host, source, scrape, target, now) -> Metric:
    fresh = parse_duration(hub.freshness.get(source))
    every = int(target["every"]) if target and target.get("every") else None
    limit = None
    if every or fresh:
        limit = max(x for x in (every * 3 if every else 0, fresh or 0))
    m = Metric(host=host, source=source, state="ok", why="",
               url=target.get("url") if target else None, every=every,
               error=target.get("error") if target else None,
               last_try=target.get("last_try") if target else None)
    if scrape is not None:
        m.at, m.seen, m.names = scrape.at, scrape.seen, scrape.names
        m.missing, m.also = list(scrape.missing), dict(scrape.also)
        m.route, m.agent = scrape.via.route, scrape.via.agent
    if target and target.get("error"):
        m.state = "down"
        m.why = f"수집 실패: {plain_error(target['error'], raw=False)}"
        return m
    if scrape is None:
        m.state = "never"
        m.why = "수신 이력 없음"
        return m
    age = _age(scrape.at, now)
    if limit and age is not None and age.total_seconds() > limit:
        m.state = "late"
        m.why = "마지막 수신 후 허용 시간 초과"
        return m
    if scrape.names == 0 and scrape.seen == 0 and scrape.missing:
        m.state = "partial"
        m.why = "응답에 지표 없음"
        return m
    names_guide = ((hub.guides.get(source) or {}).get("names") or {})
    fixed = [n for n in scrape.missing if (names_guide.get(n) or {}).get("why") == "unsupported"]
    if len(scrape.missing) > len(fixed):
        m.state = "partial"
        m.why = f"팩 지표 {len(scrape.missing)}개 미수집"
        return m
    m.state = "ok"
    m.why = "팩 지표 모두 수신" + (f" (미지원 {len(fixed)}개 제외)" if fixed else "")
    return m


def plain_error(text: str, raw: bool = True) -> str:
    """긁기 실패 사유를 사람 말로. 원문은 괄호에 남깁니다 — 검색할 때 씁니다."""
    low = (text or "").lower()
    if "refused" in low or "errno 61" in low or "errno 111" in low:
        said = "연결 거부: exporter 미실행 또는 포트 닫힘"
    elif "timed out" in low or "timeout" in low:
        said = "응답 없음: 시간 초과"
    elif "name or service not known" in low or "nodename nor servname" in low or "getaddrinfo" in low:
        said = "호스트 이름 조회 실패: 주소 확인 필요"
    elif low.startswith("http 404"):
        said = "경로 없음: /metrics 경로 확인 필요"
    elif low.startswith("http "):
        said = "exporter 오류 응답"
    elif "no route" in low or "unreachable" in low:
        said = "경로 없음: 네트워크·방화벽 확인 필요"
    else:
        return text
    return f"{said} ({text})" if raw else said


def _history(cells: dict[int, tuple[int, int, int]], now_slot: int, now: datetime):
    """10분 칸을 30분 칸 48개로 묶습니다. **안 받은 칸은 회색으로 남깁니다** —
    빈칸을 초록으로 메우면 안 받은 시간이 받은 시간처럼 보입니다."""
    out: list[tuple[str, str]] = []
    first = min(cells) if cells else None
    seen = counted = 0
    for i in range(48):
        start = now_slot - 143 + i * 3
        ok = partial = failed = 0
        for slot in range(start, start + 3):
            a, b, c = cells.get(slot, (0, 0, 0))
            ok, partial, failed = ok + a, partial + b, failed + c
        when = datetime.fromtimestamp(start * 600, now.tzinfo).strftime("%m-%d %H:%M")
        if ok + partial + failed == 0:
            state, said = "none", f"{when} 수신 없음"
        elif ok + partial == 0:
            state, said = "down", f"{when} 수집 실패 {failed}회"
        elif partial:
            state, said = "partial", f"{when} 수신 {ok + partial}회 · 일부 지표 누락"
        else:
            state, said = "ok", f"{when} 수신 {ok}회"
        if failed and state != "down":
            said += f" · 실패 {failed}회"
        if first is not None and start + 2 >= first:
            counted += 1
            seen += state in {"ok", "partial"}
        out.append((state, said))
    return out, (seen / counted if counted else None)


def _occurrence_sources(store) -> set[str]:
    with store._db() as db:
        rows = db.execute("SELECT DISTINCT source FROM occurrence").fetchall()
    return {r["source"] for r in rows}


def _components(yaml_text: str) -> set[str]:
    import yaml

    try:
        raw = yaml.safe_load(yaml_text) or {}
    except yaml.YAMLError:
        return set()
    comps = raw.get("components") or {}
    return set(comps) if isinstance(comps, dict) else set()
