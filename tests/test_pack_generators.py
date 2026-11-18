"""Kubernetes pack 생성기가 현재 레코드를 재현하는지 검사합니다."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMPORT = ROOT / "tools" / "import"
sys.path.insert(0, str(IMPORT))

from common import load_yaml, render_workaround  # noqa: E402
from k8s_events import main as k8s_events_main  # noqa: E402
from kube_gpu import main as kube_gpu_main  # noqa: E402


def _assert_concise(lines: list[str]) -> None:
    text = "\n".join(lines)
    assert 2 <= len(lines) <= 4
    assert len(text) <= 500


def test_kubernetes_generated_records_name_an_existing_generator() -> None:
    marker = re.compile(r"^# 자동 생성 — (tools/import/[^.]+\.py)")
    for pack in ("kubernetes", "kube-gpu"):
        for path in (ROOT / "packs" / pack / "issues").glob("*.yaml"):
            first = path.read_text(encoding="utf-8").splitlines()[0]
            matched = marker.match(first)
            assert matched, f"{path}: 생성기 표시가 없습니다"
            assert (ROOT / matched.group(1)).is_file()


def test_kubernetes_workaround_sources_render_concisely() -> None:
    count = 0
    for name in ("alerts.yaml", "k8s_cve.yaml"):
        for entry in load_yaml(IMPORT / "workarounds" / name).values():
            _assert_concise(render_workaround(entry))
            count += 1
    assert count > 0


def test_k8s_event_generator_matches_pack() -> None:
    assert k8s_events_main(["--check", "--packs", str(ROOT / "packs")]) == 0


def test_kube_gpu_generator_matches_pack() -> None:
    assert kube_gpu_main(["--check", "--out", str(ROOT / "packs" / "kube-gpu" / "issues")]) == 0
