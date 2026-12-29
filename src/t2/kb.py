"""KB Pack 검증, 콘텐츠 manifest, 갱신 diff."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from . import __version__
from .loader import load_record
from .models import IssueRecord

PACK_SCHEMA_VERSION = 1


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


@dataclass(frozen=True)
class PackMetadata:
    name: str
    version: str
    schema_version: int
    engine: str
    description: str = ""
    maintainers: tuple[str, ...] = ()
    updated: str | None = None


@dataclass(frozen=True)
class ValidationMessage:
    level: str  # error | warning
    location: str
    message: str


@dataclass(frozen=True)
class ValidationReport:
    packs: int
    records: int
    messages: list[ValidationMessage] = field(default_factory=list)

    @property
    def errors(self) -> list[ValidationMessage]:
        return [item for item in self.messages if item.level == "error"]

    @property
    def warnings(self) -> list[ValidationMessage]:
        return [item for item in self.messages if item.level == "warning"]


def load_pack_metadata(pack_dir: Path) -> PackMetadata:
    path = pack_dir / "pack.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return PackMetadata(
        name=str(raw["name"]),
        # main의 기존 팩은 아직 이 선택 메타데이터가 없습니다. manifest 기능이
        # 기존 팩을 소유하지 않도록 안전한 기본값으로 읽습니다.
        version=str(raw.get("version", "0.0.0")),
        schema_version=int(raw.get("schema_version", PACK_SCHEMA_VERSION)),
        engine=str(raw.get("engine", ">=0.0.1")),
        description=str(raw.get("description", "")),
        maintainers=tuple(str(item) for item in raw.get("maintainers", [])),
        updated=str(raw["updated"]) if raw.get("updated") else None,
    )


def _pack_dirs(packs_dir: Path) -> list[Path]:
    return sorted(
        path for path in packs_dir.iterdir() if path.is_dir() and (path / "pack.yaml").is_file()
    )


def _date_readable(value: str | None) -> bool:
    if not value:
        return False
    try:
        date.fromisoformat(value[:10])
    except ValueError:
        return False
    return True


def _validate_metadata(pack: Path, report: list[ValidationMessage]) -> PackMetadata | None:
    try:
        metadata = load_pack_metadata(pack)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        report.append(ValidationMessage("error", str(pack / "pack.yaml"), f"메타데이터 오류: {exc}"))
        return None
    if metadata.name != pack.name:
        report.append(ValidationMessage("error", str(pack), "pack 이름과 디렉터리 이름이 다릅니다"))
    if metadata.schema_version != PACK_SCHEMA_VERSION:
        report.append(
            ValidationMessage(
                "error", str(pack),
                f"지원하지 않는 schema_version {metadata.schema_version} (지원: {PACK_SCHEMA_VERSION})",
            )
        )
    try:
        Version(metadata.version)
    except InvalidVersion:
        report.append(ValidationMessage("error", str(pack), f"Pack version을 읽지 못합니다: {metadata.version}"))
    try:
        compatible = Version(__version__) in SpecifierSet(metadata.engine)
    except InvalidSpecifier:
        report.append(ValidationMessage("error", str(pack), f"engine 범위를 읽지 못합니다: {metadata.engine}"))
    else:
        if not compatible:
            report.append(
                ValidationMessage(
                    "error", str(pack), f"현재 엔진 {__version__}이 Pack 범위 {metadata.engine} 밖입니다"
                )
            )
    if not metadata.maintainers:
        report.append(ValidationMessage("error", str(pack), "maintainers가 비어 있습니다"))
    if not _date_readable(metadata.updated):
        report.append(ValidationMessage("warning", str(pack), "updated 날짜가 없거나 잘못됐습니다"))
    return metadata


def _validate_record(record: IssueRecord, path: Path, messages: list[ValidationMessage]) -> None:
    where = str(path)
    if not record.references:
        messages.append(ValidationMessage("warning", where, "reference가 없습니다"))
    if record.withdrawn and not _date_readable(record.withdrawn):
        messages.append(ValidationMessage("error", where, "withdrawn 날짜가 잘못됐습니다"))


def _validate_unknown(pack: Path, report: list[ValidationMessage]) -> None:
    """components.yaml 의 `unknown`(미분류 거르기). 틀리면 서버가 안 뜹니다 — 여기서 먼저 잡습니다.

    가족마다 `example` 을 그 팩의 마스크로 가려서 패턴이 걸리는지 봅니다. 마스크와
    패턴이 어긋나면(`<PCI_ADDR>` 를 안 가리는 판) 가족이 영영 안 걸리는데, 화면은
    조용해서 아무도 모릅니다.
    """
    from .loader import load_masks
    from .normalize import normalize
    from .unknown import gates_from

    path = pack / "components.yaml"
    if not path.is_file():
        return
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        gates = gates_from(raw.get("unknown"), pack.name)
    except Exception as exc:  # 선언 오류를 파일 위치와 함께 보여줍니다.
        report.append(ValidationMessage("error", str(path), f"unknown 선언 오류: {exc}"))
        return
    masks = load_masks(pack)
    for source, gate in gates.items():
        for family in gate.families:
            if not family.hit(normalize(family.example, masks, source)):
                report.append(ValidationMessage(
                    "error", str(path),
                    f"unknown.{source}.families.{family.name}: example 이 가린 뒤 패턴에 안 걸립니다",
                ))


def validate_kb(packs_dir: Path) -> ValidationReport:
    messages: list[ValidationMessage] = []
    records: list[tuple[IssueRecord, Path]] = []
    for pack in _pack_dirs(packs_dir):
        _validate_metadata(pack, messages)
        _validate_unknown(pack, messages)
        for path in sorted((pack / "issues").glob("*.yaml")):
            try:
                record = load_record(path)
            except Exception as exc:  # 스키마 오류를 레코드 위치와 함께 모아 보여줍니다.
                messages.append(ValidationMessage("error", str(path), f"레코드를 읽지 못했습니다: {exc}"))
                continue
            _validate_record(record, path, messages)
            records.append((record, path))

    by_id: dict[str, Path] = {}
    aliases: dict[str, str] = {}
    for record, path in records:
        if record.id in by_id:
            messages.append(
                ValidationMessage("error", str(path), f"중복 레코드 ID; 먼저 등장: {by_id[record.id]}")
            )
        by_id[record.id] = path
        for alias in record.aliases:
            folded = alias.casefold()
            if folded in aliases and aliases[folded] != record.id:
                messages.append(
                    ValidationMessage(
                        "warning", str(path),
                        f"별칭 {alias}가 {aliases[folded]}와 겹쳐 ID 없이 조회하면 모호합니다",
                    )
                )
            aliases[folded] = record.id

    ids = set(by_id)
    manifest_path = packs_dir / "manifest.json"
    if manifest_path.is_file():
        try:
            saved = load_manifest(manifest_path)
            current = build_manifest(packs_dir)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            messages.append(ValidationMessage("error", str(manifest_path), f"manifest 오류: {exc}"))
        else:
            if saved.get("kb_sha256") != current.get("kb_sha256"):
                messages.append(
                    ValidationMessage(
                        "error", str(manifest_path),
                        "현재 Pack 내용과 해시가 다릅니다; t2 kb manifest를 다시 실행하세요",
                    )
                )
    else:
        messages.append(
            ValidationMessage("warning", str(manifest_path), "고정된 KB manifest가 없습니다")
        )

    return ValidationReport(packs=len(_pack_dirs(packs_dir)), records=len(records), messages=messages)


def build_manifest(packs_dir: Path) -> dict[str, Any]:
    packs: dict[str, dict[str, Any]] = {}
    records: dict[str, dict[str, str]] = {}
    for pack in _pack_dirs(packs_dir):
        metadata = load_pack_metadata(pack)
        file_hashes: dict[str, str] = {}
        # 디코드 표처럼 판정·조치에 쓰이는 팩 루트 자산도 manifest에 포함합니다.
        # 파일 이름을 열거하면 새 자산이 추가될 때 해시에서 조용히 빠집니다.
        candidates = sorted(pack.glob("*.yaml"))
        candidates.extend(sorted((pack / "issues").glob("*.yaml")))
        for path in candidates:
            if not path.is_file():
                continue
            relative = path.relative_to(packs_dir).as_posix()
            digest = _hash(path.read_bytes())
            file_hashes[relative] = digest
            if path.parent.name == "issues":
                record = load_record(path)
                records[record.id] = {"pack": pack.name, "path": relative, "sha256": digest}
        pack_digest = _hash(_canonical(file_hashes))
        packs[pack.name] = {
            "version": metadata.version,
            "schema_version": metadata.schema_version,
            "engine": metadata.engine,
            "record_count": sum(1 for item in records.values() if item["pack"] == pack.name),
            "sha256": pack_digest,
            "files": file_hashes,
        }
    identity = {"engine_version": __version__, "packs": packs, "records": records}
    return {
        "schema_version": 1,
        "generated_at": _now(),
        **identity,
        "kb_sha256": _hash(_canonical(identity)),
    }


def write_manifest(manifest: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_manifest(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def diff_manifests(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    old_records = before.get("records", {})
    new_records = after.get("records", {})
    old_ids, new_ids = set(old_records), set(new_records)
    changed = sorted(
        rid for rid in old_ids & new_ids if old_records[rid].get("sha256") != new_records[rid].get("sha256")
    )
    old_packs = before.get("packs", {})
    new_packs = after.get("packs", {})
    unversioned = sorted(
        name
        for name in set(old_packs) & set(new_packs)
        if old_packs[name].get("sha256") != new_packs[name].get("sha256")
        and old_packs[name].get("version") == new_packs[name].get("version")
    )
    return {
        "added": sorted(new_ids - old_ids),
        "changed": changed,
        "removed": sorted(old_ids - new_ids),
        "unversioned_packs": unversioned,
        "before_sha256": before.get("kb_sha256"),
        "after_sha256": after.get("kb_sha256"),
    }
