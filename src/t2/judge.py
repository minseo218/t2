"""판정. 규칙만 씁니다.

이 모듈은 LLM을 부르지 않습니다. 같은 입력이면 언제나 같은 결과가 나와야 하고,
왜 그렇게 판정했는지를 사람이 그대로 따라갈 수 있어야 합니다.
CI에 이 규칙을 강제하는 검사가 있습니다 (tests/test_judge_has_no_llm.py).

엔진은 분야를 모릅니다. 무엇을 가릴지는 팩이, 어떤 축으로 판정할지는 레코드가 정합니다.

그리고 **못 본 것을 안 맞았다고 말하지 않습니다.** 판정에 필요한 정보가 없으면
추측하지 말고 판정을 보류하고 무엇이 필요한지 알립니다.
"""

from __future__ import annotations

import re
from dataclasses import replace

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
    Signature,
    Status,
    Verdict,
    VersionMatch,
)
from .normalize import normalize
from .versions import SCHEMES, spec_is_readable, version_state


def _unreadable_spec(spec: str | None, scheme: str) -> bool:
    return spec is not None and not spec_is_readable(spec, scheme)


def _matches(sig: Signature, cleaned: dict) -> list[str] | None:
    """걸린 **원본 줄**들. 로그를 아예 안 받았으면 None — "안 맞았다"가 아니라 "못 봤다"입니다.

    대조는 가린 형태로 하고 **보고는 원래 값으로** 합니다. 마스크는 비교를 되게
    하려고 가리는 것이지 정보를 버리려는 게 아닙니다. GPU가 여덟 장 꽂힌 서버에서
    "Xid 94가 났다"만으로는 아무것도 못 합니다 — **어느 카드인지**가 있어야 합니다.
    """
    if sig.source not in cleaned:
        return None
    return [raw for masked, raw in cleaned[sig.source][0] if sig.pattern in masked]


def _hit(sig: Signature, cleaned: dict) -> bool | None:
    """맞았나. `times`가 2 이상이면 그만큼 나와야 맞은 것입니다."""
    found = _matches(sig, cleaned)
    return None if found is None else len(found) >= sig.times


def _when(sig: Signature, cleaned: dict, env: Environment, freshness: dict | None = None) -> str:
    """언제 뜬 로그인지. **묵었으면 묵었다고 말합니다.**

    로그는 지표와 다릅니다. 지표가 묵으면 "지금 그렇다"를 말 못 하니 안 씁니다.
    로그 한 줄은 **일어난 일의 기록**이라 묵어도 사실입니다 — 지우면 안 됩니다.

    그렇다고 그냥 두면, 30시간 전에 난 Xid 가 "방금 난 장애"의 답으로 나옵니다.
    버리지는 않되 **눈에 띄게** 합니다. 그리고 그만큼 **그 뒤에 난 일은 못 본
    것**이라는 뜻이기도 합니다.
    """
    when = cleaned[sig.source][1] or env.collected_at
    seen = f" ({sig.source} {fresh.label(when)} 기준)" if when else f" ({sig.source})"
    if when and fresh.stale(when, env.collected_at, (freshness or {}).get(sig.source)):
        seconds = fresh.age_seconds(when, env.collected_at)
        ago = fresh.describe(seconds) if seconds is not None else "오래"
        seen += f" ⚠ 묵었습니다 ({ago}). 그 뒤에 난 일은 못 봤습니다"
    if sig.times > 1:
        n = len(_matches(sig, cleaned) or [])
        seen = f" ({n}번, {sig.times}번 이상 필요)" + seen
    return seen


Masked = dict[str, tuple[list[tuple[str, str]], "str | None"]]


