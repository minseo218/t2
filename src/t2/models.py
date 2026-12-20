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

    @property
    def symptom(self) -> bool:
        """**사건이 났다는 증거**가 되는 축인가.

        signature는 로그에 찍힌 흔적이고 metric은 넘어선 수치라, 둘 다 "무슨 일이
        있었다"를 말합니다. version은 아닙니다 — 버전은 장애가 나든 말든 그대로입니다.

        그래서 **버전만 보는 레코드는 장애의 답이 될 수 없습니다.** 걸리기는 하지만
        "이 환경이 원래 해당하는 것"이지 "방금 난 일"이 아닙니다. 그걸 섞어서 내놓으면
        조용한 서버에서도 "알려진 문제입니다"가 나옵니다. 오탐입니다.
        """
        return self in SYMPTOM_AXES


class MetricKind(str, Enum):
    """수치 조건이 **스스로 풀리는가.**

    팩이 정합니다. 엔진은 "선언된 종류대로 갈라 놓는다"까지만 압니다.
    """

    GAUGE = "gauge"
    """스스로 풀립니다. 온도가 내려가면 여유가 돌아옵니다 — **사건**입니다."""

    LATCHED = "latched"
    """누가 손대야 풀립니다. 누적 카운터, 래치된 플래그, 설정값 — **상태**입니다."""


STANDING_AXES = frozenset({Axis.VERSION, Axis.METRIC})
SYMPTOM_AXES = frozenset({Axis.SIGNATURE, Axis.METRIC})
"""사건의 증거가 되는 축. 판정(`t2 judge`)의 답은 여기서만 나옵니다."""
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


class Severity(str, Enum):
    """얼마나 급한가. **레코드가 선언합니다** — 엔진은 순서를 매길 뿐입니다.

    판정을 바꾸지 않습니다. 걸린 건 다 보여주고 **순서만** 정합니다.
    심각도로 걸러내면 "근거를 다 보여준다"와 충돌합니다.
    """

    CRITICAL = "critical"  # 하드웨어가 상하는 중. 드레인·교체
    HIGH = "high"  # 서비스에 영향. 리셋·재부팅이 필요
    MEDIUM = "medium"  # 작업 재시작으로 풀림 (생략 시 기본)
    LOW = "low"  # 성능 저하나 설정 문제
    INFO = "info"  # 조치 불필요. 알아두기만

    @property
    def rank(self) -> int:
        return _RANK[self]


_RANK = {
    Severity.CRITICAL: 0,
    Severity.HIGH: 1,
    Severity.MEDIUM: 2,
    Severity.LOW: 3,
    Severity.INFO: 4,
}

