"""커널의 SCSI 센스 키 표에서 레코드를 만듭니다.

NVMe 와 같은 모양입니다 — 커널 소스에 표가 있고, 같은 커널이 그 글자를
로그에 찍습니다. 디스크가 상하는 건 데이터센터에서 흔한 실패이고, 이름이
`Medium Error` 인지 `Hardware Error` 인지에 따라 할 일이 다릅니다.

표와 출력 형식이 **다른 파일**에 있어서 둘 다 봅니다.

    drivers/scsi/constants.c      snstext[] — 센스 키 16개
    drivers/scsi/scsi_logging.c   scnprintf(..., "Sense Key : ")  그리고 "%s "

합치면 로그에 이렇게 찍힙니다. 띄어쓰기까지 그대로입니다 — 콜론 **앞에**
빈칸이 하나 있습니다.

    sd 0:0:0:0: [sda] tag#0 Sense Key : Medium Error [current]

ASC/ASCQ 표(`sense_codes.h`, 700여 개)는 **안 씁니다.** 레코드가 700건
늘어나는데 대부분은 조치가 같습니다. 센스 키가 "무엇을 해야 하는가"를
가르는 칸입니다.

심각도는 **우리 판단입니다.** 커널은 뜻만 적지 급한 정도를 말하지 않습니다.
주석을 옮겨 설명에 싣고, 급한 정도는 "무엇을 해야 하는가" 로 매깁니다
(docs/sources.md).

여기도 판정 경로가 아닙니다. 네트워크는 수입할 때만 씁니다.
"""

from __future__ import annotations

import re
import urllib.request

from .models import Axis, IssueRecord, Reference, Severity, Signature, Status

KERNEL = "https://raw.githubusercontent.com/torvalds/linux/master"
TABLE = f"{KERNEL}/drivers/scsi/constants.c"
PRINTER = f"{KERNEL}/drivers/scsi/scsi_logging.c"

ANCHOR = "Sense Key : "
"""`scsi_logging.c` 가 찍는 머리말. 콜론 앞 빈칸까지 그대로입니다."""

SOURCE = "dmesg"

# 커널이 뜻을 적어 둡니다. 급한 정도는 우리가 "무엇을 해야 하는가"로 매깁니다.
SEVERITY = {
    "Medium Error": Severity.HIGH,  # 매체에 데이터 오류. 디스크를 뺄 준비
    "Hardware Error": Severity.HIGH,  # 컨트롤러나 장치 고장
    "Not Ready": Severity.MEDIUM,  # 대상이 준비되지 않음
    "Aborted Command": Severity.MEDIUM,  # 명령이 중단됨. 재시도로 풀리기도 합니다
    "Unit Attention": Severity.LOW,  # 매체 교체·리셋 같은 상태 변화
    "Data Protect": Severity.LOW,  # 쓰기 막힘. 대개 설정입니다
    "Volume Overflow": Severity.LOW,
    "Blank Check": Severity.LOW,
    "Miscompare": Severity.MEDIUM,
    "Copy Aborted": Severity.LOW,
    "Illegal Request": Severity.LOW,  # 요청이 잘못됨. 대개 소프트웨어입니다
    "Recovered Error": Severity.INFO,  # 고쳐서 끝났습니다. 쌓이면 보세요
}

ACTIONS = {
    "Medium Error": "그 디스크의 SMART 를 보고 교체를 잡습니다. 매체에 난 오류는 재시도로 안 풀립니다.",
    "Hardware Error": "장치나 컨트롤러 고장입니다. 케이블·백플레인 체결을 보고 안 되면 교체합니다.",
    "Not Ready": "장치가 준비되지 않았습니다. 스핀업 중이거나 빠졌는지 봅니다.",
    "Aborted Command": "명령이 중단됐습니다. 반복되면 케이블과 컨트롤러를 봅니다.",
    "Unit Attention": "매체 교체나 리셋 같은 상태 변화입니다. 한 번이면 정상일 수 있습니다.",
    "Data Protect": "쓰기가 막혀 있습니다. 쓰기 보호 설정을 봅니다.",
    "Illegal Request": "요청이 잘못됐습니다. 대개 드라이버나 애플리케이션 쪽입니다.",
    "Recovered Error": "고쳐서 끝났습니다. 조치는 필요 없지만 쌓이면 매체를 의심합니다.",
}