def masked(env: Environment, masks: list[Mask]) -> Masked:
    """관측한 글을 **가린 모양으로** 한 번 만들어 둡니다. {소스: (줄들, 시각)}

    줄마다 (가린 것, 원본) 짝입니다. 대조는 가린 것으로 하고 보고는 원본으로
    합니다.

    같은 소스를 여러 번 수집할 수 있습니다(dmesg 를 나눠 떠오거나 이어붙이거나).
    사전으로 뭉개면 **마지막 덩어리만** 보고 앞엣것을 놓칩니다.

    **레코드와 무관합니다.** 가리는 건 마스크와 소스만 보고 하는 일이라, 레코드
    907건을 대조하면서 같은 줄을 907번 다시 가릴 이유가 없습니다. 한 번 만들어
    `judge()` 가 돌려씁니다 — 줄 하나에 `re.sub` 가 11000번에서 16번이 됩니다.
    """
    out: Masked = {}
    for obs in env.observations:
        lines = [
            (normalize(line, masks, obs.source), line.strip())
            for line in obs.text.splitlines()
        ]
        before, at = out.get(obs.source, ([], None))
        out[obs.source] = (before + lines, obs.at or at)  # 가장 최근 시각을 씁니다
    return out


def _signature_axis(
    record: IssueRecord,
    env: Environment,
    masks: list[Mask],
    freshness: dict | None = None,
    cleaned: Masked | None = None,
) -> tuple[AxisState, list[str], list[str], list[str], list[str], list[str]]:
    """(상태, 걸린 시그니처, 근거 줄, 필요한데 없는 것, 레코드 문제, **걸린 원본 줄**)

    세 묶음을 봅니다. **어느 쪽인지는 레코드가 고릅니다** — 엔진이 정하지 않습니다.

        signatures  하나라도 보이면        (OR)  같은 장애의 여러 모습
        all         전부 보여야            (AND) 복합 조건
        none        하나라도 보이면 아님   (NOT) 오탐 거르기

    셋을 같이 적으면 전부 만족해야 축이 만족입니다.
    그리고 못 본 것을 안 맞았다고 하지 않습니다. 로그를 안 받았으면 "모름"입니다.
    """
    if cleaned is None:
        cleaned = masked(env, masks)

    if not (record.signatures or record.all_of):
        why = f"{record.id}: 시그니처를 판정 축으로 쓰는데 맞춰볼 시그니처가 없습니다"
        return AxisState.UNKNOWN, [], [why], [], [why], []

    hits: list[str] = []
    notes: list[str] = []
    needs: list[str] = []
    observed: list[str] = []
    unseen = False

    def missed(sig: Signature, why: str) -> None:
        nonlocal unseen
        notes.append(why)
        need = f"{sig.source} 로그가 수집되지 않았습니다"
        if need not in needs:
            needs.append(need)
        unseen = True

    SHOW = 5
    """근거에 싣는 원본 줄 수. 넘으면 몇 개 더 있는지 적습니다 — 조용히 자르지 않습니다."""

    def keep(sig: Signature) -> None:
        found = [raw for raw in (_matches(sig, cleaned) or []) if raw and raw not in observed]
        observed.extend(found[:SHOW])
        if len(found) > SHOW:
            observed.append(f"… 같은 시그니처 {len(found) - SHOW}줄 더")

    # none 먼저. 하나라도 보이면 이 레코드가 아니라서 더 볼 필요가 없습니다.
    for sig in record.none_of:
        seen = _hit(sig, cleaned)
        if seen:
            notes.append(f"제외 시그니처가 보입니다: {sig.pattern}{_when(sig, cleaned, env, freshness)}")
            keep(sig)
            return AxisState.UNSATISFIED, [], notes, [], [], observed
        if seen is None:
            missed(sig, f"{sig.source} 로그가 없어 제외 조건을 확인하지 못했습니다")

    # all. 하나라도 "봤는데 없으면" 그걸로 끝입니다.
    for sig in record.all_of:
        seen = _hit(sig, cleaned)
        if seen:
            hits.append(sig.pattern)
            notes.append(f"시그니처 일치(필수): {sig.pattern}{_when(sig, cleaned, env, freshness)}")
            keep(sig)
        elif seen is None:
            missed(sig, f"{sig.source} 로그가 수집되지 않았습니다")
        else:
            notes.append(f"시그니처 없음(필수): {sig.pattern}")
            return AxisState.UNSATISFIED, hits, notes, [], [], observed

    # signatures. 하나라도 보이면 됩니다.
    if record.signatures:
        found = [sig for sig in record.signatures if _hit(sig, cleaned)]
        if found:
            for sig in found:
                hits.append(sig.pattern)
                notes.append(f"시그니처 일치: {sig.pattern}{_when(sig, cleaned, env, freshness)}")
                keep(sig)
        else:
            sources = {sig.source for sig in record.signatures}
            absent = sorted(s for s in sources if s not in cleaned)
            if len(absent) == len(sources):
                for sig in record.signatures:
                    missed(sig, f"{sig.source} 로그가 수집되지 않았습니다")
            else:
                short = [
                    f"{sig.pattern} — {len(_matches(sig, cleaned) or [])}번"
                    f" ({sig.times}번 이상 필요)"
                    for sig in record.signatures
                    if sig.times > 1 and sig.source in cleaned
                ]
                notes += short or ["시그니처 일치: 없음"]
                return AxisState.UNSATISFIED, hits, notes, [], [], observed

    if unseen:
        return AxisState.UNKNOWN, hits, notes, needs, [], observed
    return AxisState.SATISFIED, hits, notes, [], [], observed


