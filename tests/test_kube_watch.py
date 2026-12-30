"""쿠버네티스 Event 및 파드 로그 상시 수집기 (`t2.kube_watch`) 검증."""

from __future__ import annotations

import io
from pathlib import Path
from urllib.parse import urlparse

import yaml

from t2 import cli
from t2.kube_watch import (
    KubeCollector,
    LineShipper,
    PodLogTarget,
    discover_pod_targets,
    format_k8s_event,
    parse_pod_log_spec,
)
from t2.loader import record_from
from t2.models import Status
from t2.server.app import Handler
from t2.server.core import Hub
from t2.server.store import Store

PACKS = Path(__file__).resolve().parent.parent / "packs"


def _invoke_http(hub: Hub, method: str, path: str, body: bytes = b"", headers: dict | None = None) -> tuple[int, bytes]:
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
    head, _, payload = out_buf.getvalue().partition(b"\r\n\r\n")
    status_code = int(head.splitlines()[0].decode("ascii").split()[1])
    return status_code, payload


def _event(
    uid: str,
    *,
    ns: str = "default",
    kind: str = "Pod",
    name: str = "demo-pod",
    ev_type: str = "Warning",
    reason: str = "Failed",
    message: str = 'Error: configmap "missing-cm" not found',
    count: int = 1,
    host: str = "t2-k8s-node",
    ts: str = "2026-12-28T12:00:00Z",
) -> dict:
    return {
        "metadata": {
            "uid": uid,
            "namespace": ns,
            "name": f"{name}.{uid}",
            "resourceVersion": "100",
        },
        "involvedObject": {"kind": kind, "name": name, "namespace": ns},
        "type": ev_type,
        "reason": reason,
        "message": message,
        "count": count,
        "source": {"component": "kubelet", "host": host},
        "lastTimestamp": ts,
    }


class FakeKubeClient:
    def __init__(self, events: list[dict] | None = None, pods: list[dict] | None = None) -> None:
        self.events = list(events or [])
        self.pods = list(pods or [])
        self.logs: dict[tuple[str, str, str], list[str]] = {}
        self.rv = "100"

    def list_events(self) -> tuple[str, list[dict]]:
        return self.rv, list(self.events)

    def list_pods(self, namespace: str | None, label_selector: str) -> list[dict]:
        key, _, val = label_selector.partition("=")
        out = []
        for p in self.pods:
            meta = p.get("metadata") or {}
            if namespace and meta.get("namespace") != namespace:
                continue
            labels = meta.get("labels") or {}
            if labels.get(key) == val:
                out.append(p)
        return out

    def pod_logs(
        self,
        namespace: str,
        pod: str,
        container: str,
        *,
        since_time: str | None = None,
        tail_lines: int = 200,
    ) -> str:
        lines = self.logs.get((namespace, pod, container), [])
        if not since_time:
            return "\n".join(lines[-tail_lines:])
        kept = []
        for ln in lines:
            ts = ln.split(" ", 1)[0]
            if ts >= since_time:
                kept.append(ln)
        return "\n".join(kept[-tail_lines:])


def test_format_k8s_event_matches_pack_go_template():
    ev = _event(
        "u1",
        ns="kube-system",
        kind="Pod",
        name="coredns-55cb58b774-abc",
        ev_type="Warning",
        reason="BackOff",
        message="Back-off restarting failed container coredns\nin pod coredns-55cb58b774-abc",
    )
    formatted = format_k8s_event(ev)
    assert formatted == (
        'kube-system/Pod/coredns-55cb58b774-abc type="Warning" reason="BackOff" '
        'message="Back-off restarting failed container coredns in pod coredns-55cb58b774-abc"'
    )


def test_discover_pod_targets_reads_pack_components():
    targets = discover_pod_targets(PACKS)
    by_source = {t.source: t for t in targets}
    assert "nvidia-device-plugin-logs" in by_source
    assert by_source["nvidia-device-plugin-logs"].namespace == "kube-system"
    assert by_source["nvidia-device-plugin-logs"].label_selector == "app=nvidia-device-plugin-daemonset"
    assert "gpu-operator-logs" in by_source
    assert "pod_log" in by_source
    assert by_source["pod_log"].namespace is None
    assert by_source["pod_log"].label_selector == "app=vllm"

    custom = parse_pod_log_spec("pod_log=serving:app=my-vllm")
    assert custom == PodLogTarget(source="pod_log", namespace="serving", label_selector="app=my-vllm")


def test_collector_skips_historical_events_on_startup_and_tracks_count_increments():
    old_ev = _event("uid-old", count=3)
    fake = FakeKubeClient(events=[old_ev])
    collector = KubeCollector(fake, default_host="fallback-node")

    # 첫 기동: 기존 이벤트는 책갈피만 찍고 내보내지 않습니다(start_at: end).
    assert collector.step() == []

    # 새 이벤트 추가 + 기존 이벤트 재발(count 3 -> 4)
    new_ev = _event("uid-new", name="fresh-pod", count=1, host="worker-02")
    old_bumped = _event("uid-old", count=4, host="worker-01")
    fake.events = [old_bumped, new_ev]

    batch = collector.step()
    assert len(batch) == 2
    assert {(x.host, x.source) for x in batch} == {
        ("worker-01", "k8s-events"),
        ("worker-02", "k8s-events"),
    }

    # 변화가 없으면 중복 전송하지 않습니다.
    assert collector.step() == []