SEVERITY_LABEL = {
    Severity.CRITICAL: "심각",
    Severity.HIGH: "높음",
    Severity.MEDIUM: "보통",
    Severity.LOW: "낮음",
    Severity.INFO: "참고",
}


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
    source: str | None = None
    """어느 소스에만 적용할지. 비우면 전부입니다.

    소스마다 가려야 할 것이 다릅니다. dmesg에서는 Xid **번호가 의미**라 숫자를
    가리면 안 되는데, DCGM 메시지는 `"replays per minute for GPU %u"` 처럼
    **숫자가 장비마다 달라서** 가려야 합니다. 팩 전체에 거는 마스크 하나로는
    둘을 같이 못 다룹니다.
    """
    entity: str | None = None
    """가린 값에서 **같은 장치인지 가를 부분**만 뽑는 정규식. 비우면 가린 값 전체입니다.

    레코드가 `per` 로 "같은 장치끼리만 보라" 고 할 때 씁니다. PCI 주소는 드라이버 판과
    MIG 에 따라 `PCI:0000:3b:00`, `0000:3b:00.0`, `... GPU-I:3 GPU-CI:1` 로 찍히는데
    **같은 카드**입니다. Xid 48 은 MIG 꼬리를 달고 63 은 안 달면, 전체 글자로 견주면
    다른 카드가 되어 버립니다. 무엇이 같은 장치인지는 팩이 압니다 — 엔진은 모릅니다.
    """
    fields: bool = False
    """이건 가리는 규칙이 아니라 **줄에서 칸을 뽑는 규칙**입니다. 이름 붙은 묶음
    (`(?P<link>-?\\d+)`)이 칸 이름이 됩니다. 가리는 데는 안 씁니다.

    시그니처의 `where` 가 이 칸들을 봅니다. Xid 144~150 은 번호만으로 무슨 일인지
    모르고 서브코드·레지스터·링크 번호까지 봐야 합니다(카탈로그의 XID Parsing Policy).
    그 값들이 줄 **어디에** 있는지는 팩이 압니다 — 엔진은 모릅니다.
    """
    time: bool = False
    """이 마스크가 가리는 값이 **그 줄이 찍힌 시각**인가.

    dmesg 는 부팅 이후 전부를 줍니다. 수집은 방금이어도 걸린 줄은 사흘 전일 수
    있습니다 — 그걸 수집 시각으로 읽으면 사흘 전 Xid 가 "방금 난 장애" 의 답이
    됩니다. 줄마다 시각이 어디에 어떤 모양으로 찍히는지는 엔진이 모르고, 그걸
    가리는 마스크는 팩에 이미 있습니다. 그래서 그 마스크에 표시만 합니다.
    값은 ISO 8601 로 읽힐 때만 씁니다(`2026-11-23T01:00:00,123+09:00`, `...+0900`).
    """
    keyed: bool = True
    """가린 값이 **어느 장치인지**를 말하나. 아니면 `false` 로 적습니다.

    서버는 가린 값으로 사건을 가릅니다(`normalize.device_of`). 부팅 후 경과 시간
    `[2210331.120443]` 이나 pid, 커널 주소처럼 **줄마다 바뀌는 값**이 거기 끼면
    같은 장애가 줄 수만큼 다른 사건으로 쪼개집니다(12/20, conntrack 4줄이 4건).
    가리기는 그대로 하고 가르는 데만 안 씁니다. 시각(`time`)도 같은 이유로 안 씁니다.
    """

    example: str | None = None
    """이 마스크가 가리는 **실제 값 하나.** 판정에는 안 쓰입니다.

    CI 가 레코드마다 "자기 시그니처로 만든 줄에 자기가 걸리는가" 를 봅니다
    (tests/test_every_record.py). 자리표시자를 실제 값으로 되돌려야 줄을 만들 수
    있는데, 그 값을 아는 건 마스크를 쓴 사람입니다. 시그니처에 쓰이는 자리표시자에
    예시가 없으면 CI 가 멈춥니다.
    """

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
    times: int = 1
    """몇 번 이상 보여야 만족인가.

    한 번이면 일시적인데 **반복되면 진짜**인 것들이 있습니다 — 디스크 I/O 오류,
    Xid 반복. 1이면 지금까지와 같습니다.

    **수집된 로그 안에서 셉니다.** 수집 범위를 좁게 잡으면 덜 세집니다.
    "몇 분 안에" 는 `within` 으로 적습니다.
    """
    where: tuple[tuple[str, tuple[str, ...]], ...] = ()
    """같은 줄에서 **칸 값까지** 맞아야 합니다. `((칸 이름, (허용 값, ...)), ...)`.

    YAML 로는 `where: {subcode: [NETIR_LINK_EVT], link: ["[0:35]"]}`. 칸은 팩의
    `fields` 규칙이 줄에서 뽑습니다. 값 모양으로 비교법이 정해집니다 — 엔진은 칸의
    뜻을 모릅니다.

        0x00000004            16진수로 같은가
        [0:35]                정수 범위 안인가(양 끝 포함)
        ------000100--------  32비트 마스크에 맞는가(`-` 는 아무거나)
        그 밖                  글자가 같은가(대소문자 무시)

    칸 이름 `line` 은 뽑지 않고 **줄 전체에 그 글자가 있는가**입니다
    (카탈로그의 `{"context":"Channel"}` 이 이것입니다).

    값을 하나라도 못 뽑으면 그 줄은 이 시그니처에 **안 맞습니다** — 칸을 못 본
    줄을 맞았다고 하지 않습니다.
    """
    within: str | None = None
    """`times` 번이 **이 시간 안에** 몰려야 합니다. "10m", "1h" — 팩 `freshness` 와 같은 모양.

    정정된 ECC 오류 열 번이 한 달에 걸쳐 난 것과 1분 안에 난 것은 다른 일입니다.
    줄마다 찍힌 시각(마스크의 `time: true`, 또는 판정 서버가 받은 줄의 시각)으로
    셉니다. **시각이 없어 못 센 줄**로 모자란 만큼을 채울 수 있으면 "모른다" 입니다.
    """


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
    differs_from: str | None = None
    """이 구성 요소가 **저 구성 요소와 같아야** 하는데 다를 때 걸립니다.

    범위로는 못 씁니다. "드라이버가 580.82.07 이면 Fabric Manager 도
    580.82.07" 은 드라이버 판마다 다른 숫자라, 범위로 쓰면 **드라이버 판
    수만큼 레코드가 생깁니다.** 134건을 찍어 봤자 장비 한 대는 그중 하나만
    맞습니다. 그리고 아직 안 나온 판은 영영 못 봅니다.

    NVIDIA 가 이렇게 적습니다 —
      "For NVIDIA GPU driver releases earlier than 620, the Fabric Manager
       package version must match the driver package version."

    **둘 다 수집됐을 때만** 봅니다. 하나라도 없으면 "모른다" 입니다.
    """
    alternative_to: str | None = None
    """이 구성 요소 **대신** 깔리는 것. 둘 중 하나만 있는 게 정상입니다.

    보안 공지 하나가 Tesla 드라이버와 RTX 드라이버를 같이 다루는데 번호가 달라서
    칸이 둘입니다. 장비는 둘 중 하나만 깝니다.

    이게 없으면 Tesla 서버에서 "RTX 드라이버 버전을 수집하세요"가 500건 넘게
    쏟아집니다. 할 수 있는 게 없는 요구는 소음이고, 소음은 진짜 요구를 묻습니다.

    **넓게 잡지 않습니다.** "다른 칸이 수집됐으면 이 칸은 안 묻는다"로 뭉뚱그리면,
    드라이버와 CUDA 처럼 **둘 다 있어야 하는** 레코드에서 한쪽을 조용히 건너뜁니다.
    대체인지는 레코드가 말해야 압니다.
    """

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
    severity: Severity = Severity.MEDIUM
    """생략하면 보통입니다. 급한 것을 위로 올리려면 레코드가 말해야 합니다."""
    decided_by: tuple[Axis, ...] = DEFAULT_AXES
    aliases: list[str] = field(default_factory=list)  # CVE-2024-1234, GHSA-...
    modified: str | None = None  # OSV의 modified. 팩 갱신과 철회를 다루려면 필요합니다
    source: str | None = None
    """어디서 받았나. 손으로 쓴 레코드는 비어 있습니다."""
    license: str | None = None
    """받아온 레코드가 달고 온 조건. 대부분 출처를 밝히라는 것입니다.

    **통째로 받은 것에만 붙습니다.** 읽고 사실만 뽑아 쓴 레코드에는 안 붙습니다 —
    사실에는 저작권이 없습니다(docs/sources.md).
    """
    withdrawn: str | None = None  # 철회된 레코드. 지우지 않습니다 — 과거 판정을 설명해야 합니다
    retrieved: str | None = None
    """이 내용을 원본에서 **받은 날**. 받아온 레코드에만 있습니다.

    바뀐 게 없으면 날짜도 그대로 둡니다. 매일 오늘 날짜로 덮으면 906건이
    날마다 달라지고, 아무 내용 없는 PR 이 매일 열립니다. 그러면 "언제 받은
    내용인가" 를 아무도 못 읽습니다.
    """
    vendor: dict[str, str] = field(default_factory=dict)
    """벤더가 쓴 **원문 그대로**. 키는 벤더의 분류 이름, 값은 벤더 문장.

    우리가 우리 말로 옮긴 것(`workaround`)과 **따로** 둡니다. 옮긴 말이
    틀렸거나 좁으면 사람이 원문을 보고 압니다 — 번역은 우리 것이고 원문은
    벤더 것입니다. 실제로 11/10에 분류 이름 6개를 다른 문장 안에서 뽑아
    지어낸 적이 있습니다. 원문이 옆에 있었으면 바로 보였을 것입니다.

    **여기에 우리 문장을 넣지 않습니다.** 원문이 없으면 비워 둡니다.
    """
    assembled_from: list[str] = field(default_factory=list)
    """시그니처가 **여러 조각이 합쳐진** 것일 때, 그 조각들.

    커널은 접두어를 매크로로 붙입니다. `mce: [Hardware Error]` 는 한 군데도
    그렇게 적혀 있지 않습니다 —

        include/linux/printk.h            #define HW_ERR "[Hardware Error]: "
        arch/x86/.../mce/internal.h       #define pr_fmt(fmt) "mce: " fmt

    통째로 찾으면 "원본에 없음" 이 됩니다. 멀쩡한 레코드인데요. 조각을 적어 두면
    `t2 verify --online` 이 **조각마다** 참조 중 어디에 있는지 봅니다.

    쓰는 쪽이 조각을 지어내면 소용없으므로, 조각은 **합쳐서 시그니처가 되어야**
    합니다. CI 가 그걸 봅니다.
    """
    affected: list[Affected] = field(default_factory=list)
    """**하나라도** 범위 안이면 만족 (OR). 같은 결함이 여러 브랜치에 있을 때 씁니다."""
    affected_all: list[Affected] = field(default_factory=list)
    """**전부** 범위 안이어야 만족 (AND). YAML 키는 `affected_all`.

    구성 요소 **둘이 맞물려야** 문제가 되는 것들이 있습니다. CUDA 12.x 는 드라이버
    525 이상을 요구합니다 — CUDA 만 보거나 드라이버만 봐서는 아무 말도 못 합니다.
    "CUDA 가 12.x 이면서 드라이버가 525 미만" 이라야 문제입니다.

    OR 로 적으면 둘 중 하나만 맞아도 걸려서, 멀쩡한 장비가 전부 걸립니다.
    """
    signatures: list[Signature] = field(default_factory=list)
    """**하나라도** 보이면 만족 (OR). 같은 장애가 여러 모습으로 찍힐 때 씁니다."""
    all_of: list[Signature] = field(default_factory=list)
    """**전부** 보여야 만족 (AND). YAML 키는 `all`. 복합 조건에 씁니다."""
    none_of: list[Signature] = field(default_factory=list)
    """**하나라도 보이면 이 레코드가 아님** (NOT). YAML 키는 `none`. 오탐을 거릅니다."""
    policy: str | None = None
    """이 레코드가 속한 **규칙표** 이름. 같은 표의 규칙은 `order` 순서로 **먼저 맞은
    하나만** 답이 됩니다. 비우면 다른 레코드처럼 다 나옵니다.

    NVIDIA 카탈로그의 XID Parsing Policy 가 이렇게 생겼습니다 — *Once a match is
    found, additional processing will not occur.* 48·63 이 같이 났을 때 "94 가 있으면
    작업 재시작" 과 "아무것도 없으면 나중에 리셋" 이 둘 다 걸리면 받는 사람은 뭘 할지
    모릅니다. 순서는 벤더가 정했습니다. 엔진은 그 순서대로 고를 뿐입니다.
    """
    order: int | None = None
    """규칙표 안의 순서. 작을수록 먼저 봅니다."""
    per: str | None = None
    """**같은 장치끼리만** 묶어서 봅니다. 값은 자리표시자 이름 — `PCI_ADDR`, `DEVICE`.

    안 적으면 수집된 줄 전체를 한 덩이로 봅니다. 그러면 이렇게 틀립니다.

      - Xid 48 이 3b 카드에, Xid 63 이 5e 카드에 났는데 "48 이면서 63" 으로 봅니다.
        3b 는 혼자 난 48 이라 리셋이면 되는데 드레인 후 리셋이 나옵니다.
      - sda·sdb·sdc 에서 I/O 오류가 한 번씩 났는데 "같은 디스크에서 세 번" 이 됩니다.

    적으면 `signatures`·`all`·`none`·`times` 를 **그 값이 같은 줄끼리** 봅니다.
    그 자리표시자가 없는 줄(값을 못 뽑은 줄)은 어느 장치에나 같이 셉니다 —
    누구 것인지 모르는 제외 조건을 버리면 확정이 헐거워지기 때문입니다.

    **켜는 건 레코드입니다.** 같은 디스크인지가 판정을 가르는 레코드도 있고
    (LNX-0009), 장치가 달라도 같이 봐야 하는 레코드도 있습니다 — LVM 위 ext4
    오류(dm-3)와 그 밑 디스크의 I/O 오류(sda)는 이름이 달라도 한 사건입니다(LNX-0004).
    """
    metrics: list[MetricCheck] = field(default_factory=list)
    models: list[str] = field(default_factory=list)
    """이 문제가 **정의된 하드웨어 모델**. 비어 있으면 모델을 가리지 않습니다.

    Xid 카탈로그는 코드마다 `Applies to A100 / H100 / B100 / GB200`를 따로 적습니다.
    28개 코드는 B100·GB200에만 있고 A100에는 없습니다.

    **판정을 바꾸지 않습니다.** 로그에 그 줄이 찍혔으면 그 일은 일어난 것입니다.
    모델이 안 맞으면 틀린 건 레코드가 아니라 **환경 정보**입니다 — 로그를 다른
    호스트 것으로 붙였거나 모델을 잘못 적은 것입니다. 그래서 떨어뜨리지 않고
    경고만 답니다. 떨어뜨리면 조용히 놓칩니다.
    """
    details: str | None = None  # OSV의 details
    workaround: str | None = None
    alone: str | None = None
    """**이 레코드만 걸렸을 때의** 조치. 비우면 `workaround` 하나로 갑니다.

    벤더 문서에 "Solo / Not Solo"로 갈리는 조치가 실제로 있습니다. Xid 45는
    혼자 났으면 Fabric Manager 재시작이고, 다른 Xid와 같이 났으면 그쪽을 따릅니다.
    94·95는 혼자 났을 때만 신고합니다.

    **엔진은 "혼자 걸렸는가"만 압니다.** 무엇이 혼자인지, 왜 갈리는지는 레코드가
    정합니다. 분야를 모르는 채로 쓸 수 있는 조건이라 엔진에 둡니다.
    """
    references: list[Reference] = field(default_factory=list)

    @property
    def clears_itself(self) -> bool:
        """수치 조건이 **전부** 스스로 풀리는 종류인가.

        하나라도 래치가 섞여 있으면 레코드는 안 풀립니다. 나머지가 풀려도
        그 하나가 계속 잡고 있으니까요. 그래서 전부여야 합니다.
        """
        return bool(self.metrics) and all(
            m.kind is MetricKind.GAUGE for m in self.metrics
        )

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
    entity: dict[str, str] = field(default_factory=dict)
    """**어느 장치인지.** dcgm-exporter가 라벨로 같이 줍니다 — `gpu`, `UUID`, `modelName`.

    GPU가 여덟 장 꽂힌 서버에서 "ECC 오류가 2건"만으로는 아무것도 못 합니다.
    OpenTelemetry 리소스 속성과 같은 생각이라 이름을 새로 만들지 않습니다.
    """

    @property
    def label(self) -> str:
        """사람에게 보여줄 한 줄. 비어 있으면 빈 문자열."""
        return " ".join(f"{k}={v}" for k, v in self.entity.items())


