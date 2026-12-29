"""받은 줄 하나를 판정에 걸고 **걸린 것만** 남깁니다.

판정은 `judge()` 그대로입니다. 서버가 하는 건 입력을 만들어 주는 것뿐입니다 —
그 호스트의 **상시 사실**과 **방금 온 줄 하나**를 합쳐 환경 하나로 만들어
넘깁니다. 그래서 `judge()` 는 여전히 순수 함수이고, 테스트도 그대로 섭니다.

    상시 사실(어제 올라온 것)  +  줄 하나(방금 온 것)  →  judge()  →  판정

**상시 사실이 없어도 돕니다.** 시그니처만 보는 레코드가 700건이라 버전을
몰라도 걸립니다. 상시 사실은 버전 축 203건을 살리는 것이고, 없으면 그
203건이 답에 안 쓰일 뿐입니다 — 틀린 답이 나오는 게 아닙니다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

import yaml

from ..freshness import _moment, parse_duration
from ..judge import (
    _all_met,
    _blocked_only_by_missing_info,
    _first_rule_only,
    _happened,
    _identity,
    masked,
    match,
    stale_sources,
)
from ..loader import environment_from, load_pack
from ..models import Environment, MetricSample, Observation, Status, Verdict
from ..normalize import device_of, normalize
from ..unknown import KEEP_DAYS, SHAPES_PER_SOURCE, load_gates, sort_out

UNEXPANDED = re.compile(r"\$\{[^}]*\}|\$[A-Za-z_][A-Za-z0-9_]*")
"""수집기 설정에서 **안 펴진 변수**. `${VECTOR_SELF_NODE_NAME:-unknown}` 같은 것."""


def unexpanded(name: str) -> str | None:
    """이름에 안 펴진 변수가 있으면 그 조각을, 없으면 None.

    vector 는 `payload_prefix` 안의 `${VAR}` 를 펴지 않습니다. 그래서 설정을
    베껴 쓴 장비가 변수 이름 그대로를 호스트로 보냅니다. 그걸 받아 두면 **장비
    한 대가 두 대로 보입니다** — 보고서의 호스트 수가 틀어지고, 같은 장비의
    장애가 두 군데로 갈립니다.

    받은 뒤에 지우는 건 늦습니다. 지울 때까지 화면과 보고서가 틀린 수를
    말합니다. 그래서 **받는 자리에서 거부합니다.**

    호스트 이름에 `$` 는 애초에 못 씁니다(RFC 1123). 멀쩡한 이름을 막을 일이
    없다는 뜻입니다.
    """
    found = UNEXPANDED.search(name)
    return found.group(0) if found else None


WINDOW_LINES = 2000
"""호스트·소스 하나에 들고 있는 최근 줄의 상한. 폭주할 때 메모리를 지킵니다.

