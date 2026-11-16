"""레코드 ID 체계와 조치(workaround)를 검사합니다.

- ID는 `팩접두사-숫자 4자리`(Xid는 GPU-XID-숫자 3자리)이고, 변환기가 만든 ID는 대장(ids.yaml)에 있습니다
- workaround는 사용자가 바로 실행할 핵심 확인·조치·복구 확인 2~4줄입니다
- 의미·영향·근거·벤더 원문을 workaround에 섞지 않습니다
- `t2 show`와 `t2 judge`가 전체 조치를 보여줍니다
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from t2.cli import main
from t2.loader import load_packs

ROOT = Path(__file__).resolve().parents[1]
RECORDS, _, _ = load_packs(ROOT / "packs")
BOOK = yaml.safe_load((ROOT / "tools" / "import" / "ids.yaml").read_text(encoding="utf-8"))
GENERATED = [r for r in RECORDS if not re.fullmatch(r"GPU-0\d{3}", r.id)]  # GPU-0002 등은 사람이 쓴 레코드


def test_ids_are_numbers() -> None:
    for r in RECORDS:
        assert re.fullmatch(r"(LNX|K8S|GPU|KGPU)-\d{4}|GPU-XID-\d{3}", r.id), r.id


def test_ids_are_unique_and_in_the_book() -> None:
    ids = [r.id for r in RECORDS]
    assert len(ids) == len(set(ids))
    booked = [rid for block in BOOK["ids"].values() for rid in block.values()]
    assert len(booked) == len(set(booked)), "대장에 같은 번호가 두 번 있습니다"
    for block, entries in BOOK["ids"].items():
        assert block in BOOK["blocks"]
        for rid in entries.values():
            assert rid.startswith(block), (block, rid)
    numbered = {r.id for r in GENERATED if not r.id.startswith("GPU-XID-")}
    assert numbered <= set(booked), sorted(numbered - set(booked))


@pytest.mark.parametrize("record", GENERATED, ids=lambda r: r.id)
def test_workaround_is_concise(record) -> None:
    text = (record.workaround or "").strip()
    assert text
    lines = text.splitlines()
    assert 2 <= len(lines) <= 4, f"2~4줄이 아닙니다: {record.id} ({len(lines)}줄)"
    assert len(text) <= 500, f"workaround가 너무 깁니다: {record.id} ({len(text)}자)"
    for marker in ("즉시 조치 [", "확인:", "조치:", "근거:", "NVIDIA 설명(원문):", "세부 절차는 아래 NVIDIA 원문"):
        assert marker not in text, f"상세 정보가 workaround에 남았습니다: {record.id} {marker}"
    assert "TODO" not in text


def test_alerts_are_not_one_big_group() -> None:
    alerts = [r for r in GENERATED if any(s.source == "alertmanager" for s in r.signatures)]
    firsts = {r.workaround.splitlines()[0] for r in alerts}
    assert len(firsts) >= len(alerts) // 2, f"경보 {len(alerts)}건이 조치 {len(firsts)}개로만 묶입니다"


def test_show_prints_the_whole_workaround(capsys) -> None:
    assert main(["show", "KubeletDown", "--packs", str(ROOT / "packs")]) == 0
    out = capsys.readouterr().out
    assert "kubelet 상태를 확인하고 복구합니다" in out


def test_show_unknown_id_fails(capsys) -> None:
    assert main(["show", "LNX-9999", "--packs", str(ROOT / "packs")]) == 1
    assert "그런 레코드가 없습니다" in capsys.readouterr().out


def test_judge_prints_workaround_for_known(tmp_path, capsys) -> None:
    env = tmp_path / "env.yaml"
    env.write_text(
        "observations:\n"
        "  - source: dmesg\n"
        "    text: 'NVRM: Xid (PCI:0000:65:00): 79, GPU has fallen off the bus'\n",
        encoding="utf-8",
    )
    assert main(["judge", "--env", str(env), "--packs", str(ROOT / "packs")]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Known")
    assert "── 조치" in out and "서버를 재부팅합니다" in out
