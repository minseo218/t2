import urllib.error

from t2.models import IssueRecord, MetricCheck, Signature, Status
from t2.verify import DCGM_FIELDS, _probe, offline, ungrounded, unknown_metrics


def _record(record_id: str, pattern: str) -> IssueRecord:
    return IssueRecord(
        id=record_id,
        title=record_id,
        status=Status.DRAFT,
        signatures=[Signature(source="dmesg", pattern=pattern)],
        references=[],
    )


def test_prefix_signature_overlap_is_reported() -> None:
    records = [_record("XID-8", "Xid: 8"), _record("XID-80", "Xid: 80")]
    problems = offline(records)
    assert any(problem.kind == "시그니처 겹침" for problem in problems)


def test_404_is_gone_but_429_is_temporarily_unreached(monkeypatch) -> None:
    def missing(*args, **kwargs):
        raise urllib.error.HTTPError("https://example.test", 404, "missing", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", missing)
    assert _probe("https://example.test")[0] == "gone"

    def throttled(*args, **kwargs):
        raise urllib.error.HTTPError("https://example.test", 429, "slow", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", throttled)
    assert _probe("https://example.test")[0] == "unreached"


def test_raw_vendor_code_in_human_text_is_reported() -> None:
    record = _record("GPU-RAW", "error")
    object.__setattr__(record, "workaround", "DCGM_FR_NVLINK_ERROR")
    assert any(problem.kind == "원문 코드 노출" for problem in offline([record]))


def test_unknown_metric_is_checked_against_official_header() -> None:
    record = _record("GPU-METRIC", "error")
    object.__setattr__(record, "metrics", [MetricCheck("DCGM_FI_DEV_NOT_REAL", "> 0")])
    problems = unknown_metrics([record], lambda url: "DCGM_FI_DEV_GPU_TEMP" if url == DCGM_FIELDS else None)
    assert problems[0].kind == "없는 지표 이름"


def test_pack_ground_is_compared_without_changing_record_schema(tmp_path) -> None:
    pack = tmp_path / "sample"
    pack.mkdir()
    (pack / "grounds.yaml").write_text(
        "grounds:\n  - what: collector flag\n    url: https://example.test/source\n    probe: --safe\n",
        encoding="utf-8",
    )
    assert ungrounded(tmp_path, lambda url: "usage: tool --other")
    assert ungrounded(tmp_path, lambda url: "usage: tool --safe") == []
