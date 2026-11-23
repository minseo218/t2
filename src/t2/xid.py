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
    "IGNORE (sympathetic)": "다른 문제에 딸려 나오는 것입니다. 원래 문제를 찾으세요.",
    "RESTART_APP": "해당 작업을 다시 시작하면 됩니다. GPU 리셋이나 재부팅은 필요 없습니다.",
    "RESET_GPU": "GPU를 리셋합니다. 작업을 내리고 nvidia-smi -r 또는 노드를 드레인합니다.",
    "RESTART_BM": "장비를 재부팅합니다.",
    "RESTART_VM": "해당 GPU를 쓰는 VM을 재시작합니다.",
    "CHECK_MECHANICALS": "카드 체결과 케이블, 보조 전원 연결을 확인합니다.",
    "UPDATE_SWFW": "드라이버와 펌웨어를 최신으로 올립니다.",
    "CONTACT_SUPPORT": "NVIDIA 지원에 문의합니다.",
    "CHECK_APP/CUDA": "애플리케이션이 잘못된 데이터나 사용법을 쓴 쪽을 먼저 봅니다.",
    "INVESTIGATE_SW": "사용자 또는 NVIDIA 소프트웨어 쪽을 더 봐야 합니다.",
    # --- 11/10에 채운 것 ---------------------------------------------------
    # **여기 키는 카탈로그 "Resolution Buckets" 시트에 있는 이름만** 넣습니다.
    # 다른 분류의 문장 안에 나오는 단어(DRAIN_AND_RESET, RUN_FIELDDIAG 등)를
    # 분류인 양 넣었다가 `t2 verify` 에 6건 잡혔습니다. 원문에 없는 것을
    # 적어 두면 그게 바로 "기억으로 쓴 것"입니다.
    # 카탈로그의 "Resolution Buckets" 시트에 33종이 적혀 있는데 11종만 옮겨 둬서,
    # 나머지는 레코드에 "NVIDIA 분류: WORKFLOW_NVLINK5_ERR" 처럼 **분류 이름이 그대로**
    # 나가고 있었습니다. 조치를 보려고 보는 칸에 영문 코드가 찍히는 건 안 됩니다.
    # 빠진 것이 또 생기면 CI가 잡습니다(test_xid.py).
    "WORKFLOW_XID_13": "같은 SM에서 반복되면 DCGM 진단을, 통과하면 필드 진단을 돌립니다. 한 번뿐이면 애플리케이션 쪽을 봅니다.",
    "WORKFLOW_XID_31": "같은 GPU에 MMU 오류가 반복되면 DCGM 진단을, 통과하면 필드 진단을 돌립니다. 다른 GPU에 흩어지면 애플리케이션 쪽입니다.",
    "WORKFLOW_XID_45": "혼자 났으면 Fabric Manager를 재시작합니다. 다른 Xid와 같이 났으면 그쪽을 따릅니다.",
    "WORKFLOW_XID_48": "혼자 났으면 GPU를 리셋합니다. 63·64와 같이 났으면 드레인 후 리셋하고, SRAM 임계 플래그가 서 있으면 필드 진단을 돌립니다.",
    "WORKFLOW_NVLINK_ERR": "Xid 메시지의 레지스터를 비트별로 봐야 합니다. 카탈로그의 안내를 보세요 (Hopper 이전이라 t2 decode 범위 밖입니다).",
    "WORKFLOW_NVLINK5_ERR": "서브코드와 IntrInfo·ErrStatus 레지스터를 풀어야 조치가 정해집니다. `t2 decode --env env.yaml` 이 풀어 줍니다.",
    "XID_154": "같이 올라온 Xid 154의 안내를 따릅니다.",
    "XID_154_EVAL": "Xid 154가 같이 보이면 그쪽을 따르고, 없으면 작업을 다시 시작합니다.",
    "XID_137_FLOW": "NVLink 피어 접근이 잘못된 경우입니다. cuda-gdb나 compute-sanitizer로 돌려 보세요.",
    "CHECK_UVM": "UVM이나 vGPU를 쓰면 GPU를 리셋하고, 아니면 무시해도 됩니다.",
    "INVESTIGATE_SW_USER": "의도한 동작이 아니면 소프트웨어나 사용자 조작 쪽을 봅니다.",
    "INVESTIGATE_SW_USER_LINK_SI": "소프트웨어·사용자 조작을 보고, 필요하면 링크 신호 품질까지 봅니다.",
    "INVESTIGATE_LINK_SI": "링크 텔레메트리로 신호 품질을 봅니다. GB200은 복원력 서비스 흐름을 따릅니다.",
    "INVESTIGATE_LINK_SI_AND_CABLES": "케이블·온도·트랜시버·체결까지 넓혀서 봅니다.",
    "INVESTIGATE_HOST": "다른 로그를 같이 봅니다. 대개 다른 문제의 2차 증상입니다.",
    "INVESTIGATE_PEER_DEVICE": "상대 장치에서 난 문제입니다. 144-150 디코드 표의 비고를 보세요.",
    "SYMPATHETIC_REPORT_SOLO": "다른 문제에 딸려 나오는 것입니다. 혼자 났을 때만 신고합니다.",
    "CHECK_NVLINK_FAILURE_FLOW": "30초 안에 파티션에서 링크가 끊겼는지 봅니다. 끊겼으면 그쪽이 원인입니다.",
    "REPORT_ISSUE (if seen >1 per day)": "하루 한 번을 넘으면 NVIDIA에 신고합니다.",
    "N/A Informational only regarding another Xid": "알림용입니다. 같이 올라온 다른 Xid를 보세요.",
    "Solo: RESTART_FM Not Solo: IGNORE (follow other Xid)": (
        "혼자 났으면 Fabric Manager를 재시작합니다. 다른 Xid와 같이 났으면 그쪽을 따릅니다."
    ),
}

