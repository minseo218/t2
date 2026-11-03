"""레코드와 환경 스냅샷의 자료 구조.

이 스키마는 W1에서 예찬님과 같이 확정합니다. 손 판정 10건의 결과를 반영해
`packs/*/issues/*.yaml`과 모양을 맞추기 전까지는 초안입니다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Verdict(str, Enum):
    KNOWN = "known"
    POSSIBLE = "possible"
    UNKNOWN = "unknown"


class VersionMatch(str, Enum):
    """버전 대조 결과. "모른다"를 "아니다"와 구분합니다.

    둘을 뭉개면 수집이 망가진 걸 아무도 모르게 됩니다.
    """

    AFFECTED = "affected"  # 읽었고, 영향 범위 안
    NOT_AFFECTED = "not_affected"  # 읽었고, 범위 밖
    UNKNOWN = "unknown"  # 버전을 확인하지 못함 (값이 없거나 읽히지 않음)


class Status(str, Enum):
    """레코드의 검증 상태. judge는 VERIFIED만 Known 판정에 씁니다."""

    DRAFT = "draft"
    VERIFIED = "verified"


@dataclass(frozen=True)
class Signature:
    """장애 상황에서 관측되는 흔적 하나."""

    source: str  # dmesg, nvidia-smi, pod_log, dcgm ...
    pattern: str  # 원문에서 찾을 문자열 (정규식 아님, 원문 대조)


@dataclass(frozen=True)
class Affected:
    """영향 받는 구성 요소와 버전 범위."""

    component: str  # nvidia-driver, vllm, kubernetes ...
    introduced_in: str | None = None
    fixed_in: str | None = None


@dataclass(frozen=True)
class IssueRecord:
    """Known Issue 레코드 한 건."""

    id: str
    title: str
    status: Status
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
    signature_hits: list[str] = field(default_factory=list)
    version: VersionMatch = VersionMatch.UNKNOWN
    version_notes: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    """버전을 확인하지 못해 판정이 더 못 올라간 지점."""
    note: str = ""


@dataclass(frozen=True)
class Judgement:
    verdict: Verdict
    evidence: list[Evidence] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    """수집을 고쳐야 판정이 올라가는 지점. 판정 결과와 같이 보여줍니다."""
