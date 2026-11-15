"""팩과 환경 파일을 읽습니다. 여기도 LLM을 부르지 않습니다."""

from __future__ import annotations

from pathlib import Path

import yaml

from .models import (
    DEFAULT_AXES,
    Affected,
    Axis,
    CollectionAttempt,
    Environment,
    IssueRecord,
    KnownWhen,
    Mask,
    MetricCheck,
    MetricSample,
    Observation,
    Package,
    Provenance,
    Reference,
    Selection,
    Signature,
    Status,
    Verification,
)
from .osv import spec_from_events


def _axes(raw: object) -> tuple[Axis, ...]:
    """레코드가 말하지 않으면 전부 봅니다.

    빠뜨린 것을 관대함으로 해석하지 않습니다. 느슨해지려면 레코드가 명시해야 합니다.
    """
    if raw is None:
        return DEFAULT_AXES
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"decided_by는 비어 있지 않은 목록이어야 합니다: {raw!r}")
    return tuple(Axis(a) for a in raw)


def _affected(raw: dict) -> Affected:
    """사람이 쓰는 짧은 형태와 OSV 형태를 둘 다 받습니다.

        component: nvidia-driver            # 짧은 형태
        versions: ">=535.0,<550.54"

        package: {ecosystem: Kubernetes, name: kubernetes}   # OSV 형태
        ranges: [{events: [{introduced: "1.28.0"}, {fixed: "1.28.5"}]}]

    읽고 나면 같은 모양입니다. 사람은 짧게 쓰고, 가져온 데이터는 그대로 들어옵니다.
    """
    if "package" in raw:
        package = Package(name=raw["package"]["name"], ecosystem=raw["package"].get("ecosystem"))
    else:
        package = Package(name=raw["component"], ecosystem=raw.get("ecosystem"))

    versions = raw.get("versions")
    if versions is None and (ranges := raw.get("ranges")):
        versions = spec_from_events(ranges[0].get("events", []))

    return Affected(package=package, versions=versions, scheme=raw.get("scheme", "pep440"))


def _reference(raw: object) -> Reference:
    """URL 한 줄도 되고, OSV의 {type, url}도 됩니다."""
    if isinstance(raw, str):
        return Reference(url=raw)
    return Reference(url=raw["url"], type=raw.get("type", "WEB"))


def _provenance(raw: object) -> Provenance | None:
    if not isinstance(raw, dict):
        return None
    return Provenance(
        source=str(raw.get("source", "")),
        url=str(raw.get("url", "")),
        retrieved=str(raw.get("retrieved", "")),
        commit=raw.get("commit"),
        license=raw.get("license"),
        content_hash=raw.get("content_hash"),
    )


def _verification(raw: object) -> Verification | None:
    if not isinstance(raw, dict):
        return None
    return Verification(
        source_verified=bool(raw.get("source_verified", False)),
        rule_validated=bool(raw.get("rule_validated", False)),
        reviewer=raw.get("reviewer"),
        reviewed_at=raw.get("reviewed_at"),
        cases=tuple(str(case) for case in raw.get("cases", [])),
    )


def _selection(raw: object) -> Selection | None:
    if not isinstance(raw, dict) or not raw.get("reason"):
        return None
    return Selection(
        reason=str(raw["reason"]),
        tags=tuple(str(tag) for tag in raw.get("tags", [])),
        signals=dict(raw.get("signals", {})),
    )


def load_record(path: Path) -> IssueRecord:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    axes = _axes(raw.get("decided_by"))
    known_when = KnownWhen(raw["known_when"]) if raw.get("known_when") else None
    if known_when is KnownWhen.SIGNATURE and Axis.SIGNATURE not in axes:
        raise ValueError(f"{raw['id']}: known_when=signature인데 signature 판정 축이 없습니다")
    if known_when is KnownWhen.VERSION and Axis.VERSION not in axes:
        raise ValueError(f"{raw['id']}: known_when=version인데 version 판정 축이 없습니다")
    return IssueRecord(
        id=raw["id"],
        title=raw["title"],
        status=Status(raw.get("status", "draft")),
        decided_by=axes,
        known_when=known_when,
        aliases=raw.get("aliases", []),
        modified=raw.get("modified"),
        withdrawn=raw.get("withdrawn"),
        affected=[_affected(a) for a in raw.get("affected", [])],
        signatures=[Signature(**s) for s in raw.get("signatures", [])],
        all_of=[Signature(**s) for s in raw.get("all", [])],
        none_of=[Signature(**s) for s in raw.get("none", [])],
        metrics=[MetricCheck(**m) for m in raw.get("metrics", [])],
        details=raw.get("details"),
        workaround=raw.get("workaround"),
        references=[_reference(r) for r in raw.get("references", [])],
        provenance=_provenance(raw.get("provenance")),
        verification=_verification(raw.get("verification")),
        selection=_selection(raw.get("selection")),
        duplicate_of=raw.get("duplicate_of"),
        supersedes=[str(item) for item in raw.get("supersedes", [])],
        related=[str(item) for item in raw.get("related", [])],
    )


def load_masks(pack_dir: Path) -> list[Mask]:
    """팩이 선언한 정규화 규칙. 적은 순서를 지킵니다."""
    path = pack_dir / "normalize.yaml"
    if not path.is_file():
        return []
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return [Mask(**m) for m in raw.get("masks", [])]


def load_freshness(pack_dir: Path) -> dict[str, str]:
    """소스마다 얼마나 묵으면 "못 봤다"로 칠지. 팩이 정합니다.

    DCGM은 10초 간격이고 어떤 지표는 5분 간격입니다. 엔진이 하나로 정할 수 없습니다.

        freshness:
          dcgm: 1m
          dmesg: 10m
    """
    path = pack_dir / "components.yaml"
    if not path.is_file():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return dict(raw.get("freshness", {}))


def load_pack(pack_dir: Path) -> tuple[list[IssueRecord], list[Mask], dict[str, str]]:
    records = [load_record(p) for p in sorted((pack_dir / "issues").glob("*.yaml"))]
    return records, load_masks(pack_dir), load_freshness(pack_dir)


def load_packs(packs_dir: Path) -> tuple[list[IssueRecord], list[Mask], dict[str, str]]:
    """packs/ 아래 팩을 전부 읽습니다.

    마스크는 모든 팩의 것을 합쳐서 씁니다. 팩마다 다른 로그를 보기 때문에
    실제로 겹치는 일은 드뭅니다. 겹쳐서 문제가 생기면 그때 팩별로 나눕니다.
    """
    records: list[IssueRecord] = []
    masks: list[Mask] = []
    freshness: dict[str, str] = {}
    for pack in sorted(packs_dir.iterdir()):
        if (pack / "issues").is_dir():
            r, m, f = load_pack(pack)
            records += r
            masks += m
            freshness |= f
    return records, masks, freshness


def environment_from_dict(raw: dict) -> Environment:
    """파일뿐 아니라 webhook·평가 데이터도 같은 환경 스키마를 사용하게 합니다."""
    return Environment(
        components=raw.get("components", {}),
        observations=[Observation(**o) for o in raw.get("observations", [])],
        metrics=[MetricSample(**m) for m in raw.get("metrics", [])],
        collection=[CollectionAttempt(**item) for item in raw.get("collection", [])],
        resource=raw.get("resource", {}),
        collected_at=raw.get("collected_at"),
    )


def load_environment(path: Path) -> Environment:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"환경 파일은 객체여야 합니다: {path}")
    return environment_from_dict(raw)