@dataclass(frozen=True)
class MetricCheck:
    """레코드가 거는 수치 조건. `condition`은 식입니다: "> 0", ">=85", ">0,<100"."""

    name: str
    condition: str
    kind: MetricKind | None = None
    """조건이 **스스로 풀리는 종류인지.** 판정은 안 바뀝니다 — 놓을 자리가 바뀝니다.

    `DCGM_FI_DEV_GPU_TEMP_MARGIN_CELSIUS <= 0` 은 식으면 도로 양수가 됩니다.
    사건입니다. `DCGM_FI_DEV_ECC_MODE == 0` 은 누가 켜기 전까지 계속 0입니다.
    사건이 아니라 **상태**입니다.

    둘을 같이 두면 상태 쪽이 영원히 "진행중"으로 남습니다. 그게 틀린 판정이라서가
    아닙니다 — ECC 는 정말로 계속 꺼져 있습니다. 틀린 건 **놓는 자리**입니다.

    안 적으면 `t2 verify` 가 잡습니다. 엔진이 넷을 똑같이 보면 조용히 어긋납니다.
    """


@dataclass(frozen=True)
class Environment:
    """`t2 collect`가 만든 env.yaml의 메모리 표현.

    resource는 OpenTelemetry semantic conventions의 리소스 속성 이름을 씁니다
    (`host.name`, `k8s.cluster.name`, `k8s.node.name`). 판정에는 쓰지 않고
    리포트에 "어느 장비 이야기인지"를 적기 위해 둡니다. 이름을 새로 만들지 않습니다.
    """

    components: dict[str, str] = field(default_factory=dict)  # 이름 -> 버전
    hardware: dict[str, str] = field(default_factory=dict)
    """이름 -> 모델명. `{"gpu": "NVIDIA H100 80GB HBM3"}`.

    components와 나눈 이유는 **버전이 아니기 때문**입니다. 모델명에는 대소 관계가
    없어서 `>=535` 같은 식을 쓸 수 없습니다. 억지로 한 칸에 넣으면 버전 비교가
    모델명을 만나 조용히 UNKNOWN을 냅니다.
    """
    observations: list[Observation] = field(default_factory=list)
    metrics: list[MetricSample] = field(default_factory=list)
    resource: dict[str, str] = field(default_factory=dict)
    collected_at: str | None = None  # 언제 수집했나. 장애 시각과 맞는지 보려면 필요합니다


