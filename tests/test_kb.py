from __future__ import annotations

import json
from pathlib import Path

from t2.kb import build_manifest, diff_manifests, load_pack_metadata, validate_kb

ROOT = Path(__file__).resolve().parents[1]
PACKS = ROOT / "packs"


def test_pack_metadata_accepts_main_and_versioned_packs() -> None:
    for path in sorted(PACKS.iterdir()):
        if not (path / "pack.yaml").is_file():
            continue
        metadata = load_pack_metadata(path)
        assert metadata.name == path.name
        assert metadata.schema_version == 1
        assert metadata.version


def test_current_kb_has_no_validation_errors() -> None:
    report = validate_kb(PACKS)
    assert report.packs == 5
    assert report.records >= 1000
    assert report.errors == []


def test_manifest_is_deterministic_except_for_generation_time() -> None:
    first = build_manifest(PACKS)
    second = build_manifest(PACKS)
    assert first["kb_sha256"] == second["kb_sha256"]
    assert first["packs"] == second["packs"]
    assert len(first["records"]) >= 1000
    assert first["records"]["GPU-XID-079"]["sha256"]


def _small_pack(root: Path, *, version: str = "1.0.0", title: str = "원래 제목") -> Path:
    pack = root / "sample"
    issues = pack / "issues"
    issues.mkdir(parents=True)
    (pack / "pack.yaml").write_text(
        f"""name: sample
version: {version}
schema_version: 1
engine: ">=0.0.1,<0.2.0"
updated: "2026-11-15"
maintainers: [tester]
""",
        encoding="utf-8",
    )
    (issues / "SAMPLE-1.yaml").write_text(
        f"""id: SAMPLE-1
title: {title}
status: verified
decided_by: [signature]
signatures: [{{source: log, pattern: ERROR-1}}]
references: [https://example.com/1]
""",
        encoding="utf-8",
    )
    return pack


def test_manifest_diff_requires_pack_version_bump(tmp_path: Path) -> None:
    _small_pack(tmp_path)
    before = build_manifest(tmp_path)
    issue = tmp_path / "sample" / "issues" / "SAMPLE-1.yaml"
    issue.write_text(issue.read_text(encoding="utf-8").replace("원래 제목", "바뀐 제목"), encoding="utf-8")
    after = build_manifest(tmp_path)
    assert diff_manifests(before, after)["unversioned_packs"] == ["sample"]

    pack_yaml = tmp_path / "sample" / "pack.yaml"
    pack_yaml.write_text(
        pack_yaml.read_text(encoding="utf-8").replace("version: 1.0.0", "version: 1.0.1"),
        encoding="utf-8",
    )
    bumped = build_manifest(tmp_path)
    assert diff_manifests(before, bumped)["unversioned_packs"] == []


def test_manifest_json_is_serializable() -> None:
    assert json.loads(json.dumps(build_manifest(PACKS)))["kb_sha256"]
