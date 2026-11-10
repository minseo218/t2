"""모니터링이 내놓은 지표 글을 읽습니다.

형식은 dcgm-exporter 소스 주석에서 가져왔습니다(`render_metrics.go`):

    FIELD_ID{gpu="GPU_INDEX_0",UUID="GPU_UUID", attr...} VALUE

**값 뒤에 시각이 없습니다.** 그래서 `at` 은 우리가 읽은 때입니다.
"""

from __future__ import annotations

import math

from t2.prom import declared, samples

AT = "2026-11-10T06:00:00Z"

REAL = """# HELP DCGM_FI_DEV_GPU_TEMP_CELSIUS GPU temperature (in C).
# TYPE DCGM_FI_DEV_GPU_TEMP_CELSIUS gauge
DCGM_FI_DEV_GPU_TEMP_CELSIUS{gpu="0",UUID="GPU-aaa",modelName="NVIDIA H100 80GB HBM3"} 41
DCGM_FI_DEV_GPU_TEMP_CELSIUS{gpu="3",UUID="GPU-ddd",modelName="NVIDIA H100 80GB HBM3"} 88
DCGM_FI_DEV_FB_FREE{gpu="0"} 81000
"""


def test_the_card_comes_with_the_value() -> None:
    """GPU 가 여덟 장 꽂힌 서버에서 "88도"만으로는 아무것도 못 합니다."""
    got = samples(REAL, "dcgm", AT)
    hot = [s for s in got if s.value == 88]
    assert len(hot) == 1
    assert hot[0].entity["gpu"] == "3"
    assert hot[0].entity["modelName"] == "NVIDIA H100 80GB HBM3"


def test_comments_and_blank_lines_are_skipped() -> None:
    assert all(not s.name.startswith("#") for s in samples(REAL, "dcgm", AT))
    assert samples("\n\n# HELP x y\n", "dcgm", AT) == []


def test_only_the_names_the_pack_declared_are_kept() -> None:
    """dcgm-exporter 는 지표를 수백 개 내놓고 카드마다 한 줄씩입니다.

    다 담으면 env.yaml 이 수천 줄이 됩니다.
    """
    got = samples(REAL, "dcgm", AT, keep={"DCGM_FI_DEV_GPU_TEMP_CELSIUS"})
    assert {s.name for s in got} == {"DCGM_FI_DEV_GPU_TEMP_CELSIUS"}
    assert len(got) == 2


def test_nan_is_not_a_number() -> None:
    """NaN 은 "값이 없다"는 뜻입니다. 숫자로 들고 가면 조건이 이상하게 맞습니다."""
    assert samples('X{gpu="0"} NaN\n', "dcgm", AT) == []
    assert samples('X{gpu="0"} nan\n', "dcgm", AT) == []


def test_infinities_are_kept() -> None:
    """`+Inf` 는 형식이 정한 값입니다. 못 읽는 것과 다릅니다."""
    (one,) = samples('X{gpu="0"} +Inf\n', "dcgm", AT)
    assert math.isinf(one.value)


def test_a_metric_without_labels_still_reads() -> None:
    (one,) = samples("up 1\n", "dcgm", AT)
    assert one.name == "up" and one.value == 1.0 and one.entity == {}


def test_an_escaped_quote_in_a_label_does_not_cut_it_short() -> None:
    (one,) = samples(r'X{note="a\"b",gpu="0"} 1' + "\n", "dcgm", AT)
    assert one.entity == {"note": 'a"b', "gpu": "0"}


def test_a_timestamp_in_the_line_wins_over_when_we_read_it() -> None:
    """형식은 시각을 둘 수 있게 해 두었습니다. 있으면 그걸 씁니다."""
    (one,) = samples('X{gpu="0"} 1 1762750800000\n', "dcgm", AT)
    assert one.at != AT and one.at.endswith("Z")


def test_a_line_we_cannot_read_is_skipped_not_guessed() -> None:
    """모르는 모양은 우리가 모르는 것이지 장비가 틀린 게 아닙니다."""
    assert samples("이건 지표가 아닙니다\n", "dcgm", AT) == []
    assert samples('X{gpu="0"} 숫자아님\n', "dcgm", AT) == []


def test_what_the_pack_declared_is_read_from_its_own_file() -> None:
    raw = {"metrics": [{"source": "dcgm", "names": ["A", "B"]}, {"source": "dcgm", "names": ["C"]}]}
    assert declared(raw) == {"dcgm": {"A", "B", "C"}}
