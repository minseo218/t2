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
    Applies,
    Axis,
    AxisState,
    Environment,
    Finding,
    IssueRecord,
    ScanResult,
)


def _watch(record: IssueRecord) -> list[str]:
    """증상이 나면 무엇이 보이는지. 조건부 레코드에 "뭘 보고 있어야 하나"를 답합니다."""
    return [f"{sig.source}: {sig.pattern}" for sig in record.signatures]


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
                notes=notes,
                needs=needs,
                workaround=record.workaround,
            )
        )

    order = {Applies.YES: 0, Applies.CONDITIONAL: 1, Applies.UNCHECKED: 2}
    findings.sort(key=lambda f: (order[f.applies], f.record_id))
    return ScanResult(findings=findings, checked=checked, problems=problems)
