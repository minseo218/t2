"""NVSwitch SXid 오류표에서 레코드 초안을 만듭니다.

SXid는 NVSwitch(HGX·DGX)의 Xid입니다. 멀티 GPU 장비에서 GPU끼리 못 통신하면
여기에 찍힙니다. 단일 GPU 작업은 멀쩡해서 늦게 발견됩니다.

**코드 목록**은 열려 있는 헤더에 있습니다.

    src/common/nvswitch/interface/ctrl_dev_nvswitch.h
    NVSWITCH_ERR_HW_NPORT_INGRESS_CMDDECODEERR = 11001,

**메시지 형식**은 Fabric Manager 사용자 가이드에 있습니다.

    nvidia-nvswitch3: SXid (PCI:0000:c1:00.0): 28006, Non-fatal, Link 46 ...
    https://docs.nvidia.com/datacenter/tesla/fabric-manager-user-guide/

둘 다 문서·소스라 추론이 없습니다. 그래서 `verified`로 냅니다.
Xid와 똑같이 **번호 뒤 쉼표**를 넣습니다 — 안 넣으면 `: 11001,`이 `: 110010`에 걸립니다.

심각도도 **가이드의 표를 받아서 읽습니다.** 손으로 베껴두면 가이드가 바뀔 때
조용히 낡습니다. 표가 안 읽히면 **거부합니다** — 묵은 목록으로 넘어가지 않습니다.
"""

from __future__ import annotations

import re
import urllib.request
from html.parser import HTMLParser

from .models import Axis, IssueRecord, Reference, Severity, Signature, Status

HEADER = (
    "https://raw.githubusercontent.com/NVIDIA/open-gpu-kernel-modules/main"
    "/src/common/nvswitch/interface/ctrl_dev_nvswitch.h"
)
GUIDE = "https://docs.nvidia.com/datacenter/tesla/fabric-manager-user-guide/"

_ENUM = re.compile(r"(NVSWITCH_ERR_HW_[A-Z_0-9]+)\s*=\s*(\d+)")

class _Tables(HTMLParser):
    """`<caption>`으로 표를 알아보고 **첫 칸만** 모읍니다.

    가이드가 Sphinx로 만들어져서 표마다 캡션이 붙어 있습니다.
    첫 칸이 SXid 번호입니다.
    """

    def __init__(self) -> None:
        super().__init__()
        self.tables: dict[str, list[str]] = {}
        self.rows: dict[str, list[list[str]]] = {}
        """캡션 → 줄마다 **모든 칸.** 표 25 는 코드마다 설명이 따로 있습니다."""
        self.caption = ""
        self.cells: list[str] = []
        self.row: list[str] = []
        self.lines: list[list[str]] = []
        self.depth = 0
        self.in_caption = False
        self.in_cell = False
        self.in_any = False
        self.first = False

    def handle_starttag(self, tag, attrs):  # noqa: ANN001, ARG002
        if tag == "table":
            self.depth += 1
            self.caption, self.cells, self.lines = "", [], []
        elif tag == "caption" and self.depth:
            self.in_caption = True
        elif tag == "tr" and self.depth:
            self.first = True
            self.row = []
        elif tag in ("td", "th") and self.depth:
            self.in_any = True
            self.row.append("")
            if self.first:
                self.in_cell, self.first = True, False
                self.cells.append("")

    def handle_endtag(self, tag):  # noqa: ANN001
        if tag == "caption":
            self.in_caption = False
        elif tag in ("td", "th"):
            self.in_cell = self.in_any = False
        elif tag == "tr" and self.depth and self.row:
            self.lines.append(self.row)
        elif tag == "table" and self.depth:
            self.depth -= 1
            if self.caption:
                flat = " ".join(self.caption.split())
                self.tables[flat] = self.cells
                self.rows[flat] = self.lines

    def handle_data(self, data):  # noqa: ANN001
        if self.in_caption:
            self.caption += data
        else:
            if self.in_cell and self.cells:
                self.cells[-1] += data
            if self.in_any and self.row:
                self.row[-1] += data


