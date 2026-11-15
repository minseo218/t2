from __future__ import annotations

import json
from pathlib import Path

import pytest

from t2.cli import main
from t2.evaluation import evaluate, load_cases
from t2.models import (
    Affected,
    Axis,
    Environment,
    IssueRecord,
    KnownWhen,
    Observation,
    Package,
    Signature,
    Status,
    Verdict,
)

ROOT = Path(__file__).resolve().parents[1]


def record(*, known_when: KnownWhen = KnownWhen.SIGNATURE) -> IssueRecord:
    return IssueRecord(
        id="TEST-1",
        title="평가용 레코드",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        known_when=known_when,
        signatures=[Signature(source="log", pattern="ERROR-42")],
    )


def _write_cases(path: Path, *, kind: str = "synthetic", reference: str | None = None) -> None:
    reference_line = f"\n      reference: {reference}" if reference else ""
    path.write_text(
        f"""schema_version: 1
cases:
  - id: case-1
    origin:
      kind: {kind}{reference_line}
    environment:
      observations:
        - {{source: log, text: ERROR-42}}
    expected:
      verdict: known
      records: [TEST-1]
""",
        encoding="utf-8",
    )


def test_matching_case_passes(tmp_path: Path) -> None:
    path = tmp_path / "cases.yaml"
    _write_cases(path)
    report = evaluate(load_cases(path), [record()])
    assert report.ok
    assert report.known_precision == 1.0
    assert report.known_recall == 1.0
    assert report.origins == {"synthetic": 1}


def test_known_false_positive_fails_the_gate(tmp_path: Path) -> None:
    path = tmp_path / "cases.yaml"
    _write_cases(path)
    text = path.read_text(encoding="utf-8").replace("verdict: known", "verdict: possible")
    path.write_text(text, encoding="utf-8")
    report = evaluate(load_cases(path), [record()])
    assert not report.ok
    assert report.known_false_positives == 1


def test_external_case_requires_a_reference(tmp_path: Path) -> None:
    path = tmp_path / "cases.yaml"
    _write_cases(path, kind="external")
    with pytest.raises(ValueError, match="origin.reference"):
        load_cases(path)


def test_version_ablation_catches_known_without_required_version(tmp_path: Path) -> None:
    path = tmp_path / "cases.yaml"
    _write_cases(path)
    text = path.read_text(encoding="utf-8").replace(
        "observations:", 'components: {component: "1.0"}\n      observations:'
    )
    path.write_text(text, encoding="utf-8")
    unsafe = IssueRecord(
        id="TEST-1",
        title="버전도 선언한 레코드",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE, Axis.VERSION),
        known_when=KnownWhen.SIGNATURE,
        signatures=[Signature(source="log", pattern="ERROR-42")],
        affected=[Affected(package=Package(name="component"), versions="<2")],
    )
    report = evaluate(load_cases(path), [unsafe])
    assert report.version_ablation_cases == 1
    assert report.unsafe_known_without_version == 1
    assert not report.ok


def test_repository_smoke_cases_pass_and_json_is_serializable(capsys) -> None:
    code = main(
        [
            "eval",
            "--cases",
            str(ROOT / "evaluations" / "cases"),
            "--packs",
            str(ROOT / "packs"),
            "--format",
            "json",
        ]
    )
    assert code == 0
    output = json.loads(capsys.readouterr().out)
    assert output["total"] == 8
    assert output["known_false_positives"] == 0
    assert output["origins"] == {"external": 4, "synthetic": 4}
    assert output["version_ablation_cases"] == 1
    assert output["unsafe_known_without_version"] == 0


def test_withdrawn_record_is_not_used_by_judge() -> None:
    withdrawn = IssueRecord(
        id="OLD-1",
        title="철회됨",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        known_when=KnownWhen.SIGNATURE,
        withdrawn="2026-01-01T00:00:00Z",
        signatures=[Signature(source="log", pattern="ERROR-42")],
    )
    case_env = Environment(observations=[Observation(source="log", text="ERROR-42")])
    from t2.judge import judge

    assert judge([withdrawn], case_env).verdict is Verdict.UNKNOWN
