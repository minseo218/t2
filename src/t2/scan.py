"""점검. 장애가 나기 전에 "이 환경이 지금 걸리는 게 있나"를 봅니다.

판정과 같은 레코드, 같은 규칙을 씁니다. 규칙은 한 줄입니다 —
**보이면 본다. 못 보면, 아무 때나 읽히는 건 요구하고 사건이 나야 생기는 건 요구하지 않는다.**

`judge`를 그대로 쓰면 안 됩니다. 로그가 없는 환경을 judge에 넣으면 시그니처 축이
"못 봤다"가 되어 판정 보류가 나고, **아직 나지도 않은 장애의 로그를 내놓으라고 합니다.**

그렇다고 **로그가 있는데 안 보는 것도 틀렸습니다.** 새벽에 찍히고 아무도 못 본 장애를
아침 점검이 잡아내는 게 이 모드에서 제일 값어치 있는 쓰임입니다. 요구하지 않는 것과
보지 않는 것은 다릅니다.

여기도 LLM을 부르지 않습니다 (tests/test_judge_has_no_llm.py가 검사합니다).
"""

from __future__ import annotations

from .judge import _metric_axis, _signature_axis, _version_axis
from .models import (
    Affected,
    Applies,
    Axis,
    AxisState,
    Change,
    Environment,
    Finding,
    IssueRecord,
    Mask,
    ScanDiff,
    ScanResult,
    Upgrade,
    VersionMatch,
)
from .versions import upper_bounds, version_state


def _watch(record: IssueRecord) -> list[str]:
    """증상이 나면 무엇이 보이는지. 조건부 레코드에 "뭘 보고 있어야 하나"를 답합니다.

    **세 묶음을 다 말합니다.** `signatures`(하나라도)만 보던 때는 `all` 과 `none`
    으로만 쓰인 레코드가 "볼 게 없다"고 나왔습니다 — Xid 48 분기 레코드가 그
    모양이라, 정작 Xid 48 을 봐야 한다는 말을 못 했습니다.

    반복 횟수와 제외 조건도 적습니다. "이게 보이면 이 레코드"라고만 하고 "단
    세 번 이상" 이나 "단 저게 같이 보이면 아님" 을 빼면, 보고 있어도 틀립니다.
    """

    def one(sig) -> str:
        times = f" ({sig.times}번 이상)" if sig.times > 1 else ""
        return f"{sig.source}: {sig.pattern}{times}"

    out = [one(sig) for sig in record.all_of]
    if record.signatures:
        shown = [one(sig) for sig in record.signatures]
        out += shown if len(shown) == 1 else [f"{s}  (이 중 하나)" for s in shown]
    out += [f"{one(sig)}  ← 이게 보이면 **아닙니다**" for sig in record.none_of]
    return out


def _matched(record: IssueRecord, env: Environment) -> list[Affected]:
    """영향 범위 안으로 확인된 항목만. 무엇을 올리면 해소되는지 세는 데 씁니다."""
    return [
        a
        for a in record.affected
        if version_state(env.components.get(a.component), a.versions, a.scheme)
        is VersionMatch.AFFECTED
    ]


def _look(
    record: IssueRecord,
    env: Environment,
    axis: Axis,
    masks: list[Mask],
    freshness: dict[str, str],
) -> tuple[AxisState, list[str], list[str], list[str]]:
    """축 하나를 봅니다. (상태, 근거 줄, 수집 안 된 것, 레코드·도구 문제)

    판정과 **같은 함수**를 씁니다. 점검이라고 다르게 보지 않습니다.
    """
    if axis is Axis.SIGNATURE:
        state, _, notes, needs, problems, _seen, _devices = _signature_axis(
            record, env, masks, freshness
        )
        return state, notes, needs, problems
    if axis is Axis.VERSION:
        state, _, notes, needs, problems = _version_axis(record, env)
        return state, notes, needs, problems
    if axis is Axis.METRIC:
        return _metric_axis(record, env, freshness)
    raise NotImplementedError(f"보는 법이 없는 축입니다: {axis}")


