"""DCGM 공식 필드 기반 지표 레코드의 선언과 원문을 검사합니다."""

from __future__ import annotations

import argparse
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
RECORD = ROOT / "packs/nvidia-gpu/issues/GPU-2001.yaml"
FIELDS = "https://raw.githubusercontent.com/NVIDIA/DCGM/master/dcgmlib/dcgm_fields.h"
EXPECTED = {
    "id": "GPU-2001",
    "decided_by": ["metric"],
    "known_when": "metric",
    "metric": "DCGM_FI_DEV_ECC_DBE_VOL_TOTAL",
    "condition": "> 0",
}


def check() -> list[str]:
    raw = yaml.safe_load(RECORD.read_text(encoding="utf-8"))
    metric = (raw.get("metrics") or [{}])[0]
    actual = {
        "id": raw.get("id"),
        "decided_by": raw.get("decided_by"),
        "known_when": raw.get("known_when"),
        "metric": metric.get("name"),
        "condition": metric.get("condition"),
    }
    return [f"{key}: {actual[key]!r} != {value!r}" for key, value in EXPECTED.items() if actual[key] != value]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="팩 레코드 선언을 확인합니다")
    parser.add_argument("--verify", action="store_true", help="공식 DCGM 헤더의 필드 이름도 확인합니다")
    args = parser.parse_args(argv)
    problems = check()
    if args.verify:
        body = urllib.request.urlopen(FIELDS, timeout=30).read().decode("utf-8", "replace")  # noqa: S310
        if EXPECTED["metric"] not in body:
            problems.append(f"공식 DCGM 헤더에 {EXPECTED['metric']}가 없습니다")
    if problems:
        print("문제가 있습니다:", *problems, sep="\n  ")
        return 1
    print("DCGM 지표 레코드 확인 완료")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
