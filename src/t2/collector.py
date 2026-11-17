"""읽기 전용 환경 수집기.

Pack은 필요한 component/source 이름을 선언합니다. 실제 명령은 코드의 allowlist registry가
소유하므로 Pack에 임의 명령을 넣어도 실행되지 않습니다. 명령 하나가 멈추거나 출력이
폭주해도 timeout과 bounded tail buffer로 나머지 수집을 계속합니다.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import yaml

from .models import CollectionAttempt, Environment, MetricSample, Observation

DEFAULT_COMPONENT_TIMEOUT = 8.0
DEFAULT_OBSERVATION_TIMEOUT = 15.0
DEFAULT_COMPONENT_BYTES = 64 * 1024
DEFAULT_OBSERVATION_BYTES = 1024 * 1024
DEFAULT_STDERR_BYTES = 16 * 1024


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class _TailBuffer:
    """전체 크기는 세되 메모리에는 마지막 limit 바이트만 둡니다."""

    def __init__(self, limit: int):
        self.limit = max(1, limit)
        self.data = bytearray()
        self.total = 0
        self.truncated = False
        self._lock = threading.Lock()

    def append(self, chunk: bytes) -> None:
        with self._lock:
            self.total += len(chunk)
            self.data.extend(chunk)
            if len(self.data) > self.limit:
                del self.data[: len(self.data) - self.limit]
                self.truncated = True

    def text(self) -> str:
        with self._lock:
            return bytes(self.data).decode("utf-8", errors="replace")


@dataclass(frozen=True)
class CommandResult:
    status: str
    stdout: str = ""
    stderr: str = ""
    exit_code: int | None = None
    duration_ms: int = 0
    truncated: bool = False
    stdout_bytes: int = 0
    error: str | None = None


def _drain(pipe, buffer: _TailBuffer) -> None:
    try:
        while chunk := pipe.read(64 * 1024):
            buffer.append(chunk)
    except (OSError, ValueError):
        pass  # timeout 경로에서 부모가 pipe를 닫을 수 있습니다.


_ENV = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _expand(command: tuple[str, ...], environ: dict[str, str]) -> tuple[str, ...]:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in environ:
            raise KeyError(name)
        return environ[name]

    return tuple(_ENV.sub(replace, arg) for arg in command)


def run_command(
    command: tuple[str, ...],
    *,
    timeout: float,
    max_bytes: int,
    environ: dict[str, str] | None = None,
    terminate_grace: float = 0.3,
) -> CommandResult:
    """명령을 새 프로세스 그룹에서 실행하고 출력은 bounded tail로 읽습니다."""
    started = time.monotonic()
    environ = dict(os.environ if environ is None else environ)
    try:
        resolved = _expand(command, environ)
    except KeyError as exc:
        return CommandResult(
            status="unavailable",
            error=f"환경 변수 {exc.args[0]}가 설정되지 않았습니다",
        )

    try:
        proc = subprocess.Popen(
            resolved,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=environ,
            start_new_session=True,
        )
    except FileNotFoundError:
        return CommandResult(status="unavailable", error=f"명령을 찾지 못했습니다: {resolved[0]}")
    except OSError as exc:
        return CommandResult(status="unavailable", error=f"명령을 시작하지 못했습니다: {exc}")

    stdout = _TailBuffer(max_bytes)
    stderr = _TailBuffer(DEFAULT_STDERR_BYTES)
    threads = [
        threading.Thread(target=_drain, args=(proc.stdout, stdout), daemon=True),
        threading.Thread(target=_drain, args=(proc.stderr, stderr), daemon=True),
    ]
    for thread in threads:
        thread.start()

    timed_out = False
    still_running = False
    try:
        proc.wait(timeout=max(0.01, timeout))
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=terminate_grace)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                proc.wait(timeout=terminate_grace)
            except subprocess.TimeoutExpired:
                # D-state처럼 커널에서 반환하지 않는 프로세스를 기다리며 수집 전체를
                # 멈추지 않습니다. pipe를 닫고 이 소스만 timeout으로 남깁니다.
                still_running = True

    if still_running:
        for pipe in (proc.stdout, proc.stderr):
            try:
                pipe.close()
            except OSError:
                pass
    for thread in threads:
        thread.join(timeout=0.5)

    duration = int((time.monotonic() - started) * 1000)
    out = stdout.text()
    err = stderr.text().strip()
    if timed_out:
        message = f"{timeout:g}초 안에 끝나지 않아 중단했습니다"
        if still_running:
            message += "; 프로세스가 종료 신호에도 응답하지 않습니다"
        return CommandResult(
            status="timed_out",
            stdout=out,
            stderr=err,
            exit_code=proc.poll(),
            duration_ms=duration,
            truncated=stdout.truncated,
            stdout_bytes=stdout.total,
            error=message,
        )

    code = proc.returncode
    return CommandResult(
        status="collected" if code == 0 else "failed",
        stdout=out,
        stderr=err,
        exit_code=code,
        duration_ms=duration,
        truncated=stdout.truncated,
        stdout_bytes=stdout.total,
        error=None if code == 0 else (err or f"종료 코드 {code}"),
    )


VersionParser = Callable[[str], str]


@dataclass(frozen=True)
class CollectorDefinition:
    command: tuple[str, ...]
    parser: VersionParser | None = None
    timeout: float = DEFAULT_COMPONENT_TIMEOUT
    max_bytes: int = DEFAULT_COMPONENT_BYTES
    alternatives: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class CollectorRegistry:
    components: dict[str, CollectorDefinition]
    observations: dict[str, CollectorDefinition]


_VERSION = re.compile(r"(?<![A-Za-z0-9])v?(\d+(?:\.\d+)+(?:[-+][0-9A-Za-z.-]+)?)")


def _first_version(text: str) -> str:
    matched = _VERSION.search(text)
    if not matched:
        raise ValueError("출력에서 버전을 찾지 못했습니다")
    return matched.group(1)


def _nvidia_driver(text: str) -> str:
    values = {line.strip() for line in text.splitlines() if line.strip()}
    if not values:
        raise ValueError("nvidia-smi가 드라이버 버전을 출력하지 않았습니다")
    if len(values) > 1:
        raise ValueError(f"GPU마다 드라이버 버전이 다릅니다: {', '.join(sorted(values))}")
    return _first_version(values.pop())


def _image_version(text: str) -> str:
    """컨테이너 이미지 태그의 배포 suffix를 제외한 구성 요소 버전."""
    version = _first_version(text)
    return re.sub(r"-\d+$", "", version)


def _kubernetes_server(text: str) -> str:
    try:
        value = json.loads(text)["serverVersion"]["gitVersion"]
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise ValueError("kubectl JSON에서 serverVersion.gitVersion을 읽지 못했습니다") from exc
    return _first_version(str(value))


def default_registry() -> CollectorRegistry:
    """코드가 검토한 읽기 전용 명령만 실행 가능한 기본 registry."""
    components = {
        "kernel": CollectorDefinition(("uname", "-r"), _first_version),
        "nvidia-driver": CollectorDefinition(
            ("nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"),
            _nvidia_driver,
        ),
        "cuda": CollectorDefinition(("nvcc", "--version"), _first_version),
        "vllm": CollectorDefinition(
            ("python", "-c", "import vllm; print(vllm.__version__)"), _first_version
        ),
        "kubernetes": CollectorDefinition(("kubectl", "version", "-o", "json"), _kubernetes_server),
        "kube-apiserver": CollectorDefinition(
            ("kubectl", "version", "-o", "json"), _kubernetes_server
        ),
        "kubelet": CollectorDefinition(("kubelet", "--version"), _first_version),
        "containerd": CollectorDefinition(("containerd", "--version"), _first_version),
        "runc": CollectorDefinition(("runc", "--version"), _first_version),
        "etcd": CollectorDefinition(
            (
                "kubectl", "-n", "kube-system", "get", "pod", "-l", "component=etcd",
                "-o", "jsonpath={.items[0].spec.containers[0].image}",
            ),
            _image_version,
        ),
        "coredns": CollectorDefinition(
            (
                "kubectl", "-n", "kube-system", "get", "deploy", "coredns",
                "-o", "jsonpath={.spec.template.spec.containers[0].image}",
            ),
            _image_version,
        ),
        "ingress-nginx": CollectorDefinition(
            (
                "kubectl", "get", "pods", "-A", "-l",
                "app.kubernetes.io/name=ingress-nginx,app.kubernetes.io/component=controller",
                "-o", "jsonpath={.items[0].spec.containers[0].image}",
            ),
            _image_version,
        ),
        "csi-driver-nfs": CollectorDefinition(
            (
                "kubectl", "-n", "kube-system", "get", "pods", "-l", "app=csi-nfs-controller",
                "-o", "jsonpath={.items[0].spec.containers[?(@.name==\"nfs\")].image}",
            ),
            _image_version,
        ),
    }
    observations = {
        "dmesg": CollectorDefinition(
            ("dmesg", "--time-format", "iso"),
            timeout=DEFAULT_OBSERVATION_TIMEOUT,
            max_bytes=DEFAULT_OBSERVATION_BYTES,
            alternatives=(
                ("journalctl", "-k", "-b", "--no-pager", "-o", "short-iso"),
                ("journalctl", "-k", "--no-pager", "-o", "short-iso"),
            ),
        ),
        "nvidia-smi": CollectorDefinition(
            ("nvidia-smi", "-q"),
            timeout=DEFAULT_OBSERVATION_TIMEOUT,
            max_bytes=DEFAULT_OBSERVATION_BYTES,
        ),
        "alertmanager": CollectorDefinition(
            (
                "amtool", "alert", "query", "-o", "extended",
                "--alertmanager.url", "${ALERTMANAGER_URL}",
            ),
            timeout=DEFAULT_OBSERVATION_TIMEOUT,
            max_bytes=DEFAULT_OBSERVATION_BYTES,
        ),
        "k8s-events": CollectorDefinition(
            (
                "kubectl", "get", "events", "-A", "-o",
                'jsonpath={range .items[*]}{.metadata.namespace}/{.involvedObject.kind}/'
                '{.involvedObject.name} type="{.type}" reason="{.reason}" '
                'message="{.message}"{"\\n"}{end}',
            ),
            timeout=DEFAULT_OBSERVATION_TIMEOUT,
            max_bytes=DEFAULT_OBSERVATION_BYTES,
        ),
        "infiniband": CollectorDefinition(
            (
                "sh", "-c",
                'for p in /sys/class/infiniband/*/ports/*; do [ -e "$p/state" ] && '
                'echo "$p state=$(cat $p/state) phys_state=$(cat $p/phys_state) '
                'link_layer=$(cat $p/link_layer)"; done; true',
            ),
            timeout=DEFAULT_OBSERVATION_TIMEOUT,
            max_bytes=DEFAULT_OBSERVATION_BYTES,
        ),
        "smartd": CollectorDefinition(
            ("journalctl", "-t", "smartd", "--since", "-1d", "--no-pager", "-o", "cat"),
            timeout=DEFAULT_OBSERVATION_TIMEOUT,
            max_bytes=DEFAULT_OBSERVATION_BYTES,
        ),
        "pod_log": CollectorDefinition(
            ("kubectl", "logs", "-l", "app=vllm", "--tail=2000"),
            timeout=DEFAULT_OBSERVATION_TIMEOUT,
            max_bytes=DEFAULT_OBSERVATION_BYTES,
        ),
        "nvidia-device-plugin-logs": CollectorDefinition(
            (
                "kubectl", "logs", "-A", "-l",
                "app.kubernetes.io/name=nvidia-device-plugin",
                "--all-containers=true", "--tail=2000", "--prefix=true",
            ),
            timeout=DEFAULT_OBSERVATION_TIMEOUT,
            max_bytes=DEFAULT_OBSERVATION_BYTES,
        ),
        "gpu-operator-device-plugin-logs": CollectorDefinition(
            (
                "kubectl", "logs", "-A", "-l", "app=nvidia-device-plugin-daemonset",
                "--all-containers=true", "--tail=2000", "--prefix=true",
            ),
            timeout=DEFAULT_OBSERVATION_TIMEOUT,
            max_bytes=DEFAULT_OBSERVATION_BYTES,
        ),
        "gpu-operator-validator-logs": CollectorDefinition(
            (
                "kubectl", "logs", "-A", "-l", "app=nvidia-operator-validator",
                "--all-containers=true", "--tail=2000", "--prefix=true",
            ),
            timeout=DEFAULT_OBSERVATION_TIMEOUT,
            max_bytes=DEFAULT_OBSERVATION_BYTES,
        ),
        "gpu-operator-logs": CollectorDefinition(
            (
                "kubectl", "logs", "-A", "-l", "app=gpu-operator",
                "--all-containers=true", "--tail=2000", "--prefix=true",
            ),
            timeout=DEFAULT_OBSERVATION_TIMEOUT,
            max_bytes=DEFAULT_OBSERVATION_BYTES,
        ),
        "nvidia-dra-driver-logs": CollectorDefinition(
            (
                "kubectl", "logs", "-A", "-l",
                "app.kubernetes.io/name=dra-driver-nvidia-gpu",
                "--all-containers=true", "--tail=2000", "--prefix=true",
            ),
            timeout=DEFAULT_OBSERVATION_TIMEOUT,
            max_bytes=DEFAULT_OBSERVATION_BYTES,
        ),
        "hami-scheduler-logs": CollectorDefinition(
            (
                "kubectl", "logs", "-A", "-l",
                "app.kubernetes.io/component=hami-scheduler",
                "--all-containers=true", "--tail=2000", "--prefix=true",
            ),
            timeout=DEFAULT_OBSERVATION_TIMEOUT,
            max_bytes=DEFAULT_OBSERVATION_BYTES,
        ),
    }
    return CollectorRegistry(components=components, observations=observations)


@dataclass(frozen=True)
class CollectionPlan:
    components: tuple[str, ...]
    observations: tuple[str, ...]
    metrics: dict[str, tuple[str, ...]]


def _unique(items: list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(items))


def load_collection_plan(packs_dir: Path, selected: set[str] | None = None) -> CollectionPlan:
    components: list[str] = []
    observations: list[str] = []
    metrics: dict[str, list[str]] = {}
    found: set[str] = set()
    for pack in sorted(packs_dir.iterdir()):
        if not pack.is_dir() or (selected is not None and pack.name not in selected):
            continue
        path = pack / "components.yaml"
        if not path.is_file():
            continue
        found.add(pack.name)
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        components.extend(str(item["name"]) for item in raw.get("components", []))
        observations.extend(str(item["source"]) for item in raw.get("observations", []))
        for item in raw.get("metrics", []):
            source = str(item["source"])
            metrics.setdefault(source, []).extend(str(name) for name in item.get("names", []))

    if selected is not None:
        missing = selected - found
        if missing:
            raise ValueError(f"그런 Pack이 없습니다: {', '.join(sorted(missing))}")
    return CollectionPlan(
        components=_unique(components),
        observations=_unique(observations),
        metrics={source: _unique(names) for source, names in metrics.items()},
    )


def load_metric_files(
    inputs: list[str | Path],
    allowed: dict[str, tuple[str, ...]] | None = None,
) -> list[MetricSample]:
    """YAML 스냅샷과 ``source=Prometheus파일``을 모두 읽습니다."""
    from .prom import samples as prometheus_samples

    samples: list[MetricSample] = []
    for item in inputs:
        value = str(item)
        source, separator, filename = value.partition("=")
        if not separator:
            source, filename = "dcgm", value
        path = Path(filename)
        text = path.read_text(encoding="utf-8", errors="replace")
        try:
            raw = yaml.safe_load(text) or {}
        except yaml.YAMLError:
            raw = None
        rows = raw.get("metrics") if isinstance(raw, dict) else None
        if isinstance(rows, list):
            samples.extend(MetricSample(**row) for row in rows)
            continue
        keep = None if allowed is None else set(allowed.get(source, ()))
        samples.extend(prometheus_samples(text, source, _now(), keep))
    return samples


def _attempt(kind: str, name: str, at: str, result: CommandResult) -> CollectionAttempt:
    return CollectionAttempt(
        kind=kind,
        name=name,
        status=result.status,
        at=at,
        duration_ms=result.duration_ms,
        exit_code=result.exit_code,
        truncated=result.truncated,
        stdout_bytes=result.stdout_bytes,
        error=result.error,
    )


def collect_environment(
    plan: CollectionPlan,
    *,
    registry: CollectorRegistry | None = None,
    deadline: float = 60.0,
    max_observation_bytes: int = DEFAULT_OBSERVATION_BYTES,
    environ: dict[str, str] | None = None,
    metrics: list[MetricSample] | None = None,
) -> Environment:
    registry = registry or default_registry()
    started = time.monotonic()
    collected_at = _now()
    components: dict[str, str] = {}
    observations: list[Observation] = []
    attempts: list[CollectionAttempt] = []
    cache: dict[tuple[str, ...], CommandResult] = {}

    def execute(kind: str, name: str, definition: CollectorDefinition | None) -> CommandResult:
        if definition is None:
            return CommandResult(status="unavailable", error="allowlist collector가 없습니다")
        remaining = deadline - (time.monotonic() - started)
        if remaining <= 0:
            return CommandResult(status="timed_out", error="전체 수집 deadline을 초과했습니다")
        try:
            key = _expand(definition.command, dict(os.environ if environ is None else environ))
        except KeyError:
            key = definition.command
        if key in cache:
            return cache[key]
        limit = definition.max_bytes if kind == "component" else max_observation_bytes
        result = run_command(
            definition.command,
            timeout=min(definition.timeout, remaining),
            max_bytes=limit,
            environ=environ,
        )
        cache[key] = result
        return result

    for name in plan.components:
        definition = registry.components.get(name)
        result = execute("component", name, definition)
        if result.status == "collected" and definition and definition.parser:
            try:
                components[name] = definition.parser(result.stdout)
            except ValueError as exc:
                result = CommandResult(
                    **{**asdict(result), "status": "failed", "error": str(exc)}
                )
        attempts.append(_attempt("component", name, _now(), result))

    for source in plan.observations:
        definition = registry.observations.get(source)
        result = execute("observation", source, definition)
        if result.status != "collected" and definition:
            primary_error = result.error
            for alternative in definition.alternatives:
                fallback = run_command(
                    alternative,
                    timeout=min(definition.timeout, max(0.01, deadline - (time.monotonic() - started))),
                    max_bytes=max_observation_bytes,
                    environ=environ,
                )
                if fallback.status == "collected":
                    result = CommandResult(
                        **{
                            **asdict(fallback),
                            "error": (
                                f"{definition.command[0]} 실패 후 {alternative[0]} 사용"
                                + (f": {primary_error}" if primary_error else "")
                            ),
                        }
                    )
                    break
                result = fallback
        if result.stdout:
            observations.append(Observation(source=source, text=result.stdout, at=_now()))
        attempts.append(_attempt("observation", source, _now(), result))

    metric_samples = [
        sample
        for sample in (metrics or [])
        if sample.source in plan.metrics and sample.name in plan.metrics[sample.source]
    ]
    for source, names in plan.metrics.items():
        found = [sample for sample in metric_samples if sample.source == source and sample.name in names]
        attempts.append(
            CollectionAttempt(
                kind="metric",
                name=source,
                status="collected" if found else "skipped",
                at=_now(),
                error=None if found else "push 방식 지표 입력이 제공되지 않았습니다",
            )
        )

    return Environment(
        components=components,
        observations=observations,
        metrics=metric_samples,
        collection=attempts,
        collected_at=collected_at,
    )


def environment_dict(env: Environment) -> dict:
    return {
        "collected_at": env.collected_at,
        "resource": env.resource,
        "components": env.components,
        "observations": [asdict(item) for item in env.observations],
        "metrics": [asdict(item) for item in env.metrics],
        "collection": [asdict(item) for item in env.collection],
    }


def write_environment(env: Environment, path: Path | None) -> str:
    text = yaml.safe_dump(environment_dict(env), allow_unicode=True, sort_keys=False)
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return text