def _version_axis(
    record: IssueRecord, env: Environment
) -> tuple[AxisState, VersionMatch, list[str], list[str], list[str]]:
    """(상태, 버전 대조 결과, 근거 줄, 수집되지 않은 것, 레코드·도구 문제)

    하나라도 영향 범위 안이면 만족입니다.
    아니면 확인 못 한 게 하나라도 있는 한 못 봤다고 하고, 전부 읽었을 때만 안 맞았다고 합니다.
    """
    if not record.affected and not record.affected_all:
        # 버전을 축으로 쓰겠다면서 범위를 안 적었습니다. 레코드가 덜 쓰인 것이지
        # "아무 버전에나 해당한다"는 뜻이 아니므로 통과시키지 않습니다.
        why = f"{record.id}: 버전을 판정 축으로 쓰는데 affected가 비어 있습니다"
        return AxisState.UNKNOWN, VersionMatch.UNKNOWN, [why], [], [why]

    best = VersionMatch.NOT_AFFECTED
    notes: list[str] = []
    needs: list[str] = []
    problems: list[str] = []

    def instead_of(aff) -> bool:
        """이 칸 **대신** 깔리는 것이 이미 수집됐나.

        레코드가 `alternative_to` 로 말해 줄 때만 봅니다. 넓게 잡으면
        드라이버와 CUDA 처럼 둘 다 있어야 하는 레코드에서 한쪽을 조용히 건너뜁니다.
        """
        other = aff.alternative_to
        return bool(other) and env.components.get(other) is not None

    # affected_all 은 **전부** 맞아야 합니다. 구성 요소 둘이 맞물려야 문제가 되는
    # 것들이 있습니다 — CUDA 12.x 이면서 드라이버가 525 미만일 때처럼. 하나만
    # 보면 아무 말도 못 하고, OR 로 적으면 멀쩡한 장비가 전부 걸립니다.
    for aff in record.affected_all:
        installed = env.components.get(aff.component)

        # "저쪽과 같아야 한다" 는 범위가 아니라 **둘을 견주는 것**입니다.
        if aff.differs_from:
            other = env.components.get(aff.differs_from)
            if installed is None or other is None:
                # **하나라도 못 보면 나머지가 맞아도 모르는 것입니다.**
                # 여기서 이어 가면 아래 "affected_all 은 다 맞았다" 로 떨어져서,
                # Fabric Manager 가 아예 없는 장비에 "FM 버전이 다릅니다" 가
                # 뜹니다. NVSwitch 없는 장비에는 FM 이 없습니다.
                missing = aff.component if installed is None else aff.differs_from
                why = f"{missing} 버전이 수집되지 않았습니다"
                needs.append(why)
                notes.append(why)
                return AxisState.UNKNOWN, VersionMatch.UNKNOWN, notes, needs, problems
            if installed == other:
                notes.append(
                    f"{aff.component} {installed} == {aff.differs_from} {other} — 같으므로 이 레코드가 아닙니다"
                )
                return AxisState.UNSATISFIED, VersionMatch.NOT_AFFECTED, notes, [], []
            notes.append(f"{aff.component} {installed} ≠ {aff.differs_from} {other} — 달라야 할 것이 아닙니다")
            best = VersionMatch.AFFECTED
            continue

        state = version_state(installed, aff.versions, aff.scheme)
        shown = f"{aff.component} {installed} ({aff.versions})"

        if state is VersionMatch.NOT_AFFECTED:
            notes.append(f"{shown} — 범위 밖이라 이 레코드가 아닙니다")
            return AxisState.UNSATISFIED, VersionMatch.NOT_AFFECTED, notes, [], []
        if state is VersionMatch.UNKNOWN:
            if installed is None and not instead_of(aff):
                why = f"{aff.component} 버전이 수집되지 않았습니다"
                needs.append(why)
            elif _unreadable_spec(aff.versions, aff.scheme):
                why = f"{record.id}: 버전 범위를 읽지 못했습니다 — {aff.versions!r}"
                problems.append(why)
            else:
                why = f"{aff.component} 버전을 읽지 못했습니다: {installed!r}"
                needs.append(why)
            notes.append(why)
            # 하나라도 못 보면 **나머지가 맞아도** 모르는 것입니다.
            return AxisState.UNKNOWN, VersionMatch.UNKNOWN, notes, needs, problems
        notes.append(f"{shown} — 영향 범위 안 (필수)")

    if record.affected_all and not record.affected:
        return AxisState.SATISFIED, VersionMatch.AFFECTED, notes, [], []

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
            if aff.scheme not in SCHEMES:
                why = f"{record.id}: {aff.scheme} 버전 체계는 아직 비교하지 못합니다"
                problems.append(why)
            elif installed is None:
                why = f"{aff.component} 버전이 수집되지 않았습니다"
                if instead_of(aff):
                    # 대신 깔리는 것이 수집됐습니다. 이 장비는 그쪽입니다.
                    notes.append(f"{aff.component} 은(는) 이 장비에 없습니다 ({aff.alternative_to} 쪽)")
                    continue
                needs.append(why)
            elif _unreadable_spec(aff.versions, aff.scheme):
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

    # 같은 지표가 GPU마다 옵니다. 하나만 남기면 **나머지 카드를 못 봅니다.**
    samples: dict[str, list] = {}
    for m in env.metrics:
        samples.setdefault(m.name, []).append(m)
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

        found = samples.get(check.name)
        if not found:
            why = f"{check.name} 지표가 수집되지 않았습니다"
            needs.append(why)
            notes.append(why)
            unknown = True
            continue

        met: list[str] = []
        clean = 0
        for sample in found:
            where = f"{sample.label} · " if sample.label else ""
            when = sample.at or env.collected_at
            if fresh.stale(when, env.collected_at, freshness.get(sample.source)):
                seconds = fresh.age_seconds(when, env.collected_at)
                ago = f" ({fresh.describe(seconds)})" if seconds is not None else ""
                why = (
                    f"{check.name} — 마지막 수집 {fresh.label(when)}{ago}. "
                    f"그 뒤는 모릅니다. {sample.source} 수집을 확인하세요"
                )
                if why not in needs:
                    needs.append(why)
                    notes.append(why)
                unknown = True
                continue

            shown = f"{check.name} {sample.value} ({check.condition})"
            if metric_state(sample.value, check.condition) is AxisState.SATISFIED:
                # 다른 카드도 걸릴 수 있으니 멈추지 않고 전부 모읍니다.
                met.append(f"{shown} — 조건 맞음 [{where}{fresh.label(when)}]")
            else:
                clean += 1

        if met:
            # **걸린 것만** 보여줍니다. 멀쩡한 카드까지 줄줄이 적으면 안 읽힙니다.
            notes += met
            if clean:
                notes.append(f"  (같은 지표 {len(found)}개 중 {len(met)}개가 걸렸습니다)")
            return AxisState.SATISFIED, notes, [], []
        if clean:
            notes.append(f"{check.name} ({check.condition}) — 조건에 맞는 것 없음 ({clean}개 확인)")

    if unknown:
        return AxisState.UNKNOWN, notes, needs, problems
    return AxisState.UNSATISFIED, notes, [], []


