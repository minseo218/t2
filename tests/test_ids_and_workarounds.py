"""이 브랜치가 추가한 Kubernetes 팩의 ID와 조치 형식을 검사합니다."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from t2.loader import load_pack

ROOT = Path(__file__).resolve().parents[1]
BOOK = yaml.safe_load((ROOT / "tools" / "import" / "ids.yaml").read_text(encoding="utf-8"))
RECORDS = []
for name in ("kubernetes", "kube-gpu"):
    records, _, _ = load_pack(ROOT / "packs" / name)
    RECORDS.extend(records)


def test_kubernetes_ids_are_numeric_and_unique() -> None:
    ids = [record.id for record in RECORDS]
    assert len(ids) == len(set(ids))
    for record_id in ids:
        assert re.fullmatch(r"(?:K8S|KGPU)-\d{4}", record_id), record_id


def test_generated_ids_are_reserved_in_the_id_book() -> None:
    booked = {rid for block in BOOK["ids"].values() for rid in block.values()}
    assert {record.id for record in RECORDS} <= booked


def test_kubernetes_workarounds_are_present_and_bounded() -> None:
    for record in RECORDS:
        text = (record.workaround or "").strip()
        assert text, record.id
        assert len(text) <= 500, record.id
        assert "TODO" not in text, record.id


def test_alerts_do_not_share_one_generic_action() -> None:
    alerts = [r for r in RECORDS if any(s.source == "alertmanager" for s in r.signatures)]
    first_lines = {r.workaround.splitlines()[0] for r in alerts}
    assert len(first_lines) >= len(alerts) // 2
