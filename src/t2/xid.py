"""NVIDIA Xid 카탈로그에서 레코드 초안을 만듭니다.

GPU 팩의 자동화 소스입니다. osv.dev에는 하드웨어·드라이버 생태계가 없어서
NVIDIA가 직접 내는 이 표가 사실상 유일한 기계 판독 소스입니다.

시그니처 모양은 NVIDIA 문서의 예시를 따릅니다.

    NVRM: Xid (0000:03:00): 14, Channel 00000001
    https://docs.nvidia.com/deploy/xid-errors/working-with-xid-errors.html

**번호 뒤 쉼표를 반드시 넣습니다.** 안 넣으면 `): 8`이 `): 80`에 걸려서
Xid 8 레코드가 Xid 80 로그에 오탐으로 뜹니다. 접두어가 겹치는 코드가 많습니다.

표에서 가져오는 것은 **사실**뿐입니다 — 코드 번호, 니모닉, 적용 GPU, 조치 분류.
설명은 우리 말로 씁니다(docs/sources.md의 A). 원문은 참조 URL로 가리킵니다.

**여기서 나온 레코드는 `verified`입니다.** 11/3에 정한 자동 승격 규칙 그대로입니다 —
추론이 하나도 없으면 사람 손 없이 올라갑니다. 시그니처는 표의 코드 칸에서 기계적으로
만들었고, 제목은 니모닉 그대로, 심각도는 NVIDIA 분류 그대로입니다. **사람은 오타를
내지만 파서는 안 냅니다.**

추론이 끼는 어댑터는 이렇게 하면 안 됩니다. osv.dev 수입분이 `draft`로 남는 이유입니다 —
거기선 버전 범위를 우리 체계로 옮기면서 해석이 들어갑니다(배포판 커널이 그래서 틀렸습니다).

여기도 판정 경로가 아닙니다. 네트워크는 수입할 때만 씁니다.
xlsx는 zip + XML이라 표준 라이브러리로 읽습니다. 의존성을 늘리지 않습니다.
"""

from __future__ import annotations

import re
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from io import BytesIO
from urllib.parse import urljoin

from .models import Axis, IssueRecord, Reference, Severity, Signature, Status

PAGE = "https://docs.nvidia.com/deploy/xid-errors/latest/analyzing-xid-catalog.html"
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

