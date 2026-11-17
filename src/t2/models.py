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
    METRIC = "metric"

    @property
    def standing(self) -> bool:
        """사건이 나지 않아도 볼 수 있는 축인가.

        version과 metric은 아무 일이 없어도 지금 읽으면 나옵니다(상시 축).
        signature는 장애가 나야 로그에 생깁니다(사건 축).

        이 구분은 **무엇을 볼지**가 아니라 **못 봤을 때 요구할지**를 정합니다.
        상시 축은 수집하면 되니 요구하고, 사건 축은 없는 게 정상이라 요구하지 않습니다.
        보이는 건 어느 쪽이든 봅니다.
        """
        return self in STANDING_AXES


STANDING_AXES = frozenset({Axis.VERSION, Axis.METRIC})
"""상시 축. 축을 늘릴 때 여기에 넣을지만 정하면 나머지가 따라옵니다."""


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


class KnownWhen(str, Enum):
    """어떤 증거가 레코드를 Known으로 올릴 수 있는가.

    `required`는 후보 시그니처 외의 추가 증거가 필요한 레코드에 사용합니다.
    """

    SIGNATURE = "signature"
    VERSION = "version"
    METRIC = "metric"
    REQUIRED = "required"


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
class Provenance:
    """레코드 사실을 가져온 원천과 고정된 revision."""

    source: str
    url: str
    retrieved: str
    commit: str | None = None
    license: str | None = None
    content_hash: str | None = None


@dataclass(frozen=True)
class Verification:
    """원문 확인과 실제 판정 규칙 검증을 구분합니다."""

    source_verified: bool = False
    rule_validated: bool = False
    reviewer: str | None = None
    reviewed_at: str | None = None
    cases: tuple[str, ...] = ()


@dataclass(frozen=True)
class Selection:
    """왜 이 이슈를 KB에 넣었는지와 선별 신호."""

    reason: str
    tags: tuple[str, ...] = ()
    signals: dict[str, str | int | float | bool] = field(default_factory=dict)


@dataclass(frozen=True)
class IssueRecord:
    """Known Issue 레코드 한 건."""

    id: str
    title: str  # OSV의 summary
    status: Status
    decided_by: tuple[Axis, ...] = DEFAULT_AXES
    known_when: KnownWhen | None = None
    """None은 이전 Pack/직접 생성 레코드와의 호환을 위해 기존 전체 축 만족 규칙을 씁니다."""
    aliases: list[str] = field(default_factory=list)  # CVE-2024-1234, GHSA-...
    modified: str | None = None  # OSV의 modified. 팩 갱신과 철회를 다루려면 필요합니다
    withdrawn: str | None = None  # 철회된 레코드. 지우지 않습니다 — 과거 판정을 설명해야 합니다
    affected: list[Affected] = field(default_factory=list)
    signatures: list[Signature] = field(default_factory=list)
    """**하나라도** 보이면 만족 (OR). 같은 장애가 여러 모습으로 찍힐 때 씁니다."""
    all_of: list[Signature] = field(default_factory=list)
    """**전부** 보여야 만족 (AND). YAML 키는 `all`. 복합 조건에 씁니다."""
    none_of: list[Signature] = field(default_factory=list)
    """**하나라도 보이면 이 레코드가 아님** (NOT). YAML 키는 `none`. 오탐을 거릅니다."""
    metrics: list[MetricCheck] = field(default_factory=list)
    details: str | None = None  # OSV의 details
    workaround: str | None = None
    references: list[Reference] = field(default_factory=list)
    provenance: Provenance | None = None
    verification: Verification | None = None
    selection: Selection | None = None
    duplicate_of: str | None = None
    supersedes: list[str] = field(default_factory=list)
    related: list[str] = field(default_factory=list)

    @property
    def every_signature(self) -> list[Signature]:
        """세 묶음을 합친 것. 정규화 검사처럼 전부 훑어야 하는 곳에서 씁니다."""
        return [*self.signatures, *self.all_of, *self.none_of]


@dataclass(frozen=True)
class Observation:
    """수집기가 떠온 환경 스냅샷 한 덩어리."""

    source: str
    text: str
    at: str | None = None
    """이 소스를 **언제 떴는지**. 없으면 환경의 collected_at을 씁니다.

    환경 전체에 시각이 하나뿐이면 "dmesg는 방금, DCGM은 3시간 전"을 표현할 수 없습니다.
    """


@dataclass(frozen=True)
class MetricSample:
    """모니터링이 준 지표 한 점. **값만이 아니라 시각이 같이 옵니다.**

    OpenMetrics도 OTLP도 샘플마다 타임스탬프를 들고 있습니다. 새로 만드는 게 아니라
    받은 것을 버리지 않는 것입니다.
    """

    source: str  # dcgm, prometheus, otlp ...
    name: str
    value: float
    at: str | None = None
    # 기존 필드는 그대로 두고, 다중 GPU·Pod를 구분하는 표준 라벨만 선택적으로 보존합니다.
    entity: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class MetricCheck:
    """레코드가 거는 수치 조건. `condition`은 식입니다: "> 0", ">=85", ">0,<100"."""

    name: str
    condition: str


