"""팩과 환경 파일을 읽습니다. 여기도 LLM을 부르지 않습니다."""

from __future__ import annotations

from pathlib import Path

import yaml

from .models import (
    DEFAULT_AXES,
    Affected,
    Axis,
    Environment,
    IssueRecord,
    Mask,
    Observation,
    Signature,
    Status,
)


def _axes(raw: object) -> tuple[Axis, ...]:
    """레코드가 말하지 않으면 전부 봅니다.

    빠뜨린 것을 관대함으로 해석하지 않습니다. 느슨해지려면 레코드가 명시해야 합니다.
    """
    if raw is None:
        return DEFAULT_AXES
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"decided_by는 비어 있지 않은 목록이어야 합니다: {raw!r}")
    return tuple(Axis(a) for a in raw)


def load_record(path: Path) -> IssueRecord:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return IssueRecord(
        id=raw["id"],
        title=raw["title"],
        status=Status(raw.get("status", "draft")),
        decided_by=_axes(raw.get("decided_by")),
        affected=[Affected(**a) for a in raw.get("affected", [])],
        signatures=[Signature(**s) for s in raw.get("signatures", [])],
        workaround=raw.get("workaround"),
        references=raw.get("references", []),
    )


def load_masks(pack_dir: Path) -> list[Mask]:
    """팩이 선언한 정규화 규칙. 적은 순서를 지킵니다."""
    path = pack_dir / "normalize.yaml"
    if not path.is_file():
        return []
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return [Mask(**m) for m in raw.get("masks", [])]


def load_pack(pack_dir: Path) -> tuple[list[IssueRecord], list[Mask]]:
    records = [load_record(p) for p in sorted((pack_dir / "issues").glob("*.yaml"))]
    return records, load_masks(pack_dir)


def load_packs(packs_dir: Path) -> tuple[list[IssueRecord], list[Mask]]:
    """packs/ 아래 팩을 전부 읽습니다.

    마스크는 모든 팩의 것을 합쳐서 씁니다. 팩마다 다른 로그를 보기 때문에
    실제로 겹치는 일은 드뭅니다. 겹쳐서 문제가 생기면 그때 팩별로 나눕니다.
    """
    records: list[IssueRecord] = []
    masks: list[Mask] = []
    for pack in sorted(packs_dir.iterdir()):
        if (pack / "issues").is_dir():
            r, m = load_pack(pack)
            records += r
            masks += m
    return records, masks


def load_environment(path: Path) -> Environment:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return Environment(
        components=raw.get("components", {}),
        observations=[Observation(**o) for o in raw.get("observations", [])],
    )