# 조치 분류를 우리 말로. 표의 문장을 베끼지 않고 뜻만 옮깁니다.
ACTIONS = {
    "IGNORE": "조치가 필요 없습니다. 다른 Xid가 같이 있으면 그쪽을 보세요.",
    "RESTART_APP": "해당 작업을 다시 시작하면 됩니다. GPU 리셋이나 재부팅은 필요 없습니다.",
    "RESET_GPU": "GPU를 리셋합니다. 작업을 내리고 nvidia-smi -r 또는 노드를 드레인합니다.",
    "RESTART_BM": "장비를 재부팅합니다.",
    "RESTART_VM": "해당 GPU를 쓰는 VM을 재시작합니다.",
    "UPDATE_SWFW": "드라이버와 펌웨어를 최신으로 올립니다.",
    "CONTACT_SUPPORT": "NVIDIA 지원에 문의합니다.",
    "CHECK_APP/CUDA": "애플리케이션이 잘못된 데이터나 사용법을 쓴 쪽을 먼저 봅니다.",
    "INVESTIGATE_SW": "사용자 또는 NVIDIA 소프트웨어 쪽을 더 봐야 합니다.",
    # --- 11/10에 채운 것 ---------------------------------------------------
    # **여기 키는 카탈로그의 분류 정의 시트에 있는 이름만** 넣습니다. 다른 분류의
    # 문장 안에 나오는 단어를 분류인 양 넣었다가 `t2 verify` 에 잡힌 적이 있습니다.
    # 빠진 것이 또 생기면 CI가 잡습니다(test_xid.py).
    "WORKFLOW_XID_13": "같은 SM에서 반복되면 DCGM 진단을, 통과하면 필드 진단을 돌립니다. 한 번뿐이면 애플리케이션 쪽을 봅니다.",
    "WORKFLOW_XID_31": "같은 GPU에 MMU 오류가 반복되면 DCGM 진단을, 통과하면 필드 진단을 돌립니다. 다른 GPU에 흩어지면 애플리케이션 쪽입니다.",
    "WORKFLOW_NVLINK_ERR": "Xid 메시지의 레지스터를 비트별로 봐야 합니다. 카탈로그의 안내를 보세요 (Hopper 이전이라 t2 decode 범위 밖입니다).",
    "WORKFLOW_NVLINK5_ERR": "서브코드와 IntrInfo·ErrStatus 레지스터를 풀어야 조치가 정해집니다. `t2 decode --env env.yaml` 이 풀어 줍니다.",
    # 12/20: 예전 글은 "같이 올라온 Xid 154의 안내를 따릅니다" 라 Xid 154 레코드가 자기 자신을 가리켰습니다.
    "XID_154": "Xid 154 줄 끝에 적힌 복구 조치를 따릅니다(GPU Reset Required · Node Reboot Required 등).",
    "XID_154_EVAL": "Xid 154가 같이 보이면 그쪽을 따르고, 없으면 작업을 다시 시작합니다.",
    "XID_137_FLOW": "NVLink 피어 접근이 잘못된 경우입니다. cuda-gdb나 compute-sanitizer로 돌려 보세요.",
    "CHECK_UVM": "UVM이나 vGPU를 쓰면 GPU를 리셋하고, 아니면 무시해도 됩니다.",
    "INVESTIGATE_SW_USER": "의도한 동작이 아니면 소프트웨어나 사용자 조작 쪽을 봅니다.",
    "INVESTIGATE_SW_USER_LINK_SI": "소프트웨어·사용자 조작을 보고, 필요하면 링크 신호 품질까지 봅니다.",
    "INVESTIGATE_LINK_SI": "링크 신호 품질 조사가 필요해 지원 쪽에 문의합니다.",
    "INVESTIGATE_LINK_SI_AND_CABLES": "케이블·커넥터·트랜시버·체결·온도 조사가 필요해 지원 쪽에 문의합니다.",
    "INVESTIGATE_PEER_DEVICE": "상대 장치에서 난 문제입니다. 144-150 디코드 표의 비고를 보세요.",
    "SYMPATHETIC_REPORT_SOLO": "다른 문제에 딸려 나오는 것입니다. 혼자 났을 때만 신고합니다.",
    "CHECK_NVLINK_FAILURE_FLOW": "30초 안에 파티션에서 링크가 끊겼는지 봅니다. 끊겼으면 그쪽이 원인입니다.",
    # --- 11/24: 카탈로그 개편으로 바뀌거나 생긴 것 ---------------------------
    # 시트 이름이 "Resolution Buckets" 에서 "Guidance Classes" 로 바뀌었습니다.
    # Xid 45 는 예전에 "혼자면 Fabric Manager 재시작" 이었는데 지금은 "혼자면 작업
    # 재시작" 입니다. 우리 말이 원문보다 **한 판 늦어 있었습니다.**
    "WORKFLOW_XID_45": "혼자 났으면 작업을 다시 시작하고, 원인 조사는 지원 쪽에 알립니다. 다른 Xid와 같이 났으면 그쪽을 따릅니다.",
    "RESET_GPU_DEFERRED": "다음에 틈이 날 때 GPU를 리셋합니다. 지금 돌고 있는 작업을 끊을 필요는 없습니다.",
    "RECOVER_FEATURE_RESET_GPU": "GPU는 계속 돌지만 해당 기능이 제대로 안 됩니다. 기능이 필요하면 원인을 고치고 GPU를 리셋하고, 아니면 그대로 써도 됩니다.",
    "RETURN_TO_PROVIDER": "장비를 공급사에 돌려보내 점검받습니다.",
    "REPORT_ISSUE": "플랫폼 담당이나 지원 쪽에 알립니다. 필요하면 NVIDIA까지 올라갑니다.",
    "UNEXPECTED_ERR_REPORT_ISSUE": "나면 안 되는 오류입니다. NVIDIA에 알립니다.",
    "INVESTIGATE_PSHC": "전력 평활(power smoothing) 상태를 봅니다. 꺼졌거나 수명이 낮거나 0이면 지원 쪽에 문의합니다.",
    "WORKFLOW_XID_DBE": (
        "카탈로그의 XID Parsing Policy 규칙에 맞는 것이 있으면 그쪽을 먼저 따릅니다. 없으면 Xid 154가 "
        "있으면 그 안내를, 없으면 nvidia-smi 의 GPU Recovery Action 을, 그것도 없으면 GPU를 리셋합니다. "
        "SRAM 임계 플래그(sram_threshold_exceeded)가 서 있으면 지원 쪽에 문의합니다."
    ),
    "WORKFLOW_XID_109": "Xid 154가 같이 있으면 그 안내를, 없으면 작업을 다시 시작합니다. 같은 GPU에서 되풀이되면 지원 쪽에 문의합니다.",
    "WORKFLOW_XID_168": "GPU 부팅 복구와 ECC·펌웨어 설정 변경이 필요해 지원 쪽에 문의합니다.",
    "WORKFLOW_XID_171": "혼자 났으면 GPU를 리셋합니다. 63·64와 같이 났으면 작업을 내리고 GPU를 리셋합니다. 공급사와 맞춰야 하면 지원 쪽에 문의합니다.",
    # XID Parsing Policy 규칙이 쓰는 것 (11/24)
    "WORKFLOW_ECC_CONTAINMENT": "같이 난 것이 94면 작업을 다시 시작하고, 95면 GPU를 리셋합니다.",
    "WORKFLOW_INVESTIGATE_POISON_SOURCE": (
        "오염(poison) 데이터가 어디서 왔는지 찾습니다. 다른 노드 GPU 의 Xid 48·171·172, 시스템 "
        "메모리의 EDAC 정정 불가(UE)·CPER 기록을 보고, 없으면 GPU 의 Xid 140 을 봅니다."
    ),
    "WORKFLOW_NVLINK_RESTART_APP_IF_FABRIC_HEALTHY": (
        "nvidia-smi -q 로 패브릭 상태를 봅니다. 정상이면 작업을 다시 시작하고, 아니면 상대 장치를 조사합니다."
    ),
    "WORKFLOW_NVLINK_RESTART_APP_IF_ROUTE_HEALTHY": (
        "nvidia-smi -q 의 Route Unhealthy 를 봅니다. 정상이면 작업을 다시 시작하고, 아니면 조사 조치를 따릅니다."
    ),
    "WORKFLOW_XID_172": "SYSLTC 면 무시합니다. 혼자 났으면 리셋은 선택입니다(일시 결함이 풀립니다). 156·160과 같이 났으면 작업을 내리고 GPU를 리셋합니다.",
}

