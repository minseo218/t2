"""OSV 스키마와 오가기.

https://ossf.github.io/osv-schema/

직접 만들지 않고 이미 있는 형식을 따릅니다. 덕분에 osv.dev에서 정제된 레코드를
그대로 가져올 수 있습니다. kubernetes와 라이브러리는 OSV 생태계에 있습니다.

**그대로 쓰지는 못합니다.** OSV의 package.ecosystem은 정해진 목록이고 하드웨어·드라이버
항목이 없습니다. GPU 장애는 ecosystem을 비우고 name만 씁니다. 맞지 않는 칸에 쑤셔
넣지 않습니다.

우리만 쓰는 것(시그니처, 판정 축, 검증 상태, 조치)은 OSV가 열어둔 database_specific에
담습니다. 거기까지가 규격 안에서 할 수 있는 일입니다.
"""

from __future__ import annotations

from typing import Any

from .models import (
    Affected,
    Axis,
    IssueRecord,
    KnownWhen,
    Package,
    Provenance,
    Reference,
    Selection,
    Signature,
    Status,
    Verification,
)

VENDOR = "t2"
"""database_specific 안에서 우리 몫을 담는 열쇠."""

# OSV의 range type → 우리 비교 체계.
# GIT은 커밋 해시라 버전 비교가 성립하지 않습니다. 모르는 체계로 두면
# 판정이 조용히 통과하지 않고 "확인하지 못함"이 됩니다.
_SCHEME = {"SEMVER": "pep440", "ECOSYSTEM": "pep440", "GIT": "git"}


def spec_from_events(events: list[dict[str, str]]) -> str | None:
    """OSV의 events를 우리 범위 식으로 접습니다.

    [{"introduced": "535.0"}, {"fixed": "550.54"}]  →  ">=535.0,<550.54"
    introduced "0"은 "처음부터"라는 뜻이므로 아래쪽 경계를 두지 않습니다.
    """
    parts: list[str] = []
    for event in events:
        if (v := event.get("introduced")) is not None and v != "0":
            parts.append(f">={v}")
        elif (v := event.get("fixed")) is not None:
            parts.append(f"<{v}")
        elif (v := event.get("last_affected")) is not None:
            parts.append(f"<={v}")
    return ",".join(parts) or None


def events_from_spec(spec: str | None) -> list[dict[str, str]]:
    """우리 범위 식을 OSV events로 펼칩니다. spec_from_events의 역입니다."""
    if not spec:
        return [{"introduced": "0"}]
    events: list[dict[str, str]] = []
    lower = False
    for part in (p.strip() for p in spec.split(",")):
        if part.startswith(">="):
            events.append({"introduced": part[2:]})
            lower = True
        elif part.startswith("<="):
            events.append({"last_affected": part[2:]})
        elif part.startswith("<"):
            events.append({"fixed": part[1:]})
    if not lower:
        events.insert(0, {"introduced": "0"})
    return events


def _affected_from_osv(raw: dict[str, Any]) -> list[Affected]:
    pkg = raw.get("package", {})
    package = Package(name=pkg.get("name", ""), ecosystem=pkg.get("ecosystem"))
    ranges = raw.get("ranges", [])
    if not ranges:
        # 범위 없이 versions 목록만 준 레코드. 정확히 그 값일 때만 영향받습니다.
        if versions := raw.get("versions"):
            return [Affected(package=package, versions=",".join(versions), scheme="exact")]
        return [Affected(package=package)]
    return [
        Affected(
            package=package,
            versions=spec_from_events(r.get("events", [])),
            scheme=_SCHEME.get(r.get("type", "ECOSYSTEM"), "ecosystem"),
        )
        for r in ranges
    ]


