"""Pack의 Known 승격 기준이 전 레코드에 명시됐는지 검사합니다."""

from pathlib import Path

import yaml

from t2.judge import judge
from t2.loader import load_packs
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


def test_every_pack_record_declares_when_it_can_be_known() -> None:
    values = []
    for path in ROOT.glob("packs/*/issues/*.yaml"):
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        values.append(raw.get("known_when"))
        sources = {item["source"] for item in raw.get("signatures", [])}
        if raw["decided_by"] == ["signature"] and "alertmanager" in sources:
            assert raw["known_when"] == "required", path
        elif raw["decided_by"] == ["signature"]:
            assert raw["known_when"] == "signature", path
        elif raw["decided_by"] == ["version"]:
            assert raw["known_when"] == "version", path
        elif raw["decided_by"] == ["metric"]:
            assert raw["known_when"] == "metric", path
        else:
            raise AssertionError(f"검토하지 않은 판정 축: {path} {raw['decided_by']}")
    assert len(values) == 383
    assert values.count("signature") == 284
    assert values.count("required") == 91
    assert values.count("version") == 7
    assert values.count("metric") == 1


def test_loader_reads_known_when_for_every_record() -> None:
    records, _, _ = load_packs(ROOT / "packs")
    assert len(records) == 383
    assert all(record.known_when is not None for record in records)


def test_signature_can_be_sufficient_without_a_missing_version() -> None:
    record = IssueRecord(
        id="EXAMPLE-1",
        title="공식 고유 오류",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE, Axis.VERSION),
        known_when=KnownWhen.SIGNATURE,
        affected=[Affected(package=Package(name="component"), versions=">=1")],
        signatures=[Signature(source="log", pattern="UNIQUE-ERROR-42")],
    )
    env = Environment(observations=[Observation(source="log", text="UNIQUE-ERROR-42")])
    assert judge([record], env).verdict is Verdict.KNOWN


def test_required_mode_never_promotes_a_signature_alone() -> None:
    record = IssueRecord(
        id="EXAMPLE-2",
        title="추가 확인이 필요한 증상",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        known_when=KnownWhen.REQUIRED,
        signatures=[Signature(source="alertmanager", pattern='alertname="Symptom"')],
    )
    env = Environment(
        observations=[Observation(source="alertmanager", text='alertname="Symptom"')]
    )
    assert judge([record], env).verdict is Verdict.POSSIBLE