# 심각도는 **NVIDIA가 정한 조치 분류를 그대로 옮긴 것**입니다. 우리가 판단하지 않습니다.
# 기준은 "얼마나 나쁜가"가 아니라 "무엇을 해야 하는가"입니다(docs/judging.md).
SEVERITY = {
    "IGNORE": Severity.INFO,
    "RESTART_APP": Severity.MEDIUM,
    "CHECK_APP/CUDA": Severity.MEDIUM,
    "RESET_GPU": Severity.HIGH,
    "RESTART_VM": Severity.HIGH,
    "RESTART_BM": Severity.HIGH,
    "CHECK_UVM": Severity.HIGH,
    "UPDATE_SWFW": Severity.HIGH,
    "CONTACT_SUPPORT": Severity.HIGH,
    # 아래도 "무엇을 해야 하는가"로 매깁니다. 리셋·재부팅이 필요하면 높음,
    # 더 봐야 하는 것이면 보통, 안 해도 되는 것이면 참고입니다.
    "XID_154": Severity.MEDIUM,
    "XID_154_EVAL": Severity.MEDIUM,
    "XID_137_FLOW": Severity.MEDIUM,
    "WORKFLOW_XID_13": Severity.MEDIUM,
    "WORKFLOW_XID_31": Severity.MEDIUM,
    "WORKFLOW_NVLINK_ERR": Severity.HIGH,
    "WORKFLOW_NVLINK5_ERR": Severity.HIGH,
    # 11/24. 45 는 혼자면 작업 재시작이 되어 높음에서 내려옵니다.
    "WORKFLOW_XID_45": Severity.MEDIUM,
    # 리셋은 필요하지만 **지금 작업을 끊지 않아도** 됩니다. 서비스가 끊기는 높음 아래입니다.
    "RESET_GPU_DEFERRED": Severity.MEDIUM,
    # GPU 는 계속 돌고 기능 하나가 빠집니다. 지금 할 일은 없습니다.
    "RECOVER_FEATURE_RESET_GPU": Severity.LOW,
    # 장비를 돌려보내는 것 — "하드웨어를 바꿔야 합니다" 와 같은 무게입니다.
    "RETURN_TO_PROVIDER": Severity.CRITICAL,
    "REPORT_ISSUE": Severity.MEDIUM,
    "UNEXPECTED_ERR_REPORT_ISSUE": Severity.MEDIUM,
    "WORKFLOW_XID_DBE": Severity.HIGH,      # 규칙에 안 걸리면 리셋으로 끝납니다
    "WORKFLOW_XID_109": Severity.MEDIUM,
    "WORKFLOW_XID_168": Severity.HIGH,
    "WORKFLOW_XID_171": Severity.HIGH,
    "WORKFLOW_XID_172": Severity.MEDIUM,    # 혼자면 리셋이 선택입니다
    "WORKFLOW_ECC_CONTAINMENT": Severity.HIGH,   # 95 면 리셋입니다. 나쁜 쪽에 맞춥니다
    "WORKFLOW_NVLINK_RESTART_APP_IF_FABRIC_HEALTHY": Severity.MEDIUM,
    "WORKFLOW_NVLINK_RESTART_APP_IF_ROUTE_HEALTHY": Severity.MEDIUM,
}

# 혼자 났을 때와 다른 Xid와 같이 났을 때 **조치가 갈리는** 분류입니다.
# 카탈로그 "Resolution Buckets" 시트의 문장을 옮긴 것이고, 문장이 바뀌면
# CI가 잡습니다(test_xid.py의 분기 검사).
ALONE = {
    # 11/24: "Solo: RESTART_APP (Recovery); REPORT_ISSUE (Investigatory)". 예전엔 FM 재시작이었습니다.
    "WORKFLOW_XID_45": "작업을 다시 시작합니다. 원인 조사는 지원 쪽에 알립니다.",
    # 아래는 지금 **조사 분류로만** 쓰입니다. 조사 조치는 설명 칸에 조건째로
    # 실리므로 `alone` 으로 올리지 않습니다 — 올리면 "작업을 다시 시작하세요"
    # 같은 복구 조치가 "혼자면 신고하세요"로 덮입니다.
    "SYMPATHETIC_REPORT_SOLO": "혼자 났으면 NVIDIA에 신고합니다.",
}
"""`alone` 칸에 들어갑니다. 판정 때 이 레코드만 걸렸으면 엔진이 이쪽을 고릅니다."""


class Branch:
    """같은 코드인데 **다른 Xid가 같이 보이면** 조치가 달라지는 경우.

    카탈로그가 분류 문장 안에 조건을 적어 둔 것이라, 레코드 하나로는
    한쪽만 말하게 됩니다. 그래서 코드 하나에서 레코드를 둘 만듭니다.
    """

    __slots__ = ("action", "codes", "investigatory", "severity", "suffix", "title")

    def __init__(self, suffix: str, codes: tuple[str, ...], title: str, action: str,
                 severity: Severity, investigatory: str = "") -> None:
        self.suffix, self.codes, self.title = suffix, codes, title
        # 분기의 조치는 **분류표가 아니라 분류 문장 안**에 있습니다
        # ("Solo: RESET_GPU w/ 63 or 64: DRAIN_AND_RESET"). 그래서 분류 이름으로
        # 찾지 않고 여기에 바로 적습니다. 문장이 바뀌면 CI 가 잡습니다.
        self.action, self.severity, self.investigatory = action, severity, investigatory


BRANCHES: dict[str, tuple[str, tuple[Branch, ...]]] = {
    # 11/24: 카탈로그가 개편되면서 이 분기 문장이 **48 에서 171 로** 옮겨 갔습니다.
    # 171 은 "Additional to Xid 48 providing more details" — 48 이 DRAM 에서 났을 때
    # 따라오는 줄입니다. 48 자체는 이제 XID Parsing Policy 규칙을 따르라고 합니다.
    "171": (
        "Solo: RESET_GPU. With XID 63 or 64: drain affected workloads, then RESET_GPU.",
        (
            Branch(
                "", ("63", "64"), "63·64 없이",
                "GPU를 리셋합니다. 작업을 내리고 nvidia-smi -r 또는 노드를 드레인합니다.",
                Severity.HIGH,
            ),
            Branch(
                "-WITH-63-64", ("63", "64"), "63·64와 같이",
                "작업을 내리고 GPU를 리셋합니다.", Severity.HIGH,
            ),
        ),
    ),
    # 172 는 SRAM 쪽입니다. 혼자면 리셋이 **선택**이고, 156·160 과 같이면 드레인 후 리셋.
    "172": (
        "With XID 156 or 160: drain affected workloads, then RESET_GPU.",
        (
            Branch(
                "", ("156", "160"), "156·160 없이",
                "리셋은 선택입니다. 리셋하면 일시 결함이 풀리고 작업이 끊길 위험이 줄어듭니다. SYSLTC 면 무시합니다.",
                Severity.MEDIUM,
            ),
            Branch(
                "-WITH-156-160", ("156", "160"), "156·160과 같이",
                "작업을 내리고 GPU를 리셋합니다.", Severity.HIGH,
            ),
        ),
    ),
}
"""{코드: (분류 문장에서 확인할 조각, 분기들)}.

첫 분기는 `none`(같이 보이면 아님), 둘째는 `signatures`(하나라도 보이면)입니다.
**조각이 카탈로그 문장에 그대로 있어야 합니다** — 없으면 CI가 멈춥니다.
우리가 외워서 쓴 분기가 문서와 어긋나는 걸 막는 자물쇠입니다.
"""

