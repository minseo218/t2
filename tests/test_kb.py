from __future__ import annotations

import json
from pathlib import Path

from t2.judge import judge
from t2.kb import build_manifest, diff_manifests, load_pack_metadata, validate_kb
from t2.loader import load_record
from t2.models import Environment, Observation, Verdict
from t2.osv import from_osv, to_osv

ROOT = Path(__file__).resolve().parents[1]
PACKS = ROOT / "packs"


def test_current_pack_metadata_is_versioned_and_compatible() -> None:
    for path in sorted(PACKS.iterdir()):
        if not (path / "pack.yaml").is_file():
            continue
        metadata = load_pack_metadata(path)
        assert metadata.name == path.name
        expected = "0.1.1" if path.name == "nvidia-gpu" else "0.1.0"
        assert metadata.version == expected
        assert metadata.schema_version == 1


def test_current_kb_has_no_validation_errors() -> None:
    report = validate_kb(PACKS)
    assert report.packs == 5
    assert report.records == 383
    assert report.errors == []
    assert report.warnings  # 기존 레코드의 verification/selection 이행 작업을 드러냅니다.


def test_manifest_is_deterministic_except_for_generation_time() -> None:
    first = build_manifest(PACKS)
    second = build_manifest(PACKS)
    assert first["kb_sha256"] == second["kb_sha256"]
    assert first["packs"] == second["packs"]
    assert len(first["records"]) == 383
    assert first["records"]["GPU-XID-079"]["sha256"]
    assert "nvidia-gpu/nvlink5.yaml" in first["packs"]["nvidia-gpu"]["files"]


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
description: test
maintainers: [tester]
""",
        encoding="utf-8",
    )
    (issues / "SAMPLE-1.yaml").write_text(
        f"""id: SAMPLE-1
title: {title}
status: verified
decided_by: [signature]
known_when: signature
signatures: [{{source: log, pattern: ERROR-1}}]
references: [https://example.com/1]
provenance:
  source: example
  url: https://example.com/1
  retrieved: "2026-11-15"
  content_hash: sha256:source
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
    diff = diff_manifests(before, after)
    assert diff["changed"] == ["SAMPLE-1"]
    assert diff["unversioned_packs"] == ["sample"]

    pack_yaml = tmp_path / "sample" / "pack.yaml"
    pack_yaml.write_text(
        pack_yaml.read_text(encoding="utf-8").replace("version: 1.0.0", "version: 1.0.1"),
        encoding="utf-8",
    )
    bumped = build_manifest(tmp_path)
    assert diff_manifests(before, bumped)["unversioned_packs"] == []


def test_duplicate_record_is_preserved_but_not_judged(tmp_path: Path) -> None:
    pack = _small_pack(tmp_path)
    duplicate = pack / "issues" / "SAMPLE-2.yaml"
    duplicate.write_text(
        """id: SAMPLE-2
title: duplicate
status: verified
decided_by: [signature]
known_when: signature
duplicate_of: SAMPLE-1
signatures: [{source: log, pattern: ERROR-2}]
references: [https://example.com/2]
provenance:
  source: example
  url: https://example.com/2
  retrieved: "2026-11-15"
  content_hash: sha256:source2
""",
        encoding="utf-8",
    )
    records = [load_record(path) for path in sorted((pack / "issues").glob("*.yaml"))]
    env = Environment(observations=[Observation(source="log", text="ERROR-2")])
    assert judge(records, env).verdict is Verdict.UNKNOWN
    assert validate_kb(tmp_path).errors == []


def test_explicit_unvalidated_rule_cannot_be_known(tmp_path: Path) -> None:
    pack = _small_pack(tmp_path)
    issue = pack / "issues" / "SAMPLE-1.yaml"
    issue.write_text(
        issue.read_text(encoding="utf-8")
        + """verification:
  source_verified: true
  rule_validated: false
  reviewer: reviewer@example.com
  reviewed_at: "2026-11-15"
""",
        encoding="utf-8",
    )
    record = load_record(issue)
    env = Environment(observations=[Observation(source="log", text="ERROR-1")])
    assert judge([record], env).verdict is Verdict.POSSIBLE


def test_missing_relation_target_is_an_error(tmp_path: Path) -> None:
    pack = _small_pack(tmp_path)
    issue = pack / "issues" / "SAMPLE-1.yaml"
    issue.write_text(issue.read_text(encoding="utf-8") + "related: [MISSING-1]\n", encoding="utf-8")
    assert any("관계 대상" in item.message for item in validate_kb(tmp_path).errors)


def test_governance_fields_survive_osv_round_trip(tmp_path: Path) -> None:
    pack = _small_pack(tmp_path)
    issue = pack / "issues" / "SAMPLE-1.yaml"
    issue.write_text(
        issue.read_text(encoding="utf-8")
        + """verification:
  source_verified: true
  rule_validated: true
  reviewer: reviewer@example.com
  reviewed_at: "2026-11-15"
  cases: [external-case-1]
selection:
  reason: repeated-production-incident
  tags: [gpu, pcie]
  signals: {duplicate_reports: 3, reactions: 12}
related: []
""",
        encoding="utf-8",
    )
    record = load_record(issue)
    restored = from_osv(to_osv(record))
    assert restored.provenance == record.provenance
    assert restored.verification == record.verification
    assert restored.selection == record.selection


def test_manifest_json_is_serializable() -> None:
    assert json.loads(json.dumps(build_manifest(PACKS)))["kb_sha256"]