def test_collector_tails_pod_logs_without_duplicating_boundary_timestamps():
    pod = {
        "metadata": {
            "uid": "pod-uid-1",
            "namespace": "kube-system",
            "name": "nvidia-device-plugin-ds-xyz",
            "labels": {"app": "nvidia-device-plugin-daemonset"},
        },
        "spec": {
            "nodeName": "gpu-worker-01",
            "containers": [{"name": "nvidia-device-plugin-ctr"}],
        },
        "status": {"phase": "Running"},
    }
    fake = FakeKubeClient(pods=[pod])
    key = ("kube-system", "nvidia-device-plugin-ds-xyz", "nvidia-device-plugin-ctr")
    fake.logs[key] = [
        "2026-12-28T11:50:00.000000000Z old startup log before collector started",
        "2026-12-28T12:00:05.100000000Z ERROR Failed to initialize NVML: Unknown Error",
    ]
    collector = KubeCollector(
        fake,
        default_host="fallback",
        pod_targets=[
            PodLogTarget(
                source="nvidia-device-plugin-logs",
                namespace="kube-system",
                label_selector="app=nvidia-device-plugin-daemonset",
            )
        ],
        watch_events=False,
        started_at="2026-12-28T12:00:00.000000000Z",
    )

    first = collector.step()
    assert len(first) == 1
    assert first[0].host == "gpu-worker-01"
    assert first[0].source == "nvidia-device-plugin-logs"
    assert first[0].line == "ERROR Failed to initialize NVML: Unknown Error"
    assert first[0].at == "2026-12-28T12:00:05Z"

    # 같은 줄만 남아 있을 때는 sinceTime 경계가 겹쳐도 중복 방출하지 않습니다.
    assert collector.step() == []

    # 새 로그가 한 줄 더 찍히면 그 줄만 나옵니다.
    fake.logs[key].append("2026-12-28T12:00:09.000000000Z Panic: runtime error")
    second = collector.step()
    assert [x.line for x in second] == ["Panic: runtime error"]


def test_end_to_end_kube_watch_to_server_to_unknown_draft(tmp_path):
    """kube_watch → T2 서버 `/lines` → Known / Normal 폐기 / Unknown 포착 → `t2 unknown draft` 전 구간 검증."""
    db_path = tmp_path / "e2e.db"
    hub = Hub(PACKS, Store(db_path))

    def post_inproc(url: str, body: bytes, headers: dict) -> bytes:
        path = urlparse(url).path
        code, resp = _invoke_http(hub, "POST", path, body, headers)
        assert code == 200
        return resp

    fake = FakeKubeClient(events=[])
    collector = KubeCollector(fake, default_host="t2-k8s-node")
    shipper = LineShipper("http://127.0.0.1:8420", post=post_inproc)
    collector.prime()

    fake.events = [
        # 1) Normal 이벤트 -> T2 에서 즉시 폐기
        _event(
            "e-normal",
            ev_type="Normal",
            reason="Pulled",
            message="Successfully pulled image busybox:1.36",
        ),
        # 2) 팩에 이미 있는 Known K8s 이벤트 (FailedMount -> K8S-4019) -> Known 적중
        _event(
            "e-known",
            ev_type="Warning",
            reason="FailedMount",
            message='MountVolume.SetUp failed for volume "cfg" : secret "s" not found',
        ),
        # 3) 팩에 아직 없는 신규 K8s Warning -> Unknown(UNK-*) 으로 수집
        _event(
            "e-unknown",
            ev_type="Warning",
            reason="HostPortConflict",
            message="0/1 nodes are available: 1 node(s) didn't have free ports for the requested pod ports.",
        ),
    ]

    outgoing = collector.step()
    assert len(outgoing) == 3
    stats = shipper.ship(outgoing)
    assert stats.sent == 3
    assert stats.errors == 0
    # Known 1건 + Unknown 1건 저장, Normal 1건 폐기
    assert stats.stored == 2

    eps = hub.store.episodes()
    verdicts = {e.verdict for e in eps}
    assert verdicts == {"known", "unknown"}

    # 수집된 DB 에서 곧바로 미분류 팩 초안 생성
    draft_out = tmp_path / "drafts"
    rc = cli.main([
        "unknown",
        "draft",
        "--db",
        str(db_path),
        "--packs",
        str(PACKS),
        "--out",
        str(draft_out),
    ])
    assert rc == 0
    yamls = list(draft_out.rglob("*.yaml"))
    assert len(yamls) == 1
    doc = yaml.safe_load(yamls[0].read_text(encoding="utf-8"))
    rec = record_from(doc)
    assert rec.status is Status.DRAFT
    assert rec.signatures[0].source == "k8s-events"
    assert 'reason="HostPortConflict"' in rec.signatures[0].pattern