# 심각도는 **NVIDIA가 정한 조치 분류를 그대로 옮긴 것**입니다. 우리가 판단하지 않습니다.
# 기준은 "얼마나 나쁜가"가 아니라 "무엇을 해야 하는가"입니다(docs/judging.md).
SEVERITY = {
    "IGNORE": Severity.INFO,
    "IGNORE (sympathetic)": Severity.INFO,
    "RESTART_APP": Severity.MEDIUM,
    "CHECK_APP/CUDA": Severity.MEDIUM,
    "RESET_GPU": Severity.HIGH,
    "RESTART_VM": Severity.HIGH,
    "RESTART_BM": Severity.HIGH,
    "CHECK_UVM": Severity.HIGH,
    "CHECK_MECHANICALS": Severity.HIGH,
    "UPDATE_SWFW": Severity.HIGH,
    "CONTACT_SUPPORT": Severity.HIGH,
    # 아래도 "무엇을 해야 하는가"로 매깁니다. 리셋·재부팅이 필요하면 높음,
    # 더 봐야 하는 것이면 보통, 안 해도 되는 것이면 참고입니다.
    "XID_154": Severity.MEDIUM,
    "XID_154_EVAL": Severity.MEDIUM,
    "XID_137_FLOW": Severity.MEDIUM,
    "WORKFLOW_XID_13": Severity.MEDIUM,
    "WORKFLOW_XID_31": Severity.MEDIUM,
    "WORKFLOW_XID_45": Severity.HIGH,
    "WORKFLOW_XID_48": Severity.HIGH,
    "WORKFLOW_NVLINK_ERR": Severity.HIGH,
    "WORKFLOW_NVLINK5_ERR": Severity.HIGH,
}