_CODE = re.compile(r"(?<!\d)(\d{5})(?!\d)")
"""SXid 코드는 다섯 자리입니다. 설명 문장의 "30 seconds" 같은 숫자에 안 걸립니다."""


def classified(guide_html: str) -> dict[str, set[int]]:
    """가이드의 표에서 **분류된 코드**를 읽습니다. {"always": {...}, "potential": {...}}

    손으로 베껴두면 가이드가 바뀔 때 **조용히 낡습니다.** 그래서 받아서 읽습니다.
    읽히지 않으면 **거부합니다** — 묵은 목록으로 조용히 넘어가지 않습니다.
    """
    parser = _Tables()
    parser.feed(guide_html)

    out: dict[str, set[int]] = {
        "always": set(),
        "potential": set(),
        "nonfatal": set(),
        "notable": set(),
    }
    for caption, cells in parser.tables.items():
        if "SXid Errors" not in caption:
            continue
        codes = {int(c.strip()) for c in cells if c.strip().isdigit()}
        if "Always Fatal" in caption:
            out["always"] |= codes
        elif "Potential Non-Fatal" in caption:
            # 이 표만 칸 모양이 다릅니다. 코드가 한 칸에 여럿 들어 있고 뒤에
            # 설명이 붙습니다: "11012, 11021, ... 24003 (Single bit ECC errors)".
            # 그래서 여는 괄호 앞까지만 보고 다섯 자리 숫자를 꺼냅니다.
            for cell in cells:
                out["nonfatal"] |= {int(n) for n in _CODE.findall(cell.split("(")[0])}
        elif "Potential Fatal" in caption:
            out["potential"] |= codes
        elif "Other Notable" in caption:
            # 가이드 25번 표. "additional SXid errors that might affect the
            # overall fabric/system" — 분류 셋 어디에도 안 들어가서 **통째로
            # 버리고 있었습니다.** 10001~10005 가 여기 있습니다.
            out["notable"] |= codes

    # **표 하나가 비면 멈춥니다.** 11/11에 25번 표를 통째로 버리고 있었는데,
    # 아무 오류도 안 났습니다 — 다른 셋이 차 있으면 넘어갔기 때문입니다.
    # 비어 있는 표를 "원래 없는 것" 으로 넘기면 같은 일이 또 조용히 납니다.
    empty = [name for name, codes in out.items() if not codes]
    if empty:
        raise RuntimeError(
            "Fabric Manager 가이드에서 SXid 표를 못 읽었습니다: " + ", ".join(empty) + ". "
            "표 모양이 바뀌었을 수 있습니다 — 묵은 목록으로 넘어가지 않고 멈춥니다."
        )
    return out


def notable(guide_html: str) -> dict[int, str]:
    """가이드 25번 표: {코드: NVIDIA 가 쓴 설명 원문}.

    이 표만 **코드마다 설명이 따로** 붙습니다. 분류 셋(Always/Potential/
    Non-Fatal)은 한 줄이 한 분류 전체를 설명하는데, 여기는 10003 만 "fatal to
    the fabric/system" 이고 10001·10002 는 아닙니다. 한 묶음으로 뭉개면
    **틀린 쪽이 생깁니다.**

    우리 말로 옮기지 않고 **원문 그대로** 돌려줍니다.
    """
    parser = _Tables()
    parser.feed(guide_html)
    for caption, lines in parser.rows.items():
        if "Other Notable" not in caption:
            continue
        out: dict[int, str] = {}
        for row in lines:
            cells = [" ".join(c.split()) for c in row]
            if len(cells) < 3 or not cells[0].isdigit():
                continue
            out[int(cells[0])] = " ".join(cells[2:]).strip()
        return out
    return {}


