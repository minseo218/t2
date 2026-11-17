from __future__ import annotations

import sys
import time
from pathlib import Path

from t2.collector import (
    CollectionPlan,
    CollectorDefinition,
    CollectorRegistry,
    collect_environment,
    load_collection_plan,
    load_metric_files,
    run_command,
    write_environment,
)
from t2.cli import main
from t2.loader import load_environment
from t2.models import MetricSample


def _registry(
    *,
    components: dict[str, CollectorDefinition] | None = None,
    observations: dict[str, CollectorDefinition] | None = None,
) -> CollectorRegistry:
    return CollectorRegistry(components or {}, observations or {})


def test_timeout_returns_without_waiting_for_the_hung_command() -> None:
    started = time.monotonic()
    result = run_command(
        (
            sys.executable,
            "-c",
            "import time; print('before hang', flush=True); time.sleep(30)",
        ),
        timeout=0.1,
        max_bytes=1024,
    )
    elapsed = time.monotonic() - started
    assert result.status == "timed_out"
    assert "before hang" in result.stdout
    assert elapsed < 2


def test_large_output_is_bounded_and_keeps_the_tail() -> None:
    result = run_command(
        (sys.executable, "-c", "import os; os.write(1, b'a' * 200000 + b'END')"),
        timeout=2,
        max_bytes=1024,
    )
    assert result.status == "collected"
    assert result.truncated
    assert result.stdout_bytes == 200003
    assert len(result.stdout.encode()) <= 1024
    assert result.stdout.endswith("END")


def test_failed_command_keeps_partial_output_and_error() -> None:
    result = run_command(
        (
            sys.executable,
            "-c",
            "import sys; print('partial'); print('broken', file=sys.stderr); raise SystemExit(7)",
        ),
        timeout=2,
        max_bytes=1024,
    )
    assert result.status == "failed"
    assert result.exit_code == 7
    assert "partial" in result.stdout
    assert result.error == "broken"


def test_missing_environment_variable_is_unavailable() -> None:
    result = run_command(
        ("tool", "${REQUIRED_URL}"), timeout=1, max_bytes=1024, environ={}
    )
    assert result.status == "unavailable"
    assert "REQUIRED_URL" in result.error


def test_one_timeout_does_not_discard_successful_sources() -> None:
    registry = _registry(
        components={
            "fast": CollectorDefinition(
                (sys.executable, "-c", "print('version 1.2.3')"),
                lambda text: "1.2.3",
            )
        },
        observations={
            "hung": CollectorDefinition(
                (sys.executable, "-c", "import time; time.sleep(30)"),
                timeout=0.1,
                max_bytes=1024,
            )
        },
    )
    env = collect_environment(
        CollectionPlan(("fast",), ("hung",), {}), registry=registry, deadline=2
    )
    assert env.components == {"fast": "1.2.3"}
    assert {item.name: item.status for item in env.collection} == {
        "fast": "collected",
        "hung": "timed_out",
    }


def test_failed_source_keeps_its_partial_observation() -> None:
    registry = _registry(
        observations={
            "partial": CollectorDefinition(
                (
                    sys.executable,
                    "-c",
                    "import sys; print('evidence before failure'); raise SystemExit(3)",
                ),
                timeout=2,
                max_bytes=1024,
            )
        }
    )
    env = collect_environment(CollectionPlan((), ("partial",), {}), registry=registry)
    assert env.collection[0].status == "failed"
    assert env.observations[0].text.strip() == "evidence before failure"


def test_pack_commands_are_declarations_not_executable_code(tmp_path: Path) -> None:
    marker = tmp_path / "must-not-exist"
    pack = tmp_path / "packs" / "unsafe"
    pack.mkdir(parents=True)
    (pack / "components.yaml").write_text(
        "observations:\n"
        "  - source: not-allowlisted\n"
        f"    cmd: [touch, {marker}]\n",
        encoding="utf-8",
    )
    plan = load_collection_plan(tmp_path / "packs")
    env = collect_environment(plan, registry=_registry(), deadline=1)
    assert not marker.exists()
    assert env.collection[0].status == "unavailable"
    assert "allowlist" in env.collection[0].error