SKIP = {"", "Unused"}
"""Description 칸이 이러면 코드가 안 쓰이는 것입니다.

카탈로그 칸 설명서: *"Unused" could mean Code is deprecated or V100 or earlier*.
빈 칸도 같이 봅니다.

11/10에 `"N/A"` 를 뺐습니다 — **Description 칸에 그런 값이 없습니다.** 다른 칸에서
본 것을 여기에도 있으려니 하고 적어 둔 것이었습니다. 아무것도 안 걸러서 해는
없었지만, 원문에 없는 값을 적어 두면 그게 "기억으로 쓴 것"입니다.
"""


def _column(ref: str | None) -> int | None:
    """칸 주소의 열 번호. `"C5"` → 2. 주소가 없으면 None."""
    if not ref:
        return None
    letters = re.match(r"[A-Z]+", ref)
    if not letters:
        return None
    n = 0
    for ch in letters.group(0):
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _rows(book: zipfile.ZipFile, sheet: int | str) -> list[list[str]]:
    """시트 하나를 줄들로. `sheet` 는 번호(`sheet2.xml`) 또는 **시트 이름**입니다.

    칸은 **주소(`r="F5"`)로 자리를 잡습니다.** 엑셀은 빈 칸을 아예 안 적고 건너뛰기도
    합니다. 나온 순서대로 쌓으면 그 뒤 칸이 전부 한 칸씩 당겨집니다 — 조치 칸에
    설명이 들어가는 식으로, 오류 없이 틀립니다.
    """
    if isinstance(sheet, str):
        sheet = _sheet_number(book, sheet)
    shared = [
        "".join(t.text or "" for t in si.iter(f"{_NS}t"))
        for si in ET.fromstring(book.read("xl/sharedStrings.xml"))
    ]
    out: list[list[str]] = []
    for row in ET.fromstring(book.read(f"xl/worksheets/sheet{sheet}.xml")).iter(f"{_NS}row"):
        cells: list[str] = []
        for c in row.iter(f"{_NS}c"):
            v = c.find(f"{_NS}v")
            value = "" if v is None else (shared[int(v.text)] if c.get("t") == "s" else v.text)
            at = _column(c.get("r"))
            if at is None:
                cells.append(value)
                continue
            while len(cells) < at:
                cells.append("")
            if len(cells) == at:
                cells.append(value)
            else:
                cells[at] = value
        out.append(cells)
    return out


_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _sheet_number(book: zipfile.ZipFile, *names: str) -> int:
    """시트 **이름**으로 파일 번호를 찾습니다. 이름은 앞에 적은 것부터 봅니다.

    11/24: 카탈로그가 개편되면서 시트 순서가 바뀌었습니다. 1번에 칸 설명서가 들어가고
    Xid 표는 2번으로 밀렸습니다. 번호로 읽던 어댑터는 칸 설명서를 Xid 표로 읽어
    **0건**을 냈고, `t2 verify --online` 이 Xid 110건을 전부 "표에서 사라짐" 으로
    냈습니다. 이름은 순서보다 덜 바뀝니다. 못 찾으면 멈춥니다.
    """
    sheets = ET.fromstring(book.read("xl/workbook.xml")).iter(f"{_NS}sheet")
    rels = ET.fromstring(book.read("xl/_rels/workbook.xml.rels"))
    target = {r.get("Id"): r.get("Target") for r in rels}
    found = {s.get("name"): target.get(s.get(_REL), "") for s in sheets}
    for name in names:
        m = re.search(r"sheet(\d+)\.xml$", found.get(name, ""))
        if m:
            return int(m.group(1))
    raise ValueError(
        f"카탈로그에 {' / '.join(names)} 시트가 없습니다 (있는 것: {', '.join(found)}). "
        "표 모양이 바뀌었을 수 있습니다 — 묵은 모양으로 읽지 않고 멈춥니다."
    )


STABLE = "https://docs.nvidia.com/deploy/xid-errors/Xid-Catalog.xlsx"
"""문서 쪽이 안 될 때 쓰는 주소.

11/11에 문서 페이지가 **무한 리다이렉트**에 빠졌습니다 —
`/latest/analyzing-xid-catalog.html` 이 `/latest/latest/...` 로 돌려보냅니다.
그날 이 주소는 200 이었고, 받아서 돌려 보니 **레코드 110건이 글자까지 똑같았습니다.**
그래서 같은 표라고 보고 대비책으로 둡니다.

**먼저 쓰지는 않습니다.** 문서 쪽이 갱신될 때마다 주소를 바꾸므로 거기가 본입니다.

`CLAIMS` 로 못 겁니다 — 대조기는 글자를 찾는데 이건 압축된 엑셀입니다. 대신
수입 자체가 증거입니다: 여기도 죽으면 받기가 실패하고, 배치는 철회를 보류하면서
PR 에 "못 받았다" 를 적습니다.
"""


