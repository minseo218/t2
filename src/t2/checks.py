"""받아 온 레코드에 **확인 명령**을 붙입니다.

받아 온 레코드의 조치는 벤더 표를 옮긴 한 줄이거나 비어 있습니다. "nvidia-bug-report
를 받아둡니다", "반복되면 케이블을 봅니다" 까지만 말하고, 지금 이 장비에서 무엇을
돌려 보면 되는지는 없습니다. 화면에서는 그 한 줄이 T2 가 확인한 사실처럼 읽힙니다.

레코드는 매일 다시 받아 덮어쓰므로 파일에 손으로 적으면 다음 날 사라집니다. 그래서
**팩이** `checks.yaml` 에 레코드 종류별로 적고, 받을 때 여기서 붙입니다. 마스크와
같은 자리(ingest.from_pack)입니다.

    checks:
      - match: GPU-XID-*            # 레코드 id 패턴(여럿이면 목록). 위에서부터 **처음 맞는 하나만** 씁니다
        commands:
          - "journalctl -k | grep -E 'NVRM: Xid .*: {n},'"
          - "{versions}"

  {n}         id 끝의 번호. 앞의 0 은 뺍니다 (GPU-XID-048 → 48, GPU-SXID-12028 → 12028)
  {versions}  레코드가 범위를 적은 구성 요소마다 그 팩의 `components.yaml` 의
              `version_cmd` 한 줄씩. T2 가 버전을 모을 때 쓰는 명령과 같습니다.
              명령이 없는 구성 요소는 건너뜁니다.

붙이는 모양은 손으로 쓴 레코드와 같습니다 — 조치 끝에 빈 줄, `확인:`, 명령 한 줄씩.
조치가 비어 있던 레코드는 확인 명령만 남습니다. 조치를 지어 넣지 않습니다.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, replace
from fnmatch import fnmatchcase
from pathlib import Path

import yaml

from .models import IssueRecord

HEAD = "확인:"


@dataclass(frozen=True)
class Rule:
    match: tuple[str, ...]
    commands: tuple[str, ...]


@dataclass(frozen=True)
class Checks:
    rules: tuple[Rule, ...] = ()
    versions: dict[str, str] | None = None

    def __bool__(self) -> bool:
        return bool(self.rules)


def load(pack_dir: Path) -> Checks:
    """팩의 `checks.yaml` 과, `{versions}` 에 쓸 `components.yaml` 의 버전 명령."""
    path = pack_dir / "checks.yaml"
    if not path.is_file():
        return Checks()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    rules = []
    for one in raw.get("checks", []):
        commands = tuple(str(c) for c in one.get("commands", []) if str(c).strip())
        if not one.get("match") or not commands:
            raise ValueError(f"{path}: match 와 commands 가 둘 다 있어야 합니다: {one}")
        match = one["match"]
        match = tuple(str(m) for m in (match if isinstance(match, list) else [match]))
        rules.append(Rule(match, commands))
    return Checks(tuple(rules), _versions(pack_dir))


def _versions(pack_dir: Path) -> dict[str, str]:
    path = pack_dir / "components.yaml"
    if not path.is_file():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out = {}
    for c in raw.get("components", []) or []:
        argv = c.get("version_cmd")
        if c.get("name") and argv:
            out[c["name"]] = shlex.join(str(a) for a in argv)
    return out


def rule_for(record_id: str, checks: Checks) -> Rule | None:
    for rule in checks.rules:
        if any(fnmatchcase(record_id, m) for m in rule.match):
            return rule
    return None


def commands_for(record: IssueRecord, checks: Checks) -> list[str]:
    rule = rule_for(record.id, checks)
    if rule is None:
        return []
    found = re.findall(r"\d+", record.id)
    n = str(int(found[-1])) if found else ""
    out: list[str] = []
    for line in rule.commands:
        if line.strip() == "{versions}":
            names = [a.component for a in [*record.affected, *record.affected_all]]
            for name in dict.fromkeys(names):
                cmd = (checks.versions or {}).get(name)
                if cmd:
                    out.append(f"{cmd}   # {name} 버전")
            continue
        if "{n}" in line and not n:
            continue
        out.append(line.replace("{n}", n))
    return list(dict.fromkeys(out))


def with_checks(record: IssueRecord, checks: Checks) -> IssueRecord:
    """조치 끝에 확인 명령을 붙인 레코드. 맞는 규칙이 없거나 이미 붙어 있으면 그대로."""
    if not checks:
        return record
    lines = commands_for(record, checks)
    if not lines:
        return record
    said = (record.workaround or "").rstrip()
    if f"\n{HEAD}\n" in f"\n{said}\n":
        return record
    block = HEAD + "\n" + "\n".join(f"  {c}" for c in lines) + "\n"
    return replace(record, workaround=(f"{said}\n\n{block}" if said else block))
