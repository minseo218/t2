"""판정. 규칙만 씁니다.

이 모듈은 LLM을 부르지 않습니다. 같은 입력이면 언제나 같은 결과가 나와야 하고,
왜 그렇게 판정했는지를 사람이 그대로 따라갈 수 있어야 합니다.
CI에 이 규칙을 강제하는 검사가 있습니다 (tests/test_judge_has_no_llm.py).

엔진은 분야를 모릅니다. 무엇을 가릴지는 팩이, 어떤 축으로 판정할지는 레코드가 정합니다.
"""

from __future__ import annotations

from .models import (
    Axis,
    Environment,
    Evidence,
    IssueRecord,
    Judgement,
    Mask,
    Status,
    Verdict,
    VersionMatch,
)
from .normalize import normalize
from .versions import version_state


def _signature_hits(record: IssueRecord, env: Environment, masks: list[Mask]) -> list[str]:
    """시그니처는 이미 정규화된 형태입니다. 로그만 대조 직전에 가립니다."""
    cleaned = {obs.source: normalize(obs.text, masks) for obs in env.observations}
    return [
        sig.pattern
        for sig in record.signatures
        if sig.source in cleaned and sig.pattern in cleaned[sig.source]
    ]


def _version_verdict(
    record: IssueRecord, env: Environment
) -> tuple[VersionMatch, list[str], list[str]]:
    """레코드가 적은 구성 요소를 전부 보고 하나로 줄입니다.

    하나라도 영향 범위 안이면 AFFECTED입니다.
    아니면 확인 못 한 게 하나라도 있는 한 UNKNOWN이고, 전부 읽었을 때만 NOT_AFFECTED입니다.

    돌려주는 것: (판정, 근거로 보여줄 줄, 수집이나 레코드를 고쳐야 하는 지점)
    """
    if not record.affected:
        # 버전을 축으로 쓰겠다면서 범위를 안 적었습니다. 레코드가 덜 쓰인 것이지
        # "아무 버전에나 해당한다"는 뜻이 아니므로 통과시키지 않습니다.
        why = f"{record.id}: 버전을 판정 축으로 쓰는데 affected가 비어 있습니다"
        return VersionMatch.UNKNOWN, [why], [why]

    best = VersionMatch.NOT_AFFECTED
    notes: list[str] = []
    unresolved: list[str] = []

    for aff in record.affected:
        installed = env.components.get(aff.component)
        state = version_state(installed, aff.versions, aff.scheme)
        shown = f"{aff.component} {installed} ({aff.versions})"

        if state is VersionMatch.AFFECTED:
            notes.append(f"{shown} — 영향 범위 안")
            return VersionMatch.AFFECTED, notes, unresolved

        if state is VersionMatch.UNKNOWN:
            if installed is None:
                why = f"{aff.component} 버전이 수집되지 않았습니다"
            elif aff.scheme not in ("pep440", "exact"):
                why = f"{record.id}: {aff.scheme} 버전 체계는 아직 비교하지 못합니다"
            else:
                why = (
                    f"{aff.component} 버전이나 범위를 읽지 못했습니다: "
                    f"{installed!r} / {aff.versions!r}"
                )
            notes.append(why)
            unresolved.append(why)
            best = VersionMatch.UNKNOWN
        else:
            notes.append(f"{shown} — 영향 범위 밖")

    return best, notes, unresolved


def match(record: IssueRecord, env: Environment, masks: list[Mask]) -> Evidence | None:
    """레코드 하나를 환경과 대조합니다. 축이 하나도 안 걸리면 None.

    축으로 쓰지 않는 것은 계산하지도, 근거에 싣지도 않습니다.
    Xid 79처럼 버전과 무관한 레코드는 드라이버가 죽어 버전을 못 읽어도 영향받지 않습니다.
    """
    axes = record.decided_by
    notes: list[str] = []
    unresolved: list[str] = []
    satisfied: set[Axis] = set()

    hits: list[str] = []
    if Axis.SIGNATURE in axes:
        hits = _signature_hits(record, env, masks)
        if hits:
            satisfied.add(Axis.SIGNATURE)
            notes += [f"시그니처 일치: {h}" for h in hits]
        else:
            notes.append("시그니처 일치: 없음")

    version = VersionMatch.AFFECTED
    if Axis.VERSION in axes:
        version, vnotes, unresolved = _version_verdict(record, env)
        notes += vnotes
        if version is VersionMatch.AFFECTED:
            satisfied.add(Axis.VERSION)

    # 축이 하나도 안 걸리면 이 레코드는 아무 관련이 없습니다.
    # 버전을 확인하지 못한 것만으로는 레코드를 끌어오지 않습니다. 그랬다가는
    # 그 구성 요소를 적은 레코드가 전부 Possible이 되어 결과가 쓸모없어집니다.
    if not satisfied:
        return None

    return Evidence(
        record_id=record.id,
        axes=axes,
        signature_hits=hits,
        version=version,
        notes=notes,
        unresolved=unresolved,
    )


def judge(
    records: list[IssueRecord], env: Environment, masks: list[Mask] | None = None
) -> Judgement:
    """전체 레코드를 대조해 Known / Possible / Unknown을 냅니다.

    - Known: 레코드가 선언한 축을 **전부** 만족하고, 검증된 레코드다.
    - Possible: 걸리기는 하는데 축이 하나라도 빈다. 또는 아직 검증되지 않은 레코드다.
    - Unknown: 걸리는 레코드가 없다.

    버전을 확인하지 못한 경우(UNKNOWN)는 Possible까지만 갑니다.
    왜 거기서 멈췄는지는 warnings에 담아 같이 돌려줍니다.
    """
    masks = masks or []
    evidence = [e for e in (match(r, env, masks) for r in records) if e is not None]
    by_id = {r.id: r for r in records}

    known = [
        e
        for e in evidence
        if _all_axes_met(e) and by_id[e.record_id].status is Status.VERIFIED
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


def _all_axes_met(e: Evidence) -> bool:
    if Axis.SIGNATURE in e.axes and not e.signature_hits:
        return False
    if Axis.VERSION in e.axes and e.version is not VersionMatch.AFFECTED:
        return False
    return True
