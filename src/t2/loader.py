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
    MetricCheck,
    MetricKind,
    MetricSample,
    Observation,
    Package,
    Reference,
    Severity,
    Signature,
    Status,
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

    return Affected(
        package=package,
        versions=versions,
        scheme=raw.get("scheme", "pep440"),
        alternative_to=raw.get("alternative_to"),
        differs_from=raw.get("differs_from"),
    )


def _reference(raw: object) -> Reference:
    """URL 한 줄도 되고, OSV의 {type, url}도 됩니다."""
    if isinstance(raw, str):
        return Reference(url=raw)
    return Reference(url=raw["url"], type=raw.get("type", "WEB"))


def record_from(raw: dict) -> IssueRecord:
    """읽어 둔 YAML 한 덩어리를 레코드로. 파일에서 읽은 것과 **같은 길**을 씁니다.

    판정 사례 픽스처(`tests/fixtures/judge/`)가 이걸 씁니다. 테스트가 제 손으로
    레코드를 지어내면 로더가 틀려도 테스트는 통과합니다 — 같은 문을 써야 합니다.
    """
    return IssueRecord(
        id=raw["id"],
        title=raw["title"],
        status=Status(raw.get("status", "draft")),
        severity=Severity(raw.get("severity", "medium")),
        decided_by=_axes(raw.get("decided_by")),
        aliases=raw.get("aliases", []),
        modified=raw.get("modified"),
        source=raw.get("source"),
        license=raw.get("license"),
        withdrawn=raw.get("withdrawn"),
        retrieved=raw.get("retrieved"),
        vendor=raw.get("vendor", {}),
        assembled_from=raw.get("assembled_from", []),
        affected=[_affected(a) for a in raw.get("affected", [])],
        affected_all=[_affected(a) for a in raw.get("affected_all", [])],
        signatures=[_signature(s) for s in raw.get("signatures", [])],
        all_of=[_signature(s) for s in raw.get("all", [])],
        none_of=[_signature(s) for s in raw.get("none", [])],
        per=_per(raw.get("per")),
        policy=raw.get("policy"),
        order=raw.get("order"),
        metrics=[_metric_check(m) for m in raw.get("metrics", [])],
        models=raw.get("models", []),
        details=raw.get("details"),
        workaround=raw.get("workaround"),
        alone=raw.get("alone"),
        references=[_reference(r) for r in raw.get("references", [])],
    )


def _signature(raw: dict) -> Signature:
    """`where` 는 YAML 에서 사전이고 안에서는 고정된 튜플입니다 — 시그니처는 값이라
    바뀌면 안 되고, 같은 조건이면 같은 것으로 견줘야 합니다."""
    raw = dict(raw)
    where = raw.pop("where", None) or {}
    if not isinstance(where, dict):
        raise ValueError(f"where 는 {{칸: [값, ...]}} 이어야 합니다: {where!r}")
    fixed = tuple(
        sorted((str(k), tuple(str(v) for v in (vals if isinstance(vals, list) else [vals]))) for k, vals in where.items())
    )
    return Signature(**raw, where=fixed)


def _per(raw: object) -> str | None:
    """`per: PCI_ADDR` 또는 `per: <PCI_ADDR>`. 꺾쇠는 떼고 받습니다.

    시그니처에 적는 모양(`<PCI_ADDR>`)으로 써도 같은 뜻입니다. 둘 중 하나만
    받으면 한쪽으로 쓴 레코드가 **조용히** 전체를 한 덩이로 보게 됩니다.
    """
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw.strip("<> "):
        raise ValueError(f"per 는 자리표시자 이름 하나여야 합니다: {raw!r}")
    return raw.strip().strip("<>")


def _metric_check(raw: dict) -> MetricCheck:
    """`kind` 는 글로 적히고 enum 으로 들어옵니다. 모르는 값이면 **터집니다** —
    조용히 None 으로 두면 래치가 사건 자리에 가거나 그 반대가 됩니다."""
    kind = raw.get("kind")
    return MetricCheck(
        name=raw["name"],
        condition=raw["condition"],
        kind=MetricKind(kind) if kind is not None else None,
    )


def load_record(path: Path) -> IssueRecord:
    return record_from(yaml.safe_load(path.read_text(encoding="utf-8")))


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


def environment_from(raw: dict) -> Environment:
    """읽어 둔 YAML 한 덩어리를 환경으로. `record_from` 과 같은 이유입니다."""
    return Environment(
        # 따옴표 없는 `570.86` 은 YAML 이 숫자로 읽습니다. 버전은 늘 글자입니다.
        components={k: v if v is None else str(v) for k, v in (raw.get("components") or {}).items()},
        hardware=raw.get("hardware", {}),
        observations=[Observation(**o) for o in raw.get("observations", [])],
        metrics=[MetricSample(**m) for m in raw.get("metrics", [])],
        resource=raw.get("resource", {}),
        collected_at=raw.get("collected_at"),
    )


def load_environment(path: Path) -> Environment:
    return environment_from(yaml.safe_load(path.read_text(encoding="utf-8")))
