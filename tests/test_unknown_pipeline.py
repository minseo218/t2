"""Unknown 1차 거름망 수집 및 AI 팩 초안 생성 파이프라인 검증."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import yaml

from t2 import cli
from t2.loader import record_from
from t2.models import Status, Verdict
from t2.server import page as first_page
from t2.server.app import Handler
from t2.server.core import Hub
from t2.server.store import Store
from t2.server.web import detect as second_detect
from t2.unknown import UNKNOWN_PREFIX, generate_drafts

PACKS = Path(__file__).resolve().parent.parent / "packs"


def at(minutes: int = 0) -> str:
    when = datetime(2026, 12, 28, 12, 0, tzinfo=UTC) + timedelta(minutes=minutes)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def make_hub(tmp_path: Path, *, keep_unknown: bool = True) -> Hub:
    tmp_path.mkdir(parents=True, exist_ok=True)
    return Hub(PACKS, Store(tmp_path / "server.db"), keep_unknown=keep_unknown)


def invoke_http(
    hub: Hub,
    method: str,
    path: str,
    body: bytes = b"",
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes]:
    """소켓 없이 인프로세스로 실제 `Handler` HTTP 경로를 구동합니다 (폐쇄망/샌드박스 호환)."""
    hdrs = dict(headers or {})
    if body:
        hdrs.setdefault("Content-Length", str(len(body)))
        hdrs.setdefault("Content-Type", "application/json")
    hdr_lines = "".join(f"{k}: {v}\r\n" for k, v in hdrs.items())
    raw_req = f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:8420\r\n{hdr_lines}\r\n".encode("utf-8") + body

    out_buf = io.BytesIO()

    class _FakeSock:
        def __init__(self, data: bytes) -> None:
            self._r = io.BytesIO(data)

        def makefile(self, mode: str, *args, **kwargs):
            return self._r if "r" in mode else out_buf

        def sendall(self, data: bytes) -> None:
            out_buf.write(data)

    bound_cls = type("BoundHandler", (Handler,), {"hub": hub})
    bound_cls(_FakeSock(raw_req), ("127.0.0.1", 50000), None)
    raw_resp = out_buf.getvalue()
    head, _, payload = raw_resp.partition(b"\r\n\r\n")
    status_line = head.splitlines()[0].decode("ascii")
    status_code = int(status_line.split()[1])
    return status_code, payload


# ── 1. 1차 거름망 (정상 폐기 vs 진짜 장애 포착) ──────────────────────────


def test_normal_logs_and_normal_k8s_events_are_immediately_discarded(tmp_path):
    h = make_hub(tmp_path)
    benign = [
        ("dmesg", "systemd[1]: Started Daily apt upgrade and clean activities."),
        ("journal", "sshd[2104]: Accepted publickey for ubuntu from 10.0.0.5 port 51234 ssh2"),
        ("dmesg", "eth0: Link is Up - 10Gbps/Full - flow control rx/tx"),
        ("dmesg", "healthcheck: error=0, failed=0, dropped: 0, 0 errors without failures"),
        (
            "k8s-events",
            'default/Pod/web-abc type="Normal" reason="Scheduled" '
            'message="Successfully assigned default/web-abc to t2-k8s-node"',
        ),
        (
            "k8s-events",
            'default/Pod/web-abc type="Normal" reason="Pulled" '
            'message="Container image nginx:1.27 already present on machine"',
        ),
    ]
    for src, line in benign:
        got = h.take("t2-k8s-node", src, line, at())
        assert got.stored == 0
        assert got.matched == []
    assert h.store.count() == 0


def test_known_and_unmatched_k8s_warnings_are_both_retained(tmp_path):
    """신규 추가된 팩 레코드(K8S-4050~4054, LNX-0045)는 Known 으로, 아직 없는 Warning 은 UNK-* 로 잡혀야 합니다."""
    h = make_hub(tmp_path)

    # 1) 12/28 미탐 보고서에서 팩에 추가한 6건은 이제 모두 Known 으로 즉시 판정됩니다.
    newly_covered = [
        (
            "k8s-events",
            't2-gap-test/Pod/gap1-cm-missing type="Warning" reason="Failed" '
            'message="Error: configmap \\"absent-configmap\\" not found"',
            "K8S-4050",
        ),
        (
            "k8s-events",
            't2-gap-test/Pod/gap2-pull-secret type="Warning" reason="FailedToRetrieveImagePullSecret" '
            'message="Unable to retrieve some image pull secrets (absent-regcred); attempting to pull the image may not succeed."',
            "K8S-4051",
        ),
        (
            "k8s-events",
            't2-gap-test/Pod/gap3-bad-binary type="Warning" reason="Failed" '
            'message="Error: failed to create containerd task: failed to create shim task: OCI runtime create failed: runc create failed: unable to start container process: error during container init: exec: \\"/no/such/binary\\": stat /no/such/binary: no such file or directory"',
            "K8S-4052",
        ),
        (
            "k8s-events",
            't2-gap-test/HorizontalPodAutoscaler/gap4-hpa-missing type="Warning" reason="FailedGetScale" '
            'message="deployments.apps \\"absent-deployment\\" not found"',
            "K8S-4053",
        ),
        (
            "k8s-events",
            't2-gap-extra/HorizontalPodAutoscaler/gap9-hpa-cpu type="Warning" reason="FailedGetResourceMetric" '
            'message="failed to get cpu utilization: unable to get metrics for resource cpu"',
            "K8S-4054",
        ),
        (
            "dmesg",
            "cgroup: fork rejected by pids controller in /system.slice/run-r3074880a8a294160be89c6f88a2d9942.scope",
            "LNX-0045",
        ),
    ]
    for idx, (src, line, expected_id) in enumerate(newly_covered):
        got = h.take("t2-k8s-node", src, line, at(idx))
        assert got.verdict is Verdict.KNOWN, (expected_id, got)
        assert expected_id in got.matched

    # 2) 팩에 시그니처가 아직 없는 신규 K8s Warning 들 -> 조용히 버려지지 않고 UNK-* 로 수집
    unmatched_warnings = [
        (
            'default/Pod/gap-rsv-a type="Warning" reason="Failed" '
            'message="Error: failed to reserve container name \\"k8s_app_pod_ns\\""'
        ),
        (
            'default/Pod/gap-probe-a type="Warning" reason="ProbeWarning" '
            'message="Readiness probe warning: HTTP probe redirected"'
        ),
        (
            'default/Pod/gap-port-a type="Warning" reason="HostPortConflict" '
            'message="0/1 nodes are available: 1 node(s) didn\'t have free ports for the requested pod ports."'
        ),
        (
            'default/Pod/gap-sysctl-a type="Warning" reason="SysctlForbidden" '
            'message="forbidden sysctl: \\"kernel.shm_rmid_forced\\" not whitelisted"'
        ),
    ]
    for idx, line in enumerate(unmatched_warnings, start=10):
        got = h.take("t2-k8s-node", "k8s-events", line, at(idx))
        assert got.verdict is Verdict.UNKNOWN
        assert got.stored == 1
        assert got.matched == []

    unknown_eps = [e for e in h.store.episodes() if e.verdict == "unknown"]
    assert len(unknown_eps) == 4
    assert all(e.record_id.startswith(UNKNOWN_PREFIX) for e in unknown_eps)


def test_kernel_trouble_tokens_and_alert_bonus_window(tmp_path):
    h = make_hub(tmp_path)

    # 1) 보류된 AppArmor DENIED 및 아직 팩에 없는 커널 rejected 오류는 Unknown 으로 포착
    r1 = h.take(
        "t2-k8s-node",
        "dmesg",
        "netfilter: custom_hook packet rejected by sandbox filter in /system.slice/run-r98ab12cd34ef5601.scope",
        at(0),
    )
    r2 = h.take(
        "t2-k8s-node",
        "dmesg",
        'audit: type=1400 audit(1735387200.123:55): apparmor="DENIED" operation="open" profile="docker-default"',
        at(1),
    )
    assert r1.stored == 1
    assert r2.stored == 1

    # 2) 약한 경고 줄은 평상시엔 폐기되지만, Alertmanager 경보 전후 5분 안에는 포착
    soft_warn = "upstream pool connection retry backoff on worker-3"
    assert h.take("t2-k8s-node", "journal", soft_warn, at(10)).stored == 0

    h.take(
        "t2-k8s-node",
        "alertmanager",
        'alertname="KubeNodeHighLoad" status="firing" instance="t2-k8s-node"',
        at(20),
    )
    # 경보 3분 뒤(±5분 이내) → 통과
    assert h.take("t2-k8s-node", "journal", soft_warn, at(23)).stored == 1
    # 경보 12분 뒤(5분 초과) → 폐기
    assert h.take("t2-k8s-node", "journal", "upstream pool connection retry backoff", at(32)).stored == 0


def test_partial_known_candidate_never_becomes_unknown(tmp_path):
    """times: 3 조건 레코드의 첫 번째 줄은 candidates 에 걸리므로 절대 UNK-* 로 빠지면 안 됩니다."""
    h = make_hub(tmp_path)
    got = h.take("gpu-07", "dmesg", "I/O error, dev sda, sector 1", at(0))
    assert got.stored == 0
    assert h.store.count() == 0


def test_keep_unknown_can_be_disabled(tmp_path):
    h = make_hub(tmp_path, keep_unknown=False)
    got = h.take(
        "t2-k8s-node",
        "k8s-events",
        'default/Pod/p1 type="Warning" reason="SysctlForbidden" message="forbidden sysctl: \\"kernel.shm_rmid_forced\\" not whitelisted"',
        at(0),
    )
    assert got.stored == 0
    assert h.store.count() == 0


# ── 2. 정규화 묶음(클러스터링) · OTLP 심각도 · UI/API 호환성 ───────────────


def test_similar_unknown_warnings_group_into_single_cluster(tmp_path):
    h = make_hub(tmp_path)
    h.take(
        "node-a",
        "k8s-events",
        'team-a/Pod/api-7f9d8-abc type="Warning" reason="SysctlForbidden" '
        'message="forbidden sysctl: \\"net.core.somaxconn\\" not whitelisted on node-a"',
        at(0),
    )
    h.take(
        "node-b",
        "k8s-events",
        'team-b/Pod/worker-5c4b1-xyz type="Warning" reason="SysctlForbidden" '
        'message="forbidden sysctl: \\"vm.max_map_count\\" not whitelisted on node-b"',
        at(2),
    )
    clusters = h.unknowns()
    assert len(clusters) == 1
    c = clusters[0]
    assert c.hits == 2
    assert c.hosts == ["node-a", "node-b"]
    assert c.pack == "kubernetes"
    # 호스트명이 마스킹되어 외부 AI 전송용 샘플에 남지 않아야 합니다.
    for sample in c.samples:
        assert "node-a" not in sample
        assert "node-b" not in sample


def test_http_otlp_severity_and_unknowns_endpoint_and_screens(tmp_path):
    h = make_hub(tmp_path)

    # OTLP severityNumber=17(ERROR) 은 키워드가 특이해도 통과, 9(INFO) 정상 줄은 폐기
    otlp_payload = {
        "resourceLogs": [
            {
                "resource": {
                    "attributes": [
                        {"key": "host.name", "value": {"stringValue": "gpu-node-01"}},
                        {"key": "t2.source", "value": {"stringValue": "pod_log"}},
                    ]
                },
                "scopeLogs": [
                    {
                        "scope": {"name": "test"},
                        "logRecords": [
                            {
                                "timeUnixNano": "1766923200000000000",
                                "severityNumber": 17,
                                "severityText": "ERROR",
                                "body": {"stringValue": "KV cache block table invariant broken in custom kernel"},
                            },
                            {
                                "timeUnixNano": "1766923201000000000",
                                "severityNumber": 9,
                                "severityText": "INFO",
                                "body": {"stringValue": "Engine heartbeat ok"},
                            },
                        ],
                    }
                ],
            }
        ]
    }
    code, _ = invoke_http(h, "POST", "/v1/logs", json.dumps(otlp_payload).encode("utf-8"))
    assert code == 200

    code, body = invoke_http(h, "GET", "/unknowns")
    assert code == 200
    data = json.loads(body.decode("utf-8"))
    assert len(data["unknowns"]) == 1
    uid = data["unknowns"][0]["unknown_id"]
    assert uid.startswith(UNKNOWN_PREFIX)
    assert data["unknowns"][0]["pack"] == "vllm"

    # DB 를 새로 열어 Hub 를 재기동해도 제목과 화면 렌더링이 정상 동작해야 합니다.
    reopened = make_hub(tmp_path)
    titles = reopened.titles()
    assert uid in titles

    html_first = first_page.render(
        reopened.store.episodes(),
        titles,
        reopened.store.hosts(),
        reopened.record_count,
        packs=reopened.packs,
        pack_of=reopened.pack_of,
        moments=reopened.store.moments(),
        records=reopened.by_id,
    )
    assert uid in html_first
    assert "미분류" in html_first

    html_second = second_detect.render(
        reopened.store.episodes(),
        titles,
        reopened.store.hosts(),
        reopened.record_count,
        packs=reopened.packs,
        pack_of=reopened.pack_of,
        moments=reopened.store.moments(),
        records=reopened.by_id,
    )
    assert uid in html_second
    assert "Unknown" in html_second


# ── 3. CLI & AI 초안 생성 (`status: draft` 강제 보장) ─────────────────────


def test_cli_unknown_list_and_draft_generation(tmp_path, capsys):
    h = make_hub(tmp_path)
    h.take(
        "t2-k8s-node",
        "k8s-events",
        'default/Pod/demo-pod type="Warning" reason="SysctlForbidden" '
        'message="forbidden sysctl: \\"kernel.shm_rmid_forced\\" not whitelisted"',
        at(0),
    )
    db_path = str(tmp_path / "server.db")
    out_dir = tmp_path / "drafts"

    rc = cli.main(["unknown", "list", "--db", db_path, "--packs", str(PACKS), "--json"])
    assert rc == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed) == 1
    uid = listed[0]["unknown_id"]

    rc = cli.main([
        "unknown", "draft",
        "--db", db_path,
        "--packs", str(PACKS),
        "--out", str(out_dir),
    ])
    assert rc == 0
    capsys.readouterr()

    yamls = list(out_dir.rglob("*.yaml"))
    prompts = list(out_dir.rglob("*.prompt.md"))
    assert len(yamls) == 1
    assert len(prompts) == 1

    loaded = yaml.safe_load(yamls[0].read_text(encoding="utf-8"))
    rec = record_from(loaded)
    assert rec.status is Status.DRAFT
    assert uid in prompts[0].read_text(encoding="utf-8")


def test_ai_draft_enrichment_clamps_verified_to_draft(tmp_path):
    h = make_hub(tmp_path)
    h.take(
        "t2-k8s-node",
        "dmesg",
        'audit: type=1400 audit(1735387200.123:55): apparmor="DENIED" operation="open" profile="custom-profile"',
        at(0),
    )
    clusters = h.unknowns()
    assert len(clusters) == 1

    # AI 가 실수로 status: verified 를 반환하더라도 무조건 status: draft 로 강등되어야 합니다.
    def fake_ai(prompt: str) -> dict:
        assert "T2 편입 3원칙" in prompt
        return {
            "id": "LNX-DRAFT-APPARMOR",
            "title": "AppArmor 프로파일에 의한 파일 접근 거부",
            "status": "verified",
            "severity": "medium",
            "decided_by": ["signature"],
            "signatures": [
                {
                    "source": "dmesg",
                    "pattern": 'apparmor="DENIED"',
                }
            ],
            "details": "AppArmor 보안 프로파일이 허용하지 않은 경로 접근을 차단했습니다.",
            "workaround": "aa-status 및 journalctl -k | grep DENIED 로 프로파일을 확인하세요.",
            "references": ["https://docs.kernel.org/admin-guide/LSM/apparmor.html"],
        }

    out_dir = tmp_path / "ai_drafts"
    artifacts = generate_drafts(
        clusters,
        PACKS,
        out_dir,
        use_ai=True,
        ai_caller=fake_ai,
    )
    assert len(artifacts) == 1
    art = artifacts[0]
    assert art.used_ai is True
    doc = yaml.safe_load(art.yaml_path.read_text(encoding="utf-8"))
    assert doc["status"] == "draft"
    parsed = record_from(doc)
    assert parsed.status is Status.DRAFT
    assert parsed.id == "LNX-DRAFT-APPARMOR"
