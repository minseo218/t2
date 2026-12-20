"""받아 온 레코드의 확인 명령(checks.py · 팩의 checks.yaml).

1. 조치 끝에 `확인:` 블록이 붙고, 원래 조치 문구는 그대로입니다.
2. 두 번 받아도 두 번 붙지 않습니다. 매일 갱신이 같은 결과를 내야 "그대로" 가 됩니다.
3. {n} 은 id 끝 번호, {versions} 는 레코드가 말하는 구성 요소의 version_cmd 입니다.
4. 받아 온 레코드는 빠짐없이 확인 명령이 있습니다. 새 종류가 생겼는데 규칙이
   없으면 여기서 멈춥니다. 쓰이지 않는 규칙도 잡습니다.
"""

from __future__ import annotations

from dataclasses import replace
from fnmatch import fnmatchcase
from pathlib import Path

import pytest
import yaml

from t2.checks import HEAD, Checks, Rule, commands_for, load, with_checks
from t2.models import Affected, IssueRecord, Package, Status

PACKS = Path(__file__).resolve().parent.parent / "packs"
OURS = ("linux", "nvidia-gpu", "vllm")


def rec(rid: str, workaround: str | None = "드라이버를 올립니다.", **kw) -> IssueRecord:
    return IssueRecord(id=rid, title=rid, status=Status.VERIFIED, workaround=workaround, **kw)


CHECKS = Checks(
    (
        Rule(("GPU-XID-*",), ("journalctl -k | grep -E 'NVRM: Xid .*: {n},'",)),
        Rule(("GPU-CVE-*",), ("{versions}",)),
    ),
    {"nvidia-driver": "nvidia-smi --query-gpu=driver_version --format=csv,noheader"},
)


def test_the_block_goes_after_what_was_there():
    out = with_checks(rec("GPU-XID-048"), CHECKS).workaround
    assert out.startswith("드라이버를 올립니다.\n\n확인:\n")
    assert "grep -E 'NVRM: Xid .*: 48,'" in out


def test_twice_is_the_same_as_once():
    once = with_checks(rec("GPU-XID-048"), CHECKS)
    assert with_checks(once, CHECKS) == once


def test_no_rule_leaves_the_record_alone():
    r = rec("LNX-0001")
    assert with_checks(r, CHECKS) is r


def test_an_empty_action_gets_only_the_checks():
    out = with_checks(rec("GPU-XID-079", workaround=None), CHECKS).workaround
    assert out.startswith(HEAD)


def test_versions_come_from_the_components_the_record_names():
    r = rec("GPU-CVE-2025-1", affected=[
        Affected(package=Package(name="nvidia-driver"), versions="<570"),
        Affected(package=Package(name="nvidia-driver-rtx"), versions="<570", alternative_to="nvidia-driver"),
    ])
    lines = commands_for(r, CHECKS)
    # rtx 는 version_cmd 가 없어 건너뜁니다. 같은 명령을 두 번 적지 않습니다.
    assert lines == ["nvidia-smi --query-gpu=driver_version --format=csv,noheader   # nvidia-driver 버전"]


@pytest.mark.parametrize("pack", OURS)
def test_every_imported_record_has_checks(pack):
    missing = []
    for path in sorted((PACKS / pack / "issues").glob("*.yaml")):
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not raw.get("source") or raw.get("withdrawn"):
            continue
        if f"\n{HEAD}\n" not in f"\n{raw.get('workaround') or ''}":
            missing.append(raw["id"])
    assert not missing, f"{pack}: 확인 명령이 없는 받아 온 레코드 — checks.yaml 에 규칙을 넣으세요: {missing[:10]}"


@pytest.mark.parametrize("pack", OURS)
def test_every_rule_is_used(pack):
    checks = load(PACKS / pack)
    assert checks, f"{pack}/checks.yaml 이 비어 있습니다"
    ids = [yaml.safe_load(p.read_text(encoding="utf-8"))["id"] for p in (PACKS / pack / "issues").glob("*.yaml")]
    for rule in checks.rules:
        for m in rule.match:
            assert any(fnmatchcase(i, m) for i in ids), f"{pack}: 아무 레코드에도 안 맞는 규칙 {m}"


def test_ingest_attaches_the_checks(tmp_path, monkeypatch):
    """받는 자리(from_pack)에서 붙습니다. 어댑터는 몰라도 됩니다."""
    from t2 import ingest

    (tmp_path / "sources.yaml").write_text("sources: [{type: fake}]\n", encoding="utf-8")
    (tmp_path / "checks.yaml").write_text(
        "checks:\n  - match: GPU-XID-*\n    commands: [\"echo {n}\"]\n", encoding="utf-8")

    def fake(source, kind, taken, skipped, pack_dir):
        taken.append(rec("GPU-XID-031", source="test"))

    monkeypatch.setattr(ingest, "_one", fake)
    taken, _ = ingest.from_pack(tmp_path)
    assert taken[0].workaround.endswith("확인:\n  echo 31\n")
    assert replace(taken[0], retrieved=None).id == "GPU-XID-031"
