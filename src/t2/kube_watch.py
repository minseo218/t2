"""쿠버네티스 Event 및 팩 선언 파드 로그 상시 수집기 (`t2 kube-watch`).

노드의 `otelcol-contrib` 는 `journald -k`(`dmesg`)만 보내므로, 쿠버네티스 계층의
두 가지 스트림을 별도로 T2 서버(`POST /lines`)에 흘려보냅니다.

  1. **`k8s-events`** — 클러스터 Event 를 `packs/kubernetes/components.yaml` 과
     완전히 같은 한 줄 형식(`<ns>/<kind>/<name> type="<type>" reason="<reason>" message="<msg>"`)
     으로 변환해 전송합니다. 기동 시점 이전의 묵은 이벤트는 책갈피(`resourceVersion` +
     `(uid, count)`)만 찍고 건너뛰어 과거 장애가 재발로 쌓이지 않습니다(`start_at: end`).
  2. **팩 선언 파드 로그** — `packs/*/components.yaml` 의 `kubectl ... logs -l ...`
     관측 선언(`nvidia-device-plugin-logs`, `gpu-operator-*-logs`, `hami-scheduler-logs`,
     `pod_log` 등)을 자동으로 읽어 각 파드의 새 줄만 `sinceTime` 책갈피로 따라갑니다.

외부 패키지를 쓰지 않고 표준 라이브러리만 사용하며, 파드 안에서는 ServiceAccount
In-Cluster REST API 로, 노드 바깥에서는 `kubectl` 로 동일하게 동작합니다.
"""

from __future__ import annotations

import json
import os
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import yaml

from . import __version__

SA_TOKEN_PATH = Path("/var/run/secrets/kubernetes.io/serviceaccount/token")
SA_CA_PATH = Path("/var/run/secrets/kubernetes.io/serviceaccount/ca.crt")

# kubectl --timestamps=true / K8s API timestamps=true 가 앞에 붙이는 RFC3339(Nano) 접두어
_K8S_TS_PREFIX = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))\s(?P<rest>.*)$"
)


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_now_rfc3339_nano() -> str:
    now = datetime.now(UTC)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond * 1000:09d}Z"


def _normalize_iso(ts: str | None, fallback: str | None = None) -> str:
    if not ts:
        return fallback or utc_now_iso()
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return fallback or utc_now_iso()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Event 포매팅 및 호스트 귀속 ──────────────────────────────────────────


def format_k8s_event(ev: dict) -> str | None:
    """K8s core/v1 Event 객체를 팩 시그니처와 일치하는 한 줄로 바꿉니다."""
    if not isinstance(ev, dict):
        return None
    meta = ev.get("metadata") or {}
    involved = ev.get("involvedObject") or ev.get("regarding") or {}
    kind = str(involved.get("kind") or "").strip()
    name = str(involved.get("name") or "").strip()
    if not kind or not name:
        return None
    ns = str(meta.get("namespace") or involved.get("namespace") or "default").strip()
    ev_type = str(ev.get("type") or "Normal").strip()
    reason = str(ev.get("reason") or "").strip()
    raw_msg = str(ev.get("message") or ev.get("note") or "")
    # 줄바꿈·따옴표를 한 줄 규격 안에 안전하게 정리합니다.
    msg = " ".join(raw_msg.replace("\r", "\n").splitlines()).strip()
    return f'{ns}/{kind}/{name} type="{ev_type}" reason="{reason}" message="{msg}"'


def event_host(ev: dict, default_host: str) -> str:
    """Event 를 발생시킨 노드를 찾고, 클러스터 공통 이벤트면 기본 호스트를 돌려줍니다."""
    src = ev.get("source") or {}
    if isinstance(src, dict) and src.get("host"):
        return str(src["host"]).strip()
    involved = ev.get("involvedObject") or ev.get("regarding") or {}
    if isinstance(involved, dict) and involved.get("kind") == "Node" and involved.get("name"):
        return str(involved["name"]).strip()
    rep = str(ev.get("reportingInstance") or "").strip()
    if rep:
        return rep
    return default_host