def gpu_models(env: Environment) -> list[str]:
    """환경이 말하는 하드웨어 모델명. `hardware`와 지표 라벨을 합칩니다.

    dcgm-exporter는 샘플마다 `modelName` 라벨을 답니다. 수집기가 hardware를
    안 채웠어도 지표가 있으면 모델을 압니다. 둘 다 없으면 빈 목록입니다.
    """
    found = list(env.hardware.values())
    for sample in env.metrics:
        name = sample.entity.get("modelName")
        if name and name not in found:
            found.append(name)
    return found


def _names(model: str, text: str) -> bool:
    """모델명 안에 이 이름이 **토막으로** 들어 있나.

    `A100`은 `NVIDIA A100-SXM4-40GB` 안에 있습니다. 그냥 부분 문자열로 보면
    `H200`이 `GH200`(Grace Hopper)에 걸립니다 — 다른 칩입니다. 앞뒤가 영숫자면
    다른 이름의 일부이므로 아닙니다.
    """
    return re.search(rf"(?<![0-9A-Za-z]){re.escape(model)}(?![0-9A-Za-z])", text, re.I) is not None


def model_note(record: IssueRecord, env: Environment) -> str | None:
    """레코드가 정의된 모델과 이 장비가 어긋나면 한 줄. 아니면 None.

    **판정을 바꾸지 않습니다.** 떨어뜨리지도 않습니다 — 시그니처가 찍혔다는 건
    그 일이 일어났다는 뜻이고, 어긋난 것은 환경 정보 쪽입니다.
    """
    if not record.models:
        return None
    here = gpu_models(env)
    if not here:
        return None
    if any(_names(m, text) for m in record.models for text in here):
        return None
    return (
        f"이 코드는 {', '.join(record.models)}에만 정의돼 있는데 "
        f"장비는 {', '.join(here)}입니다 — 로그 출처나 모델 정보를 확인하세요"
    )


