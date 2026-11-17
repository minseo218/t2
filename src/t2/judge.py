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
    KnownWhen,
    Signature,
    Status,
    Verdict,
    VersionMatch,
)
from .normalize import normalize
from .versions import spec_is_readable, version_state


def _unreadable_spec(spec: str | None) -> bool:
    return spec is not None and not spec_is_readable(spec)


def _hit(sig: Signature, cleaned: dict) -> bool | None:
    """맞았나. 로그를 아예 안 받았으면 None — "안 맞았다"가 아니라 "못 봤다"입니다."""
    if sig.source not in cleaned:
        return None
    return sig.pattern in cleaned[sig.source][0]


def _when(sig: Signature, cleaned: dict, env: Environment) -> str:
    when = cleaned[sig.source][1] or env.collected_at
    return f" ({sig.source} {fresh.label(when)} 기준)" if when else f" ({sig.source})"


def _signature_axis(
    record: IssueRecord, env: Environment, masks: list[Mask]
) -> tuple[AxisState, list[str], list[str], list[str], list[str]]:
    """(상태, 걸린 시그니처, 근거 줄, 필요한데 없는 것, 레코드·도구 문제)

    세 묶음을 봅니다. **어느 쪽인지는 레코드가 고릅니다** — 엔진이 정하지 않습니다.

        signatures  하나라도 보이면        (OR)  같은 장애의 여러 모습
        all         전부 보여야            (AND) 복합 조건
        none        하나라도 보이면 아님   (NOT) 오탐 거르기

    셋을 같이 적으면 전부 만족해야 축이 만족입니다.
    그리고 못 본 것을 안 맞았다고 하지 않습니다. 로그를 안 받았으면 "모름"입니다.
    """
    cleaned = {obs.source: (normalize(obs.text, masks), obs.at) for obs in env.observations}

    if not (record.signatures or record.all_of):
        # none만 적으면 "무엇이 아닌지"만 말하므로 아무것도 집어내지 못합니다.
        why = f"{record.id}: 시그니처를 판정 축으로 쓰는데 맞춰볼 시그니처가 없습니다"
        return AxisState.UNKNOWN, [], [why], [], [why]

    hits: list[str] = []
    notes: list[str] = []
    needs: list[str] = []
    unseen = False

    def missed(sig: Signature, why: str) -> None:
        nonlocal unseen
        notes.append(why)
        need = f"{sig.source} 로그가 수집되지 않았습니다"
        if need not in needs:
            needs.append(need)
        unseen = True

    # none 먼저. 하나라도 보이면 이 레코드가 아니라서 더 볼 필요가 없습니다.
    for sig in record.none_of:
        seen = _hit(sig, cleaned)
        if seen:
            notes.append(f"제외 시그니처가 보입니다: {sig.pattern}{_when(sig, cleaned, env)}")
            return AxisState.UNSATISFIED, [], notes, [], []
        if seen is None:
            missed(sig, f"{sig.source} 로그가 없어 제외 조건을 확인하지 못했습니다")

    # all. 하나라도 "봤는데 없으면" 그걸로 끝입니다.
    for sig in record.all_of:
        seen = _hit(sig, cleaned)
        if seen:
            hits.append(sig.pattern)
            notes.append(f"시그니처 일치(필수): {sig.pattern}{_when(sig, cleaned, env)}")
        elif seen is None:
            missed(sig, f"{sig.source} 로그가 수집되지 않았습니다")
        else:
            notes.append(f"시그니처 없음(필수): {sig.pattern}")
            return AxisState.UNSATISFIED, hits, notes, [], []

    # signatures. 하나라도 보이면 됩니다.
    if record.signatures:
        found = [sig for sig in record.signatures if _hit(sig, cleaned)]
        if found:
            for sig in found:
                hits.append(sig.pattern)
                notes.append(f"시그니처 일치: {sig.pattern}{_when(sig, cleaned, env)}")
        else:
            sources = {sig.source for sig in record.signatures}
            absent = sorted(s for s in sources if s not in cleaned)
            if len(absent) == len(sources):
                for sig in record.signatures:
                    missed(sig, f"{sig.source} 로그가 수집되지 않았습니다")
            else:
                notes.append("시그니처 일치: 없음")
                return AxisState.UNSATISFIED, hits, notes, [], []

    if unseen:
        return AxisState.UNKNOWN, hits, notes, needs, []
    return AxisState.SATISFIED, hits, notes, [], []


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
                if why not in needs:
                    needs.append(why)
            elif _unreadable_spec(aff.versions):
                why = f"{record.id}: 버전 범위를 읽지 못했습니다 — {aff.versions!r}"
                problems.append(why)
            else:
                why = f"{aff.component} 버전을 읽지 못했습니다: {installed!r}"
                if why not in needs:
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

    samples: dict[str, list] = {}
    for sample in env.metrics:
        samples.setdefault(sample.name, []).append(sample)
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

        candidates = samples.get(check.name, [])
        if not candidates:
            why = f"{check.name} 지표가 수집되지 않았습니다"
            needs.append(why)
            notes.append(why)
            unknown = True
            continue

        fresh_samples = []
        stale_notes: list[str] = []
        for sample in candidates:
            when = sample.at or env.collected_at
            if fresh.stale(when, env.collected_at, freshness.get(sample.source)):
                seconds = fresh.age_seconds(when, env.collected_at)
                ago = f" ({fresh.describe(seconds)})" if seconds is not None else ""
                entity = _metric_entity(sample.entity)
                why = (
                    f"{check.name}{entity} — 마지막 수집 {fresh.label(when)}{ago}. "
                    f"그 뒤는 모릅니다. {sample.source} 수집을 확인하세요"
                )
                notes.append(why)
                stale_notes.append(why)
                continue
            fresh_samples.append((sample, when))

        if not fresh_samples:
            needs.extend(stale_notes or [f"{check.name}의 모든 샘플이 오래됐습니다"])
            unknown = True
            continue

        for sample, when in fresh_samples:
            entity = _metric_entity(sample.entity)
            shown = f"{check.name}{entity} {sample.value} ({check.condition})"
            state = metric_state(sample.value, check.condition)
            if state is AxisState.SATISFIED:
                notes.append(f"{shown} — 조건 맞음 [{fresh.label(when)}]")
                return AxisState.SATISFIED, notes, [], []
            notes.append(f"{shown} — 조건 안 맞음")

    if unknown:
        return AxisState.UNKNOWN, notes, needs, problems
    return AxisState.UNSATISFIED, notes, [], []


