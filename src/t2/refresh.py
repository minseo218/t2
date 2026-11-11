"""받아 온 레코드를 **팩에 반영**합니다. 매일 도는 배치가 쓰는 쪽입니다.

표는 갱신됩니다. 새 CVE 가 나고, 코드가 늘고, 가끔 빠집니다. 사람이 안 보면
팩은 **조용히 낡습니다** — 아무 오류도 안 나면서요.

이 모듈이 하는 일은 셋입니다: 새로 생긴 것, 바뀐 것, 사라진 것.

**사라진 것을 지우지 않습니다.** `withdrawn` 에 날짜를 적습니다. 과거에 왜 그렇게
판정했는지 설명해야 하고, 판정과 점검은 철회된 레코드를 이미 건너뜁니다.

가장 위험한 것은 **받다 실패한 것을 "사라졌다"로 읽는 것**입니다. 네트워크가
끊긴 날 팩 전체가 철회될 수 있습니다. 그래서 **그 소스가 이번에 한 건이라도
실패했으면 철회를 아예 안 합니다.**
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from .ingest import Skipped
from .loader import load_record
from .models import IssueRecord


@dataclass
class Changes:
    """이번 실행에서 달라진 것."""

    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    withdrawn: list[str] = field(default_factory=list)
    kept: int = 0
    held: list[str] = field(default_factory=list)
    """철회를 **보류한** 소스. 받다 실패해서 믿을 수 없습니다."""

    @property
    def any(self) -> bool:
        return bool(self.added or self.updated or self.withdrawn)


def today() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def _shaky(skipped: list[Skipped]) -> set[str]:
    """이번에 받다 실패한 소스 이름.

    실패한 소스의 레코드는 **철회하지 않습니다.** 네트워크가 끊긴 날 팩 전체가
    철회되면, 다음 날 아무 일도 없었다는 듯 되돌아와도 그 사이 판정은 틀립니다.

    `produces` 가 비어 있는 것은 레코드와 상관없는 실패입니다 — 참고 자료를 못
    받았거나, 라이선스 때문에 **일부러** 안 받은 것입니다.
    """
    return {s.produces for s in skipped if s.produces}


def apply(
    pack_dir: Path,
    taken: list[IssueRecord],
    skipped: list[Skipped],
    render: Callable[[IssueRecord], str],
    now: str | None = None,
) -> Changes:
    """받은 것을 팩의 `issues/` 에 반영합니다.

    **손으로 쓴 레코드는 건드리지 않습니다.** `source` 가 없는 것은 사람 몫입니다.
    """
    issues = pack_dir / "issues"
    issues.mkdir(parents=True, exist_ok=True)
    stamp = now or today()
    changes = Changes()

    # 같은 id 가 둘이면 **한 파일에 두 번 씁니다** — 나중 것이 먼저 것을 지웁니다.
    # 오류는 안 납니다. 11/11에 CVE-2022-42265 가 그렇게 브랜치 하나를 잃었습니다.
    # 여기서 멈춥니다. 틀린 팩을 쓰느니 배치가 실패하는 쪽이 낫습니다.
    twice = sorted({r.id for r in taken if sum(o.id == r.id for o in taken) > 1})
    if twice:
        raise ValueError(
            "같은 id 로 레코드가 둘 이상 왔습니다. 쓰면 하나가 조용히 사라집니다: "
            + ", ".join(twice)
        )

    produced = {r.id for r in taken}
    sources = {r.source for r in taken if r.source}
    shaky = _shaky(skipped)

    for record in taken:
        path = issues / f"{record.id}.yaml"
        text = render(record)
        if not path.is_file():
            path.write_text(text, encoding="utf-8")
            changes.added.append(record.id)
        elif path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
            changes.updated.append(record.id)
        else:
            changes.kept += 1

    for path in sorted(issues.glob("*.yaml")):
        if path.stem in produced:
            continue
        try:
            old = load_record(path)
        except Exception:  # noqa: BLE001, S112 — 못 읽는 파일은 사람이 봅니다
            continue
        # 손으로 쓴 것은 사람 몫입니다. 이미 철회한 것은 두 번 안 적습니다.
        if not old.source or old.withdrawn:
            continue
        # **받다 실패한 소스를 먼저 봅니다.** 통째로 실패하면 그 소스 레코드가
        # 하나도 안 와서 아래 "이번에 안 받은 소스" 로 조용히 빠집니다. 철회는
        # 안 되지만 PR 설명에 "못 받았다" 가 한 줄도 안 남습니다.
        if _unsure(old.source, shaky):
            if old.source not in changes.held:
                changes.held.append(old.source)
            continue
        # 이번에 안 돈 소스의 레코드는 그대로 둡니다. 팩 하나에 소스가 여럿입니다.
        if old.source not in sources:
            continue
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                f"id: {old.id}",
                f"# {stamp}: 원본 표에서 빠졌습니다. 지우지 않습니다 —\n"
                f"# 과거에 왜 그렇게 판정했는지 설명해야 합니다.\n"
                f"id: {old.id}\nwithdrawn: '{stamp}'",
                1,
            ),
            encoding="utf-8",
        )
        changes.withdrawn.append(old.id)

    return changes


def _unsure(source: str, shaky: set[str]) -> bool:
    """이 소스가 이번에 흔들렸나.

    글자를 비슷하게 맞춰 보지 않습니다. `ingest.PRODUCES` 가 어댑터와 소스 이름을
    짝지어 두었고, 여기서는 **그대로** 봅니다. 비슷한 이름끼리 걸리면
    ("NVIDIA DCGM" 과 "NVIDIA 보안 공지") 엉뚱한 레코드가 묶입니다.
    """
    return source in shaky


def report(changes: Changes) -> str:
    """사람이 PR 설명으로 읽을 한 덩어리."""
    if not changes.any:
        return "달라진 것 없음."
    lines = []
    for label, ids in (
        ("새로 생김", changes.added),
        ("바뀜", changes.updated),
        ("표에서 빠져 철회", changes.withdrawn),
    ):
        if ids:
            shown = ", ".join(ids[:20]) + (f" 외 {len(ids) - 20}건" if len(ids) > 20 else "")
            lines.append(f"- **{label} {len(ids)}건** — {shown}")
    lines.append(f"- 그대로 {changes.kept}건")
    if changes.held:
        lines.append(
            f"- 철회 보류: {', '.join(changes.held)} — 이번에 받다 실패해서 "
            "사라진 것인지 못 받은 것인지 모릅니다"
        )
    return "\n".join(lines)
