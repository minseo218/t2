from __future__ import annotations

from t2.judge import match
from t2.models import (
    Axis,
    AxisState,
    Environment,
    IssueRecord,
    MetricCheck,
    MetricSample,
    Status,
)


def test_metric_axis_checks_every_gpu_and_reports_the_matching_entity() -> None:
    record = IssueRecord(
        id="GPU-METRIC-1",
        title="ECC DBE",
        status=Status.DRAFT,
        decided_by=(Axis.METRIC,),
        metrics=[MetricCheck(name="DCGM_FI_DEV_ECC_DBE_VOL_TOTAL", condition="> 0")],
    )
    environment = Environment(
        metrics=[
            MetricSample(
                source="dcgm",
                name="DCGM_FI_DEV_ECC_DBE_VOL_TOTAL",
                value=0,
                entity={"gpu": "0"},
            ),
            MetricSample(
                source="dcgm",
                name="DCGM_FI_DEV_ECC_DBE_VOL_TOTAL",
                value=2,
                entity={"gpu": "3"},
            ),
        ]
    )

    evidence, problems = match(record, environment, [])

    assert problems == []
    assert evidence is not None
    assert evidence.states[Axis.METRIC] is AxisState.SATISFIED
    assert any("gpu=3" in note for note in evidence.notes)
