"""Pack 생성기가 현재의 간결한 workaround 형식을 계속 만드는지 검사합니다."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
IMPORT = ROOT / "tools" / "import"
sys.path.insert(0, str(IMPORT))

from common import load_yaml, render_workaround  # noqa: E402
from k8s_events import main as k8s_events_main  # noqa: E402
from kube_gpu import main as kube_gpu_main  # noqa: E402
from xid import BUCKETS, workaround_lines  # noqa: E402


def _assert_concise(lines: list[str]) -> None:
    text = "\n".join(lines)
    assert 2 <= len(lines) <= 4
    assert len(text) <= 500
    assert "세부 절차는 아래 NVIDIA 원문" not in text


def test_every_named_generator_exists() -> None:
    pattern = re.compile(r"^# 자동 생성 — (tools/import/[^.]+\.py)")
    for path in ROOT.glob("packs/*/issues/*.yaml"):
        first = path.read_text(encoding="utf-8").splitlines()[0]
        matched = pattern.match(first)
        assert matched, f"{path}: 생성기 표시가 없습니다"
        assert (ROOT / matched.group(1)).is_file(), f"{path}: 생성기가 없습니다"


def test_structured_workarounds_render_concisely() -> None:
    count = 0
    for path in sorted((IMPORT / "workarounds").glob("*.yaml")):
        for entry in load_yaml(path).values():
            _assert_concise(render_workaround(entry))
            count += 1
    assert count == 110


def test_k8s_event_generator_matches_pack() -> None:
    assert k8s_events_main(["--check", "--packs", str(ROOT / "packs")]) == 0


def test_kube_gpu_generator_matches_pack() -> None:
    assert kube_gpu_main(["--check", "--out", str(ROOT / "packs" / "kube-gpu" / "issues")]) == 0


def test_xid_workaround_renderer_is_concise() -> None:
    for code, bucket in enumerate(BUCKETS, start=1):
        _assert_concise(
            workaround_lines(
                {"code": str(code), "immediate": bucket, "investigatory": ""},
                {},
            )
        )

    # 긴 리셋 절차와 재발 시 조사까지 붙어도 네 줄을 넘기지 않습니다.
    _assert_concise(
        workaround_lines(
            {"code": "79", "immediate": "RESTART_BM", "investigatory": "CONTACT_SUPPORT"},
            {},
        )
    )
