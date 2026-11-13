"""node-problem-detector에서 만든 레코드(LNX-1xxx)를 검사합니다.

샘플 로그마다 두 가지를 봅니다.
  1. NPD 원본 정규식이 그 로그를 잡는가   — 샘플이 올바른지
  2. T2 레코드도 같은 로그를 잡는가        — 고정 구간으로 바꿔도 놓치지 않는지
그리고 엉뚱한 레코드가 같이 걸리지 않는지, judge가 Known을 내는지 봅니다.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from t2.judge import judge
from t2.loader import load_pack
from t2.models import Axis, Environment, Observation, Status, Verdict
from t2.normalize import normalize

ROOT = Path(__file__).resolve().parents[1]
RECORDS, MASKS, _ = load_pack(ROOT / "packs" / "linux")
RECORDS = [r for r in RECORDS if r.id.startswith("LNX-1")]  # 이 테스트는 NPD에서 온 것(LNX-1xxx)만 봅니다
GPU_MASKS = load_pack(ROOT / "packs" / "nvidia-gpu")[1]  # judge는 모든 팩의 마스크를 같이 씁니다
BY_ID = {r.id: r for r in RECORDS}
ID_OF = {r.aliases[0]: r.id for r in RECORDS}  # NPD reason → 레코드 ID

# 실제 커널 메시지 형태의 샘플. 앞의 [ 시각]은 커널이 붙이는 것입니다.
SAMPLES = {
    "OOMKilling": "[ 5123.123456] Out of memory: Killed process 4242 (python3) total-vm:31234560kB, anon-rss:30123456kB, file-rss:1024kB, shmem-rss:0kB, UID:0 pgtables:60000kB oom_score_adj:0",
    "TaskHung": "[ 7201.000001] INFO: task kworker/u16:2:123 blocked for more than 120 seconds.",
    "UnregisterNetDevice": "[ 9100.555555] unregister_netdevice: waiting for eth0 to become free. Usage count = 1",
    "KernelOops": "[  321.000123] BUG: unable to handle kernel NULL pointer dereference at 0000000000000008",
    "Ext4Error": "[ 1500.250000] EXT4-fs error (device sda1): ext4_find_entry:1455: inode #2: comm ls: reading directory lblock 0",
    "Ext4Warning": "[ 1600.000000] EXT4-fs warning (device sda1): ext4_dx_add_entry:2006: Directory index full!",
    "IOError": "[ 1700.111111] Buffer I/O error on dev sdb1, logical block 0, async page read",
    "XfsHasShutdown": "[ 1800.222222] XFS (sdb1): Corruption of in-memory data detected.  Shutting down filesystem",
    "MemoryReadError": "[ 1900.333333] CE memory read error on CPU_SrcID#0_Ha#0_Chan#1_DIMM#0 (channel:1 slot:0 page:0x12345 offset:0x0 grain:32 syndrome:0x0)",
    "CperHardwareErrorCorrected": "[ 2000.444444] {1}[Hardware Error]: event severity: corrected",
    "CperHardwareErrorRecoverable": "[ 2100.555555] {2}[Hardware Error]: event severity: recoverable",
    "CperHardwareErrorFatal": "[ 2200.666666] {3}[Hardware Error]: event severity: fatal",
    "FilesystemIsReadOnly": "[ 2300.777777] EXT4-fs (sda1): Remounting filesystem read-only",
}
EXTRA = {  # 같은 레코드의 두 번째 시그니처
    "KernelOops": "[  654.000321] divide error: 0000 [#1] SMP PTI",
}


def _original_patterns(reason: str) -> list[str]:
    doc = yaml.safe_load((ROOT / "packs" / "linux" / "issues" / f"{ID_OF[reason]}.yaml").read_text(encoding="utf-8"))
    return [line.split("원본 정규식: ", 1)[1] for line in doc["details"].splitlines() if "원본 정규식: " in line]


def _hits(text: str) -> set[str]:
    cleaned = normalize(text, [*GPU_MASKS, *MASKS])
    return {r.id for r in RECORDS if any(s.pattern in cleaned for s in r.signatures)}


def test_records_are_all_there() -> None:
    assert set(ID_OF) == set(SAMPLES)
    for r in RECORDS:
        assert r.status is Status.VERIFIED
        assert r.decided_by == (Axis.SIGNATURE,)


@pytest.mark.parametrize("reason", sorted(SAMPLES))
def test_sample_is_caught_by_npd_and_by_t2(reason: str) -> None:
    lines = [SAMPLES[reason], *([EXTRA[reason]] if reason in EXTRA else [])]
    patterns = _original_patterns(reason)
    for text in lines:
        assert any(re.search(p, text) for p in patterns), f"샘플이 NPD 원본에 안 맞습니다: {text}"
        assert ID_OF[reason] in _hits(text), f"T2 레코드가 놓쳤습니다: {text}"


@pytest.mark.parametrize("reason", sorted(SAMPLES))
def test_no_other_record_is_hit(reason: str) -> None:
    assert _hits(SAMPLES[reason]) == {ID_OF[reason]}


def test_judge_says_known() -> None:
    env = Environment(observations=[Observation(source="dmesg", text=SAMPLES["XfsHasShutdown"])])
    result = judge(RECORDS, env, [*GPU_MASKS, *MASKS])
    assert result.verdict is Verdict.KNOWN
    assert [e.record_id for e in result.evidence] == [ID_OF["XfsHasShutdown"]]