@dataclass(frozen=True)
class Evidence:
    """왜 그렇게 판정했는지. 리포트에 그대로 실립니다."""

    record_id: str
    severity: Severity = Severity.MEDIUM
    action: str | None = None
    """이 판정에서 **실제로 해야 하는 것**. 레코드의 조치를 그대로 쓰되,
    혼자 걸렸고 `alone`이 있으면 그쪽입니다. 고른 결과를 근거에 실어 둡니다 —
    보는 쪽이 다시 고르지 않게."""
    axes: tuple[Axis, ...] = DEFAULT_AXES
    states: dict[Axis, AxisState] = field(default_factory=dict)
    signature_hits: list[str] = field(default_factory=list)
    observed: list[str] = field(default_factory=list)
    """실제로 걸린 **원본 줄**. 마스크가 가리기 전 모습입니다.

    대조는 가린 형태로 하지만 보고는 원래 값으로 합니다. GPU가 여덟 장 꽂힌
    서버에서 "Xid 94가 났다"만으로는 아무것도 못 합니다 — 어느 카드인지가 있어야 합니다.
    """
    version: VersionMatch = VersionMatch.UNKNOWN
    devices: list[str] = field(default_factory=list)
    """`per` 를 쓴 레코드가 **맞은 장치들**(가린 값에서 뽑은 것). 규칙표를 장치마다 고를 때 씁니다."""
    folded: list[str] = field(default_factory=list)
    """같은 규칙표에서 **이 규칙보다 뒤라서 접은** 레코드들. 버리지 않고 이름을 남깁니다."""
    old: bool = False
    """걸린 줄이 **전부** 팩의 `freshness` 보다 오래전에 찍혔다.

    판정은 안 바꿉니다 — 로그 한 줄은 묵어도 일어난 일입니다. 대신 "방금 난 일"
    로 읽히지 않게 보는 쪽이 이걸로 표시합니다. 줄에 시각이 안 찍혀 있으면 False 입니다.
    """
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
    severity: Severity = Severity.MEDIUM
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
    context: list[Evidence] = field(default_factory=list)
    """걸리기는 하는데 **방금 난 일의 답은 아닌** 레코드. 버전만 보는 것들입니다.

    숨기지 않고 따로 보여줍니다. 원인일 수도 있으니까요. 다만 판정에는 안 씁니다.
    """
    rules: list[Evidence] = field(default_factory=list)
    """**조합 규칙**의 답. 규칙표(`policy`) 레코드는 여기로 갑니다 — `evidence` 와 따로.

    `evidence` 는 "무엇이 났나"(Xid 79), `rules` 는 "같이 난 것까지 보면 무엇을 하라"
    (NVIDIA XID Parsing Policy 규칙 46 — VM 재시작)입니다. 섞으면 한 목록에 같은 사건이
    두 번 나오는 것처럼 읽힙니다. 판정(Known 등)은 둘을 같이 보고 정합니다.
    """
    needs: list[str] = field(default_factory=list)
    """INCOMPLETE일 때 무엇을 더 받아야 하는지."""
    problems: list[str] = field(default_factory=list)
    """레코드나 도구를 고쳐야 하는 지점. 수집으로는 해결되지 않습니다."""
    stale: list[str] = field(default_factory=list)
    """수집이 멎은 소스. **판정이 무엇이든 같이 나옵니다.**

    묵었다는 건 레코드의 성질이 아니라 수집기의 성질입니다. 레코드에 매달아 두면
    걸린 레코드가 없을 때 한 마디도 안 나옵니다 — 모니터링이 멎은 바로 그때
    조용해집니다. 그래서 환경만 보고 따로 셉니다.
    """