def catalog_url(page: str = PAGE, timeout: int = 60) -> str:
    """내려받기 주소는 갱신될 때마다 바뀝니다. 문서 쪽에서 찾아옵니다.

    문서 쪽이 안 되면 `STABLE` 로 갑니다. 표가 하루 안 열린다고 그날 장애에서
    Xid 110건이 통째로 빠지면 안 됩니다.
    """
    try:
        with urllib.request.urlopen(page, timeout=timeout) as r:  # noqa: S310 — 고정된 https 주소
            html = r.read().decode("utf-8", "replace")
        m = re.search(r'href="(_downloads/[^"]+\.xlsx)"', html)
        if m:
            return urljoin(page, m.group(1))
    except Exception:  # noqa: BLE001 — 문서 쪽이 죽어도 표는 받아야 합니다
        pass
    return STABLE


XIDS_SHEET = ("XIDs",)
BUCKETS_SHEET = ("Guidance Classes", "Resolution Buckets")
"""카탈로그의 시트 **이름**. 번호로 읽지 않습니다 — 11/24 에 순서가 바뀌었습니다.

조치 분류 시트는 개편 때 "Resolution Buckets" 에서 "Guidance Classes" 로 이름이
바뀌었습니다. 둘 다 받습니다(새 이름이 먼저).
"""


def fetch(url: str | None = None, timeout: int = 60) -> list[list[str]]:
    url = url or catalog_url()
    with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310
        book = zipfile.ZipFile(BytesIO(r.read()))
    return _rows(book, _sheet_number(book, *XIDS_SHEET))


def fetch_book(url: str | None = None, timeout: int = 60) -> zipfile.ZipFile:
    """엑셀 통째로. 조치 분류 시트처럼 1번 시트 밖을 볼 때 씁니다."""
    url = url or catalog_url()
    with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310
        return zipfile.ZipFile(BytesIO(r.read()))


BUCKETS_FILE = "buckets.yaml"


def buckets(book: zipfile.ZipFile) -> dict[str, str]:
    """"Resolution Buckets" 시트: {분류 이름: NVIDIA가 쓴 정의}.

    **우리 말(ACTIONS)과 짝을 맞춰 두기 위한 것입니다.** 우리가 옮긴 문장이 맞는지
    기계는 못 봅니다. 대신 **원문이 바뀌었는지는 볼 수 있습니다.** 바뀌면 사람이
    다시 읽어야 한다고 알립니다. 그게 "기억으로 쓴 것"을 잡는 유일한 자물쇠입니다.
    """
    out: dict[str, str] = {}
    for row in _rows(book, _sheet_number(book, *BUCKETS_SHEET))[1:]:
        cell = [" ".join(str(c).split()) for c in (list(row) + ["", ""])[:2]]
        if cell[0]:
            out[cell[0]] = cell[1]
    return out


def dump_buckets(defs: dict[str, str]) -> str:
    import yaml

    head = (
        "# NVIDIA Xid 카탈로그의 조치 분류 시트('Guidance Classes')를 그대로 옮긴 것입니다.\n"
        "# src/t2/xid.py 의 ACTIONS 가 이걸 우리 말로 옮긴 결과입니다.\n"
        "# t2 verify --online 이 원문이 바뀌었는지 봅니다. 손으로 고치지 마세요.\n"
    )
    return head + yaml.safe_dump(defs, allow_unicode=True, sort_keys=True, width=200)


def load_buckets(path) -> dict[str, str]:
    import yaml

    if not path.is_file():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _said(bucket: str) -> str | None:
    """조치 분류 하나를 우리 말로. 모르는 분류는 **이름을 그대로 내지 않습니다**."""
    if not bucket:
        return None
    return ACTIONS.get(bucket) or f"NVIDIA 분류: {bucket}"



def _mnemonics(cell: str) -> list[str]:
    """니모닉 칸이 **여러 개를 한 칸에** 적어 둔 줄이 있습니다.

        Xid 13: "GR_EXCEPTION /\n GR_ERROR_SW_NOTIFY"

    통째로 담으면 별칭 하나가 `A / B` 가 됩니다. 그 이름으로 찾으면 안 나오고,
    둘 중 아무 이름으로도 안 나옵니다 — **검색되라고 두는 칸인데 검색이 안 됩니다.**
    """
    return [one.strip() for one in cell.split("/") if one.strip()]

COLUMNS = {
    "type": ("Type",),
    "code": ("Code",),
    "mnemonic": ("Mnemonic",),
    "action": ("Tenant In-Operation Action", "Data Center Recovery Action", "Resolution Bucket"),
    "investigatory": ("Tenant Investigatory Action", "Investigatory Action"),
    "trigger": ("Trigger Conditions",),
    "description": ("Description",),
    "linkage": ("Xid 154 linkage",),
}
"""칸 이름 → 머리글이 **이렇게 시작하면** 그 칸. 앞에 적은 이름부터 봅니다.

칸을 번호로 읽지 않습니다. 11/24 개편 때 설명 칸이 3번에서 11번으로, 발생 조건이
11번에서 10번으로 옮겨 갔습니다. 번호로 읽었으면 제목에 발생 조건이 들어갔습니다.
칸 이름은 카탈로그의 "User Guide" 시트가 적어 둔 그대로입니다.
"""

REQUIRED = ("code", "mnemonic", "description", "action")
"""이게 없으면 레코드를 못 만듭니다. 못 찾으면 **멈춥니다** — 빈 칸으로 넘어가면
110건이 제목 없이, 조치 없이 조용히 만들어집니다."""