def _metric_entity(entity: dict[str, str]) -> str:
    if not entity:
        return ""
    preferred = ("gpu", "UUID", "pci_bus_id", "device", "pod", "namespace")
    selected = [(key, entity[key]) for key in preferred if key in entity]
    if not selected:
        selected = sorted(entity.items())[:3]
    return " [" + ", ".join(f"{key}={value}" for key, value in selected) + "]"


def match(
    record: IssueRecord,
    env: Environment,
    masks: list[Mask],
    freshness: dict[str, str] | None = None,
) -> tuple[Evidence | None, list[str]]:
    """레코드 하나를 환경과 대조합니다. (근거, 레코드·도구 문제)

    축이 하나도 안 걸리면 근거는 None입니다. **문제는 그래도 돌려줍니다** —
    잘못 쓰인 레코드가 후보에서 빠졌다는 이유로 조용히 사라지면 안 됩니다.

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
        state, hits, lines, missing, broken = _signature_axis(record, env, masks)
        states[Axis.SIGNATURE] = state
        notes += lines
        needs += missing
        problems += broken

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
    #
    # 다만 **실제로 걸린 시그니처가 하나라도 있으면** 관련 있는 레코드입니다.
    # all(AND)을 쓰면 "Xid 48은 봤는데 dcgm을 못 받은" 상태가 생기는데, 그건
    # 관련 없음이 아니라 한 줄만 더 받으면 답이 나오는 상태입니다.
    if AxisState.SATISFIED not in states.values() and not hits:
        return None, problems

    return Evidence(
        record_id=record.id,
        axes=record.decided_by,
        states=states,
        signature_hits=hits,
        version=version,
        notes=notes,
        needs=needs,
        problems=problems,
    ), problems


def _all_met(e: Evidence) -> bool:
    return all(s is AxisState.SATISFIED for s in e.states.values())


def _known_met(record: IssueRecord, evidence: Evidence) -> bool:
    """Pack이 명시한 Known 승격 기준을 적용합니다.

    이전 레코드(None)는 기존처럼 선언한 축을 모두 만족해야 합니다. `required`는 추가 증거
    스키마가 완성된 뒤 활성화하므로 지금은 signature만으로 Known으로 올리지 않습니다.
    """
    if record.known_when is None:
        return _all_met(evidence)
    if record.known_when is KnownWhen.SIGNATURE:
        return evidence.states.get(Axis.SIGNATURE) is AxisState.SATISFIED
    if record.known_when is KnownWhen.VERSION:
        return evidence.states.get(Axis.VERSION) is AxisState.SATISFIED
    if record.known_when is KnownWhen.METRIC:
        return evidence.states.get(Axis.METRIC) is AxisState.SATISFIED
    return False


def _can_be_known(record: IssueRecord) -> bool:
    """새 검증 메타데이터가 있으면 실제 사례 검증까지 통과해야 Known입니다.

    기존 Pack은 단계적 이행을 위해 verification이 없을 때 예전 status 규칙을 유지하며,
    `t2 kb validate --strict`가 이 레코드들을 이행 대상으로 표시합니다.
    """
    if record.status is not Status.VERIFIED:
        return False
    return record.verification is None or record.verification.rule_validated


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

    - Known: 검증된 레코드가 `known_when`에 선언한 확정 기준을 만족한다.
    - **Incomplete**: Known이 없고, 못 본 것만 없었으면 Known이었을 레코드가 있다.
      추측하지 않고 무엇이 필요한지 알립니다.
    - Possible: 걸리기는 하는데 안 맞은 축이 있거나, 아직 검증되지 않은 레코드다.
    - Unknown: 걸리는 레코드가 없다.
    """
    masks = masks or []
    # 철회된 레코드는 과거 결과 재현을 위해 보관하지만 새 판정에는 사용하지 않습니다.
    active = [r for r in records if not r.withdrawn and not r.duplicate_of]
    looked = [match(r, env, masks, freshness) for r in active]
    evidence = [e for e, _ in looked if e is not None]
    by_id = {r.id: r for r in active}
    verified = [e for e in evidence if _can_be_known(by_id[e.record_id])]

    known = [e for e in verified if _known_met(by_id[e.record_id], e)]
    problems: list[str] = []
    for _, broken in looked:  # 후보에서 빠진 레코드의 문제도 알립니다
        for why in broken:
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
