"""레코드가 정의된 하드웨어 모델과 장비가 어긋날 때.

떨어뜨리지 않습니다. 시그니처가 로그에 찍혔으면 그 일은 일어난 것이고,
어긋난 쪽은 환경 정보입니다. 그래서 **경고만** 답니다.
"""

from __future__ import annotations

from t2.judge import gpu_models, judge, match, model_note
from t2.models import (
    Axis,
    Environment,
    IssueRecord,
    Mask,
    MetricSample,
    Observation,
    Signature,
    Status,
    Verdict,
)

XID94 = IssueRecord(
    id="GPU-XID-094",
    title="Xid 94",
    status=Status.VERIFIED,
    decided_by=(Axis.SIGNATURE,),
    signatures=[Signature(source="dmesg", pattern="Xid (<PCI_ADDR>): 94,")],
    models=["B100", "GB200"],
)

LOG = Observation(source="dmesg", text="NVRM: Xid (PCI:0000:3b:00): 94, pid=123")
MASKS = [
    Mask(
        name="PCI_ADDR",
        pattern=r"(?:PCI:)?[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.?[0-9a-fA-F]?",
    )
]


def _env(**kw) -> Environment:
    return Environment(observations=[LOG], **kw)


def test_matching_model_says_nothing() -> None:
    env = _env(hardware={"gpu": "NVIDIA GB200"})
    assert model_note(XID94, env) is None


def test_mismatched_model_warns_but_still_known() -> None:
    env = _env(hardware={"gpu": "NVIDIA A100-SXM4-40GB"})
    note = model_note(XID94, env)
    assert note and "A100" in note

    result = judge([XID94], env, masks=MASKS)
    assert result.verdict is Verdict.KNOWN
    assert any("확인하세요" in n for n in result.evidence[0].notes)


def test_unknown_model_changes_nothing() -> None:
    """못 본 것을 안 맞았다고 하지 않습니다."""
    assert model_note(XID94, _env()) is None


def test_record_without_models_is_never_warned() -> None:
    plain = IssueRecord(
        id="X",
        title="X",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="dmesg", pattern="Xid (<PCI_ADDR>): 94,")],
    )
    assert model_note(plain, _env(hardware={"gpu": "NVIDIA A100"})) is None


def test_model_name_matches_on_boundaries_not_substrings() -> None:
    """`H200`은 `GH200`(Grace Hopper)이 아닙니다. 다른 칩입니다."""
    h200 = IssueRecord(
        id="Y",
        title="Y",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="dmesg", pattern="Xid (<PCI_ADDR>): 94,")],
        models=["H200"],
    )
    assert model_note(h200, _env(hardware={"gpu": "NVIDIA GH200 480GB"})) is not None
    assert model_note(h200, _env(hardware={"gpu": "NVIDIA H200 141GB HBM3e"})) is None


def test_model_comes_from_metric_labels_too() -> None:
    """수집기가 hardware를 안 채워도 dcgm-exporter 라벨에 모델이 있습니다."""
    env = Environment(
        observations=[LOG],
        metrics=[
            MetricSample(
                source="dcgm",
                name="DCGM_FI_DEV_GPU_TEMP",
                value=40.0,
                entity={"gpu": "0", "modelName": "NVIDIA A100-SXM4-40GB"},
            )
        ],
    )
    assert gpu_models(env) == ["NVIDIA A100-SXM4-40GB"]
    assert model_note(XID94, env) is not None


def test_warning_does_not_create_a_candidate() -> None:
    """모델이 맞는다고 해서 걸리지 않은 레코드를 끌어오지 않습니다."""
    quiet = Environment(
        observations=[Observation(source="dmesg", text="all fine")],
        hardware={"gpu": "NVIDIA GB200"},
    )
    evidence, _ = match(XID94, quiet, masks=MASKS)
    assert evidence is None
