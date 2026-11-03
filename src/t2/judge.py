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
    VersionMatch,
)


def _parse(v: str) -> Version | None:
    try:
        return Version(v)
    except InvalidVersion:
        return None


def version_state(
    installed: str | None, introduced_in: str | None, fixed_in: str | None
) -> VersionMatch:
    """설치된 버전이 영향 범위 안인가.

    "모른다"를 "아니다"로 바꾸지 않습니다. 버전을 확인하지 못했으면 UNKNOWN이고,
    UNKNOWN은 Known으로 올라가지 못하되 Possible로는 남습니다.
    읽히지 않는 값을 "영향 없음"으로 처리하면 수집이 망가진 걸 아무도 모르게 됩니다.
    """
    if installed is None:
        return VersionMatch.UNKNOWN

    cur = _parse(installed)
    if cur is None:
        return VersionMatch.UNKNOWN

    if introduced_in is not None:
        lo = _parse(introduced_in)
        if lo is None:
            return VersionMatch.UNKNOWN  # 레코드 쪽 범위가 깨진 것
        if cur < lo:
            return VersionMatch.NOT_AFFECTED

    if fixed_in is not None:
        hi = _parse(fixed_in)
        if hi is None:
            return VersionMatch.UNKNOWN
        if cur >= hi:
            return VersionMatch.NOT_AFFECTED

    return VersionMatch.AFFECTED


def _version_verdict(
    record: IssueRecord, env: Environment
) -> tuple[VersionMatch, list[str], list[str]]:
    """레코드가 적은 구성 요소를 전부 보고 하나로 줄입니다.

    하나라도 영향 범위 안이면 AFFECTED입니다.
    아니면 확인 못 한 게 하나라도 있는 한 UNKNOWN이고, 전부 읽었을 때만 NOT_AFFECTED입니다.

    돌려주는 것: (판정, 근거로 보여줄 줄, 수집을 고쳐야 하는 지점)
    """
    best = VersionMatch.NOT_AFFECTED if record.affected else VersionMatch.UNKNOWN
    notes: list[str] = []
    unresolved: list[str] = []

    for aff in record.affected:
        installed = env.components.get(aff.component)
        state = version_state(installed, aff.introduced_in, aff.fixed_in)

        if state is VersionMatch.AFFECTED:
            notes.append(f"{aff.component} {installed} — 영향 범위 안")
            return VersionMatch.AFFECTED, notes, unresolved

        if state is VersionMatch.UNKNOWN:
            if installed is None:
                why = f"{aff.component} 버전이 수집되지 않았습니다"
            elif _parse(installed) is None:
                why = f"{aff.component} 버전을 읽지 못했습니다: {installed!r}"
            else:
                why = f"{record.id}의 {aff.component} 영향 범위를 읽지 못했습니다"
            notes.append(why)
            unresolved.append(why)
            best = VersionMatch.UNKNOWN
        else:
            notes.append(f"{aff.component} {installed} — 영향 범위 밖")

    return best, notes, unresolved


def match(record: IssueRecord, env: Environment) -> Evidence | None:
    """레코드 하나를 환경과 대조합니다. 걸리는 게 없으면 None."""
    hits = [
        sig.pattern
        for sig in record.signatures
        for obs in env.observations
        if sig.source == obs.source and sig.pattern in obs.text
    ]

    version, notes, unresolved = _version_verdict(record, env)

    # 흔적도 없고 버전도 안 맞으면 이 레코드는 아무 관련이 없습니다.
    # 버전을 확인하지 못한 것만으로는 레코드를 끌어오지 않습니다.
    # 그랬다가는 그 구성 요소를 적은 레코드가 전부 Possible이 되어 결과가 쓸모없어집니다.
    if not hits and version is not VersionMatch.AFFECTED:
        return None

    return Evidence(
        record_id=record.id,
        signature_hits=hits,
        version=version,
        version_notes=notes,
        unresolved=unresolved,
    )


def judge(records: list[IssueRecord], env: Environment) -> Judgement:
    """전체 레코드를 대조해 Known / Possible / Unknown을 냅니다.

    - Known: 흔적이 맞고, 버전도 영향 범위 안이고, 검증된 레코드다. 셋 다 맞아야 합니다.
    - Possible: 걸리기는 하는데 셋 중 하나라도 빈다.
    - Unknown: 걸리는 레코드가 없다.

    버전을 확인하지 못한 경우(UNKNOWN)는 Possible까지만 갑니다.
    왜 거기서 멈췄는지는 warnings에 담아 같이 돌려줍니다.
    """
    evidence = [e for e in (match(r, env) for r in records) if e is not None]
    by_id = {r.id: r for r in records}

    known = [
        e
        for e in evidence
        if e.signature_hits
        and e.version is VersionMatch.AFFECTED
        and by_id[e.record_id].status is Status.VERIFIED
    ]

    warnings: list[str] = []
    for e in evidence:
        for why in e.unresolved:
            if why not in warnings:
                warnings.append(why)

    if known:
        return Judgement(verdict=Verdict.KNOWN, evidence=known, warnings=warnings)

    if evidence:
        return Judgement(verdict=Verdict.POSSIBLE, evidence=evidence, warnings=warnings)

    return Judgement(verdict=Verdict.UNKNOWN, evidence=[], warnings=warnings)