def match(
    record: IssueRecord,
    env: Environment,
    masks: list[Mask],
    freshness: dict[str, str] | None = None,
    cleaned: Masked | None = None,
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
    observed: list[str] = []
    version = VersionMatch.AFFECTED

    if Axis.SIGNATURE in record.decided_by:
        state, hits, lines, missing, broken, seen = _signature_axis(
            record, env, masks, freshness, cleaned
        )
        states[Axis.SIGNATURE] = state
        notes += lines
        needs += missing
        problems += broken
        observed += seen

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

    mismatch = model_note(record, env)
    if mismatch:
        notes.append(mismatch)

    return Evidence(
        record_id=record.id,
        severity=record.severity,
        axes=record.decided_by,
        states=states,
        signature_hits=hits,
        observed=observed,
        version=version,
        notes=notes,
        needs=needs,
        problems=problems,
    ), problems


def stale_sources(env: Environment, freshness: dict[str, str]) -> list[str]:
    """수집이 멎은 소스. **레코드와 상관없이 환경만 보고** 셉니다.

    묵었다는 건 레코드의 성질이 아니라 수집기의 성질입니다. 레코드에 매달면
    두 가지가 어긋납니다. 같은 말이 걸린 레코드 수만큼 나오고, 더 나쁘게는
    **걸린 레코드가 하나도 없을 때 아무 말도 안 나옵니다.** 지표만 보는 레코드는
    값이 묵으면 축이 UNKNOWN 이 되어 후보에서 빠지거든요 — 모니터링이 멎은
    바로 그 순간에 "걸리는 레코드가 없습니다"가 나옵니다.

    허용치를 선언하지 않은 소스는 묵었다고 하지 않습니다. 모르는 것을
    "묵었다"로 바꾸는 것도 추측입니다(`freshness.stale`).
    """
    newest: dict[str, tuple[int, str]] = {}
    for source, at in [(o.source, o.at) for o in env.observations] + [
        (m.source, m.at) for m in env.metrics
    ]:
        when = at or env.collected_at
        age = fresh.age_seconds(when, env.collected_at)
        if age is None or when is None:
            continue
        if source not in newest or age < newest[source][0]:
            newest[source] = (age, when)

    out: list[str] = []
    for source in sorted(newest):
        age, when = newest[source]
        if fresh.stale(when, env.collected_at, freshness.get(source)):
            out.append(
                f"{source} — 마지막 수집 {fresh.label(when)} ({fresh.describe(age)}),"
                f" 허용치 {freshness[source]}. 그 뒤에 난 일은 못 봤습니다"
            )
    return out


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


def _acted(answers: list[Evidence], by_id: dict[str, IssueRecord]) -> list[Evidence]:
    """근거마다 **실제로 해야 하는 것**을 붙입니다.

    벤더 문서에 "Solo / Not Solo"로 갈리는 조치가 있습니다. Xid 45는 혼자 났으면
    Fabric Manager 재시작이고, 다른 Xid와 같이 났으면 그쪽을 따릅니다. 94·95는
    혼자 났을 때만 신고합니다. 레코드 하나로 둘 다 말할 수 없어서 `alone`이 있습니다.

    **혼자인지는 사건 축으로만 셉니다.** 버전만 보는 레코드는 "방금 난 일"이 아니라
    같이 걸렸어도 혼자가 아니게 만들지 않습니다.
    """
    solo = len(answers) == 1
    out: list[Evidence] = []
    for e in answers:
        record = by_id[e.record_id]
        chosen = record.alone if (solo and record.alone) else record.workaround
        out.append(replace(e, action=chosen))
    return out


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

    그리고 **수집이 멎었으면 판정이 무엇이든 같이 말합니다.** 묵은 지표 위에서
    "걸리는 레코드가 없습니다"는 거짓말에 가깝습니다.

    **버전만 보는 레코드는 답에 쓰지 않습니다.** 버전은 장애가 나든 말든 그대로라
    "방금 난 일"을 말해주지 못합니다. 그걸 섞으면 로그가 조용한 서버에서도
    "알려진 문제입니다"가 나옵니다. 걸린 건 `context`로 따로 돌려줍니다 — 숨기지는
    않습니다. 원인일 수도 있으니까요.
    """
    masks = masks or []
    freshness = freshness or {}
    # 수집이 멎었는지는 **레코드를 보기 전에** 정합니다. 판정이 무엇이든 같이 나갑니다.
    stale = stale_sources(env, freshness)
    # 철회된 레코드는 새 판정에 쓰지 않습니다. 지우지는 않습니다 — 과거 판정을
    # 설명해야 하니까요. 점검(`t2 scan`)은 이미 이렇게 하고 있었는데 판정만
    # 안 하고 있었습니다. 벤더가 공지를 철회하면 **없는 문제를 보고**하게 됩니다.
    records = [r for r in records if not r.withdrawn]
    # 가린 글은 레코드와 무관합니다. 한 번 만들어 전부에 돌려씁니다.
    cleaned = masked(env, masks)
    looked = [match(r, env, masks, freshness, cleaned) for r in records]
    evidence = [e for e, _ in looked if e is not None]
    by_id = {r.id: r for r in records}

    # 급한 것을 위로. 심각도는 **레코드가 선언**하고 엔진은 순서만 매깁니다.
    # 판정은 안 바뀝니다 — 걸린 건 다 나오고 순서만 정합니다.
    evidence.sort(key=lambda e: (e.severity.rank, e.record_id))
    answers = _acted([e for e in evidence if any(a.symptom for a in e.axes)], by_id)
    context = [
        replace(e, action=by_id[e.record_id].workaround)
        for e in evidence
        if not any(a.symptom for a in e.axes)
    ]
    verified = [e for e in answers if by_id[e.record_id].status is Status.VERIFIED]

    known = [e for e in verified if _all_met(e)]
    problems: list[str] = []
    for _, broken in looked:  # 후보에서 빠진 레코드의 문제도 알립니다
        for why in broken:
            if why not in problems:
                problems.append(why)

    if known:
        return Judgement(Verdict.KNOWN, known, context, problems=problems, stale=stale)

    blocked = [e for e in verified if _blocked_only_by_missing_info(e)]
    if blocked:
        needs: list[str] = []
        for e in blocked:
            for why in e.needs:
                if why not in needs:
                    needs.append(why)
        return Judgement(
            Verdict.INCOMPLETE, blocked, context, needs=needs, problems=problems, stale=stale
        )

    if answers:
        return Judgement(Verdict.POSSIBLE, answers, context, problems=problems, stale=stale)

    return Judgement(Verdict.UNKNOWN, [], context, problems=problems, stale=stale)