def event_timestamp(ev: dict, fallback: str | None = None) -> str:
    meta = ev.get("metadata") or {}
    raw = (
        ev.get("lastTimestamp")
        or ev.get("eventTime")
        or ev.get("firstTimestamp")
        or (ev.get("series") or {}).get("lastObservedTime")
        or meta.get("creationTimestamp")
    )
    return _normalize_iso(raw, fallback=fallback)


def event_uid_and_count(ev: dict) -> tuple[str, int]:
    meta = ev.get("metadata") or {}
    uid = str(meta.get("uid") or f"{meta.get('namespace', '')}/{meta.get('name', '')}")
    series = ev.get("series") or {}
    raw_count = ev.get("count") or series.get("count") or 1
    try:
        count = max(1, int(raw_count))
    except (TypeError, ValueError):
        count = 1
    return uid, count


# ── 팩 선언 파드 로그 대상 탐색 ───────────────────────────────────────────


@dataclass(frozen=True)
class PodLogTarget:
    """수집할 쿠버네티스 파드 로그 소스 하나."""

    source: str
    label_selector: str
    namespace: str | None = None
    """None 이면 전체 네임스페이스에서 라벨로 찾습니다."""


def parse_pod_log_spec(spec: str) -> PodLogTarget:
    """`source=namespace:key=val` 또는 `source=key=val` 문자열을 파싱합니다."""
    source, sep, rhs = spec.partition("=")
    source = source.strip()
    rhs = rhs.strip()
    if not sep or not source or not rhs:
        raise ValueError(f"--pod-log 는 source=[namespace:]labelSelector 형식이어야 합니다: {spec!r}")
    if ":" in rhs:
        ns, _, selector = rhs.partition(":")
        return PodLogTarget(source=source, namespace=ns.strip() or None, label_selector=selector.strip())
    return PodLogTarget(source=source, namespace=None, label_selector=rhs)


def _target_from_cmd(source: str, cmd: list) -> PodLogTarget | None:
    if not isinstance(cmd, list) or not cmd or str(cmd[0]) != "kubectl":
        return None
    tokens = [str(x) for x in cmd]
    if "logs" not in tokens:
        return None
    namespace: str | None = None
    selector: str | None = None
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if tok in {"-n", "--namespace"} and i + 1 < len(tokens):
            namespace = tokens[i + 1]
            i += 2
            continue
        if tok.startswith("--namespace="):
            namespace = tok.split("=", 1)[1]
        elif tok in {"-l", "--selector"} and i + 1 < len(tokens):
            selector = tokens[i + 1]
            i += 2
            continue
        elif tok.startswith("-l="):
            selector = tok.split("=", 1)[1]
        elif tok.startswith("--selector="):
            selector = tok.split("=", 1)[1]
        i += 1
    if not selector:
        return None
    return PodLogTarget(source=source, namespace=namespace, label_selector=selector)


def discover_pod_targets(packs_dir: Path) -> list[PodLogTarget]:
    """`packs/*/components.yaml` 에서 `kubectl ... logs -l ...` 관측 대상을 자동 추출합니다."""
    seen: set[tuple[str, str | None, str]] = set()
    targets: list[PodLogTarget] = []
    if not packs_dir.is_dir():
        return targets
    for pack in sorted(packs_dir.iterdir()):
        comp = pack / "components.yaml"
        if not comp.is_file():
            continue
        try:
            doc = yaml.safe_load(comp.read_text(encoding="utf-8")) or {}
        except (yaml.YAMLError, OSError):
            continue
        for obs in doc.get("observations") or []:
            if not isinstance(obs, dict):
                continue
            src = str(obs.get("source") or "").strip()
            if not src:
                continue
            target = _target_from_cmd(src, obs.get("cmd") or [])
            if target is None:
                continue
            key = (target.source, target.namespace, target.label_selector)
            if key not in seen:
                seen.add(key)
                targets.append(target)
    return targets


# ── 쿠버네티스 API 클라이언트 (In-Cluster REST / kubectl 겸용) ────────────


