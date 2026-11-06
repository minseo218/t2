"""점검. 장애가 나기 전에 "이 환경이 지금 걸리는 게 있나"를 봅니다.

판정과 같은 레코드, 같은 규칙을 씁니다. 다른 것은 **볼 수 있는 축**뿐입니다.
점검 시점에는 아직 아무 일도 안 났으므로 로그에 흔적이 없습니다. 그래서 상시 축만 봅니다.

`judge`를 그대로 쓰면 안 됩니다. 로그가 없는 환경을 judge에 넣으면 시그니처 축이
"못 봤다"가 되어 판정 보류가 나고, **아직 나지도 않은 장애의 로그를 내놓으라고 합니다.**
그건 요구가 아니라 잡음입니다. 그래서 점검은 축을 먼저 거릅니다.

여기도 LLM을 부르지 않습니다 (tests/test_judge_has_no_llm.py가 검사합니다).
"""

from __future__ import annotations

from .judge import _version_axis
from .models import (
    Affected,
    Applies,
    Axis,
    AxisState,
    Change,
    Environment,
    Finding,
    IssueRecord,
    ScanDiff,
    ScanResult,
    Upgrade,
    VersionMatch,
)
from .versions import upper_bounds, version_state


def _watch(record: IssueRecord) -> list[str]:
    """증상이 나면 무엇이 보이는지. 조건부 레코드에 "뭘 보고 있어야 하나"를 답합니다."""
    return [f"{sig.source}: {sig.pattern}" for sig in record.signatures]


def _matched(record: IssueRecord, env: Environment) -> list[Affected]:
    """영향 범위 안으로 확인된 항목만. 무엇을 올리면 해소되는지 세는 데 씁니다."""
    return [
        a
        for a in record.affected
        if version_state(env.components.get(a.component), a.versions, a.scheme)
        is VersionMatch.AFFECTED
    ]


def _look(record: IssueRecord, env: Environment, axis: Axis):
    """상시 축 하나를 봅니다. (상태, 근거 줄, 수집 안 된 것, 레코드·도구 문제)

    축이 늘면 여기에 한 줄 붙습니다. 분야 지식은 여전히 레코드에 있습니다.
    """
    if axis is Axis.VERSION:
        state, _, notes, needs, problems = _version_axis(record, env)
        return state, notes, needs, problems
    raise NotImplementedError(f"상시 축인데 보는 법이 없습니다: {axis}")


def scan(records: list[IssueRecord], env: Environment) -> ScanResult:
    """환경 하나를 레코드 전부와 대조해 "지금 걸리는 것" 목록을 냅니다.

    - 해당: 상시 축을 다 봤고 다 맞았고, 사건 축이 없는 레코드다. 지금 영향 범위다.
    - 조건부: 상시 축은 맞는데 사건 축이 남았다. 증상이 나면 이 레코드다.
    - 확인 못 함: 상시 축을 못 봤다. 수집하면 풀린다.
    - 범위 밖이면 목록에 넣지 않습니다. 매일 도는 점검에 "아닌 것"까지 실으면 안 읽힙니다.
    """
    findings: list[Finding] = []
    problems: list[str] = []
    checked = 0

    for record in records:
        if record.withdrawn:
            continue  # 철회된 레코드. 지우지는 않지만 새 점검에 쓰지 않습니다.

        standing = tuple(a for a in record.decided_by if a.standing)
        if not standing:
            # 사건이 나야만 알 수 있는 레코드입니다. 점검으로는 할 말이 없습니다.
            # "확인 못 함"으로도 싣지 않습니다 — 영영 확인되지 않을 것을 매일 보고하게 됩니다.
            continue
        checked += 1

        states: dict[Axis, AxisState] = {}
        notes: list[str] = []
        needs: list[str] = []
        for axis in standing:
            state, lines, missing, broken = _look(record, env, axis)
            states[axis] = state
            notes += lines
            needs += missing
            for why in broken:
                if why not in problems:
                    problems.append(why)

        if AxisState.UNSATISFIED in states.values():
            continue  # 읽었고, 범위 밖입니다.

        pending = tuple(a for a in record.decided_by if not a.standing)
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
                pending=pending,
                watch=_watch(record) if pending else [],
                matched=_matched(record, env),
                notes=notes,
                needs=needs,
                workaround=record.workaround,
            )
        )

    order = {Applies.YES: 0, Applies.CONDITIONAL: 1, Applies.UNCHECKED: 2}
    findings.sort(key=lambda f: (order[f.applies], f.record_id))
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
