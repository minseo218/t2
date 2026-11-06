"""판정. 규칙만 씁니다.

이 모듈은 LLM을 부르지 않습니다. 같은 입력이면 언제나 같은 결과가 나와야 하고,
왜 그렇게 판정했는지를 사람이 그대로 따라갈 수 있어야 합니다.
CI에 이 규칙을 강제하는 검사가 있습니다 (tests/test_judge_has_no_llm.py).

엔진은 분야를 모릅니다. 무엇을 가릴지는 팩이, 어떤 축으로 판정할지는 레코드가 정합니다.

그리고 **못 본 것을 안 맞았다고 말하지 않습니다.** 판정에 필요한 정보가 없으면
추측하지 말고 판정을 보류하고 무엇이 필요한지 알립니다.
"""

from __future__ import annotations

from . import freshness as fresh
from .metrics import condition_is_readable, metric_state
from .models import (
    Axis,
    AxisState,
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
from .versions import spec_is_readable, version_state


def _unreadable_spec(spec: str | None) -> bool:
    return spec is not None and not spec_is_readable(spec)


def _signature_axis(
    record: IssueRecord, env: Environment, masks: list[Mask]
) -> tuple[AxisState, list[str], list[str], list[str]]:
    """(상태, 걸린 시그니처, 근거 줄, 필요한데 없는 것)

    로그를 아예 안 받았으면 "안 맞았다"가 아니라 "못 봤다"입니다.
    """
    cleaned = {obs.source: (normalize(obs.text, masks), obs.at) for obs in env.observations}
    hits = [
        sig
        for sig in record.signatures
        if sig.source in cleaned and sig.pattern in cleaned[sig.source][0]
    ]
    if hits:
        notes = []
        for sig in hits:
            when = cleaned[sig.source][1] or env.collected_at
            seen = f" ({sig.source} {fresh.label(when)} 기준)" if when else f" ({sig.source})"
            notes.append(f"시그니처 일치: {sig.pattern}{seen}")
        return AxisState.SATISFIED, [sig.pattern for sig in hits], notes, []

    sources = {sig.source for sig in record.signatures}
    missing = sorted(s for s in sources if s not in cleaned)
    if sources and len(missing) == len(sources):
        needs = [f"{s} 로그가 수집되지 않았습니다" for s in missing]
        return AxisState.UNKNOWN, [], list(needs), needs

    return AxisState.UNSATISFIED, [], ["시그니처 일치: 없음"], []


def _version_axis(
    record: IssueRecord, env: Environment
) -> tuple[AxisState, VersionMatch, list[str], list[str], list[str]]:
    """(상태, 버전 대조 결과, 근거 줄, 수집되지 않은 것, 레코드·도구 문제)

    하나라도 영향 범위 안이면 만족입니다.
    아니면 확인 못 한 게 하나라도 있는 한 못 봤다고 하고, 전부 읽었을 때만 안 맞았다고 합니다.
    """
    if not record.affected:
        # 버전을 축으로 쓰겠다면서 범위를 안 적었습니다. 레코드가 덜 쓰인 것이지
        # "아무 버전에나 해당한다"는 뜻이 아니므로 통과시키지 않습니다.
        why = f"{record.id}: 버전을 판정 축으로 쓰는데 affected가 비어 있습니다"
        return AxisState.UNKNOWN, VersionMatch.UNKNOWN, [why], [], [why]

    best = VersionMatch.NOT_AFFECTED
    notes: list[str] = []
    needs: list[str] = []
    problems: list[str] = []

    for aff in record.affected:
        installed = env.components.get(aff.component)
        state = version_state(installed, aff.versions, aff.scheme)
        shown = f"{aff.component} {installed} ({aff.versions})"

        if state is VersionMatch.AFFECTED:
            notes.append(f"{shown} — 영향 범위 안")
            return AxisState.SATISFIED, VersionMatch.AFFECTED, notes, [], []

        if state is VersionMatch.UNKNOWN:
            # 더 수집하면 풀리는 것과, 레코드나 도구를 고쳐야 하는 것을 가릅니다.
            # 고쳐야 하는 것을 "더 주세요"라고 하면 사람이 할 수 있는 게 없습니다.
            if aff.scheme not in ("pep440", "exact"):
                why = f"{record.id}: {aff.scheme} 버전 체계는 아직 비교하지 못합니다"
                problems.append(why)
            elif installed is None:
                why = f"{aff.component} 버전이 수집되지 않았습니다"
                needs.append(why)
            elif _unreadable_spec(aff.versions):
                why = f"{record.id}: 버전 범위를 읽지 못했습니다 — {aff.versions!r}"
                problems.append(why)
            else:
                why = f"{aff.component} 버전을 읽지 못했습니다: {installed!r}"
                needs.append(why)
            notes.append(why)
            best = VersionMatch.UNKNOWN
        else:
            notes.append(f"{shown} — 영향 범위 밖")

    if best is VersionMatch.UNKNOWN:
        return AxisState.UNKNOWN, best, notes, needs, problems
    return AxisState.UNSATISFIED, best, notes, [], []


def _metric_axis(
    record: IssueRecord, env: Environment, freshness: dict[str, str]
) -> tuple[AxisState, list[str], list[str], list[str]]:
    """(상태, 근거 줄, 수집되지 않은 것, 레코드·도구 문제)

    **묵은 값은 "아니다"가 아니라 "모른다"입니다.** 모니터링이 3시간 전에 멈췄는데
    그때 0이었다고 지금 0이라고 말하지 않습니다. 대신 **언제가 마지막인지** 알려줍니다.
    그래야 받는 사람이 수집기가 아니라 모니터링 쪽을 봅니다.
    """
    if not record.metrics:
        why = f"{record.id}: 지표를 판정 축으로 쓰는데 metrics가 비어 있습니다"
        return AxisState.UNKNOWN, [why], [], [why]

    samples = {m.name: m for m in env.metrics}
    notes: list[str] = []
    needs: list[str] = []
    problems: list[str] = []
    unknown = False

    for check in record.metrics:
        if not condition_is_readable(check.condition):
            why = f"{record.id}: 수치 조건을 읽지 못했습니다 — {check.condition!r}"
            problems.append(why)
            notes.append(why)
            unknown = True
            continue

        sample = samples.get(check.name)
        if sample is None:
            why = f"{check.name} 지표가 수집되지 않았습니다"
            needs.append(why)
            notes.append(why)
            unknown = True
            continue

        when = sample.at or env.collected_at
        if fresh.stale(when, env.collected_at, freshness.get(sample.source)):
            seconds = fresh.age_seconds(when, env.collected_at)
            ago = f" ({fresh.describe(seconds)})" if seconds is not None else ""
            why = (
                f"{check.name} — 마지막 수집 {fresh.label(when)}{ago}. "
                f"그 뒤는 모릅니다. {sample.source} 수집을 확인하세요"
            )
            needs.append(why)
            notes.append(why)
            unknown = True
            continue

        shown = f"{check.name} {sample.value} ({check.condition})"
        state = metric_state(sample.value, check.condition)
        if state is AxisState.SATISFIED:
            notes.append(f"{shown} — 조건 맞음 [{fresh.label(when)}]")
            return AxisState.SATISFIED, notes, [], []
        notes.append(f"{shown} — 조건 안 맞음")

    if unknown:
        return AxisState.UNKNOWN, notes, needs, problems
    return AxisState.UNSATISFIED, notes, [], []


def match(
    record: IssueRecord,
    env: Environment,
    masks: list[Mask],
    freshness: dict[str, str] | None = None,
) -> Evidence | None:
    """레코드 하나를 환경과 대조합니다. 축이 하나도 안 걸리면 None.

    축으로 쓰지 않는 것은 계산하지도, 근거에 싣지도 않습니다.
    Xid 79처럼 버전과 무관한 레코드는 드라이버가 죽어 버전을 못 읽어도 영향받지 않습니다.
    """
    states: dict[Axis, AxisState] = {}
    notes: list[str] = []
    needs: list[str] = []
    problems: list[str] = []
    hits: list[str] = []
    version = VersionMatch.AFFECTED

    if Axis.SIGNATURE in record.decided_by:
        state, hits, lines, missing = _signature_axis(record, env, masks)
        states[Axis.SIGNATURE] = state
        notes += lines
        needs += missing

    if Axis.VERSION in record.decided_by:
        state, version, lines, missing, broken = _version_axis(record, env)
        states[Axis.VERSION] = state
        notes += lines
        needs += missing
        problems += broken

    if Axis.METRIC in record.decided_by:
        state, lines, missing, broken = _metric_axis(record, env, freshness or {})
        states[Axis.METRIC] = state
        notes += lines
        needs += missing
        problems += broken

    # 축이 하나도 안 걸리면 이 레코드는 아무 관련이 없습니다.
    # 정보가 없다는 이유만으로는 레코드를 끌어오지 않습니다. 그랬다가는 수집되지 않은
    # 로그 하나 때문에 모든 레코드가 "정보를 더 달라"고 하게 됩니다.
    if AxisState.SATISFIED not in states.values():
        return None

    return Evidence(
        record_id=record.id,
        axes=record.decided_by,
        states=states,
        signature_hits=hits,
        version=version,
        notes=notes,
        needs=needs,
        problems=problems,
    )


def _all_met(e: Evidence) -> bool:
    return all(s is AxisState.SATISFIED for s in e.states.values())


def _blocked_only_by_missing_info(e: Evidence) -> bool:
    """못 본 것만 없으면 Known이었을 레코드인가.

    이게 참이면 추측해서 Possible을 내는 대신 정보를 요구합니다.
    안 맞은 축이 하나라도 있으면(UNSATISFIED) 그건 진짜 답이므로 요구하지 않습니다.
    """
    values = e.states.values()
    if not e.needs:
        return False  # 더 수집해도 안 풀리는 문제라면 요구하지 않습니다
    return AxisState.UNKNOWN in values and AxisState.UNSATISFIED not in values


def judge(
    records: list[IssueRecord],
    env: Environment,
    masks: list[Mask] | None = None,
    freshness: dict[str, str] | None = None,
) -> Judgement:
    """전체 레코드를 대조해 판정합니다.

    - Known: 선언한 축을 **전부** 봤고 전부 맞았고, 검증된 레코드다.
    - **Incomplete**: Known이 없고, 못 본 것만 없었으면 Known이었을 레코드가 있다.
      추측하지 않고 무엇이 필요한지 알립니다.
    - Possible: 걸리기는 하는데 안 맞은 축이 있거나, 아직 검증되지 않은 레코드다.
    - Unknown: 걸리는 레코드가 없다.
    """
    masks = masks or []
    evidence = [e for e in (match(r, env, masks, freshness) for r in records) if e is not None]
    by_id = {r.id: r for r in records}
    verified = [e for e in evidence if by_id[e.record_id].status is Status.VERIFIED]

    known = [e for e in verified if _all_met(e)]
    problems: list[str] = []
    for e in evidence:
        for why in e.problems:
            if why not in problems:
                problems.append(why)

    if known:
        return Judgement(verdict=Verdict.KNOWN, evidence=known, problems=problems)

    blocked = [e for e in verified if _blocked_only_by_missing_info(e)]
    if blocked:
        needs: list[str] = []
        for e in blocked:
            for why in e.needs:
                if why not in needs:
                    needs.append(why)
        return Judgement(
            verdict=Verdict.INCOMPLETE, evidence=blocked, needs=needs, problems=problems
        )

    if evidence:
        return Judgement(verdict=Verdict.POSSIBLE, evidence=evidence, problems=problems)

    return Judgement(verdict=Verdict.UNKNOWN, evidence=[], problems=problems)
