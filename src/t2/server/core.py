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

from dataclasses import dataclass, field, replace
from pathlib import Path

import yaml

from ..judge import _all_met, judge, match, stale_sources
from ..loader import environment_from, load_pack
from ..models import Environment, MetricSample, Observation, Status, Verdict
from ..normalize import captured
from ..prom import declared as prom_declared
from ..prom import samples as prom_samples
from .store import Store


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
    missing: list[str] = field(default_factory=list)
    """팩이 보겠다고 했는데 **글에 없던 지표 이름.**

    레코드가 거는 지표가 애초에 안 오면 그 레코드는 영영 안 걸립니다. 그런데
    화면에는 아무 일도 없어 보입니다. 그래서 따로 셉니다.
    """


class Hub:
    """팩을 한 번 읽어 들고 줄을 받습니다."""

    def __init__(self, packs_dir: str | Path, store: Store) -> None:
        self.packs_dir = Path(packs_dir)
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

        self.targets: list = []
        """`t2 serve --scrape` 로 받은 긁을 곳. 화면이 "어디를 긁고 있는지" 를 답합니다."""
        self.started_at: str | None = None
        self.db_path: str = str(getattr(store, "path", ""))

        self.on_symptom = [
            r for r in self.records if any(a.symptom for a in r.decided_by)
        ]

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

    def take(self, host: str, source: str, line: str, at: str) -> Taken:
        """줄 하나를 받습니다. 안 걸리면 **아무것도 안 남깁니다.**"""
        env = replace(
            self.standing_env(host),
            observations=[Observation(source=source, text=line, at=at)],
            collected_at=at,
        )
        result = judge(self.on_symptom, env, self.masks, self.freshness)

        # `context` 는 안 남깁니다. 버전만 보는 레코드는 상시 사실만으로 걸려서
        # **줄이 뭐든 매번 걸립니다.** 남기면 한 줄에 수백 건이 쌓입니다.
        # 그건 발생이 아니라 그 호스트의 성질이라 점검(`t2 scan`)이 할 일입니다.
        entity = captured(line, self.masks, source)
        for e in result.evidence:
            self.store.add(
                host=host,
                record_id=e.record_id,
                entity=entity,
                at=at,
                source=source,
                line=line,
                severity=e.severity.value,
                verdict=result.verdict.value,
            )
        return Taken(
            verdict=result.verdict,
            matched=[e.record_id for e in result.evidence],
            entity=entity,
            stale=list(result.stale),
            stored=len(result.evidence),
        )

    def take_metrics(self, host: str, text: str, source: str, at: str) -> Taken:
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
                    )
        return Taken(
            verdict=Verdict.KNOWN if matched else Verdict.UNKNOWN,
            matched=matched,
            stale=stale,
            stored=stored,
            missing=missing,
        )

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
