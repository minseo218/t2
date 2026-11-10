"""장애 난 서버에서 자료를 떠옵니다.

판정도 점검도 env.yaml 이 있어야 도는데 그걸 손으로 써야 했습니다. 장애
한가운데서 dmesg 를 YAML 에 붙여 넣는 사람은 없습니다.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from t2.collect import Taken, as_yaml, collect, version_from

GPU = Path("packs/nvidia-gpu")
LINUX = Path("packs/linux")


def runner(answers: dict[tuple[str, ...], str]):
    """팩이 적어 둔 명령에 이렇게 답한다고 둡니다."""

    def run(argv: list[str], timeout: int = 30) -> tuple[str | None, str]:
        got = answers.get(tuple(argv))
        return (got, "") if got is not None else (None, f"명령이 없습니다 — {argv[0]}")

    return run


def test_prose_is_not_stored_as_a_version() -> None:
    """`nvcc --version` 은 네 줄을 뱉습니다.

    그걸 통째로 버전이라 적으면 버전 대조가 **영영 어긋난 채 조용히** 돕니다.
    어디를 읽을지는 팩이 `version_re` 로 말합니다.
    """
    prose = (
        "nvcc: NVIDIA (R) Cuda compiler driver\n"
        "Copyright (c) 2005-2024 NVIDIA Corporation\n"
        "Cuda compilation tools, release 12.2, V12.2.140\n"
    )
    assert version_from(prose, r"release ([0-9]+\.[0-9]+)") == ("12.2", "")

    # version_re 가 없으면 받지 않습니다. 모르는 채 적는 것보다 못 읽었다고 하는 게 낫습니다.
    got, why = version_from(prose, None)
    assert got is None
    assert "version_re" in why


def test_a_plain_one_line_version_needs_no_pattern() -> None:
    assert version_from("535.183.01\n", None) == ("535.183.01", "")
    assert version_from("5.15.0-91-generic\n", None) == ("5.15.0-91-generic", "")


def test_a_missing_command_is_not_a_failure() -> None:
    """`dcgmi` 가 안 깔린 서버는 흔합니다. 하나 없다고 전부 포기하면 못 씁니다."""
    taken = collect(
        [GPU, LINUX],
        runner=runner({("uname", "-r"): "6.8.0-40-generic\n"}),
    )
    assert taken.components == {"kernel": "6.8.0-40-generic"}
    assert taken.missed, "못 뜬 것을 말해야 합니다"
    assert any("nvidia-smi" in m.why for m in taken.missed)


def test_the_same_log_is_not_taken_twice() -> None:
    """nvidia-gpu 와 linux 가 둘 다 dmesg 를 적어 둡니다.

    두 번 뜨면 같은 줄이 두 벌 들어가고, 반복 조건(`times`)이 **두 배로** 세집니다.
    """
    dmesg = ("dmesg", "--time-format", "iso")
    taken = collect([GPU, LINUX], runner=runner({dmesg: "한 줄\n"}))
    assert [o["source"] for o in taken.observations].count("dmesg") == 1


def test_each_log_carries_when_it_was_taken() -> None:
    """묵은 데이터를 "모른다"로 다루는 판단이 여기 걸려 있습니다."""
    dmesg = ("dmesg", "--time-format", "iso")
    (one,) = collect([GPU], runner=runner({dmesg: "줄\n"})).observations
    assert one["at"].endswith("Z") and one["at"].count("-") == 2


def test_several_cards_of_one_model_are_written_once() -> None:
    name = ("nvidia-smi", "--query-gpu=name", "--format=csv,noheader")
    taken = collect([GPU], runner=runner({name: "NVIDIA H100 80GB HBM3\nNVIDIA H100 80GB HBM3\n"}))
    assert taken.hardware == {"gpu": "NVIDIA H100 80GB HBM3"}


def test_the_rtx_slot_is_left_empty() -> None:
    """nvidia-smi 는 어느 쪽 드라이버인지 말해 주지 않고 번호만 줍니다.

    같은 명령을 RTX 칸에도 걸면 Tesla 번호가 거기 들어가고, 번호가 갈리는
    두 건에서 오탐이 납니다. 비워 두면 RTX 레코드가 안 걸립니다.
    """
    driver = ("nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader")
    taken = collect([GPU], runner=runner({driver: "570.86.15\n"}))
    assert taken.components["nvidia-driver"] == "570.86.15"
    assert "nvidia-driver-rtx" not in taken.components


def test_what_it_writes_is_what_judge_reads() -> None:
    """떠온 것이 곧 env.yaml 입니다. 손으로 옮길 자리가 없어야 합니다."""
    from t2.loader import load_environment

    taken = Taken(
        components={"nvidia-driver": "535.183.01"},
        hardware={"gpu": "NVIDIA H100 80GB HBM3"},
        observations=[{"source": "dmesg", "at": "2026-11-10T05:00:00Z", "text": "Xid 48,\n"}],
    )
    text = as_yaml(taken, {"host.name": "gpu-07"})
    path = Path("/tmp/t2-collect-test.yaml")  # noqa: S108 — 테스트에서만
    path.write_text(text, encoding="utf-8")

    env = load_environment(path)
    assert env.components == {"nvidia-driver": "535.183.01"}
    assert env.hardware == {"gpu": "NVIDIA H100 80GB HBM3"}
    assert env.observations[0].source == "dmesg"
    assert env.observations[0].at == "2026-11-10T05:00:00Z"
    assert env.resource == {"host.name": "gpu-07"}


def test_the_reasons_are_written_into_the_file_too() -> None:
    """못 뜬 걸 숨기면, 판정이 왜 "수집부터 고치세요" 라고 하는지 알 수 없습니다."""
    taken = collect([GPU], runner=runner({}))
    text = as_yaml(taken)
    assert "# 못 뜬 것:" in text
    assert "nvidia-smi" in text
    # 주석만 있고 알맹이가 없어도 YAML 로 읽혀야 합니다.
    assert isinstance(yaml.safe_load(text), dict)
