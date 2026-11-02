"""팩과 환경 파일을 읽습니다. 여기도 LLM을 부르지 않습니다."""

from __future__ import annotations

from pathlib import Path

import yaml

from .models import Affected, Environment, IssueRecord, Observation, Signature, Status


def load_record(path: Path) -> IssueRecord:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return IssueRecord(
        id=raw["id"],
        title=raw["title"],
        status=Status(raw.get("status", "draft")),
        affected=[Affected(**a) for a in raw.get("affected", [])],
        signatures=[Signature(**s) for s in raw.get("signatures", [])],
        workaround=raw.get("workaround"),
        references=raw.get("references", []),
    )


def load_pack(pack_dir: Path) -> list[IssueRecord]:
    """팩 하나의 레코드를 전부 읽습니다."""
    return [load_record(p) for p in sorted((pack_dir / "issues").glob("*.yaml"))]


def load_packs(packs_dir: Path) -> list[IssueRecord]:
    """packs/ 아래 팩을 전부 읽습니다."""
    records: list[IssueRecord] = []
    for pack in sorted(packs_dir.iterdir()):
        if (pack / "issues").is_dir():
            records.extend(load_pack(pack))
    return records


def load_environment(path: Path) -> Environment:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return Environment(
        components=raw.get("components", {}),
        observations=[Observation(**o) for o in raw.get("observations", [])],
    )
