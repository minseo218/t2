"""레코드와 환경 스냅샷의 자료 구조.

엔진은 메커니즘만 압니다. 무엇을 가릴지, 어떤 체계로 버전을 비교할지,
어떤 축으로 판정할지는 전부 팩과 레코드가 정합니다.

이 스키마는 W1에서 예찬님과 같이 확정합니다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Verdict(str, Enum):
    KNOWN = "known"
    POSSIBLE = "possible"
    UNKNOWN = "unknown"


class Axis(str, Enum):
    """판정의 축. 레코드가 무엇으로 판정될지 스스로 고릅니다."""

    SIGNATURE = "signature"
    VERSION = "version"


DEFAULT_AXES = (Axis.SIGNATURE, Axis.VERSION)
"""레코드가 말하지 않으면 둘 다 봅니다.

빠뜨린 것을 관대함으로 해석하지 않습니다. 느슨해지려면 레코드가 명시해야 합니다.
"""


class VersionMatch(str, Enum):
    """버전 대조 결과. "모른다"를 "아니다"와 구분합니다."""

    AFFECTED = "affected"  # 읽었고, 영향 범위 안
    NOT_AFFECTED = "not_affected"  # 읽었고, 범위 밖
    UNKNOWN = "unknown"  # 확인하지 못함 (수집 안 됨, 값이나 식을 못 읽음, 모르는 체계)


class Status(str, Enum):
    """레코드의 검증 상태. judge는 VERIFIED만 Known 판정에 씁니다."""

    DRAFT = "draft"
    VERIFIED = "verified"


@dataclass(frozen=True)
class Mask:
    """로그에서 장비마다 달라지는 자리를 가립니다.

    무엇을 가릴지는 팩이 정합니다(`packs/*/normalize.yaml`).
    엔진은 "팩이 준 마스크를 양쪽에 적용한다"까지만 압니다.
    """

    name: str  # PCI_ADDR, TIMESTAMP, POD ...
    pattern: str  # 정규식

    @property
    def placeholder(self) -> str:
        return f"<{self.name}>"


@dataclass(frozen=True)
class Signature:
    """장애 상황에서 관측되는 흔적 하나.

    pattern은 **정규화된 형태로** 적습니다. 장비마다 달라지는 자리는
    `<PCI_ADDR>` 같은 자리표시자여야 합니다. CI가 이걸 검사합니다.
    """

    source: str  # dmesg, nvidia-smi, pod_log, dcgm ...
    pattern: str


@dataclass(frozen=True)
class Affected:
    """영향 받는 구성 요소와 버전 범위.

    versions는 식입니다: ">=535.0,<550.54", ">=550.54", "<1.28.0".
    두 칸(introduced_in/fixed_in)으로 나누면 "550.54 이후" 같은 걸 못 적습니다.
    """

    component: str
    versions: str | None = None
    scheme: str = "pep440"  # pep440 | exact


@dataclass(frozen=True)
class IssueRecord:
    """Known Issue 레코드 한 건."""

    id: str
    title: str
    status: Status
    decided_by: tuple[Axis, ...] = DEFAULT_AXES
    affected: list[Affected] = field(default_factory=list)
    signatures: list[Signature] = field(default_factory=list)
    workaround: str | None = None
    references: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Observation:
    """수집기가 떠온 환경 스냅샷 한 덩어리."""

    source: str
    text: str


@dataclass(frozen=True)
class Environment:
    """`t2 collect`가 만든 env.yaml의 메모리 표현."""

    components: dict[str, str] = field(default_factory=dict)  # 이름 -> 버전
    observations: list[Observation] = field(default_factory=list)


@dataclass(frozen=True)
class Evidence:
    """왜 그렇게 판정했는지. 리포트에 그대로 실립니다."""

    record_id: str
    axes: tuple[Axis, ...] = DEFAULT_AXES
    signature_hits: list[str] = field(default_factory=list)
    version: VersionMatch = VersionMatch.UNKNOWN
    notes: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    """판정을 더 올리려면 고쳐야 하는 지점. 축으로 쓰이는 것만 담습니다."""


@dataclass(frozen=True)
class Judgement:
    verdict: Verdict
    evidence: list[Evidence] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
