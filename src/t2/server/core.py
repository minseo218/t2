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

from ..judge import judge
from ..loader import environment_from, load_packs
from ..models import Environment, Observation, Verdict
from ..normalize import captured
from .store import Store


@dataclass(frozen=True)
class Taken:
    """줄 하나를 받은 결과."""

    verdict: Verdict
    matched: list[str] = field(default_factory=list)
    entity: dict[str, str] = field(default_factory=dict)
    stale: list[str] = field(default_factory=list)
    stored: int = 0


class Hub:
    """팩을 한 번 읽어 들고 줄을 받습니다."""

    def __init__(self, packs_dir: str | Path, store: Store) -> None:
        self.packs_dir = Path(packs_dir)
        self.records, self.masks, self.freshness = load_packs(self.packs_dir)
        self.store = store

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
        result = judge(self.records, env, self.masks, self.freshness)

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

    def titles(self) -> dict[str, str]:
        """레코드 제목. 화면이 id 만 보여주면 사람이 다시 찾아야 합니다."""
        return {r.id: r.title for r in self.records}
