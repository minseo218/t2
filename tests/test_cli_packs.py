"""팩을 못 찾았을 때. 설치 직후 제일 먼저 만나는 상태입니다.

엔진과 팩은 따로 받습니다(`docs/install.md`). 그래서 깔자마자 치면 팩이 없는데,
여기서 파이썬 트레이스백이 나오면 **깔다 만 줄 알고 되돌립니다.** 고장이 아니라
다음 단계라고 말해야 합니다.
"""

from pathlib import Path

import pytest

from t2.cli import main

COMMANDS = [
    ["judge", "--env", "env.yaml"],
    ["scan", "--env", "env.yaml"],
    ["collect"],
    ["verify"],
]


@pytest.mark.parametrize("argv", COMMANDS, ids=lambda a: a[0])
def test_missing_packs_says_what_to_do(argv, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("T2_PACKS", raising=False)

    assert main(argv + ["--packs", str(tmp_path / "없는곳")]) == 2

    said = capsys.readouterr().err
    assert "팩 디렉터리가 없습니다" in said
    assert "T2_PACKS" in said, "어떻게 알려주는지 말해야 합니다"


def test_empty_packs_dir_is_told_apart(tmp_path, capsys) -> None:
    """폴더는 있는데 빈 것. 없는 것과 고칠 방법이 다릅니다."""
    (tmp_path / "packs").mkdir()
    assert main(["judge", "--env", "env.yaml", "--packs", str(tmp_path / "packs")]) == 2
    assert "팩이 하나도 없습니다" in capsys.readouterr().err


def test_t2_packs_env_is_the_default(tmp_path, monkeypatch) -> None:
    """T2_PACKS 를 적어두면 --packs 를 생략할 수 있어야 합니다."""
    import importlib

    import t2.cli

    monkeypatch.setenv("T2_PACKS", str(Path("packs").resolve()))
    reloaded = importlib.reload(t2.cli)
    try:
        assert reloaded._PACKS == str(Path("packs").resolve())
        # 저장소 안에서 돌리므로 그 경로는 실제로 있습니다 — 없는 곳을 기본값으로
        # 삼으면 모든 명령이 2로 떨어집니다.
        assert reloaded.main(["judge", "--env", "examples/demo/known.yaml"]) == 0
    finally:
        monkeypatch.delenv("T2_PACKS", raising=False)
        importlib.reload(t2.cli)
