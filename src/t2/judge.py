"""판정. 규칙만 씁니다.

이 모듈은 LLM을 부르지 않습니다. 같은 입력이면 언제나 같은 결과가 나와야 하고,
왜 그렇게 판정했는지를 사람이 그대로 따라갈 수 있어야 합니다.
CI에 이 규칙을 강제하는 검사가 있습니다 (tests/test_judge_has_no_llm.py).
"""

from __future__ import annotations

from packaging.version import InvalidVersion, Version

from .models import (
    Environment,
    Evidence,
    IssueRecord,
    Judgement,
    Status,
    Verdict,
)


def _parse(v: str) -> Version | None:
    try:
        return Version(v)
    except InvalidVersion:
        return None


def version_affected(installed: str, introduced_in: str | None, fixed_in: str | None) -> bool:
    """설치된 버전이 영향 범위 안에 있는가.

    범위를 못 읽으면 False입니다. 모르면 Known이 아니라는 쪽으로 틀립니다.
    오탐 0건이 1순위 지표라 이 방향은 바뀌면 안 됩니다.
    """
    cur = _parse(installed)
    if cur is None:
        return False
    if introduced_in is not None:
        lo = _parse(introduced_in)
        if lo is None or cur < lo:
            return False
    if fixed_in is not None:
        hi = _parse(fixed_in)
        if hi is None or cur >= hi:
            return False
    return True


def match(record: IssueRecord, env: Environment) -> Evidence | None:
    """레코드 하나를 환경과 대조합니다. 겹치는 게 없으면 None."""
    hits = [
        sig.pattern
        for sig in record.signatures
        for obs in env.observations
        if sig.source == obs.source and sig.pattern in obs.text
    ]

    version_match = any(
        aff.component in env.components
        and version_affected(env.components[aff.component], aff.introduced_in, aff.fixed_in)
        for aff in record.affected
    )

    if not hits and not version_match:
        return None

    return Evidence(record_id=record.id, signature_hits=hits, version_match=version_match)


def judge(records: list[IssueRecord], env: Environment) -> Judgement:
    """전체 레코드를 대조해 Known / Possible / Unknown을 냅니다.

    - Known: 시그니처가 맞고 버전 범위도 맞는 verified 레코드가 있다.
    - Possible: 둘 중 하나만 맞는 레코드가 있다.
    - Unknown: 걸리는 게 없다.

    Known은 verified 레코드에서만 나옵니다. draft는 아무리 잘 맞아도 Possible까지입니다.
    """
    evidence = [e for e in (match(r, env) for r in records) if e is not None]
    by_id = {r.id: r for r in records}

    known = [
        e
        for e in evidence
        if e.signature_hits
        and e.version_match
        and by_id[e.record_id].status is Status.VERIFIED
    ]
    if known:
        return Judgement(verdict=Verdict.KNOWN, evidence=known)

    if evidence:
        return Judgement(verdict=Verdict.POSSIBLE, evidence=evidence)

    return Judgement(verdict=Verdict.UNKNOWN, evidence=[])