@dataclass(frozen=True)
class CollectionAttempt:
    """수집 소스 하나의 실행 결과. 실패해도 다른 소스와 함께 스냅샷에 남습니다."""

    kind: str  # component | observation | metric
    name: str
    status: str  # collected | unavailable | timed_out | failed | skipped
    at: str
    duration_ms: int = 0
    exit_code: int | None = None
    truncated: bool = False
    stdout_bytes: int = 0
    error: str | None = None


@dataclass(frozen=True)
class Environment:
    """`t2 collect`가 만든 env.yaml의 메모리 표현.

    resource는 OpenTelemetry semantic conventions의 리소스 속성 이름을 씁니다
    (`host.name`, `k8s.cluster.name`, `k8s.node.name`). 판정에는 쓰지 않고
    리포트에 "어느 장비 이야기인지"를 적기 위해 둡니다. 이름을 새로 만들지 않습니다.
    """

    components: dict[str, str] = field(default_factory=dict)  # 이름 -> 버전
    observations: list[Observation] = field(default_factory=list)
    metrics: list[MetricSample] = field(default_factory=list)
    collection: list[CollectionAttempt] = field(default_factory=list)
    """소스별 성공·실패·timeout·잘림 상태. 판정과 별개로 수집 신뢰성을 설명합니다."""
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


class Applies(str, Enum):
    """점검에서 레코드 한 건이 이 환경에 어떻게 걸리는가."""

    YES = "yes"  # 상시 축을 다 봤고 다 맞음. 사건 축이 없는 레코드다
    CONDITIONAL = "conditional"  # 상시 축은 맞는데 사건 축이 남음 — 증상이 나야 확정된다
    UNCHECKED = "unchecked"  # 상시 축을 못 봄 — 수집하면 풀린다


@dataclass(frozen=True)
class Finding:
    """점검 결과 한 줄. 판정이 아니라 "지금 걸리는가"입니다."""

    record_id: str
    title: str
    applies: Applies
    status: Status
    pending: tuple[Axis, ...] = ()
    """점검으로는 볼 수 없어 남은 축. 비어 있으면 이 레코드는 점검으로 끝납니다."""
    watch: list[str] = field(default_factory=list)
    """조건부일 때 무엇이 보이면 이 레코드인지. 사건 축의 내용입니다."""
    matched: list[Affected] = field(default_factory=list)
    """영향 범위 안으로 확인된 항목. 무엇을 올리면 해소되는지 계산하는 데 씁니다."""
    notes: list[str] = field(default_factory=list)
    needs: list[str] = field(default_factory=list)
    workaround: str | None = None


@dataclass(frozen=True)
class ScanResult:
    """점검 한 번의 결과. 판정 하나가 아니라 목록입니다."""

    findings: list[Finding] = field(default_factory=list)
    checked: int = 0
    """점검으로 볼 것이 있던 레코드 수. 사건 축만 쓰는 레코드는 세지 않습니다."""
    problems: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Upgrade:
    """이걸 올리면 몇 건이 해소되는지. 새 판정이 아니라 **같은 비교를 다시 돌린 결과**입니다."""

    component: str
    installed: str
    to: str
    resolves: int
    of: int


@dataclass(frozen=True)
class Change:
    """지난 점검과 달라진 레코드 하나.

    before/after가 `None`이면 각각 "그때 없었다" / "이제 없다"는 뜻입니다.
    """

    record_id: str
    title: str
    before: Applies | None = None
    after: Applies | None = None


@dataclass(frozen=True)
class ScanDiff:
    """지난 점검과의 차이. 매일 보내는 건 이것뿐입니다.

    같은 레코드, 같은 환경이면 점검 결과는 글자까지 똑같습니다. 그걸 매일 보내면
    둘째 날부터 아무도 안 읽습니다. 그래서 **달라진 것만** 보냅니다.
    """

    appeared: list[Change] = field(default_factory=list)
    changed: list[Change] = field(default_factory=list)
    gone: list[Change] = field(default_factory=list)
    first_run: bool = False

    @property
    def empty(self) -> bool:
        return not (self.appeared or self.changed or self.gone)


@dataclass(frozen=True)
class Judgement:
    verdict: Verdict
    evidence: list[Evidence] = field(default_factory=list)
    needs: list[str] = field(default_factory=list)
    """INCOMPLETE일 때 무엇을 더 받아야 하는지."""
    problems: list[str] = field(default_factory=list)
    """레코드나 도구를 고쳐야 하는 지점. 수집으로는 해결되지 않습니다."""