class InClusterKubeClient:
    """파드 내부 ServiceAccount 토큰과 CA 로 Kubernetes API 서버를 직접 호출합니다."""

    def __init__(
        self,
        *,
        api_server: str | None = None,
        token_path: Path = SA_TOKEN_PATH,
        ca_path: Path = SA_CA_PATH,
        timeout: float = 15.0,
    ) -> None:
        if api_server:
            self.base = api_server.rstrip("/")
        else:
            host = os.environ["KUBERNETES_SERVICE_HOST"]
            port = os.environ.get("KUBERNETES_SERVICE_PORT", "443")
            wrapped = f"[{host}]" if ":" in host and not host.startswith("[") else host
            self.base = f"https://{wrapped}:{port}"
        self.token_path = token_path
        self.timeout = timeout
        if ca_path.is_file():
            self.ssl_ctx = ssl.create_default_context(cafile=str(ca_path))
        else:
            self.ssl_ctx = ssl.create_default_context()

    def _headers(self) -> dict[str, str]:
        token = self.token_path.read_text(encoding="utf-8").strip()
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "User-Agent": f"t2-kube-watch/{__version__}",
        }

    def _get_json(self, path: str, params: dict[str, str] | None = None) -> dict:
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers=self._headers())
        with urllib.request.urlopen(req, timeout=self.timeout, context=self.ssl_ctx) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    def list_events(self) -> tuple[str, list[dict]]:
        doc = self._get_json("/api/v1/events")
        rv = str((doc.get("metadata") or {}).get("resourceVersion") or "")
        return rv, list(doc.get("items") or [])

    def watch_events(self, resource_version: str, *, timeout_seconds: int = 30):
        """`watch=true` 스트림에서 `(event_type, event_object)` 를 한 줄씩 내놓습니다."""
        params = {
            "watch": "true",
            "timeoutSeconds": str(max(1, int(timeout_seconds))),
        }
        if resource_version:
            params["resourceVersion"] = resource_version
        url = self.base + "/api/v1/events?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers=self._headers())
        with urllib.request.urlopen(
            req, timeout=timeout_seconds + 10, context=self.ssl_ctx
        ) as resp:
            for raw in resp:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                item = json.loads(line)
                if isinstance(item, dict):
                    yield str(item.get("type") or ""), item.get("object") or {}

    def list_pods(self, namespace: str | None, label_selector: str) -> list[dict]:
        path = f"/api/v1/namespaces/{urllib.parse.quote(namespace)}/pods" if namespace else "/api/v1/pods"
        doc = self._get_json(path, {"labelSelector": label_selector})
        return list(doc.get("items") or [])

    def pod_logs(
        self,
        namespace: str,
        pod: str,
        container: str,
        *,
        since_time: str | None = None,
        tail_lines: int = 200,
    ) -> str:
        path = (
            f"/api/v1/namespaces/{urllib.parse.quote(namespace)}"
            f"/pods/{urllib.parse.quote(pod)}/log"
        )
        params: dict[str, str] = {
            "container": container,
            "timestamps": "true",
            "tailLines": str(tail_lines),
        }
        if since_time:
            params["sinceTime"] = since_time
        url = self.base + path + "?" + urllib.parse.urlencode(params)
        headers = self._headers()
        headers["Accept"] = "text/plain, */*"
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self.ssl_ctx) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            # 컨테이너 기동 전(ContainerCreating) 400 등은 조용히 건너뜁니다.
            if exc.code in {400, 404}:
                return ""
            raise


class KubectlKubeClient:
    """노드 또는 운영 환경의 `kubectl` 명령을 통해 동일한 인터페이스를 제공합니다."""

    def __init__(
        self,
        *,
        kubectl: str = "kubectl",
        kubeconfig: str | None = None,
        context: str | None = None,
        timeout: float = 15.0,
    ) -> None:
        self.kubectl = kubectl
        self.kubeconfig = kubeconfig
        self.context = context
        self.timeout = timeout

    def _base_cmd(self) -> list[str]:
        cmd = [self.kubectl]
        if self.kubeconfig:
            cmd += ["--kubeconfig", self.kubeconfig]
        if self.context:
            cmd += ["--context", self.context]
        return cmd

    def _run_json(self, args: list[str]) -> dict:
        proc = subprocess.run(
            [*self._base_cmd(), *args],
            capture_output=True,
            text=True,
            timeout=self.timeout,
            check=True,
        )
        return json.loads(proc.stdout or "{}")

    def list_events(self) -> tuple[str, list[dict]]:
        doc = self._run_json(["get", "events", "-A", "-o", "json"])
        rv = str((doc.get("metadata") or {}).get("resourceVersion") or "")
        return rv, list(doc.get("items") or [])

    def list_pods(self, namespace: str | None, label_selector: str) -> list[dict]:
        scope = ["-n", namespace] if namespace else ["-A"]
        doc = self._run_json(["get", "pods", *scope, "-l", label_selector, "-o", "json"])
        return list(doc.get("items") or [])

    def pod_logs(
        self,
        namespace: str,
        pod: str,
        container: str,
        *,
        since_time: str | None = None,
        tail_lines: int = 200,
    ) -> str:
        args = [
            "logs",
            "-n",
            namespace,
            pod,
            "-c",
            container,
            "--timestamps=true",
            f"--tail={tail_lines}",
        ]
        if since_time:
            args.append(f"--since-time={since_time}")
        proc = subprocess.run(
            [*self._base_cmd(), *args],
            capture_output=True,
            text=True,
            timeout=self.timeout,
            check=False,
        )
        if proc.returncode != 0:
            return ""
        return proc.stdout or ""