def model_of(header: str) -> str:
    """`Applies to H-x00` → `H?00`. 장비 모델명과 견줄 모양으로 옮깁니다.

    카탈로그는 세대를 `H-x00`, `B-x00`, `GB-x00` 으로 적습니다 — H100·H200 처럼
    숫자 하나만 다른 것들을 묶은 표기입니다. 엔진의 모델 대조에서 `?` 는 숫자 하나라
    (`judge._names`), `H?00` 이 `NVIDIA H100 80GB HBM3` 와 `NVIDIA H200` 에 맞고
    `GH200` 에는 안 맞습니다. 표기를 그대로 두면 장비 이름 어디에도 없어서
    "이 코드는 H-x00 에만 정의돼 있는데…" 가 **모든 장비에** 뜹니다.
    """
    name = re.sub(r"^Applies to\s+", "", " ".join(header.split()), flags=re.I)
    return re.sub(r"-x", "?", name)


def _columns(header: list[str]) -> dict:
    """머리글 줄에서 칸 번호를 찾습니다. 필수 칸이 없으면 멈춥니다."""
    flat = [" ".join(str(h).split()) for h in header]
    out: dict = {}
    for key, names in COLUMNS.items():
        for name in names:
            at = next((i for i, h in enumerate(flat) if h.lower().startswith(name.lower())), None)
            if at is not None:
                out[key] = at
                break
    out["applies"] = [(model_of(h), i) for i, h in enumerate(flat) if h.lower().startswith("applies to")]
    missing = [k for k in REQUIRED if k not in out]
    if missing:
        raise ValueError(
            f"Xid 표에서 칸을 못 찾았습니다: {', '.join(missing)} (머리글: {flat[:14]}). "
            "표 모양이 바뀌었을 수 있습니다 — 묵은 모양으로 읽지 않고 멈춥니다."
        )
    return out


def to_records(
    rows: list[list[str]],
    reference: str = PAGE,
    definitions: dict[str, str] | None = None,
) -> list[IssueRecord]:
    """표 한 줄을 레코드 한 건으로. 쓰이지 않는 코드는 건너뜁니다.

    칸을 **빠짐없이** 씁니다. 카탈로그의 "Customer User Guide" 시트가 칸마다
    무슨 뜻인지 적어 둔 설명서입니다. 거기 적힌 아홉 칸 중 여덟 칸을 씁니다
    (`Type XID`만 안 씁니다 — 줄이 Xid라는 표시일 뿐 내용이 없습니다).

    `definitions` 는 'Resolution Buckets' 시트입니다({분류 이름: NVIDIA 정의}).
    주면 레코드에 **원문 그대로** 실립니다. 우리가 옮긴 한 줄(`workaround`)
    옆에 원문이 있어야, 옮긴 말이 틀렸거나 좁을 때 사람이 보고 압니다.
    11/10에 분류 이름 6개를 다른 문장 안에서 뽑아 지어낸 적이 있습니다 —
    원문이 옆에 있었으면 바로 보였을 것입니다.
    """
    defs = definitions or {}
    columns = _columns(rows[0] if rows else [])
    records: list[IssueRecord] = []
    for row in rows[1:]:
        def cell(key: str) -> str:
            at = columns.get(key)
            return " ".join(row[at].split()) if at is not None and at < len(row) else ""

        code, mnemonic, description, bucket = (
            cell("code"), cell("mnemonic"), cell("description"), cell("action")
        )
        if not code.isdigit():
            continue
        # 11/24: 개편된 표에는 SXid 줄도 같은 시트에 섞일 수 있게 `Type` 칸이
        # 있습니다. SXid 는 sxid.py 가 헤더에서 만듭니다 — 여기서 같이 만들면
        # `GPU-XID-11001` 같은 엉뚱한 레코드가 생깁니다.
        kind = cell("type").upper()
        if kind and kind != "XID":
            continue

        applies = [
            name for name, at in columns["applies"]
            if at < len(row) and row[at].strip().upper() == "YES"
        ]
        # 설명이 "Unused" 라고 **안 쓰는 코드가 아닙니다.** 설명서가 그렇게 적습니다 —
        # *"Unused" could mean Code is deprecated or A100 or earlier*. 11/24 판에서
        # Xid 74(NVLink 오류)가 A100·H100 에 YES 인데 설명이 Unused 였고, 그걸 버렸다면
        # NVLink 장애가 영영 안 걸렸습니다. **어느 제품에도 안 붙은 것만** 버립니다.
        unused = description in SKIP
        if unused and not applies:
            continue
        if unused:
            description = ""
        action = _said(bucket)

        # 조사 조치는 즉시 조치와 다릅니다 — "지금 살리려면"과
        # "다시 안 나게 하려면"입니다.
        looks_into = cell("investigatory")
        investigatory = _said(looks_into)
        # 분류 **이름과 NVIDIA 정의를 그대로** 답니다. 우리 말은 옆에 둡니다.
        said = {b: defs[b] for b in (bucket, looks_into) if b and b in defs}
        if investigatory == action:
            investigatory = None  # 같은 말을 두 번 적지 않습니다
        # Xid 154 연동은 **버전 정보**입니다. 이 코드가 Xid 154로도
        # 올라오기 시작한 CUDA·드라이버 버전을 적어 둔 칸입니다.
        linkage = cell("linkage")
        # 발생 조건은 NVIDIA가 쓴 설명입니다. CVE 설명을 그대로 싣는 것과
        # 같은 자리라 원문을 그대로 두고 출처를 밝힙니다.
        trigger = cell("trigger")

        details = f"NVIDIA Xid {code}. 니모닉 {mnemonic}." if mnemonic else f"NVIDIA Xid {code}."
        if trigger and trigger not in SKIP:
            details += f" 발생 조건: {trigger}"
        if investigatory:
            details += f" 조사 조치: {investigatory}"
        if linkage and linkage not in SKIP:
            details += f" Xid 154 연동: {linkage}."
        details += " 자세한 내용은 참조의 NVIDIA 카탈로그를 보세요."

        here = Signature(source="dmesg", pattern=f"Xid (<PCI_ADDR>): {code},")
        # 제목은 **NVIDIA 가 쓴 설명 칸**을 씁니다. "Double Bit ECC Error" 는
        # 사람이 읽고 바로 아는데 "ROBUST_CHANNEL_GPU_ECC_DBE" 는 상수 이름입니다.
        # 니모닉은 버리지 않고 `aliases` 로 갑니다 — 거기서 검색됩니다.
        said_short = " ".join(description.split()) or mnemonic
        base = {
            "title": f"Xid {code} — {said_short}" if said_short else f"Xid {code}",
            "aliases": _mnemonics(mnemonic),
            "status": Status.VERIFIED,  # 추론 0 — 모듈 설명 참고
            "decided_by": (Axis.SIGNATURE,),
            "models": applies,
            "details": details,
            "references": [Reference(url=reference, type="ADVISORY")],
            "source": "NVIDIA Xid Catalog",
            "vendor": said,
        }

        split = BRANCHES.get(code)
        if split:
            # 같은 코드인데 다른 Xid가 같이 보이면 조치가 달라집니다.
            # 레코드 하나로는 한쪽만 말하게 되므로 둘로 나눕니다.
            for n, branch in enumerate(split[1]):
                others = [
                    Signature(source="dmesg", pattern=f"Xid (<PCI_ADDR>): {c},")
                    for c in branch.codes
                ]
                extra = branch.investigatory
                records.append(
                    IssueRecord(
                        **{
                            **base,
                            # 제목에 줄표가 이미 있습니다("Xid 48 — Double Bit ECC
                            # Error"). 분기까지 줄표로 붙이면 줄표가 둘입니다.
                            "title": f"{base['title']} ({branch.title})",
                            # 분기는 `alone`을 안 씁니다. 조건이 이미 갈라져 있고,
                            # 혼자일 때의 조사 조치를 `alone`에 넣으면 복구 조치가
                            # 가려집니다 — 리셋하라는 말이 사라집니다.
                            "details": f"{base['details']} 혼자 났을 때 조사: {extra}"
                            if extra and n == 0
                            else base["details"],
                        },
                        id=f"GPU-XID-{int(code):03d}{branch.suffix}",
                        severity=branch.severity,
                        all_of=[here],
                        none_of=others if n == 0 else [],
                        signatures=others if n else [],
                        # "w/ 63 or 64" 는 **같은 카드**의 63·64 입니다. 다른 카드의
                        # 63 때문에 이 카드가 드레인 대상이 되면 안 됩니다.
                        per="PCI_ADDR",
                        workaround=branch.action,
                    )
                )
            continue

        records.append(
            IssueRecord(
                **base,
                id=f"GPU-XID-{int(code):03d}",
                severity=SEVERITY.get(bucket, Severity.MEDIUM),
                signatures=[here],
                workaround=action,
                # **즉시 조치 분류에만** 겁니다. 조사 분류까지 보면 159처럼
                # "UVM 쓰면 리셋"이 "혼자면 신고"로 덮여 복구 조치가 사라집니다.
                alone=ALONE.get(bucket),
            )
        )
    return records