def known(code: int, tables: dict[str, set[int]]) -> bool:
    """가이드가 이 번호를 **어디서든 말하나.**

    말하지 않으면 "가이드를 보세요" 라고 쓰면 안 됩니다. 가서 찾으면 없습니다.
    """
    return any(code in codes for codes in tables.values())


def severity_of(code: int, tables: dict[str, set[int]]) -> Severity:
    """가이드의 분류를 **조치 기준**으로 옮깁니다. 우리가 고르지 않습니다.

    Always Fatal은 스위치가 죽은 것이라 노드를 빼야 합니다 → `critical`.
    Potential Fatal은 서비스에 영향이 가므로 리셋·점검이 필요합니다 → `high`.
    표에 없으면 기본값입니다. 모르는 것을 급하다고 올리지 않습니다.
    """
    if code in tables["always"]:
        return Severity.CRITICAL
    if code in tables["potential"]:
        return Severity.HIGH
    if code in tables.get("nonfatal", ()):
        # 비치명입니다. 스위치는 계속 돕니다 — 리셋도 재시작도 필요 없고 지켜보면
        # 됩니다. "무엇을 해야 하는가"로 매기니 낮음입니다. 이 표(가이드 22번)를
        # 안 읽던 때는 21개 코드가 전부 보통으로 올라가 있었습니다.
        return Severity.LOW
    return Severity.MEDIUM


def fetch(url: str = HEADER, timeout: int = 60) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 — 고정된 https 주소
        return r.read().decode("utf-8", "replace")


def fetch_guide(url: str = GUIDE, timeout: int = 90) -> str:
    return fetch(url, timeout)


# 분류마다 가이드가 할 일을 적어 둡니다. 우리 말로 옮긴 것이고, 원문은 CLAIMS 가
# 매번 확인합니다. **"심각" 이라고만 하고 조치를 안 적으면 제일 나쁩니다** —
# 최대 경보에 지시는 0입니다. 20건이 그 상태였습니다.
ACTIONS = {
    # "the guest VM partitions need to be shut down and one of the following
    #  tasks must occur: The host needs to be restarted. After the NVSwitches
    #  and GPUs are SBRed, restart the service VM."
    "always": (
        "파티션의 게스트 VM 을 모두 내립니다. 그다음 호스트를 재시작하거나, "
        "NVSwitch 와 GPU 를 SBR 한 뒤 서비스 VM 을 다시 올립니다."
    ),
    # "The hypervisor must track these SXid source ports (NVLink) to determine
    #  whether the error occurred on an NVSwitch trunk port or NVSwitch access
    #  port. The fatal SXid will be propagated to the GPU as Xid 74 when applicable."
    "potential": (
        "어느 포트에서 났는지부터 봅니다 — 트렁크 포트면 그 포트를 쓰는 파티션을, "
        "액세스 포트면 해당 게스트 VM 을 내립니다. GPU 쪽에는 Xid 74 로 전달됩니다."
    ),
    # Table 22 는 줄마다 영향과 복구가 다릅니다. 한 문장으로 뭉뚱그리지 않습니다.
    "nonfatal": (
        "스위치는 계속 돕니다. 가이드의 비치명 표에서 그 코드의 영향과 복구를 봅니다."
    ),
}


def action_of(code: int, tables: dict[str, set[int]]) -> str | None:
    """이 코드의 조치. 분류가 없으면 **아무 말도 안 합니다.**

    모르는 코드에 아무 조치나 붙이면, 그 말을 믿고 움직이게 됩니다.
    """
    for kind in ("always", "potential", "nonfatal"):
        if code in tables.get(kind, ()):
            return ACTIONS[kind]
    return None