def test_duplicate_sources_are_collected_once_in_the_plan(tmp_path: Path) -> None:
    for name in ("one", "two"):
        pack = tmp_path / name
        pack.mkdir()
        (pack / "components.yaml").write_text(
            "components:\n  - name: kernel\nobservations:\n  - source: dmesg\n",
            encoding="utf-8",
        )
    plan = load_collection_plan(tmp_path)
    assert plan.components == ("kernel",)
    assert plan.observations == ("dmesg",)


def test_metric_snapshot_and_collection_status_are_serialized(tmp_path: Path) -> None:
    sample = MetricSample(source="dcgm", name="temperature", value=71, at="2026-11-15T00:00:00Z")
    env = collect_environment(
        CollectionPlan((), (), {"dcgm": ("temperature",)}),
        registry=_registry(),
        metrics=[sample],
    )
    path = tmp_path / "env.yaml"
    write_environment(env, path)
    loaded = load_environment(path)
    assert loaded.metrics == [sample]
    assert loaded.collection[0].kind == "metric"
    assert loaded.collection[0].status == "collected"


def test_metrics_from_undeclared_source_are_not_saved() -> None:
    env = collect_environment(
        CollectionPlan((), (), {"dcgm": ("temperature",)}),
        registry=_registry(),
        metrics=[MetricSample(source="other", name="temperature", value=71)],
    )
    assert env.metrics == []


def test_prometheus_metrics_keep_gpu_labels_and_declared_names_only(tmp_path: Path) -> None:
    snapshot = tmp_path / "dcgm.prom"
    snapshot.write_text(
        'DCGM_FI_DEV_ECC_DBE_VOL_TOTAL{gpu="0"} 0\n'
        'DCGM_FI_DEV_ECC_DBE_VOL_TOTAL{gpu="3",modelName="H100"} 2\n'
        'DCGM_FI_DEV_FB_FREE{gpu="0"} 81000\n',
        encoding="utf-8",
    )
    samples = load_metric_files(
        [f"dcgm={snapshot}"],
        {"dcgm": ("DCGM_FI_DEV_ECC_DBE_VOL_TOTAL",)},
    )
    assert len(samples) == 2
    assert samples[1].entity == {"gpu": "3", "modelName": "H100"}
    assert all(sample.name != "DCGM_FI_DEV_FB_FREE" for sample in samples)


def test_observation_uses_allowlisted_fallback_after_primary_failure() -> None:
    registry = _registry(
        observations={
            "kernel": CollectorDefinition(
                (sys.executable, "-c", "raise SystemExit(1)"),
                timeout=2,
                alternatives=((sys.executable, "-c", "print('fallback kernel log')"),),
            )
        }
    )
    env = collect_environment(CollectionPlan((), ("kernel",), {}), registry=registry)
    assert env.collection[0].status == "collected"
    assert env.observations[0].text.strip() == "fallback kernel log"


def test_collect_cli_writes_an_environment_file(tmp_path: Path) -> None:
    packs = tmp_path / "packs"
    pack = packs / "host"
    pack.mkdir(parents=True)
    (pack / "components.yaml").write_text(
        "components:\n  - name: kernel\n",
        encoding="utf-8",
    )
    output = tmp_path / "env.yaml"
    assert main(["collect", "--packs", str(packs), "--output", str(output)]) == 0
    env = load_environment(output)
    assert "kernel" in env.components
    assert env.collection[0].status == "collected"


def test_registry_parses_kubernetes_json_and_image_tags() -> None:
    from t2.collector import default_registry

    registry = default_registry()
    k8s = registry.components["kubernetes"].parser
    etcd = registry.components["etcd"].parser
    assert k8s and k8s('{"serverVersion":{"gitVersion":"v1.31.2"}}') == "1.31.2"
    assert etcd and etcd("registry.k8s.io/etcd:3.5.16-0") == "3.5.16"