SKIP = ("No Sense", "Vendor Specific", "Completed", "Reserved", "Equal")
"""장애가 아닙니다. `No Sense` 는 센스 정보가 없다는 뜻이고,
`Vendor Specific` 은 뜻이 정해져 있지 않습니다."""

_TABLE = re.compile(r"static const char \* const snstext\[\]\s*=\s*\{(.*?)\n\};", re.S)
_ENTRY = re.compile(r'"((?:[^"\\]|\\.)*)"')
_NOTE = re.compile(r'"(?:[^"\\]|\\.)*",?\s*/\*\s*[0-9A-Fa-f]:\s*(.*?)\*/', re.S)


def _get(url: str, timeout: int = 60) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 — 고정된 https 주소
        return r.read().decode("utf-8", "replace")


def fetch(table: str = TABLE, printer: str = PRINTER) -> tuple[str, str]:
    """(표, 출력 형식). 둘이 다른 파일이라 둘 다 받습니다.

    기본값은 커널 master 입니다. **팩이 다른 주소를 줄 수 있습니다** — 폐쇄망
    거울이나 고정된 판을 볼 때 씁니다.
    """
    return _get(table), _get(printer)


def keys(constants: str) -> list[tuple[str, str]]:
    """표에서 (센스 키 문구, 커널이 적은 뜻). 뜻이 없으면 빈 문자열."""
    block = _TABLE.search(constants)
    if not block:
        return []
    body = block.group(1)
    notes = {}
    for hit in _NOTE.finditer(body):
        text = _ENTRY.search(hit.group(0))
        if text:
            notes[text.group(1)] = " ".join(hit.group(1).split())
    return [(m.group(1), notes.get(m.group(1), "")) for m in _ENTRY.finditer(body)]


def to_records(constants: str, printer: str) -> list[IssueRecord]:
    """표 한 줄을 레코드 한 건으로.

    **출력 형식이 소스에 아직 있는지 먼저 봅니다.** 없으면 머리말이 바뀐
    것이고, 그 상태로 만든 레코드는 하나도 안 걸립니다. 조용히 0건이 되느니
    아무것도 안 만드는 게 낫습니다.
    """
    if ANCHOR not in printer:
        return []

    records: list[IssueRecord] = []
    for text, note in keys(constants):
        if not text or text.startswith(SKIP):
            continue
        slug = re.sub(r"[^A-Z0-9]+", "_", text.upper()).strip("_")
        details = "커널 SCSI 센스 키입니다."
        if note:
            details += f" 커널이 적은 뜻: {note}"
        records.append(
            IssueRecord(
                id=f"LNX-SCSI-{slug}",
                title=f"SCSI {text}",
                status=Status.VERIFIED,  # 표를 옮긴 것뿐입니다
                severity=SEVERITY.get(text, Severity.MEDIUM),
                decided_by=(Axis.SIGNATURE,),
                signatures=[Signature(source=SOURCE, pattern=f"{ANCHOR}{text}")],
                details=details,
                workaround=ACTIONS.get(text),
                references=[
                    Reference(url=TABLE, type="ADVISORY"),
                    Reference(url=PRINTER, type="ADVISORY"),
                ],
                source="Linux SCSI sense keys",
                license="GPL-2.0 (커널 소스에서 문구만)",
            )
        )
    return records


from .claims import Claim  # noqa: E402

CLAIMS = (
    Claim(
        what="scsi 센스 키 표",
        url=TABLE,
        probe="static const char * const snstext[]",
        why="센스 키 문구가 여기서 옵니다",
    ),
    Claim(
        what="scsi 출력 머리말",
        url=PRINTER,
        probe='"Sense Key : "',
        why="콜론 앞 빈칸까지 그대로입니다. 바뀌면 레코드가 하나도 안 걸립니다",
    ),
)
