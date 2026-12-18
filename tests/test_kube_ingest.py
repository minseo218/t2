"""팩별 자동 수집과 부분 실패의 회귀 테스트."""

import json
from pathlib import Path

from t2 import kube_ingest
from t2.cli import _draft_yaml
from t2.collect import version_from
from t2.ingest import from_pack
from t2.loader import record_from
from t2.models import Status
from t2.refresh import apply

ROOT = Path(__file__).resolve().parents[1]


def test_partial_cve_download_keeps_existing_record(tmp_path, monkeypatch):
    incidents = [
        {
            "id": key, "summary": "Example", "date_published": "2026-01-01",
            "url": "https://example.org/kubernetes", "external_url": "https://example.org/cve",
        }
        for key in ("CVE-2022-3172", "CVE-2023-2431")
    ]

    def read(url):
        if "index.json" in url:
            return json.dumps({"items": incidents})
        if "CVE-2023-2431" in url:
            raise OSError("unavailable")
        return json.dumps({
            "cveMetadata": {"cveId": "CVE-2022-3172", "assignerShortName": "kubernetes"},
            "containers": {"cna": {"affected": [{
                "product": "kubernetes", "versions": [
                    {"version": "1.20.0", "lessThan": "1.21.0", "status": "affected"}
                ],
            }]}},
        })

    monkeypatch.setattr(kube_ingest, "read", read)
    pack = ROOT / "packs/kubernetes"
    source = kube_ingest.yaml_file(pack / "sources.yaml")["sources"][0]
    records, missed = kube_ingest.kubernetes_cves(pack, source)
    assert [record.id for record in records] == ["K8S-1001"]

    issues = tmp_path / "issues"
    issues.mkdir()
    old = record_from({
        "id": "K8S-1002", "title": "Existing", "status": "verified", "source": kube_ingest.CVE_SOURCE,
        "decided_by": ["version"], "affected": [{"component": "kubernetes", "versions": "<1.30"}],
    })
    path = issues / "K8S-1002.yaml"
    path.write_text(_draft_yaml(old))
    changes = apply(tmp_path, records, missed, _draft_yaml)
    assert changes.held == [kube_ingest.CVE_SOURCE]
    assert changes.withdrawn == []
    assert path.read_text() == _draft_yaml(old)


def test_gpu_pack_ingests_only_the_mapped_product(monkeypatch):
    monkeypatch.setattr(kube_ingest, "read", lambda url: "")
    monkeypatch.setattr(kube_ingest, "github_json", lambda url, **kwargs: [{
        "ghsa_id": "GHSA-wqq7-v22c-gpfp", "cve_id": "CVE-2024-0133",
        "severity": "moderate", "html_url": "https://github.com/NVIDIA/gpu-operator/security/advisories",
        "vulnerabilities": [
            {"package": {"name": name}, "vulnerable_version_range": "< 24.6.1", "patched_versions": "24.6.2"}
            for name in ["NVIDIA GPU Operator", "libnvidia-container1"]
        ],
    }])

    pack = ROOT / "packs/kube-gpu"
    records, skipped = from_pack(pack)
    (record,) = records
    assert record.id == "KGPU-2002"
    assert record.aliases == ["GHSA-wqq7-v22c-gpfp", "CVE-2024-0133"]
    assert record.status is Status.DRAFT
    assert [(a.component, a.versions) for a in record.affected] == [("gpu-operator", "<24.6.1")]
    assert any("에서 찾지 못한 신호" in item.why for item in skipped)

    config = kube_ingest.yaml_file(pack / "components.yaml")
    pattern = next(c["version_re"] for c in config["components"] if c["name"] == "gpu-operator")
    image = "nvcr.io/nvidia/gpu-operator:v24.6.0"
    assert version_from(image, pattern)[0] == "24.6.0"
    assert version_from(f"{image}\n{image}", pattern)[0] is None


def test_prometheus_alerts_use_registered_ids_and_report_new_names(monkeypatch):
    def read(url):
        rules = []
        if "ControlPlane" in url:
            rules = [
                {"alert": name, "labels": {"severity": "warning"}, "for": "15m"}
                for name in ("KubePodCrashLooping", "NewKubeAlert", "NodeNetworkInterfaceFlapping")
            ]
        return json.dumps({"spec": {"groups": [{"name": "kubernetes-apps", "rules": rules}]}})

    monkeypatch.setattr(kube_ingest, "read", read)
    pack = ROOT / "packs/kubernetes"
    source = kube_ingest.yaml_file(pack / "sources.yaml")["sources"][1]
    records, skipped = kube_ingest.prometheus_alerts(pack, source)
    (record,) = records
    assert record.id == "K8S-2001"
    assert record.status is Status.DRAFT
    assert record.signatures[0].pattern == 'alertname="KubePodCrashLooping"'
    assert [(item.id, item.produces) for item in skipped] == [("NewKubeAlert", None)]


def test_refresh_preserves_legacy_format_when_only_the_github_ref_differs(tmp_path):
    record_file = ROOT / "packs/kubernetes/issues/K8S-2001.yaml"
    original = record_file.read_text()
    legacy = kube_ingest.yaml_file(record_file)
    legacy["source"] = kube_ingest.ALERT_SOURCE
    legacy["retrieved"] = "2026-12-19"
    legacy["references"][0] = legacy["references"][0].replace(
        "a690e3efe17f1dd5a5a9580c5b5c5d2ec1cdcc6f", "main",
    )
    issues = tmp_path / "issues"
    issues.mkdir()
    path = issues / record_file.name
    path.write_text(original)

    changes = apply(tmp_path, [record_from(legacy)], [], _draft_yaml)
    assert not changes.any
    assert path.read_text() == original

    legacy["title"] += " (changed)"
    assert apply(tmp_path, [record_from(legacy)], [], _draft_yaml).updated == [legacy["id"]]