이걸 넘으면 오래된 줄부터 빠집니다 — 10분에 2000줄이 넘게 오는 소스라면
`times` 가 그만큼 덜 셉니다. 그 정도면 이미 레코드 하나가 아니라 장비가 넘어간 것입니다.
"""
from ..prom import declared as prom_declared
from ..prom import samples as prom_samples
from .gauges import Reader
from .store import Store, Via


@dataclass(frozen=True)
class Pack:
    """팩 하나. **화면에 그대로 띄웁니다.**

    무엇을 들고 있는지 안 보여주면, 걸린 게 없을 때 화면이 "아무 일 없음"과
    "아무것도 안 보고 있음"을 똑같이 그립니다. 둘은 전혀 다른 상태입니다.
    """

    name: str
    description: str
    record_ids: tuple[str, ...]

    @property
    def records(self) -> int:
        return len(self.record_ids)


@dataclass(frozen=True)
class Taken:
    """줄 하나를 받은 결과."""

    verdict: Verdict
    matched: list[str] = field(default_factory=list)
    entity: dict[str, str] = field(default_factory=dict)
    stale: list[str] = field(default_factory=list)
    stored: int = 0
    unknown: str = ""
    """안 걸린 줄을 어떻게 했는지. family · level · wording(미분류로 남김) · overflow(모양 상한에
    막혀 세기만 함) · 빈 값(오류 신호 없음, 지나감)."""
    missing: list[str] = field(default_factory=list)
    """팩이 보겠다고 했는데 **글에 없던 지표 이름.**

    레코드가 거는 지표가 애초에 안 오면 그 레코드는 영영 안 걸립니다. 그런데
    화면에는 아무 일도 없어 보입니다. 그래서 따로 셉니다.
    """


class Hub:
    """팩을 한 번 읽어 들고 줄을 받습니다."""

    def __init__(self, packs_dir: str | Path, store: Store) -> None:
        self.packs_dir = Path(packs_dir)
        self.gauges = Reader()
        # `load_packs()` 를 그대로 쓰지 않고 팩마다 따로 읽습니다. 합쳐진
        # 목록만 받으면 **어느 레코드가 어느 팩에서 왔는지**가 사라져서,
        # 화면이 팩별로 나눠 보여줄 수가 없습니다. 읽는 순서와 결과는
        # `load_packs()` 와 같습니다.
        self.records, self.masks, self.freshness = [], [], {}
        self.packs: list[Pack] = []
        for folder in sorted(self.packs_dir.iterdir()):
            if not (folder / "issues").is_dir():
                continue
            found, masks, fresh = load_pack(folder)
            self.records += found
            self.masks += masks
            self.freshness |= fresh
            meta = _pack_meta(folder)
            self.packs.append(
                Pack(
                    name=meta.get("name") or folder.name,
                    description=meta.get("description") or "",
                    record_ids=tuple(r.id for r in found),
                )
            )
        # 레코드가 0건인 팩도 목록에 남습니다. 들고는 있는데 아직 아는 게
        # 없다는 것과, 아예 안 깔려 있다는 것은 다릅니다.
        self.pack_of = {rid: pack.name for pack in self.packs for rid in pack.record_ids}
        # 레코드 파일마다 sha256. **판정할 때 같이 적으려고** 띄울 때 한 번 읽습니다.
        # 레코드는 팩 갱신으로 바뀌는데, 바뀌고 나면 지난 판정이 무엇과 대 본
        # 것이었는지 지금 파일을 읽어도 안 나옵니다. 그 자리에서 안 적으면
        # 영영 못 되짚습니다. 팩을 다시 깔면 서버도 다시 뜨니 여기면 됩니다.
        from .review import record_hashes

        self.record_sha = record_hashes(self.packs_dir)
        self.by_id = {r.id: r for r in self.records}
        self.store = store

        # 줄을 볼 때는 **사건 축을 가진 레코드만** 봅니다. 버전만 보는 레코드는
        # 상시 사실만으로 걸려서 판정의 `context` 로 가는데, 서버는 그걸
        # 안 남깁니다(줄마다 수백 건이 쌓입니다). 안 쓸 것을 줄마다 계산하면
        # 폭주할 때 그만큼 못 받습니다. 판정과 종료는 안 바뀝니다 — 버전만
        # 보는 레코드는 애초에 답이 되지 않습니다.
        # 팩이 **어떤 지표를 보겠다고 했는지.** 들어온 것과 대 보려고 들고 있습니다.
        self.wants: dict[str, set[str]] = {}
        # 지표가 안 올 때 사람이 할 일. **팩이 말합니다**(components.yaml 의
        # when_missing). 엔진은 무엇이 왜 꺼져 있는지 모릅니다.
        self.guides: dict[str, dict] = {}
        self.declared: dict[str, dict] = {}
        """팩마다 components.yaml 을 읽은 것. 설정 화면이 그대로 보여줍니다."""
        for pack in sorted(d for d in self.packs_dir.iterdir() if d.is_dir()):
            raw = pack / "components.yaml"
            if not raw.is_file():
                continue
            loaded = yaml.safe_load(raw.read_text(encoding="utf-8")) or {}
            self.declared[pack.name] = loaded
            for source, names in prom_declared(loaded).items():
                self.wants.setdefault(source, set()).update(names)
            for source, guide in (loaded.get("when_missing") or {}).items():
                if isinstance(guide, dict):
                    self.guides.setdefault(source, {}).update(guide)

        # 안 걸린 줄 가운데 장애로 볼 줄의 기준. **팩이 말합니다**(components.yaml 의
        # unknown). 틀린 선언이면 여기서 터집니다 — 조용히 넘기면 가족이 영영 안 걸립니다.
        self.gates = load_gates(self.packs_dir)

        self.targets: list = []
        """`t2 serve --scrape` 로 받은 긁을 곳. 화면이 "어디를 긁고 있는지" 를 답합니다."""
        self.started_at: str | None = None
        self.db_path: str = str(getattr(store, "path", ""))

        # **철회된 레코드는 뺍니다.** `judge()` 는 스스로 거르지만, 줄을 받을 때는
        # 레코드마다 `match()` 를 부르므로 여기서 걸러야 합니다. 11/24 에 Xid 카탈로그가
        # 개편되면서 48 분기를 철회했는데 서버에서는 계속 걸리고 있었습니다.
        self.on_symptom = [
            r for r in self.records
            if not r.withdrawn and any(a.symptom for a in r.decided_by)
        ]
        # 바깥 수집기로 내보내는 자리. **없어도 똑같이 돕니다** — 기본은
        # None 이고, 꽂혀 있을 때만 판정이 한 건씩 흘러 나갑니다. 내보내기가
        # 막히거나 죽어도 여기서 하는 일은 큐에 넣는 것뿐이라 대조가 안 멈춥니다.
        self.out = None

        # 어느 레코드든 시그니처에 들어 있는 글자. 이 중 하나라도 걸리는 줄만 최근
        # 줄로 둡니다(`none` 도 넣습니다 — 제외 조건도 다른 줄의 판정을 바꿉니다).
        self._shapes: dict[str, set[str]] = {}
        for r in self.on_symptom:
            if r.withdrawn:
                continue
            for s in r.every_signature:
                self._shapes.setdefault(s.source, set()).add(s.pattern)

        # 이미 쌓인 미분류를 지금 레코드와 다시 대 볼 때 쓰는 글자. `take()` 가 레코드
        # 후보를 고를 때 보는 것과 같습니다(`none` 은 후보를 만들지 않아 뺍니다).
        self._takes: dict[str, set[str]] = {}
        for r in self.on_symptom:
            for s in (*r.signatures, *r.all_of):
                self._takes.setdefault(s.source, set()).add(s.pattern)
        self._still: set[tuple[str, str, str]] = set()
        """지금 레코드로 봤는데도 안 걸린 모양. 이건 다시 대조해도 안 뺍니다."""

    @property
    def record_count(self) -> int:
        """몇 건과 대조하고 있는지. **화면에 그대로 띄웁니다.**

        걸린 게 없을 때 "해당 없음" 세 글자만 보여주면 커버리지가 침묵에
        숨습니다. 몇 건과 대조해서 안 걸린 건지를 같이 보여줘야 합니다.
        """
        return len(self.records)

    def standing_env(self, host: str) -> Environment:
        """올라와 있는 상시 사실. 없으면 빈 환경."""
        kept = self.store.get_standing(host)
        if not kept:
            return Environment()
        raw = yaml.safe_load(kept[0]) or {}
        env = environment_from(raw)
        # 로그와 지표는 **버립니다.** 누가 `t2 collect` 로 뜬 통짜 env.yaml 을
        # 올려도 상시 사실만 씁니다. 안 버리면 어제 로그가 상시 사실 행세를 해서
        # 오늘 들어오는 줄마다 같이 걸립니다 — 한 줄 받을 때마다 어제 장애가
        # 다시 발생한 것으로 쌓입니다.
        return replace(env, observations=[], metrics=[])

    def _recent(self, host: str, source: str, line: str, at: str, here: str) -> list[tuple[str, str]]:
        """이 호스트·소스의 **최근 줄**에 방금 온 줄을 더해 돌려줍니다.

        줄을 하나씩만 보면 줄 여럿을 같이 봐야 하는 규칙이 **영영 안 걸립니다.**
        11/23 에 레코드마다 넣어 보다가 나왔습니다.

          - `times: 3` — 같은 디스크의 I/O 오류 세 번이 한 줄씩 오면 매번 1번입니다
          - `all` + `signatures` — Xid 48 과 63 은 다른 줄입니다
          - `none` — 63 이 1초 전에 왔어도 48 줄 혼자 보면 "63 없음" 입니다

        얼마나 거슬러 볼지는 팩의 `freshness` 입니다 — 그보다 묵은 줄은 엔진이
        이미 "방금 일" 로 안 봅니다. 허용치가 없는 소스는 예전처럼 줄 하나만 봅니다.

        **발생 기록 파일에 둡니다.** 메모리에만 두면 서버를 다시 띄운 직후 한동안
        덜 셉니다. 대신 **어느 레코드든 시그니처에 걸리는 줄만** 둡니다 — 안 걸리는
        줄은 어떤 판정도 바꾸지 않으니 들고 있을 이유가 없고, "모양을 아는 줄만
        남긴다" 는 약속도 그대로입니다.
        """
        limit = parse_duration(self.freshness.get(source))
        if not limit:
            return [(at, line)]
        if not any(p in here for p in self._shapes.get(source, ())):
            return [(at, line)]
        now = _epoch(at)
        self.store.remember(
            host=host, source=source, at=at, epoch=now, line=line, keep_after=now - limit
        )
        return self.store.recent(host, source, since=now - limit, cap=WINDOW_LINES) or [(at, line)]

    def take(self, host: str, source: str, line: str, at: str,
             *, via: Via | None = None, level: int | None = None) -> Taken:
        """줄 하나를 받습니다. 안 걸리면 **원문은 안 남깁니다.**

        안 걸린 줄은 미분류 거르기(`unknown.sort_out`)로 갑니다. 오류 신호가 없으면
        지금처럼 지나가고, 있으면 **가린 모양만** 미분류로 셉니다. `level` 은 받는 길이
        실어 온 등급(syslog 숫자)입니다 — journald PRIORITY, OTLP severity.

        **이 줄이 걸린 레코드만** 봅니다. 시그니처(`signatures`·`all`)가 이 줄에
        없는 레코드는 최근 줄 때문에 걸려도 이번 줄의 발생이 아닙니다 — 이미 그
        줄이 왔을 때 남았습니다. 그리고 900건을 줄마다 다 돌리지 않으니 빨라집니다.
        """
        here = normalize(line, self.masks, source)
        recent = self._recent(host, source, line, at, here)
        candidates = [
            r
            for r in self.on_symptom
            if any(s.source == source and s.pattern in here for s in (*r.signatures, *r.all_of))
        ]
        entity = device_of(line, self.masks, source)
        env = replace(
            self.standing_env(host),
            # 줄마다 관측 하나로 넘깁니다. 한 줄짜리 관측의 `at` 은 엔진이 **그 줄의
            # 시각**으로 씁니다 — vector 가 보낸 줄에는 시각이 안 찍혀 있습니다.
            observations=[Observation(source=source, text=text, at=when) for when, text in recent],
            collected_at=at,
        )
        stale = stale_sources(env, self.freshness)
        if not candidates:
            return Taken(verdict=Verdict.UNKNOWN, entity=entity, stale=stale,
                         unknown=self._unknown(host, source, line, here, at, level, via))

        cleaned = masked(env, self.masks)
        kept: list[tuple] = []
        for record in candidates:
            mine, view = env, cleaned
            if record.per:
                # 장치마다 따로 보는 레코드는 **이번 줄의 장치**에서 맞아야 합니다.
                # 다른 카드가 맞았다고 이번 줄을 그 레코드로 남기면, 3b 의 "혼자 난
                # 48" 이 63 이 같이 난 5e 의 줄에 붙습니다.
                one = _identity(line, source, record.per, self.masks)
                if one is not None:
                    mine = replace(env, observations=[
                        Observation(source=source, text=text, at=when)
                        for when, text in recent
                        if _identity(text, source, record.per, self.masks) in (one, None)
                    ])
                    view = masked(mine, self.masks)
            evidence, _ = match(record, mine, self.masks, self.freshness, view)
            # **증상이 맞아야** 발생입니다. 축 하나라도 맞으면 남기던 때는, 반만 걸린
            # 시그니처가 상시 사실(버전) 덕에 발생으로 쌓였습니다(12/20). 판정도 그렇게 봅니다.
            if evidence is None or not _happened(evidence):
                continue
            if any(e.record_id == record.id for e, _ in kept):
                continue
            kept.append((evidence, _line_verdict(record, evidence)))

        # 규칙표는 판정과 같이 **장치마다 먼저 맞은 규칙 하나만** 남깁니다. 안 그러면
        # 48 한 줄에 "규칙 20" 과 "규칙 57" 이 둘 다 쌓여, 무엇을 할지 두 번 말합니다.
        chosen = {e.record_id for e in _first_rule_only([e for e, _ in kept], self.by_id, self.masks)}
        kept = [(e, v) for e, v in kept if e.record_id in chosen]

        # `context` 는 안 남깁니다. 버전만 보는 레코드는 상시 사실만으로 걸려서
        # **줄이 뭐든 매번 걸립니다.** 남기면 한 줄에 수백 건이 쌓입니다.
        # 그건 발생이 아니라 그 호스트의 성질이라 점검(`t2 scan`)이 할 일입니다.
        kept.sort(key=lambda pair: (pair[0].severity.rank, pair[0].record_id))
        for e, verdict in kept:
            self.store.add(
                host=host,
                record_id=e.record_id,
                entity=entity,
                at=at,
                source=source,
                line=line,
                severity=e.severity.value,
                verdict=verdict.value,
                sha=self.record_sha.get(e.record_id, ""),
                pack=self.pack_of.get(e.record_id, ""),
                via=via,
            )
            self._out(
                host=host,
                record_id=e.record_id,
                entity=entity,
                at=at,
                severity=e.severity.value,
                verdict=verdict.value,
                sample=here,
                source=source,
            )
        best = min((v for _, v in kept), key=_VERDICT_ORDER.index, default=Verdict.UNKNOWN)
        return Taken(
            verdict=best,
            matched=[e.record_id for e, _ in kept],
            entity=entity,
            stale=stale,
            stored=len(kept),
        )

    def unknowns(self, *, today: str) -> list:
        """미분류 목록. **그 뒤에 생긴 레코드에 걸리는 모양은 뺍니다.**

        레코드를 넣으면 다음 줄부터 레코드에 걸리는데, 전에 쌓인 모양은 그대로 남아
        이미 아는 오류가 새 오류와 섞여 보였습니다. 그래서 꺼낼 때마다 지금 레코드의
        시그니처와 다시 대 봅니다.

        **지우지 않고 안 보일 뿐입니다.** 레코드가 철회되면 다시 나옵니다. 발생으로 옮기지도
        않습니다 — 원문이 없어서 장치도, `times`·`none` 조건도 알 수 없습니다.

        확실한 것만 뺍니다.

          - 숫자가 든 시그니처는 모양에서 그 숫자가 `<N>` 이라 안 맞습니다. 다른 번호일
            수도 있으니 남깁니다. 가족(Xid)은 번호를 들고 있어 맞습니다
          - 모양은 공백을 하나로 줄인 것이라 원문은 안 걸리는데 모양만 맞을 수 있습니다.
            서버가 뜬 뒤에 **또 안 걸린** 모양은 `_still` 에 있으므로 도로 보입니다
        """
        return [
            u for u in self.store.unknowns(today=today)
            if (u.host, u.source, u.shape) in self._still
            or not any(p in u.shape for p in self._takes.get(u.source, ()))
        ]

    def _unknown(self, host: str, source: str, line: str, here: str, at: str,
                 level: int | None, via: Via | None) -> str:
        """안 걸린 줄 하나를 가르고, 오류로 보이면 **모양만** 셉니다.

        **레코드 후보가 하나라도 있었던 줄은 여기 안 옵니다.** 시그니처는 걸렸는데
        `times`·`none` 같은 조건이 안 찬 줄은 팩이 아는 모양이라 미분류가 아닙니다.

        호스트 이름은 모양에서 지웁니다. 줄에 자기 이름을 찍는 데몬이 흔하고,
        그대로 두면 같은 오류가 호스트마다 다른 모양이 됩니다.
        """
        # 두 글자 이하 이름(`db`)은 지우지 않습니다. `mongodb` 의 db 까지 지워 모양이 깨집니다.
        # `redact.known_values` 와 같은 기준입니다.
        known = [host] if len(host) >= 3 else []
        caught = sort_out(self.gates.get(source), source, line, here, level, known=known)
        if caught is None:
            return ""
        moment = _moment(at)
        if moment is not None and moment.tzinfo is not None:
            day = moment.astimezone(UTC).date().isoformat()
        elif moment is not None:
            day = moment.date().isoformat()
        else:
            day = datetime.now(UTC).date().isoformat()
        kept = self.store.unknown_seen(
            host=host, source=source, shape=caught.shape, kind=caught.kind,
            family=caught.family, code=caught.code, level=caught.level, at=at, day=day,
            via=via, cap=SHAPES_PER_SOURCE, keep_days=KEEP_DAYS,
        )
        if not kept:
            return "overflow"
        self._still.add((host, source, caught.shape))
        return caught.kind

    def take_metrics(self, host: str, text: str, source: str, at: str,
                     *, via: Via | None = None) -> Taken:
        """모니터링이 내놓은 지표 글 한 장을 받습니다.

        **장치마다 따로 봅니다.** 같은 이름이 카드 수만큼 오는데 한 번에 넘기면
        "여덟 장 중 어느 것"이 뭉개집니다. 줄에서 가린 값으로 카드를 가르는
        것과 같은 이유입니다.

        그리고 걸린 것을 **두 자리로 갈라 놓습니다.**

            게이지   스스로 풀립니다 → 사건. 발생 기록에 쌓습니다
            래치     누가 손대야 풀립니다 → 상태. 점검 칸에 덮어씁니다

        안 가르면 ECC 가 꺼져 있는 호스트가 스크랩마다 한 건씩 쌓여서 하루면
        5760건이 됩니다. 그건 5760번 일어난 게 아니라 **하루 종일 그랬던**
        것입니다.

        **`judge()` 가 아니라 `match()` 로 레코드마다 따로 봅니다.** `judge()` 는
        확실한 답이 하나 나오면 나머지를 접습니다 — 장애의 답은 하나여야 하니
        맞는 동작입니다. 그런데 여기서 보는 건 답이 아니라 **지금 걸려 있는
        상태들**이고, 그건 서로 경쟁하지 않습니다. 접으면 DBE 가 난 카드에서
        "ECC 가 꺼져 있다"가 통째로 사라집니다.
        """
        from ..collect import metrics_from

        packs = sorted(d for d in self.packs_dir.iterdir() if d.is_dir())
        raw = metrics_from(packs, text, source, at)
        # 화면에 그릴 값은 판정과 따로 남깁니다. 남기다 실패해도 판정은 계속합니다.
        try:
            self.store.keep_readings(host, at, self.gauges.read(host, text, at))
        except Exception:  # noqa: BLE001
            pass

        # **무엇이 안 왔는지 셉니다.** dcgm-exporter 는 기본 설정에서 우리가 보는
        # 필드를 대부분 주석 처리해 둡니다(etc/default-counters.csv). 그러면
        # 레코드가 영영 안 걸리는데 화면은 멀쩡해 보입니다 — 오탐이 아니라
        # 미탐이라 더 위험합니다. 조용히 넘기지 않습니다.
        here = {s.name for s in prom_samples(text, source, at)}
        missing = sorted(self.wants.get(source, set()) - here)
        # 안 온 이름이 **다른 이름으로** 와 있으면 적어 둡니다. exporter 판이
        # 바뀌면 이름이 통째로 바뀝니다 — 설정을 고칠 일이 아니라 판 차이입니다.
        names_guide = (self.guides.get(source) or {}).get("names") or {}
        also = {
            want: other
            for want in missing
            for other in (names_guide.get(want) or {}).get("also") or []
            if other in here
        }
        # 이 exporter 판에서 **켤 수 없는** 이름만 빠졌으면 수신 칸은 정상으로 칩니다.
        # 그것까지 노랑으로 칠하면 모든 길이 늘 노랑이라 경고가 배경음이 됩니다.
        # 이름은 여전히 missing 에 남고, 못 보는 레코드로도 셉니다.
        actionable = [n for n in missing if (names_guide.get(n) or {}).get("why") != "unsupported"]
        self.store.saw_metrics(
            host=host,
            source=source,
            at=at,
            seen=len(raw),
            missing=missing,
            names=len(here),
            also=also,
            complete=not actionable,
            via=via,
        )
        if not raw:
            return Taken(verdict=Verdict.UNKNOWN, missing=missing)

        grouped: dict[tuple, list[MetricSample]] = {}
        for one in raw:
            grouped.setdefault(tuple(sorted(one["entity"].items())), []).append(
                MetricSample(**one)
            )

        base = self.standing_env(host)
        watched = [r for r in self.records if r.metrics and not r.withdrawn]
        matched: list[str] = []
        stored = 0
        stale: list[str] = []

        for key, samples in grouped.items():
            env = replace(base, observations=[], metrics=samples, collected_at=at)
            for why in stale_sources(env, self.freshness):
                if why not in stale:
                    stale.append(why)
            entity = dict(key)
            for record in watched:
                evidence, _ = match(record, env, self.masks, self.freshness)
                if evidence is None or not _all_met(evidence):
                    continue
                shown = _shown(evidence)
                matched.append(record.id)
                if record.clears_itself:
                    self.store.add(
                        host=host,
                        record_id=record.id,
                        entity=entity,
                        at=at,
                        source=source,
                        line=shown,
                        severity=evidence.severity.value,
                        verdict=_verdict_of(record).value,
                        sha=self.record_sha.get(record.id, ""),
                        pack=self.pack_of.get(record.id, ""),
                        via=via,
                    )
                    self._out(
                        host=host,
                        record_id=record.id,
                        entity=entity,
                        at=at,
                        severity=evidence.severity.value,
                        verdict=_verdict_of(record).value,
                        sample=shown,
                        source=source,
                    )
                    stored += 1
                else:
                    self.store.note(
                        host=host,
                        record_id=record.id,
                        entity=entity,
                        at=at,
                        severity=evidence.severity.value,
                        sample=shown,
                        status=record.status.value,
                        sha=self.record_sha.get(record.id, ""),
                        pack=self.pack_of.get(record.id, ""),
                        source=source,
                        via=via,
                    )
                    self._out(
                        host=host,
                        record_id=record.id,
                        entity=entity,
                        at=at,
                        severity=evidence.severity.value,
                        verdict=_verdict_of(record).value,
                        sample=shown,
                        source=source,
                        kind="finding",
                    )
        return Taken(
            verdict=Verdict.KNOWN if matched else Verdict.UNKNOWN,
            matched=matched,
            stale=stale,
            stored=stored,
            missing=missing,
        )

    def _out(self, *, host, record_id, entity, at, severity, verdict,
             sample, source="", kind="occurrence") -> None:
        """판정 하나를 바깥으로. **원본 줄은 안 보냅니다.**

        `sample` 로 나가는 건 마스크를 씌운 형태입니다. 원본은 어느 장비인지를
        그대로 들고 있어서, 바깥 도구로 넘기면 그게 거기 쌓입니다. 무엇이
        걸렸는지는 레코드 번호와 가린 값(`entity`)으로 말해집니다.
        """
        if self.out is None:
            return
        from ..otel import Report

        record = self.by_id.get(record_id)
        self.out.report(Report(
            host=host,
            record_id=record_id,
            verdict=verdict,
            severity=severity,
            at=at,
            kind=kind,
            title=record.title if record else "",
            pack=self.pack_of.get(record_id, ""),
            status=record.status.value if record else "verified",
            source=source,
            entity=dict(entity),
            sample=sample,
        ))

    def titles(self) -> dict[str, str]:
        """레코드 제목. 화면이 id 만 보여주면 사람이 다시 찾아야 합니다."""
        return {r.id: r.title for r in self.records}


def _shown(evidence) -> str:
    """사람이 보는 한 줄. 수치 근거는 `observed` 가 아니라 `notes` 에 옵니다."""
    if evidence.observed:
        return evidence.observed[0]
    if evidence.notes:
        return evidence.notes[0]
    return evidence.record_id


_VERDICT_ORDER = [Verdict.KNOWN, Verdict.POSSIBLE, Verdict.INCOMPLETE, Verdict.UNKNOWN]


def _epoch(at: str) -> float:
    """정렬·지우기용 숫자 시각. 못 읽으면 **받은 때**입니다 — 시각 없는 줄을 버리지 않습니다."""
    moment = _moment(at)
    if moment is None:
        import time

        return time.time()
    return moment.timestamp()


def _line_verdict(record, evidence) -> Verdict:
    """레코드 한 건의 판정. `judge()` 와 같은 규칙을 레코드 하나에 겁니다.

    예전에는 줄 하나의 **전체 판정**을 걸린 레코드마다 똑같이 붙였습니다. 최근
    줄을 같이 보면 그러면 안 됩니다 — 10분 전의 Known 하나가 방금 온 줄의 초안
    레코드까지 Known 으로 적게 됩니다.
    """
    if record.status is not Status.VERIFIED:
        return Verdict.POSSIBLE
    if _all_met(evidence):
        return Verdict.KNOWN
    if _blocked_only_by_missing_info(evidence):
        return Verdict.INCOMPLETE
    return Verdict.POSSIBLE


def _verdict_of(record) -> Verdict:
    """레코드 하나만 볼 때의 판정. **검증된 것만 Known 입니다** — 초안은
    아무리 잘 맞아도 Possible 까지입니다. `judge()` 와 같은 규칙입니다."""
    return Verdict.KNOWN if record.status is Status.VERIFIED else Verdict.POSSIBLE


def _pack_meta(folder: Path) -> dict:
    """pack.yaml. 없거나 깨졌으면 폴더 이름으로 버팁니다 — 팩 하나가 이름을
    안 적었다고 서버가 안 뜨면 안 됩니다."""
    path = folder / "pack.yaml"
    if not path.is_file():
        return {}
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (yaml.YAMLError, OSError):
        return {}