# --- 이 상수들이 어디서 왔는지 -------------------------------------------

from .claims import Claim  # noqa: E402

CLAIMS = (
    Claim(
        what="xid 시그니처 형식",
        url="https://docs.nvidia.com/deploy/xid-errors/working-with-xid-errors.html",
        probe="Xid (0000:03:00): 14,",
        why="번호 뒤 쉼표까지가 형식입니다. 안 넣으면 `): 8` 이 `): 80` 에 걸립니다",
    ),
)


# --- XID Parsing Policy ---------------------------------------------------------

POLICY_SHEET = ("XID Parsing Policy",)
POLICY = "NVIDIA XID Parsing Policy"
"""레코드의 `policy` 칸. 같은 값끼리는 **먼저 맞은 규칙 하나만** 답이 됩니다."""

POLICY_COLUMNS = {
    "order": ("Priority Order",),
    "category": ("Category",),
    "subcategory": ("Sub-Category",),
    "disruption": ("Job Disruption",),
    "present": ("XIDs Present",),
    "partial": ("XIDs Partially Present",),
    "optional": ("XIDs Optionally Present",),
    "absent": ("XIDs Absent",),
    "comments": ("Comments",),
    "action": ("Tenant In-Operation Action",),
    "investigatory": ("Tenant Investigatory Action",),
}

QUALIFIERS = {
    "context": "line",          # 줄 어딘가에 그 글자 — 엔진의 `line` 칸
    "subcode": "subcode",
    "errorstatus": "errorstatus",
    "intrinfo": "intrinfo",
    "link": "link",
}
"""카탈로그의 조건 이름 → 시그니처 `where` 의 칸 이름. 칸 값은 팩의 `fields` 규칙이 뽑습니다.
**여기 없는 조건이 나오면 멈춥니다** — 모르는 조건을 빼고 규칙을 만들면 더 넓게 걸리는
규칙이 조용히 생깁니다."""


def _tokens(cell: str) -> list[tuple[str, dict[str, list[str]]]]:
    """`48, 160{"context":"Channel"}, 145{"subcode":"A;B"}` → [(코드, {조건: [값]})].

    쉼표는 중괄호 **밖**에서만 나눕니다. 끝에 붙은 쉼표, 값 안의 공백, 값 끝의 `;`
    은 표에 실제로 있는 모양입니다.
    """
    import json

    out: list[tuple[str, dict[str, list[str]]]] = []
    depth, part = 0, ""
    for ch in (cell or "") + ",":
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        if ch == "," and depth == 0:
            item = " ".join(part.split())
            part = ""
            if not item or item == "*":
                continue
            m = re.fullmatch(r"(\d+)\s*(\{.*\})?", item)
            if not m:
                raise ValueError(f"XID Parsing Policy 칸을 못 읽었습니다: {item!r}")
            raw = json.loads(m.group(2)) if m.group(2) else {}
            where: dict[str, list[str]] = {}
            for key, value in raw.items():
                if key not in QUALIFIERS:
                    raise ValueError(
                        f"XID Parsing Policy 에 모르는 조건이 있습니다: {key!r} ({item}). "
                        "엔진이 볼 수 있게 한 뒤에 들입니다."
                    )
                where[QUALIFIERS[key]] = [v.strip() for v in str(value).split(";") if v.strip()]
            out.append((m.group(1), where))
            continue
        part += ch
    return out


