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
    INCOMPLETE = "incomplete"
    """판정 보류. 판정에 필요한 정보가 수집되지 않았습니다.

    추측해서 Possible이나 Unknown을 내지 않습니다. 무엇이 필요한지 말하고 멈춥니다.
    """


class Axis(str, Enum):
    """판정의 축. 레코드가 무엇으로 판정될지 스스로 고릅니다."""

    SIGNATURE = "signature"
    VERSION = "version"


DEFAULT_AXES = (Axis.SIGNATURE, Axis.VERSION)
"""레코드가 말하지 않으면 둘 다 봅니다.

빠뜨린 것을 관대함으로 해석하지 않습니다. 느슨해지려면 레코드가 명시해야 합니다.
"""


class AxisState(str, Enum):
    """축 하나의 상태. "안 맞았다"와 "못 봤다"를 구분합니다."""

    SATISFIED = "satisfied"  # 봤고, 맞음
    UNSATISFIED = "unsatisfied"  # 봤고, 안 맞음
    UNKNOWN = "unknown"  # 못 봄 — 필요한 정보가 수집되지 않음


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
class Package:
    """무엇이 영향받는가. OSV의 `affected[].package`와 같은 자리입니다.

    ecosystem은 OSV가 정한 목록(PyPI, npm, Kubernetes, Linux ...)입니다.
    OSV에는 하드웨어·드라이버 생태계가 없으므로 nvidia-driver 같은 건 ecosystem을
    비웁니다. 억지로 맞는 칸에 넣지 않습니다.
    """

    name: str
    ecosystem: str | None = None


@dataclass(frozen=True)
class Affected:
    """영향 받는 구성 요소와 버전 범위.

    versions는 식입니다: ">=535.0,<550.54", ">=550.54", "<1.28.0".
    OSV의 ranges/events로도 쓸 수 있고, 읽을 때 같은 모양으로 합쳐집니다.
    """

    package: Package
    versions: str | None = None
    scheme: str = "pep440"  # pep440 | exact

    @property
    def component(self) -> str:
        return self.package.name


@dataclass(frozen=True)
class Reference:
    """OSV의 `references[]`. type은 ADVISORY, FIX, REPORT, WEB 등."""

    url: str
    type: str = "WEB"


@dataclass(frozen=True)
class IssueRecord:
    """Known Issue 레코드 한 건."""

    id: str
    title: str  # OSV의 summary
    status: Status
    decided_by: tuple[Axis, ...] = DEFAULT_AXES
    aliases: list[str] = field(default_factory=list)  # CVE-2024-1234, GHSA-...
    modified: str | None = None  # OSV의 modified. 팩 갱신과 철회를 다루려면 필요합니다
    withdrawn: str | None = None  # 철회된 레코드. 지우지 않습니다 — 과거 판정을 설명해야 합니다
    affected: list[Affected] = field(default_factory=list)
    signatures: list[Signature] = field(default_factory=list)
    details: str | None = None  # OSV의 details
    workaround: str | None = None
    references: list[Reference] = field(default_factory=list)


@dataclass(frozen=True)
class Observation:
    """수집기가 떠온 환경 스냅샷 한 덩어리."""

    source: str
    text: str


@dataclass(frozen=True)
class Environment:
    """`t2 collect`가 만든 env.yaml의 메모리 표현.

    resource는 OpenTelemetry semantic conventions의 리소스 속성 이름을 씁니다
    (`host.name`, `k8s.cluster.name`, `k8s.node.name`). 판정에는 쓰지 않고
    리포트에 "어느 장비 이야기인지"를 적기 위해 둡니다. 이름을 새로 만들지 않습니다.
    """

    components: dict[str, str] = field(default_factory=dict)  # 이름 -> 버전
    observations: list[Observation] = field(default_factory=list)
    resource: dict[str, str] = field(default_factory=dict)
    collected_at: str | None = None  # 언제 수집했나. 장애 시각과 맞는지 보려면 필요합니다


@dataclass(frozen=True)
class Evidence:
    """왜 그렇게 판정했는지. 리포트에 그대로 실립니다."""

    record_id: str
    axes: tuple[Axis, ...] = DEFAULT_AXES
    states: dict[Axis, AxisState] = field(default_factory=dict)
    signature_hits: list[str] = field(default_factory=list)
    version: VersionMatch = VersionMatch.UNKNOWN
    notes: list[str] = field(default_factory=list)
    needs: list[str] = field(default_factory=list)
    """판정에 필요한데 **수집되지 않은 것**. 사람이 채워 넣으면 해결됩니다."""
    problems: list[str] = field(default_factory=list)
    """레코드나 도구 쪽 문제. 더 수집해도 해결되지 않으므로 요구하지 않습니다."""


@dataclass(frozen=True)
class Judgement:
    verdict: Verdict
    evidence: list[Evidence] = field(default_factory=list)
    needs: list[str] = field(default_factory=list)
    """INCOMPLETE일 때 무엇을 더 받아야 하는지."""
    problems: list[str] = field(default_factory=list)
    """레코드나 도구를 고쳐야 하는 지점. 수집으로는 해결되지 않습니다."""