def to_records(
    header: str, guide_html: str, guide: str = GUIDE, source: str = HEADER
) -> list[IssueRecord]:
    """헤더의 enum 한 줄을 레코드 한 건으로.

    1000의 배수는 **구간 기준점**이지 실제 오류가 아닙니다(`..._HW_NPORT_INGRESS = 11000`).

    **`NVSWITCH_ERR_HW_*` 열거에서만 그렇습니다.** 헤더에는 `= 1000`, `= 2000`,
    `= 3000` 인 진짜 오류 코드도 있는데 그건 `NVSWITCH_NVLINK_ERR_*` 쪽이고
    `_ENUM` 이 안 읽습니다. 규칙을 넓게 적어 두면 나중에 그 열거를 읽기 시작할 때
    멀쩡한 코드 셋이 조용히 사라집니다.
    건너뜁니다 — 안 그러면 안 나는 오류의 레코드가 생깁니다.
    """
    tables = classified(guide_html)
    # 25번 표는 코드마다 설명이 따로입니다. 분류 한 줄로 뭉개지 않습니다.
    extra = notable(guide_html)
    records: list[IssueRecord] = []
    for name, raw in _ENUM.findall(header):
        code = int(raw)
        if code % 1000 == 0:
            continue

        mnemonic = name.removeprefix("NVSWITCH_ERR_HW_")
        records.append(
            IssueRecord(
                id=f"GPU-SXID-{code}",
                title=f"SXid {code} ({mnemonic})",
                status=Status.VERIFIED,  # 코드도 형식도 문서·소스에서 왔습니다
                severity=severity_of(code, tables),
                workaround=action_of(code, tables),
                decided_by=(Axis.SIGNATURE,),
                signatures=[Signature(source="dmesg", pattern=f"SXid (<PCI_ADDR>): {code},")],
                # **가이드가 이 코드를 말할 때만** 가이드를 보라고 합니다.
                # 399건 중 가이드에 나오는 건 92건입니다. 나머지 307건에도
                # "자세한 분류는 가이드를 보세요" 라고 적어 두고 있었습니다 —
                # 가서 찾으면 그 번호가 아예 없습니다. 없는 것을 있다고 한 겁니다.
                details=(
                    f"NVSwitch SXid {code}. 식별자 {name}. "
                    "멀티 GPU 장비(HGX·DGX)의 스위치에서 나는 오류입니다. "
                    + (
                        "자세한 분류는 참조의 Fabric Manager 가이드를 보세요."
                        if known(code, tables)
                        else "이 번호는 Fabric Manager 가이드의 분류 표에 없습니다 — "
                        "헤더의 열거에만 있습니다. 조치는 같은 시각의 다른 SXid·Xid 를 보세요."
                    )
                ),
                # 25번 표의 설명은 **원문 그대로** 싣습니다. 우리 말로 옮기면
                # 10003("fatal to the fabric/system")과 10001("not fatal")이
                # 한 문장으로 뭉개집니다.
                vendor=(
                    {"Other Notable NVSwitch SXid Errors": extra[code]}
                    if code in extra
                    else {}
                ),
                references=[
                    Reference(url=source, type="ADVISORY"),
                    Reference(url=guide, type="ADVISORY"),
                ],
                source="NVIDIA NVSwitch header",
            )
        )
    return records


# --- 이 상수들이 어디서 왔는지 -------------------------------------------

from .claims import Claim  # noqa: E402

CLAIMS = (
    Claim(
        what="sxid 치명 조치",
        url=GUIDE,
        probe="the guest VM partitions need to be shut down",
        why="Always Fatal 일 때 할 일입니다. 우리 말로 옮긴 원문",
    ),
    Claim(
        what="sxid 부분 치명 조치",
        url=GUIDE,
        probe="whether the error occurred on an NVSwitch trunk port",
        why="Potential Fatal 은 어느 포트인지부터 봐야 합니다",
    ),
    Claim(
        what="sxid 열거 접두어",
        url=HEADER,
        probe="NVSWITCH_ERR_HW_NPORT_INGRESS = 11000",
        why="코드는 이 열거에서 옵니다. 1000의 배수는 구간 기준점입니다",
    ),
)