def from_osv(raw: dict[str, Any]) -> IssueRecord:
    """OSV 문서 하나를 레코드로 읽습니다.

    우리 몫(database_specific.t2)이 없으면 시그니처 없이 버전으로만 판정하는
    레코드가 되고, 검증 전이므로 draft입니다. 가져온 것을 바로 Known으로
    올리지 않습니다.
    """
    ours = (raw.get("database_specific") or {}).get(VENDOR, {})
    axes = ours.get("decided_by") or ([Axis.VERSION.value] if not ours.get("signatures") else None)

    provenance = ours.get("provenance")
    verification = ours.get("verification")
    selection = ours.get("selection")
    return IssueRecord(
        id=raw["id"],
        title=raw.get("summary", raw["id"]),
        status=Status(ours.get("status", "draft")),
        decided_by=tuple(Axis(a) for a in axes) if axes else (Axis.SIGNATURE, Axis.VERSION),
        known_when=KnownWhen(ours["known_when"]) if ours.get("known_when") else None,
        aliases=raw.get("aliases", []),
        modified=raw.get("modified"),
        withdrawn=raw.get("withdrawn"),
        affected=[a for entry in raw.get("affected", []) for a in _affected_from_osv(entry)],
        signatures=[Signature(**s) for s in ours.get("signatures", [])],
        all_of=[Signature(**s) for s in ours.get("all", [])],
        none_of=[Signature(**s) for s in ours.get("none", [])],
        details=raw.get("details"),
        workaround=ours.get("workaround"),
        references=[
            Reference(url=r["url"], type=r.get("type", "WEB")) for r in raw.get("references", [])
        ],
        provenance=Provenance(**provenance) if isinstance(provenance, dict) else None,
        verification=(
            Verification(
                source_verified=bool(verification.get("source_verified", False)),
                rule_validated=bool(verification.get("rule_validated", False)),
                reviewer=verification.get("reviewer"),
                reviewed_at=verification.get("reviewed_at"),
                cases=tuple(verification.get("cases", [])),
            )
            if isinstance(verification, dict)
            else None
        ),
        selection=(
            Selection(
                reason=selection["reason"],
                tags=tuple(selection.get("tags", [])),
                signals=dict(selection.get("signals", {})),
            )
            if isinstance(selection, dict) and selection.get("reason")
            else None
        ),
        duplicate_of=ours.get("duplicate_of"),
        supersedes=list(ours.get("supersedes", [])),
        related=list(ours.get("related", [])),
    )


def to_osv(record: IssueRecord) -> dict[str, Any]:
    """레코드를 OSV 문서로 내보냅니다."""
    affected: list[dict[str, Any]] = []
    for a in record.affected:
        package: dict[str, str] = {"name": a.package.name}
        if a.package.ecosystem:
            package["ecosystem"] = a.package.ecosystem
        affected.append(
            {
                "package": package,
                "ranges": [
                    {
                        "type": "ECOSYSTEM" if a.scheme == "pep440" else "ECOSYSTEM",
                        "events": events_from_spec(a.versions),
                    }
                ],
            }
        )

    doc: dict[str, Any] = {
        "schema_version": "1.6.0",
        "id": record.id,
        "summary": record.title,
        "affected": affected,
        "database_specific": {
            VENDOR: {
                "status": record.status.value,
                "decided_by": [a.value for a in record.decided_by],
                "signatures": [
                    {"source": s.source, "pattern": s.pattern} for s in record.signatures
                ],
                "all": [{"source": s.source, "pattern": s.pattern} for s in record.all_of],
                "none": [{"source": s.source, "pattern": s.pattern} for s in record.none_of],
            }
        },
    }
    if record.aliases:
        doc["aliases"] = record.aliases
    if record.modified:
        doc["modified"] = record.modified
    if record.withdrawn:
        doc["withdrawn"] = record.withdrawn
    if record.details:
        doc["details"] = record.details
    if record.workaround:
        doc["database_specific"][VENDOR]["workaround"] = record.workaround
    if record.known_when:
        doc["database_specific"][VENDOR]["known_when"] = record.known_when.value
    if record.references:
        doc["references"] = [{"type": r.type, "url": r.url} for r in record.references]
    ours = doc["database_specific"][VENDOR]
    if record.provenance:
        ours["provenance"] = {k: v for k, v in record.provenance.__dict__.items() if v is not None}
    if record.verification:
        ours["verification"] = {
            "source_verified": record.verification.source_verified,
            "rule_validated": record.verification.rule_validated,
            "reviewer": record.verification.reviewer,
            "reviewed_at": record.verification.reviewed_at,
            "cases": list(record.verification.cases),
        }
    if record.selection:
        ours["selection"] = {
            "reason": record.selection.reason,
            "tags": list(record.selection.tags),
            "signals": record.selection.signals,
        }
    if record.duplicate_of:
        ours["duplicate_of"] = record.duplicate_of
    if record.supersedes:
        ours["supersedes"] = record.supersedes
    if record.related:
        ours["related"] = record.related
    return doc