def _sig(code: str, where: dict[str, list[str]] | None = None) -> Signature:
    return Signature(
        source="dmesg",
        pattern=f"Xid (<PCI_ADDR>): {code},",
        where=tuple(sorted((k, tuple(v)) for k, v in (where or {}).items())),
    )


def policy_records(
    rules: list[list[str]],
    codes: list[str],
    reference: str = PAGE,
    definitions: dict[str, str] | None = None,
) -> list[IssueRecord]:
    """규칙 한 줄을 레코드 한 건으로. `codes` 는 Xid 표에 있는 코드 전부 — `*` 에 씁니다.

        XIDs Present            → all         전부 있어야
        XIDs Partially Present  → signatures  하나라도 있어야
        XIDs Optionally Present → (안 봄)     있어도 되고 없어도 됨
        XIDs Absent             → none        있으면 아님. `*` 는 위에 안 적힌 Xid 전부

    같은 카드끼리만 봅니다(`per: PCI_ADDR`). 규칙은 카드 하나의 Xid 들을 놓고 읽는 것입니다.
    """
    defs = definitions or {}
    columns = {}
    flat = [" ".join(str(h).split()) for h in (rules[0] if rules else [])]
    for key, names in POLICY_COLUMNS.items():
        for name in names:
            at = next((i for i, h in enumerate(flat) if h.lower().startswith(name.lower())), None)
            if at is not None:
                columns[key] = at
                break
    missing = [k for k in ("order", "present", "partial", "absent", "action") if k not in columns]
    if missing:
        raise ValueError(
            f"XID Parsing Policy 표에서 칸을 못 찾았습니다: {', '.join(missing)} (머리글: {flat[:12]}). "
            "표 모양이 바뀌었을 수 있습니다 — 묵은 모양으로 읽지 않고 멈춥니다."
        )

    out: list[IssueRecord] = []
    for row in rules[1:]:
        def cell(key: str) -> str:
            at = columns.get(key)
            return " ".join(str(row[at]).split()) if at is not None and at < len(row) else ""

        if not cell("order").isdigit():
            continue
        order = int(cell("order"))
        present, partial = _tokens(cell("present")), _tokens(cell("partial"))
        optional = _tokens(cell("optional"))
        if not present and not partial:
            continue  # 아무것도 집어내지 못하는 규칙입니다
        mentioned = {code for code, _ in present + partial + optional}
        absent = cell("absent")
        if absent.strip() == "*":
            # **위에 안 적힌 Xid 전부**가 없어야 합니다. 표에 있는 코드로 펼칩니다.
            none = [_sig(code) for code in codes if code not in mentioned]
        else:
            none = [_sig(code, where) for code, where in _tokens(absent)]

        action, looks_into = cell("action"), cell("investigatory")
        said = {b: defs[b] for b in (action, looks_into) if b and b in defs}
        investigatory = _said(looks_into)
        details = (
            f"NVIDIA XID Parsing Policy 규칙 {order} — {cell('category')} / {cell('subcategory')}. "
            f"작업 중단 여부: {cell('disruption') or '적혀 있지 않음'}."
        )
        if cell("comments"):
            details += f" 설명: {cell('comments')}"
        if investigatory and investigatory != _said(action):
            details += f" 조사 조치: {investigatory}"
        details += " 규칙표는 위에서부터 보고, 먼저 맞은 규칙 하나만 씁니다."

        out.append(
            IssueRecord(
                id=f"GPU-XPA-{order:02d}",
                title=f"Xid 규칙 {order} — {cell('category')} · {cell('subcategory')}",
                status=Status.VERIFIED,  # 표의 칸을 그대로 옮겼습니다. 추론이 없습니다
                severity=SEVERITY.get(action, Severity.MEDIUM),
                decided_by=(Axis.SIGNATURE,),
                all_of=[_sig(c, w) for c, w in present],
                signatures=[_sig(c, w) for c, w in partial],
                none_of=none,
                per="PCI_ADDR",
                policy=POLICY,
                order=order,
                workaround=_said(action),
                details=details,
                vendor=said,
                references=[Reference(url=reference, type="ADVISORY")],
                source="NVIDIA Xid Catalog",
            )
        )
    return out


def records_from_book(book, reference: str = PAGE, definitions: dict[str, str] | None = None) -> list[IssueRecord]:
    """엑셀 한 권에서 Xid 레코드와 규칙 레코드를 같이. 같은 출처라 **같이 받아야** 합니다 —
    따로 받으면 한쪽만 받은 날 다른 쪽이 "표에서 빠졌다" 며 철회됩니다."""
    rows = _rows(book, _sheet_number(book, *XIDS_SHEET))
    made = to_records(rows, reference, definitions)
    columns = _columns(rows[0])
    codes = []
    for row in rows[1:]:
        code = " ".join(row[columns["code"]].split()) if columns["code"] < len(row) else ""
        kind = row[columns["type"]].strip().upper() if "type" in columns and columns["type"] < len(row) else "XID"
        if code.isdigit() and kind in ("", "XID") and code not in codes:
            codes.append(code)
    rules = _rows(book, _sheet_number(book, *POLICY_SHEET))
    return made + policy_records(rules, codes, reference, definitions)