def auto_kube_client(
    *,
    kubeconfig: str | None = None,
    context: str | None = None,
    timeout: float = 15.0,
):
    """클러스터 내부 파드면 In-Cluster REST, 아니면 `kubectl` 클라이언트를 고릅니다."""
    if not kubeconfig and not context and os.environ.get("KUBERNETES_SERVICE_HOST") and SA_TOKEN_PATH.is_file():
        return InClusterKubeClient(timeout=timeout)
    return KubectlKubeClient(kubeconfig=kubeconfig, context=context, timeout=timeout)


# ── T2 서버 전송기 (`POST /lines`) ────────────────────────────────────────


@dataclass(frozen=True)
class OutgoingLine:
    host: str
    source: str
    line: str
    at: str


@dataclass
class ShipStats:
    sent: int = 0
    stored: int = 0
    batches: int = 0
    errors: int = 0
    hits: list[dict] = field(default_factory=list)


class LineShipper:
    """수집된 줄들을 `(host, source)` 별로 묶어 T2 서버 `/lines` 로 전송합니다."""

    def __init__(
        self,
        server_url: str,
        *,
        batch_size: int = 100,
        timeout: float = 10.0,
        dry_run: bool = False,
        out_stream=None,
        post=None,
    ) -> None:
        self.url = server_url.rstrip("/") + "/lines"
        self.batch_size = max(1, batch_size)
        self.timeout = timeout
        self.dry_run = dry_run
        self.out_stream = out_stream or sys.stdout
        self._post = post

    def ship(self, items: list[OutgoingLine]) -> ShipStats:
        stats = ShipStats()
        if not items:
            return stats

        grouped: dict[tuple[str, str], list[dict]] = {}
        for item in items:
            grouped.setdefault((item.host, item.source), []).append(
                {"line": item.line, "at": item.at}
            )

        for (host, source), rows in grouped.items():
            for start in range(0, len(rows), self.batch_size):
                chunk = rows[start : start + self.batch_size]
                payload = {"host": host, "source": source, "lines": chunk}
                if self.dry_run:
                    print(json.dumps(payload, ensure_ascii=False), file=self.out_stream)
                    stats.sent += len(chunk)
                    stats.batches += 1
                    continue

                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                headers = {
                    "Content-Type": "application/json",
                    "User-Agent": f"t2-kube-watch/{__version__}",
                }
                try:
                    if self._post is not None:
                        raw_resp = self._post(self.url, body, headers)
                        got = json.loads(raw_resp.decode("utf-8") if isinstance(raw_resp, bytes) else (raw_resp or "{}"))
                    else:
                        req = urllib.request.Request(
                            self.url,
                            data=body,
                            headers=headers,
                            method="POST",
                        )
                        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                            got = json.loads(resp.read().decode("utf-8") or "{}")
                    stats.sent += int(got.get("received", len(chunk)))
                    stats.stored += int(got.get("stored", 0))
                    stats.batches += 1
                    stats.hits.extend(got.get("hits") or [])
                except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
                    stats.errors += 1
                    print(f"전송 실패 ({host}/{source}, {len(chunk)}줄): {exc}", file=sys.stderr)
        return stats


