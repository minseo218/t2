"""`t2 judge --json` — 기계가 읽는 쪽과의 약속.

에이전트가 장애 난 서버에서 떠서 보내고, 받는 쪽이 읽습니다. 그래서 사람 출력과
달리 **모양이 약속**입니다. 여기서 못 박는 것은 네 가지입니다.

1. 파이프 건너편이 파싱할 수 있어야 합니다 — 사람 글이 한 줄도 섞이면 안 됩니다.
2. 판정과 종료 코드가 사람 출력과 **같아야** 합니다. 출력 방식이 게이트를 바꾸면
   JSON 으로 돌린 CI 와 사람이 본 결과가 갈립니다.
3. `stale` 은 판정이 무엇이든 실려야 합니다. 수집이 멎은 걸 Known 일 때 빼면,
   제일 조용해야 할 때 제일 조용해집니다.
4. 받는 쪽에 팩이 없을 수 있습니다. id 만 보내면 거기서 번역을 다시 해야 합니다.
"""

from __future__ import annotations

import json

import pytest

from t2.cli import main

TOP = {
    "schema",
    "tool",
    "tool_version",
    "verdict",
    "records",
    "env",
    "collected_at",
    "resource",
    "stale",
    "evidence",
    "rules",
    "context",
    "needs",
    "problems",
}

DEMOS = ["known", "possible", "unknown"]


def run(capsys, argv: list[str]) -> tuple[int, dict]:
    code = main(argv)
    out = capsys.readouterr().out
    # 사람 글이 섞이면 여기서 터집니다. 그게 이 테스트의 본론입니다.
    return code, json.loads(out)


@pytest.mark.parametrize("demo", DEMOS)
def test_one_json_object_and_nothing_else(demo, capsys) -> None:
    code, got = run(capsys, ["judge", "--env", f"examples/demo/{demo}.yaml", "--json"])
    assert code == 0
    assert set(got) == TOP, "위쪽 칸을 늘리거나 줄이면 schema 를 올리세요"
    assert got["schema"] == 2   # 11/24: 조합 규칙 `rules` 를 위쪽에 더했습니다
    assert got["verdict"] == demo


@pytest.mark.parametrize("demo", DEMOS)
def test_json_does_not_change_the_verdict_or_the_gate(demo, capsys) -> None:
    """출력 방식이 판정을 바꾸면 안 됩니다."""
    human = main(["judge", "--env", f"examples/demo/{demo}.yaml"])
    said = capsys.readouterr().out
    code, got = run(capsys, ["judge", "--env", f"examples/demo/{demo}.yaml", "--json"])

    assert code == human
    for e in got["evidence"]:
        assert e["record_id"] in said, "사람이 본 근거가 JSON 에서 빠졌습니다"


def test_every_evidence_carries_its_title(capsys) -> None:
    """받는 쪽에 팩이 없어도 읽히게."""
    _, got = run(capsys, ["judge", "--env", "examples/demo/known.yaml", "--json"])
    assert got["evidence"]
    for e in got["evidence"]:
        assert e["title"], f"{e['record_id']} 제목이 비었습니다"


def pack(tmp_path, record: str, components: str = "") -> str:
    """레코드 한 건짜리 팩. 엔진이 읽는 길 그대로 씁니다."""
    where = tmp_path / "packs" / "t"
    (where / "issues").mkdir(parents=True)
    (where / "issues" / "R.yaml").write_text(record, encoding="utf-8")
    if components:
        (where / "components.yaml").write_text(components, encoding="utf-8")
    return str(tmp_path / "packs")


def env(tmp_path, text: str) -> str:
    where = tmp_path / "env.yaml"
    where.write_text(text, encoding="utf-8")
    return str(where)


def test_incomplete_keeps_exit_2_and_says_what_it_needs(tmp_path, capsys) -> None:
    """판정 보류는 JSON 에서도 보류입니다. 0 으로 내보내면 게이트가 통과시킵니다."""
    packs = pack(
        tmp_path,
        """
id: R-1
title: 버전까지 봐야 하는 것
status: verified
decided_by: [signature, version]
signatures:
  - source: dmesg
    pattern: "보임"
affected:
  - package: {name: 안받은것}
    versions: ">=1.0"
""",
    )
    where = env(
        tmp_path,
        """
collected_at: "2026-11-16T10:00:00Z"
observations:
  - source: dmesg
    at: "2026-11-16T09:59:00Z"
    text: "보임"
""",
    )
    code, got = run(capsys, ["judge", "--env", where, "--packs", packs, "--json"])
    assert code == 2
    assert got["verdict"] == "incomplete"
    assert got["needs"], "무엇이 모자란지 말하지 않으면 고칠 수가 없습니다"


def test_stale_rides_along_with_a_known_verdict(tmp_path, capsys) -> None:
    """수집이 멎은 건 판정이 무엇이든 같이 나가야 합니다."""
    packs = pack(
        tmp_path,
        """
id: R-1
title: 시그니처만 보는 것
status: verified
decided_by: [signature]
signatures:
  - source: dmesg
    pattern: "보임"
""",
        components="freshness:\n  dmesg: 10m\n",
    )
    where = env(
        tmp_path,
        """
collected_at: "2026-11-16T10:00:00Z"
observations:
  - source: dmesg
    at: "2026-11-16T06:00:00Z"
    text: "보임"
""",
    )
    code, got = run(capsys, ["judge", "--env", where, "--packs", packs, "--json"])
    assert got["verdict"] == "known"
    assert code == 0
    assert got["stale"], "4시간 묵었는데 아무 말이 없습니다"
    assert "dmesg" in got["stale"][0]


def test_context_is_not_folded(tmp_path, capsys) -> None:
    """사람 출력은 `--all` 없이 접습니다. 기계한테 접어 보낼 이유가 없습니다."""
    packs = pack(
        tmp_path,
        """
id: R-1
title: 버전만 보는 것
status: verified
decided_by: [version]
affected:
  - package: {name: 뭔가}
    versions: ">=1.0"
""",
    )
    where = env(
        tmp_path,
        """
collected_at: "2026-11-16T10:00:00Z"
components:
  뭔가: "2.0"
""",
    )
    _, got = run(capsys, ["judge", "--env", where, "--packs", packs, "--json"])
    assert len(got["context"]) == 1
    assert got["context"][0]["record_id"] == "R-1"
    assert got["context"][0]["title"], "접지 않는다면 제목도 같이 가야 합니다"