# 혼자 났을 때와 다른 Xid와 같이 났을 때 **조치가 갈리는** 분류입니다.
# 카탈로그 "Resolution Buckets" 시트의 문장을 옮긴 것이고, 문장이 바뀌면
# CI가 잡습니다(test_xid.py의 분기 검사).
ALONE = {
    "WORKFLOW_XID_45": "Fabric Manager를 재시작합니다.",
    # 아래 둘은 지금 **조사 분류로만** 쓰입니다(94·95·159). 조사 조치는 설명 칸에
    # 조건째로 실리므로 `alone` 으로 올리지 않습니다 — 올리면 "작업을 다시
    # 시작하세요" 같은 복구 조치가 "혼자면 신고하세요"로 덮입니다.
    # 카탈로그가 이것들을 즉시 분류로 쓰기 시작하면 그때 동작합니다.
    "IGNORE (sympathetic)": "혼자 났으면 NVIDIA에 신고합니다.",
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
    # 48: "Solo: RESET_GPU  w/ 63 or 64: DRAIN_AND_RESET"
    #      "Solo: RUN_FIELDDIAG  Not Solo: ... FB: follow Xid63/64 guidance"
    "48": (
        "Solo: RESET_GPU w/ 63 or 64: DRAIN_AND_RESET",
        (
            Branch(
                "", ("63", "64"), "63·64 없이",
                "GPU를 리셋합니다. 작업을 내리고 nvidia-smi -r 또는 노드를 드레인합니다.",
                Severity.HIGH, "필드 진단을 돌립니다.",
            ),
            Branch(
                "-WITH-63-64", ("63", "64"), "63·64와 같이",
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


def _rows(book: zipfile.ZipFile, sheet: int) -> list[list[str]]:
    shared = [
        "".join(t.text or "" for t in si.iter(f"{_NS}t"))
        for si in ET.fromstring(book.read("xl/sharedStrings.xml"))
    ]
    out: list[list[str]] = []
    for row in ET.fromstring(book.read(f"xl/worksheets/sheet{sheet}.xml")).iter(f"{_NS}row"):
        cells: list[str] = []
        for c in row.iter(f"{_NS}c"):
            v = c.find(f"{_NS}v")
            cells.append("" if v is None else (shared[int(v.text)] if c.get("t") == "s" else v.text))
        out.append(cells)
    return out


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


XIDS_SHEET = 1
BUCKETS_SHEET = 3
"""카탈로그의 시트 번호. 1=Xids, 2=XID 144-150 Decode, 3=Resolution Buckets,
4=Customer User Guide(칸 설명서)."""


def fetch(url: str | None = None, timeout: int = 60) -> list[list[str]]:
    url = url or catalog_url()
    with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310
        return _rows(zipfile.ZipFile(BytesIO(r.read())), XIDS_SHEET)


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
    for row in _rows(book, BUCKETS_SHEET)[1:]:
        cell = [" ".join(str(c).split()) for c in (list(row) + ["", ""])[:2]]
        if cell[0]:
            out[cell[0]] = cell[1]
    return out


def dump_buckets(defs: dict[str, str]) -> str:
    import yaml

    head = (
        "# NVIDIA Xid 카탈로그의 'Resolution Buckets' 시트를 그대로 옮긴 것입니다.\n"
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
    records: list[IssueRecord] = []
    for row in rows[1:]:
        cell = (row + [""] * 12)[:12]
        code, mnemonic, description, bucket = (
            cell[1].strip(),
            " ".join(cell[2].split()),
            cell[3].strip(),
            " ".join(cell[8].split()),
        )
        if not code.isdigit() or description in SKIP:
            continue

        applies = [name for name, yes in zip(("A100", "H100", "B100", "GB200"), cell[4:8]) if yes == "YES"]
        action = _said(bucket)

        # 조사 조치(9번 칸)는 즉시 조치와 다릅니다 — "지금 살리려면"과
        # "다시 안 나게 하려면"입니다. 표의 109줄 중 97줄에 들어 있습니다.
        looks_into = " ".join(cell[9].split())
        investigatory = _said(looks_into)
        # 분류 **이름과 NVIDIA 정의를 그대로** 답니다. 우리 말은 옆에 둡니다.
        said = {b: defs[b] for b in (bucket, looks_into) if b and b in defs}
        if investigatory == action:
            investigatory = None  # 같은 말을 두 번 적지 않습니다
        # Xid 154 연동(10번 칸)은 **버전 정보**입니다. 이 코드가 Xid 154로도
        # 올라오기 시작한 CUDA·드라이버 버전을 적어 둔 칸입니다.
        linkage = " ".join(cell[10].split())
        # 발생 조건(11번 칸)은 NVIDIA가 쓴 설명입니다. CVE 설명을 그대로 싣는 것과
        # 같은 자리라 원문을 그대로 두고 출처를 밝힙니다.
        trigger = " ".join(cell[11].split())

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
        said_short = " ".join(description.split())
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
