"""외부 반출 전 민감정보 제거, 정책 승인, 해시 연결 감사 로그.

원본 env.yaml은 로컬 진단을 위해 그대로 유지합니다. 외부용 사본은 항상 이 모듈에서
redact하며, 기본 정책은 외부 목적지를 모두 거부합니다. 이 모듈은 네트워크 전송을 하지
않고 검토 가능한 export bundle만 만듭니다.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import yaml

from .collector import environment_dict
from .models import CollectionAttempt, Environment, Observation


class EgressDenied(ValueError):
    pass


@dataclass(frozen=True)
class PrivacyPolicy:
    local_only: bool = True
    allowed_destinations: tuple[str, ...] = ()
    host_identifiers: tuple[str, ...] = ()
    customer_identifiers: tuple[str, ...] = ()


@dataclass(frozen=True)
class RedactionReport:
    environment: Environment
    counts: dict[str, int] = field(default_factory=dict)


_BEARER = re.compile(r"(?i)\b(Bearer\s+)([^\s,;]+)")
_AUTHORIZATION = re.compile(r"(?i)\b(Authorization\s*:\s*)(?!Bearer\b)([^\s,;]+)")
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|refresh[_-]?token|token|password|passwd|secret)"
    r"(\s*[:=]\s*)([^\s,;&]+)"
)
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_EMAIL = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![\w.-])")
_IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
_IPV6 = re.compile(r"(?<![\w:.])(?:[0-9A-Fa-f]{1,4}:){2,7}[0-9A-Fa-f]{0,4}(?![\w:.])")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Redactor:
    def __init__(self, policy: PrivacyPolicy, env: Environment):
        self.policy = policy
        self.counts: dict[str, int] = {}
        self.values: dict[str, dict[str, str]] = {}
        resource_hosts = [
            value
            for key, value in env.resource.items()
            if key in {"host.name", "k8s.node.name", "k8s.cluster.name"} and value
        ]
        self.known: dict[str, tuple[str, ...]] = {
            "HOST": tuple(dict.fromkeys([*resource_hosts, *policy.host_identifiers])),
            "CUSTOMER": policy.customer_identifiers,
        }

    def _placeholder(self, category: str, value: str) -> str:
        mapping = self.values.setdefault(category, {})
        if value not in mapping:
            mapping[value] = f"<{category}_{len(mapping) + 1}>"
            self.counts[category.lower()] = self.counts.get(category.lower(), 0) + 1
        return mapping[value]

    def _known_values(self, text: str) -> str:
        for category, values in self.known.items():
            for value in sorted(values, key=len, reverse=True):
                if value and value in text:
                    text = text.replace(value, self._placeholder(category, value))
        return text

    def redact(self, text: str | None) -> str | None:
        if text is None:
            return None
        text = self._known_values(text)
        text = _BEARER.sub(
            lambda m: m.group(1) + self._placeholder("TOKEN", m.group(2)), text
        )
        text = _AUTHORIZATION.sub(
            lambda m: m.group(1) + self._placeholder("SECRET", m.group(2)), text
        )
        text = _SECRET_ASSIGNMENT.sub(
            lambda m: m.group(1) + m.group(2) + self._placeholder("SECRET", m.group(3)),
            text,
        )
        text = _JWT.sub(lambda m: self._placeholder("TOKEN", m.group(0)), text)
        text = _EMAIL.sub(lambda m: self._placeholder("EMAIL", m.group(0)), text)

        def ipv4(match: re.Match[str]) -> str:
            try:
                ipaddress.IPv4Address(match.group(0))
            except ipaddress.AddressValueError:
                return match.group(0)
            return self._placeholder("IP", match.group(0))

        def ipv6(match: re.Match[str]) -> str:
            try:
                ipaddress.IPv6Address(match.group(0))
            except ipaddress.AddressValueError:
                return match.group(0)
            return self._placeholder("IP", match.group(0))

        text = _IPV4.sub(ipv4, text)
        return _IPV6.sub(ipv6, text)


def redact_environment(env: Environment, policy: PrivacyPolicy | None = None) -> RedactionReport:
    policy = policy or PrivacyPolicy()
    redactor = Redactor(policy, env)
    resource = {key: redactor.redact(value) or "" for key, value in env.resource.items()}
    observations = [
        Observation(source=item.source, text=redactor.redact(item.text) or "", at=item.at)
        for item in env.observations
    ]
    collection = [
        CollectionAttempt(
            kind=item.kind,
            name=item.name,
            status=item.status,
            at=item.at,
            duration_ms=item.duration_ms,
            exit_code=item.exit_code,
            truncated=item.truncated,
            stdout_bytes=item.stdout_bytes,
            error=redactor.redact(item.error),
        )
        for item in env.collection
    ]
    return RedactionReport(
        environment=Environment(
            components=dict(env.components),
            observations=observations,
            metrics=list(env.metrics),
            collection=collection,
            resource=resource,
            collected_at=env.collected_at,
        ),
        counts=dict(redactor.counts),
    )


def load_privacy_policy(path: Path | None) -> PrivacyPolicy:
    if path is None:
        return PrivacyPolicy()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"개인정보 정책은 객체여야 합니다: {path}")
    return PrivacyPolicy(
        local_only=bool(raw.get("local_only", True)),
        allowed_destinations=tuple(str(x) for x in raw.get("allowed_destinations", [])),
        host_identifiers=tuple(str(x) for x in raw.get("host_identifiers", [])),
        customer_identifiers=tuple(str(x) for x in raw.get("customer_identifiers", [])),
    )


def _destination_host(destination: str) -> str | None:
    parsed = urlparse(destination)
    return parsed.hostname


def _is_local(destination: str) -> bool:
    parsed = urlparse(destination)
    if parsed.scheme == "file":
        return True
    if parsed.scheme == "":
        return (
            destination in {"local", "local-review"}
            or destination.startswith("/")
            or destination.startswith("./")
            or destination.startswith("../")
        )
    host = parsed.hostname
    if host is None:
        return True
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def authorize_destination(policy: PrivacyPolicy, destination: str, *, approved: bool) -> bool:
    """목적지가 외부면 영구 정책 허용과 이번 실행 승인이 모두 필요합니다."""
    parsed = urlparse(destination)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise EgressDenied("목적지에는 자격 증명, query, fragment를 넣을 수 없습니다")
    if _is_local(destination):
        return False
    host = _destination_host(destination)
    if policy.local_only:
        raise EgressDenied("local_only 정책이 외부 목적지를 금지합니다")
    if not host or host not in policy.allowed_destinations:
        raise EgressDenied(f"정책 allowlist에 없는 목적지입니다: {host or destination}")
    if not approved:
        raise EgressDenied("외부 반출에는 이번 실행의 명시적 승인이 필요합니다")
    if parsed.scheme != "https":
        raise EgressDenied("외부 목적지는 HTTPS만 허용합니다")
    return True


def _last_event_hash(path: Path) -> str | None:
    if not path.is_file():
        return None
    last = ""
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                last = line
    if not last:
        return None
    try:
        return json.loads(last).get("event_hash")
    except json.JSONDecodeError:
        return "CORRUPT"


def append_audit(path: Path, event: dict) -> dict:
    """이전 이벤트 해시를 포함하는 append-only JSONL 감사 기록."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(event)
    payload["previous_hash"] = _last_event_hash(path)
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    payload["event_hash"] = _sha256(canonical.encode("utf-8"))
    line = json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n"
    fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, line.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    return payload


