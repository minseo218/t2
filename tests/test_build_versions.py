"""관리형 쿠버네티스·배포판 패키지의 버전 표기.

`v1.28.3-eks-4f4795d`, `1.27.3-gke.100` 은 pep440 으로 못 읽어서 전부 "모름" 이었습니다.
그러면 EKS·GKE 에서는 kube-apiserver 레코드가 하나도 안 돕니다.
"""

from __future__ import annotations

import pytest

from t2.models import VersionMatch
from t2.versions import build_note, upstream, version_state


@pytest.mark.parametrize(
    "value,core",
    [
        ("v1.28.3-eks-4f4795d", "1.28.3"),
        ("1.27.3-gke.100", "1.27.3"),
        ("1.28.5-aliyun.1", "1.28.5"),
        ("570.86.15-1ubuntu1", "570.86.15"),
    ],
)
def test_a_build_is_read_by_its_upstream_number(value, core) -> None:
    assert upstream(value)[0] == core


@pytest.mark.parametrize("value", ["1.28.3", "v1.28.3+k3s1", "1.2.3-4", "N/A", "알 수 없음", "abc-def"])
def test_what_pep440_reads_or_nothing_reads_is_left_alone(value) -> None:
    """pep440 이 이미 읽는 것(`+k3s1`, 숫자 꼬리)은 그대로, 버전이 아닌 것은 여전히 모름."""
    assert upstream(value) is None


def test_inside_and_outside() -> None:
    assert version_state("v1.24.3-eks-4f4795d", ">=1.24.0,<=1.24.4", "pep440") is VersionMatch.AFFECTED
    assert version_state("v1.24.9-eks-4f4795d", ">=1.24.0,<=1.24.4", "pep440") is VersionMatch.NOT_AFFECTED
    assert version_state("N/A", ">=1.24.0", "pep440") is VersionMatch.UNKNOWN


def test_a_build_inside_the_range_says_it_may_have_a_backport() -> None:
    """앞 번호로 견준 것은 **대부분** 맞습니다. 대부분이라 숨기지 않습니다."""
    assert "백포트" in build_note("1.24.3-gke.100", "pep440")
    assert build_note("1.24.3", "pep440") == ""
    assert build_note("5.15.0-91-generic", "kernel") == ""   # 커널은 다른 규칙입니다
