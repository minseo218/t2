"""독립 장애 사례로 판정 품질을 재현 가능하게 측정합니다.

평가 데이터의 출처를 pack-derived / synthetic / external로 명시해, 레코드에서 만든
자기 참조 데이터만으로 성능을 주장하지 못하게 합니다.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .judge import judge
from .loader import environment_from_dict
from .models import Axis, Environment, IssueRecord, Judgement, Mask, Verdict

ORIGIN_KINDS = frozenset({"external", "synthetic", "pack-derived"})


@dataclass(frozen=True)
class CaseOrigin:
    kind: str
    reference: str | None = None


@dataclass(frozen=True)
class EvaluationCase:
    id: str
    origin: CaseOrigin
    environment: Environment
    expected_verdict: Verdict
    expected_records: tuple[str, ...] = ()
    allow_additional_records: bool = False
    description: str | None = None


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    origin: str
    expected_verdict: str
    actual_verdict: str
    expected_records: tuple[str, ...]
    actual_records: tuple[str, ...]
    passed: bool
    known_false_positive: bool
    unsafe_known_without_version: bool = False


@dataclass(frozen=True)
class EvaluationReport:
    total: int
    passed: int
    verdict_accuracy: float
    known_predictions: int
    known_correct: int
    known_false_positives: int
    known_precision: float | None
    expected_known: int
    known_recall: float | None
    unresolved_known: int
    version_ablation_cases: int
    unsafe_known_without_version: int
    origins: dict[str, int] = field(default_factory=dict)
    verdicts: dict[str, int] = field(default_factory=dict)
    results: list[CaseResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.passed == self.total and self.unsafe_known_without_version == 0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _case(raw: dict, source: Path) -> EvaluationCase:
    origin_raw = raw.get("origin") or {}
    kind = origin_raw.get("kind")
    if kind not in ORIGIN_KINDS:
        raise ValueError(
            f"{source}: {raw.get('id', '<id 없음>')} origin.kind는 "
            f"{sorted(ORIGIN_KINDS)} 중 하나여야 합니다"
        )
    reference = origin_raw.get("reference")
    if kind == "external" and not reference:
        raise ValueError(f"{source}: external 사례에는 origin.reference가 필요합니다")

    expected = raw.get("expected") or {}
    if "verdict" not in expected:
        raise ValueError(f"{source}: {raw.get('id', '<id 없음>')} expected.verdict가 필요합니다")
    environment = raw.get("environment")
    if not isinstance(environment, dict):
        raise ValueError(f"{source}: {raw.get('id', '<id 없음>')} environment가 필요합니다")

    return EvaluationCase(
        id=raw["id"],
        description=raw.get("description"),
        origin=CaseOrigin(kind=kind, reference=reference),
        environment=environment_from_dict(environment),
        expected_verdict=Verdict(expected["verdict"]),
        expected_records=tuple(expected.get("records", [])),
        allow_additional_records=bool(expected.get("allow_additional_records", False)),
    )


def load_cases(path: Path) -> list[EvaluationCase]:
    """단일 YAML 파일이나 디렉터리의 모든 YAML 평가 사례를 읽습니다."""
    files = [path] if path.is_file() else sorted([*path.glob("*.yaml"), *path.glob("*.yml")])
    if not files:
        raise ValueError(f"평가 사례 YAML이 없습니다: {path}")

    cases: list[EvaluationCase] = []
    seen: set[str] = set()
    for file in files:
        doc = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
        if not isinstance(doc, dict) or doc.get("schema_version") != 1:
            raise ValueError(f"{file}: 지원하는 schema_version은 1입니다")
        rows = doc.get("cases") if isinstance(doc, dict) else None
        if not isinstance(rows, list):
            raise ValueError(f"{file}: 최상위 cases 목록이 필요합니다")
        for raw in rows:
            case = _case(raw, file)
            if case.id in seen:
                raise ValueError(f"중복 평가 사례 ID: {case.id}")
            seen.add(case.id)
            cases.append(case)
    return cases


def _actual_records(result: Judgement) -> tuple[str, ...]:
    return tuple(sorted(e.record_id for e in result.evidence))


def _records_match(case: EvaluationCase, actual: tuple[str, ...]) -> bool:
    if not case.expected_records:
        return not actual
    expected = set(case.expected_records)
    got = set(actual)
    return expected <= got if case.allow_additional_records else expected == got


def _version_ablation(
    case: EvaluationCase,
    records_by_id: dict[str, IssueRecord],
    records: list[IssueRecord],
    masks: list[Mask],
    freshness: dict[str, str],
) -> tuple[bool, bool]:
    """(시험 대상인가, 버전 없이도 위험하게 Known이 됐는가)."""
    expected = [records_by_id[rid] for rid in case.expected_records if rid in records_by_id]
    required_components = {
        affected.component
        for record in expected
        if Axis.VERSION in record.decided_by
        for affected in record.affected
    }
    present = required_components & case.environment.components.keys()
    if not present:
        return False, False

    stripped = Environment(
        components={k: v for k, v in case.environment.components.items() if k not in present},
        observations=case.environment.observations,
        metrics=case.environment.metrics,
        resource=case.environment.resource,
        collected_at=case.environment.collected_at,
    )
    result = judge(records, stripped, masks, freshness)
    actual = set(_actual_records(result))
    unsafe = result.verdict is Verdict.KNOWN and bool(actual & set(case.expected_records))
    return True, unsafe


def evaluate(
    cases: list[EvaluationCase],
    records: list[IssueRecord],
    masks: list[Mask] | None = None,
    freshness: dict[str, str] | None = None,
) -> EvaluationReport:
    masks = masks or []
    freshness = freshness or {}
    records_by_id = {record.id: record for record in records}
    results: list[CaseResult] = []
    ablation_count = 0
    unsafe_count = 0

    for case in cases:
        unknown = sorted(set(case.expected_records) - records_by_id.keys())
        if unknown:
            raise ValueError(f"{case.id}: 팩에 없는 expected record: {', '.join(unknown)}")

        judged = judge(records, case.environment, masks, freshness)
        actual = _actual_records(judged)
        verdict_ok = judged.verdict is case.expected_verdict
        records_ok = _records_match(case, actual)
        known_fp = judged.verdict is Verdict.KNOWN and not (
            case.expected_verdict is Verdict.KNOWN and records_ok
        )
        ablated, unsafe = _version_ablation(
            case, records_by_id, records, masks, freshness
        )
        ablation_count += int(ablated)
        unsafe_count += int(unsafe)
        results.append(
            CaseResult(
                case_id=case.id,
                origin=case.origin.kind,
                expected_verdict=case.expected_verdict.value,
                actual_verdict=judged.verdict.value,
                expected_records=case.expected_records,
                actual_records=actual,
                passed=verdict_ok and records_ok,
                known_false_positive=known_fp,
                unsafe_known_without_version=unsafe,
            )
        )

    total = len(results)
    passed = sum(r.passed for r in results)
    verdict_correct = sum(r.expected_verdict == r.actual_verdict for r in results)
    predicted_known = [r for r in results if r.actual_verdict == Verdict.KNOWN.value]
    known_correct = sum(r.passed for r in predicted_known)
    expected_known = [r for r in results if r.expected_verdict == Verdict.KNOWN.value]
    recalled_known = sum(r.passed for r in expected_known)
    return EvaluationReport(
        total=total,
        passed=passed,
        verdict_accuracy=(verdict_correct / total) if total else 0.0,
        known_predictions=len(predicted_known),
        known_correct=known_correct,
        known_false_positives=sum(r.known_false_positive for r in results),
        known_precision=(known_correct / len(predicted_known)) if predicted_known else None,
        expected_known=len(expected_known),
        known_recall=(recalled_known / len(expected_known)) if expected_known else None,
        unresolved_known=len(expected_known) - recalled_known,
        version_ablation_cases=ablation_count,
        unsafe_known_without_version=unsafe_count,
        origins=dict(Counter(r.origin for r in results)),
        verdicts=dict(Counter(r.actual_verdict for r in results)),
        results=results,
    )