def prepare_export(
    env: Environment,
    *,
    input_bytes: bytes,
    destination: str,
    policy: PrivacyPolicy,
    approved: bool,
    output: Path,
    audit: Path,
) -> dict:
    input_hash = _sha256(input_bytes)
    try:
        external = authorize_destination(policy, destination, approved=approved)
    except EgressDenied as exc:
        append_audit(
            audit,
            {
                "at": _now(),
                "action": "denied",
                "destination": destination,
                "input_sha256": input_hash,
                "reason": str(exc),
                "transmitted": False,
            },
        )
        raise

    report = redact_environment(env, policy)
    bundle = {
        "schema_version": 1,
        "prepared_at": _now(),
        "destination": destination,
        "external": external,
        "transmitted": False,
        "input_sha256": input_hash,
        "redactions": report.counts,
        "environment": environment_dict(report.environment),
    }
    encoded = yaml.safe_dump(bundle, allow_unicode=True, sort_keys=False).encode("utf-8")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(encoded)
    try:
        os.chmod(output, 0o600)
    except OSError:
        pass
    append_audit(
        audit,
        {
            "at": _now(),
            "action": "prepared",
            "destination": destination,
            "external": external,
            "approved": approved,
            "input_sha256": input_hash,
            "output_sha256": _sha256(encoded),
            "redactions": report.counts,
            "transmitted": False,
        },
    )
    return bundle
