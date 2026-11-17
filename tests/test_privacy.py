from __future__ import annotations

import ast
import json
import stat
from pathlib import Path

import pytest
import yaml

from t2.cli import main
from t2.collector import write_environment
from t2.models import CollectionAttempt, Environment, Observation
from t2.privacy import (
    EgressDenied,
    PrivacyPolicy,
    authorize_destination,
    prepare_export,
    redact_environment,
)

ROOT = Path(__file__).resolve().parents[1]


def sensitive_environment() -> Environment:
    return Environment(
        resource={"host.name": "gpu-node-17", "service.name": "t2"},
        observations=[
            Observation(
                source="pod_log",
                text=(
                    "host=gpu-node-17 peer=10.23.4.8 email=operator@example.com "
                    "Authorization: Bearer secret-token password=hunter2 "
                    "jwt=eyJabcdefghijk.abcdefghijkl.mnopqrstuvwx "
                    "customer=acme-private version=1.24.4 PCI=0000:65:00.0"
                ),
            )
        ],
        collection=[
            CollectionAttempt(
                kind="observation",
                name="pod_log",
                status="failed",
                at="2026-11-15T00:00:00Z",
                error="request to 10.23.4.8 failed with token=another-secret",
            )
        ],
        collected_at="2026-11-15T00:00:00Z",
    )


def test_redaction_removes_sensitive_values_but_keeps_diagnostic_values() -> None:
    report = redact_environment(
        sensitive_environment(),
        PrivacyPolicy(customer_identifiers=("acme-private",)),
    )
    text = report.environment.observations[0].text
    for secret in (
        "gpu-node-17",
        "10.23.4.8",
        "operator@example.com",
        "secret-token",
        "hunter2",
        "acme-private",
    ):
        assert secret not in text
    assert "version=1.24.4" in text
    assert "PCI=0000:65:00.0" in text
    assert report.environment.resource["host.name"] == "<HOST_1>"
    assert "10.23.4.8" not in report.environment.collection[0].error
    assert sum(report.counts.values()) >= 7
    assert report.counts["host"] == 1


def test_default_policy_denies_external_destination() -> None:
    with pytest.raises(EgressDenied, match="local_only"):
        authorize_destination(PrivacyPolicy(), "https://api.example.com/upload", approved=True)


def test_allowlist_still_requires_per_run_approval() -> None:
    policy = PrivacyPolicy(local_only=False, allowed_destinations=("api.example.com",))
    with pytest.raises(EgressDenied, match="명시적 승인"):
        authorize_destination(policy, "https://api.example.com/upload", approved=False)
    assert authorize_destination(policy, "https://api.example.com/upload", approved=True)


@pytest.mark.parametrize(
    "destination",
    [
        "http://api.example.com/upload",
        "https://user:password@api.example.com/upload",
        "https://api.example.com/upload?token=secret",
        "api.example.com",
    ],
)
def test_unsafe_destination_forms_are_denied(destination: str) -> None:
    policy = PrivacyPolicy(local_only=False, allowed_destinations=("api.example.com",))
    with pytest.raises(EgressDenied):
        authorize_destination(policy, destination, approved=True)


def test_prepare_export_is_redacted_not_transmitted_and_audited(tmp_path: Path) -> None:
    env = sensitive_environment()
    policy = PrivacyPolicy(
        local_only=False,
        allowed_destinations=("api.example.com",),
        customer_identifiers=("acme-private",),
    )
    output = tmp_path / "export.yaml"
    audit = tmp_path / "audit.jsonl"
    raw = b"raw input bytes"
    bundle = prepare_export(
        env,
        input_bytes=raw,
        destination="https://api.example.com/upload",
        policy=policy,
        approved=True,
        output=output,
        audit=audit,
    )
    encoded = output.read_text(encoding="utf-8")
    assert "secret-token" not in encoded
    assert "10.23.4.8" not in encoded
    assert bundle["transmitted"] is False
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    event = json.loads(audit.read_text(encoding="utf-8"))
    assert event["action"] == "prepared"
    assert event["transmitted"] is False
    assert event["event_hash"]


def test_denied_export_writes_audit_but_no_bundle(tmp_path: Path) -> None:
    output = tmp_path / "must-not-exist.yaml"
    audit = tmp_path / "audit.jsonl"
    with pytest.raises(EgressDenied):
        prepare_export(
            sensitive_environment(),
            input_bytes=b"raw",
            destination="https://api.example.com/upload",
            policy=PrivacyPolicy(),
            approved=True,
            output=output,
            audit=audit,
        )
    assert not output.exists()
    event = json.loads(audit.read_text(encoding="utf-8"))
    assert event["action"] == "denied"
    assert event["transmitted"] is False


def test_audit_events_form_a_hash_chain(tmp_path: Path) -> None:
    audit = tmp_path / "audit.jsonl"
    for name in ("one", "two"):
        prepare_export(
            sensitive_environment(),
            input_bytes=name.encode(),
            destination="local-review",
            policy=PrivacyPolicy(),
            approved=False,
            output=tmp_path / f"{name}.yaml",
            audit=audit,
        )
    events = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    assert events[0]["previous_hash"] is None
    assert events[1]["previous_hash"] == events[0]["event_hash"]


def test_prepare_export_cli_defaults_to_local_only(tmp_path: Path, capsys) -> None:
    source = tmp_path / "env.yaml"
    write_environment(sensitive_environment(), source)
    code = main(
        [
            "prepare-export",
            "--env", str(source),
            "--destination", "https://api.example.com/upload",
            "--output", str(tmp_path / "out.yaml"),
            "--audit", str(tmp_path / "audit.jsonl"),
            "--approve",
        ]
    )
    assert code == 3
    assert "local_only" in capsys.readouterr().err


def test_only_explicit_source_verification_imports_a_network_client() -> None:
    """기본 진단·반출 경로는 무전송이며 ``verify --online``만 조회할 수 있습니다."""
    forbidden = {"requests", "httpx", "aiohttp", "urllib.request", "socket"}
    found: list[tuple[str, str]] = []
    for path in (ROOT / "src" / "t2").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for name in names:
                if name in forbidden:
                    found.append((path.name, name))
    assert found == [("verify.py", "urllib.request")]
