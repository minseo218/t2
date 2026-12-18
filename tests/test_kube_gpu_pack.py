"""Kubernetes GPU 교차 영역이 독립 Pack으로 유지되는지 검사합니다."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from t2.judge import judge
from t2.loader import load_pack
from t2.models import Environment, Observation, Verdict

ROOT = Path(__file__).resolve().parents[1]


def test_gpu_records_are_only_in_kube_gpu_pack() -> None:
    kube_gpu, _, _ = load_pack(ROOT / "packs" / "kube-gpu")
    kubernetes, _, _ = load_pack(ROOT / "packs" / "kubernetes")

    assert {record.id for record in kube_gpu} == {
        "K8S-4017",
        "KGPU-1001",
        "KGPU-1002",
        "KGPU-1003",
        "KGPU-1004",
        "KGPU-1005",
        "KGPU-1101",
        "KGPU-1102",
        "KGPU-1103",
        "KGPU-1104",
        "KGPU-1105",
        "KGPU-1106",
    }
    assert "K8S-4017" not in {record.id for record in kubernetes}


def test_kube_gpu_collection_plan_covers_cluster_and_gpu_evidence() -> None:
    plan = yaml.safe_load(
        (ROOT / "packs" / "kube-gpu" / "components.yaml").read_text(encoding="utf-8")
    )

    assert {item["name"] for item in plan["components"]} == {
        "kubernetes",
        "kubelet",
        "containerd",
        "nvidia-driver",
        "cuda",
        "gpu-operator",
    }
    assert all(item.get("version_cmd") for item in plan["components"])
    assert {item["source"] for item in plan["observations"]} == {
        "k8s-events",
        "dmesg",
        "nvidia-smi",
        "nvidia-device-plugin-logs",
        "gpu-operator-device-plugin-logs",
        "gpu-operator-validator-logs",
        "gpu-operator-logs",
        "nvidia-dra-driver-logs",
        "hami-scheduler-logs",
    }
    assert all(item.get("cmd") for item in plan["observations"])
    # GPU 지표는 main의 nvidia-gpu 팩이 소유합니다. 같은 이름을 여기서 다시
    # 선언하면 서버의 수집 커버리지와 중복됩니다.
    assert "metrics" not in plan


CASES = {
    "KGPU-1001": ("nvidia-device-plugin-logs", "Failed to initialize NVML: ERROR_UNKNOWN"),
    "KGPU-1002": (
        "k8s-events",
        'type="Warning" reason="UnexpectedAdmissionError" message="Allocate failed: '
        'maximum request size for shared resources is 1"',
    ),
    "KGPU-1003": ("gpu-operator-validator-logs", "failed to validate driver: timed out"),
    "KGPU-1004": ("nvidia-dra-driver-logs", "error preparing devices for claim default/claim-a"),
    "KGPU-1005": ("gpu-operator-logs", "nodeSelector validation failed"),
    "KGPU-1101": ("k8s-events", 'reason="FilteringFailed" message="1 nodes CardInsufficientMemory(node-a)"'),
    "KGPU-1102": ("k8s-events", 'reason="FilteringFailed" message="1 nodes CardInsufficientCore(node-a)"'),
    "KGPU-1103": ("k8s-events", 'reason="FilteringFailed" message="1 nodes CardNotHealth(node-a)"'),
    "KGPU-1104": ("k8s-events", 'reason="FilteringFailed" message="1 nodes CardTimeSlicingExhausted(node-a)"'),
    "KGPU-1105": ("k8s-events", 'reason="FilteringFailed" message="1 nodes NodeInsufficientDevice(node-a)"'),
    "KGPU-1106": ("k8s-events", 'reason="FilteringFailed" message="1 nodes CardCordoned(node-a)"'),
}


@pytest.mark.parametrize(("record_id", "case"), CASES.items())
def test_every_kube_gpu_rule_matches_and_rejects_noise(record_id: str, case: tuple[str, str]) -> None:
    records, masks, freshness = load_pack(ROOT / "packs" / "kube-gpu")
    record = next(record for record in records if record.id == record_id)
    source, text = case

    matched = judge(
        [record], Environment(observations=[Observation(source=source, text=text)]), masks, freshness
    )
    noise = judge(
        [record], Environment(observations=[Observation(source=source, text="unrelated")]), masks, freshness
    )

    assert matched.verdict is Verdict.KNOWN
    assert noise.verdict is Verdict.UNKNOWN
