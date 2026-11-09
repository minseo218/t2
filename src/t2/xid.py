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
}

SKIP = {"", "Unused", "N/A"}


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


def catalog_url(page: str = PAGE, timeout: int = 60) -> str:
    """내려받기 주소는 갱신될 때마다 바뀝니다. 문서 쪽에서 찾아옵니다."""
    with urllib.request.urlopen(page, timeout=timeout) as r:  # noqa: S310 — 고정된 https 주소
        html = r.read().decode("utf-8", "replace")
    m = re.search(r'href="(_downloads/[^"]+\.xlsx)"', html)
    if not m:
        raise RuntimeError(f"Xid 카탈로그 내려받기 주소를 못 찾았습니다: {page}")
    return urljoin(page, m.group(1))


def fetch(url: str | None = None, timeout: int = 60) -> list[list[str]]:
    url = url or catalog_url()
    with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310
        return _rows(zipfile.ZipFile(BytesIO(r.read())), 1)


def to_records(rows: list[list[str]], reference: str = PAGE) -> list[IssueRecord]:
    """표 한 줄을 레코드 한 건으로. 쓰이지 않는 코드는 건너뜁니다."""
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
        action = ACTIONS.get(bucket, f"NVIDIA 분류: {bucket}" if bucket else None)

        details = f"NVIDIA Xid {code}. 니모닉 {mnemonic}." if mnemonic else f"NVIDIA Xid {code}."
        if applies:
            details += f" 적용: {', '.join(applies)}."
        details += " 자세한 내용은 참조의 NVIDIA 카탈로그를 보세요."

        records.append(
            IssueRecord(
                id=f"GPU-XID-{int(code):03d}",
                title=f"Xid {code} ({mnemonic})" if mnemonic else f"Xid {code}",
                status=Status.VERIFIED,  # 추론 0 — 모듈 설명 참고
                severity=SEVERITY.get(bucket, Severity.MEDIUM),
                decided_by=(Axis.SIGNATURE,),
                signatures=[Signature(source="dmesg", pattern=f"Xid (<PCI_ADDR>): {code},")],
                details=details,
                workaround=action,
                references=[Reference(url=reference, type="ADVISORY")],
                source="NVIDIA Xid Catalog",
            )
        )
    return records