def scan(
    records: list[IssueRecord],
    env: Environment,
    masks: list[Mask] | None = None,
    freshness: dict[str, str] | None = None,
    axes: frozenset[Axis] | None = None,
) -> ScanResult:
    """환경 하나를 레코드 전부와 대조해 "지금 걸리는 것" 목록을 냅니다.

    - 해당: 볼 수 있는 축을 다 봤고 다 맞았고, 남은 축이 없다.
    - 조건부: 상시 축은 맞는데 사건 축이 안 보인다. 증상이 나면 이 레코드다.
    - 확인 못 함: 상시 축을 못 봤다. 수집하면 풀린다.
    - 범위 밖이면 목록에 넣지 않습니다. 매일 도는 점검에 "아닌 것"까지 실으면 안 읽힙니다.

    `axes`를 주면 그 축만 봅니다. 부른 쪽이 "나는 이것밖에 안 줬다"고 말하는 경우입니다
    (`--target 이름=버전`). 안 준 걸 요구하면 잡음입니다.
    """
    masks = masks or []
    freshness = freshness or {}
    findings: list[Finding] = []
    problems: list[str] = []
    checked = 0

    for record in records:
        if record.withdrawn:
            continue  # 철회된 레코드. 지우지는 않지만 새 점검에 쓰지 않습니다.

        states: dict[Axis, AxisState] = {}
        pending: list[Axis] = []
        notes: list[str] = []
        needs: list[str] = []

        for axis in record.decided_by:
            if axes is not None and axis not in axes:
                pending.append(axis)  # 부른 쪽이 안 준 축. 요구하지 않습니다.
                continue
            state, lines, missing, broken = _look(record, env, axis, masks, freshness)
            if not axis.standing and state is not AxisState.SATISFIED:
                # 사건 축은 맞았을 때만 의미가 있습니다. 로그에 없는 걸 요구하지 않고,
                # "조건부"로도 억지로 끌어오지 않습니다 — 그러면 모든 노드가 모든
                # 시그니처 레코드를 영원히 달고 다닙니다.
                pending.append(axis)
                continue
            states[axis] = state
            notes += lines
            needs += missing
            for why in broken:
                if why not in problems:
                    problems.append(why)

        if not states:
            continue  # 볼 수 있는 축이 하나도 없습니다. 할 말이 없습니다.
        checked += 1

        if AxisState.UNSATISFIED in states.values():
            continue  # 봤고, 안 맞습니다.

        if AxisState.UNKNOWN in states.values():
            applies = Applies.UNCHECKED
        elif pending:
            applies = Applies.CONDITIONAL
        else:
            applies = Applies.YES

        findings.append(
            Finding(
                record_id=record.id,
                title=record.title,
                applies=applies,
                status=record.status,
                severity=record.severity,
                pending=tuple(pending),
                watch=_watch(record) if Axis.SIGNATURE in pending else [],
                matched=_matched(record, env),
                notes=notes,
                needs=needs,
                workaround=record.workaround,
            )
        )

    order = {Applies.YES: 0, Applies.CONDITIONAL: 1, Applies.UNCHECKED: 2}
    findings.sort(key=lambda f: (order[f.applies], f.severity.rank, f.record_id))
    return ScanResult(findings=findings, checked=checked, problems=problems)


def upgrade_options(findings: list[Finding], env: Environment) -> list[Upgrade]:
    """지금 걸리는 것을 한 번에 가장 많이 해소하는 버전.

    새 판정 규칙이 아닙니다. **같은 비교를 후보 버전으로 다시 돌려볼 뿐입니다.**
    그래서 "올리면 해소됩니다"가 추측이 아니라 계산입니다.

    사람이 움직이는 단위는 레코드가 아니라 **조치**입니다. 20건짜리 목록은 피로지만
    "드라이버 올리세요"는 할 일입니다.
    """
    pairs: dict[str, list[tuple[str, Affected]]] = {}
    for f in findings:
        for a in f.matched:
            pairs.setdefault(a.component, []).append((f.record_id, a))

    out: list[Upgrade] = []
    for component, matched in sorted(pairs.items()):
        installed = env.components.get(component)
        if installed is None or len({rid for rid, _ in matched}) < 2:
            continue  # 한 건이면 레코드에 적힌 조치로 충분합니다

        candidates = sorted({c for _, a in matched for c in upper_bounds(a.versions, a.scheme)})
        best: Upgrade | None = None
        for candidate in candidates:
            resolved = {
                rid
                for rid, a in matched
                if version_state(candidate, a.versions, a.scheme) is not VersionMatch.AFFECTED
            }
            if best is None or len(resolved) > best.resolves:
                best = Upgrade(
                    component=component,
                    installed=installed,
                    to=candidate,
                    resolves=len(resolved),
                    of=len({rid for rid, _ in matched}),
                )
        if best is not None and best.resolves:
            out.append(best)
    return out


def _by_id(change: Change) -> str:
    return change.record_id


def snapshot(result: ScanResult) -> dict[str, dict[str, str]]:
    """다음 점검과 비교하려고 남기는 것. 결과 전체가 아니라 비교에 필요한 만큼만."""
    return {
        f.record_id: {"applies": f.applies.value, "title": f.title} for f in result.findings
    }


def diff(previous: dict[str, dict[str, str]] | None, result: ScanResult) -> ScanDiff:
    """지난 점검과 뭐가 달라졌나.

    처음 실행이면(`previous`가 None) 전부 새로 걸린 것으로 봅니다. 숨기지 않습니다.
    """
    now = snapshot(result)
    if previous is None:
        return ScanDiff(
            appeared=[
                Change(record_id=rid, title=v["title"], after=Applies(v["applies"]))
                for rid, v in sorted(now.items())
            ],
            first_run=True,
        )

    appeared, changed, gone = [], [], []
    for rid, v in now.items():
        after = Applies(v["applies"])
        if rid not in previous:
            appeared.append(Change(record_id=rid, title=v["title"], after=after))
            continue
        before = Applies(previous[rid]["applies"])
        if before is not after:
            changed.append(Change(record_id=rid, title=v["title"], before=before, after=after))

    for rid, v in previous.items():
        if rid not in now:
            gone.append(
                Change(record_id=rid, title=v.get("title", rid), before=Applies(v["applies"]))
            )

    # 출력이 매번 같은 순서여야 어제 것과 눈으로 비교가 됩니다
    return ScanDiff(
        appeared=sorted(appeared, key=_by_id),
        changed=sorted(changed, key=_by_id),
        gone=sorted(gone, key=_by_id),
    )