# ── 상태 추적 및 수집 엔진 ───────────────────────────────────────────────


class KubeCollector:
    """Event 책갈피와 파드별 `sinceTime` 커서를 들고 새 줄만 뽑아내는 수집기."""

    def __init__(
        self,
        client,
        *,
        default_host: str | None = None,
        pod_targets: list[PodLogTarget] | None = None,
        watch_events: bool = True,
        started_at: str | None = None,
    ) -> None:
        self.client = client
        self.default_host = default_host or socket.gethostname()
        self.pod_targets = list(pod_targets or [])
        self.watch_events_enabled = watch_events
        self.started_at = started_at or utc_now_rfc3339_nano()

        self.resource_version: str = ""
        self._seen_events: dict[str, int] = {}
        self._primed: bool = False

        # (source, pod_uid, container) -> (last_rfc3339_ts, set_of_lines_at_that_ts)
        self._pod_cursors: dict[tuple[str, str, str], tuple[str, set[str]]] = {}

    def prime(self) -> None:
        """기동 시점의 기존 Event 들을 책갈피에만 기록해 과거 이벤트 재전송을 막습니다."""
        if self.watch_events_enabled:
            rv, items = self.client.list_events()
            self.resource_version = rv
            for ev in items:
                uid, count = event_uid_and_count(ev)
                self._seen_events[uid] = max(count, self._seen_events.get(uid, 0))
        self._primed = True

    def _consume_event(self, ev_type: str, ev: dict) -> OutgoingLine | None:
        if ev_type == "DELETED" or not isinstance(ev, dict):
            return None
        meta = ev.get("metadata") or {}
        rv = str(meta.get("resourceVersion") or "")
        if rv:
            self.resource_version = rv

        uid, count = event_uid_and_count(ev)
        prev = self._seen_events.get(uid, 0)
        if count <= prev:
            return None
        self._seen_events[uid] = count
        # 메모리 보호: 오래된 UID 가 무한히 늘어나지 않도록 상한을 둡니다.
        if len(self._seen_events) > 20000:
            keep = list(self._seen_events.items())[-10000:]
            self._seen_events = dict(keep)

        formatted = format_k8s_event(ev)
        if not formatted:
            return None
        return OutgoingLine(
            host=event_host(ev, self.default_host),
            source="k8s-events",
            line=formatted,
            at=event_timestamp(ev),
        )

    def poll_events(self) -> list[OutgoingLine]:
        """현재 Event 목록에서 새로 생기거나 `count` 가 증가한 항목만 뽑습니다."""
        rv, items = self.client.list_events()
        if rv:
            self.resource_version = rv
        out: list[OutgoingLine] = []
        for ev in items:
            got = self._consume_event("ADDED", ev)
            if got is not None:
                out.append(got)
        return out

    def poll_pod_logs(self) -> list[OutgoingLine]:
        """선언된 라벨 셀렉터들의 파드 컨테이너에서 마지막 커서 이후 새 로그만 읽습니다."""
        out: list[OutgoingLine] = []
        active_keys: set[tuple[str, str, str]] = set()

        for target in self.pod_targets:
            try:
                pods = self.client.list_pods(target.namespace, target.label_selector)
            except Exception as exc:  # noqa: BLE001
                print(
                    f"파드 목록 조회 실패 ({target.source} / {target.label_selector}): {exc}",
                    file=sys.stderr,
                )
                continue

            for pod in pods:
                meta = pod.get("metadata") or {}
                spec = pod.get("spec") or {}
                status = pod.get("status") or {}
                phase = str(status.get("phase") or "")
                if phase == "Pending":
                    continue
                ns = str(meta.get("namespace") or target.namespace or "default")
                pod_name = str(meta.get("name") or "")
                pod_uid = str(meta.get("uid") or f"{ns}/{pod_name}")
                node_name = str(spec.get("nodeName") or "").strip() or self.default_host
                if not pod_name:
                    continue

                containers = [
                    str(c.get("name"))
                    for c in (spec.get("containers") or [])
                    if isinstance(c, dict) and c.get("name")
                ]
                for cname in containers:
                    ckey = (target.source, pod_uid, cname)
                    active_keys.add(ckey)
                    last_ts, seen_at_ts = self._pod_cursors.get(ckey, (self.started_at, set()))
                    try:
                        raw_text = self.client.pod_logs(
                            ns,
                            pod_name,
                            cname,
                            since_time=last_ts,
                        )
                    except Exception as exc:  # noqa: BLE001
                        print(
                            f"파드 로그 조회 실패 ({ns}/{pod_name}/{cname}): {exc}",
                            file=sys.stderr,
                        )
                        continue

                    new_last_ts = last_ts
                    new_seen_at_ts = set(seen_at_ts)
                    for raw_line in raw_text.splitlines():
                        if not raw_line.strip():
                            continue
                        m = _K8S_TS_PREFIX.match(raw_line)
                        if m:
                            line_ts = m.group("ts")
                            msg = m.group("rest")
                        else:
                            line_ts = utc_now_rfc3339_nano()
                            msg = raw_line
                        if not msg.strip():
                            continue

                        if line_ts < new_last_ts:
                            continue
                        if line_ts == new_last_ts:
                            if msg in new_seen_at_ts:
                                continue
                            new_seen_at_ts.add(msg)
                        else:
                            new_last_ts = line_ts
                            new_seen_at_ts = {msg}

                        out.append(OutgoingLine(
                            host=node_name,
                            source=target.source,
                            line=msg,
                            at=_normalize_iso(line_ts),
                        ))
                    self._pod_cursors[ckey] = (new_last_ts, new_seen_at_ts)

        # 사라진 파드 커서 정리
        if len(self._pod_cursors) > 4096:
            self._pod_cursors = {
                k: v for k, v in self._pod_cursors.items() if k in active_keys
            }
        return out

    def step(self, *, include_existing: bool = False) -> list[OutgoingLine]:
        """한 주기 수집을 수행합니다."""
        if not self._primed:
            if include_existing:
                self._primed = True
            else:
                self.prime()
        lines: list[OutgoingLine] = []
        if self.watch_events_enabled:
            lines.extend(self.poll_events())
        if self.pod_targets:
            lines.extend(self.poll_pod_logs())
        return lines

    def run_forever(
        self,
        shipper: LineShipper,
        *,
        interval: float = 5.0,
        stop_event=None,
    ) -> None:
        """상시 실행 루프. In-Cluster 클라이언트는 watch 스트림을 우선 사용합니다."""
        self.prime()
        can_stream = self.watch_events_enabled and hasattr(self.client, "watch_events")
        next_pod_poll = 0.0

        while stop_event is None or not stop_event.is_set():
            now = time.monotonic()
            if self.pod_targets and now >= next_pod_poll:
                shipper.ship(self.poll_pod_logs())
                next_pod_poll = time.monotonic() + max(1.0, interval)

            if can_stream:
                watch_sec = max(1, int(interval))
                try:
                    pending: list[OutgoingLine] = []
                    for ev_type, obj in self.client.watch_events(
                        self.resource_version, timeout_seconds=watch_sec
                    ):
                        if ev_type == "ERROR":
                            # 410 Gone (resourceVersion 만료) → 다시 목록 책갈피 동기화
                            self.prime()
                            break
                        got = self._consume_event(ev_type, obj)
                        if got is not None:
                            pending.append(got)
                        if len(pending) >= shipper.batch_size:
                            shipper.ship(pending)
                            pending = []
                    if pending:
                        shipper.ship(pending)
                except (TimeoutError, socket.timeout):
                    pass
                except urllib.error.HTTPError as exc:
                    if exc.code == 410:
                        self.prime()
                    else:
                        print(f"Event watch 오류 (HTTP {exc.code}): {exc}", file=sys.stderr)
                        time.sleep(min(interval, 5.0))
                except Exception as exc:  # noqa: BLE001
                    print(f"Event watch 재연결 대기: {exc}", file=sys.stderr)
                    time.sleep(min(interval, 5.0))
            else:
                if self.watch_events_enabled:
                    try:
                        shipper.ship(self.poll_events())
                    except Exception as exc:  # noqa: BLE001
                        print(f"Event 조회 오류: {exc}", file=sys.stderr)
                if stop_event is not None:
                    stop_event.wait(max(0.5, interval))
                else:
                    time.sleep(max(0.5, interval))
