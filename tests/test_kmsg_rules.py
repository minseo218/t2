"""커널·드라이버 로그 규칙(LNX-2xxx 커널 / LNX-3xxx NIC / GPU-1xxx GPU)을 검사합니다.

규칙마다 샘플 로그로 세 가지를 봅니다.
  1. 규칙 도구(NVSentinel·gpud)의 원본 정규식이 그 샘플을 잡는가 — 샘플이 올바른지
  2. T2 레코드가 같은 샘플을 잡는가
  3. 다른 레코드는 아무것도 안 걸리는가 — 모든 팩을 통틀어
원본과 커널 소스에 실제로 있는지는 `python tools/import/kmsg.py --verify`가 봅니다(네트워크 필요).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest
import yaml

from t2.judge import judge
from t2.loader import load_packs
from t2.models import Environment, Observation, Verdict
from t2.normalize import normalize

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "import"))
from kmsg import check_derivation  # noqa: E402

RULES = yaml.safe_load((ROOT / "tools" / "import" / "kmsg_rules.yaml").read_text(encoding="utf-8"))["rules"]
RECORDS, MASKS, _ = load_packs(ROOT / "packs")
IDS = yaml.safe_load((ROOT / "tools" / "import" / "ids.yaml").read_text(encoding="utf-8"))["ids"]
for _rule in RULES:
    _rule["id"] = IDS[_rule["block"]][_rule["key"]]  # 대장에서 받은 번호


def _hits(text: str) -> set[str]:
    cleaned = normalize(text, MASKS)
    return {
        r.id
        for r in RECORDS
        if any(s.source == "dmesg" and s.pattern in cleaned for s in r.signatures)
    }


def test_every_rule_became_a_record() -> None:
    ids = {r.id for r in RECORDS}
    assert {rule["id"] for rule in RULES} <= ids


@pytest.mark.parametrize("rule", RULES, ids=lambda r: r["key"])
def test_signature_comes_from_the_original_rule(rule: dict) -> None:
    assert check_derivation(rule) == []


@pytest.mark.parametrize("rule", RULES, ids=lambda r: r["key"])
def test_sample_is_caught_by_the_original_and_only_by_this_record(rule: dict) -> None:
    assert re.search(rule["original"], rule["sample"]), "샘플이 원본 정규식에 맞지 않습니다"
    assert _hits(rule["sample"]) == {rule["id"]}


def test_judge_says_known_for_a_nic_fatal_error() -> None:
    rule = next(r for r in RULES if r["key"] == "Mlx5HealthCompromised")
    result = judge(RECORDS, Environment(observations=[Observation(source="dmesg", text=rule["sample"])]), MASKS)
    assert result.verdict is Verdict.KNOWN
    assert [e.record_id for e in result.evidence] == [rule["id"]]
    assert rule["id"].startswith("LNX-3")
