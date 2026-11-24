"""리눅스 커널의 NVMe 상태 코드표에서 레코드 초안을 만듭니다.

NVMe 디스크가 오류를 돌려주면 커널이 상태 문자열을 그대로 찍습니다.

    drivers/nvme/host/core.c:
        pr_err_ratelimited("%s: %s(0x%x) @ LBA %llu, %u blocks, %s (sct 0x%x / sc 0x%x) %s%s\\n", ...)
    실제:
        nvme0n1: Read(0x2) @ LBA 1234, 8 blocks, Data Transfer Error (sct 0x0 / sc 0x4) DNR

문자열 목록은 `drivers/nvme/host/constants.c`의 `nvme_statuses[]`,
숫자 값은 `include/linux/nvme.h`에 있습니다. 둘을 이름으로 잇습니다.

**심각도는 상태 코드가 스스로 말합니다.** 값의 윗바이트가 분류(sct)입니다.

    NVME_SC_WRITE_FAULT = 0x280   →  sct 2 = Media and Data Integrity Errors

이 분류는 **종류**를 말하지 조치를 말하지 않습니다. 그래서 `high`까지만 올립니다 —
"리셋·점검이 필요하다"는 말할 수 있지만 **"하드웨어를 바꿔라"는 우리 판단**이라
못 합니다. 같은 분류에 `Deallocated or Unwritten Logical Block` 처럼 고장이
아닌 것도 들어 있습니다.

나머지는 기본값입니다 — "어느 이름이 심각해 보인다"로 고르지 않습니다.

여기도 판정 경로가 아닙니다. 네트워크는 수입할 때만 씁니다.
"""

from __future__ import annotations

import re
import urllib.request

from .models import Axis, IssueRecord, Reference, Severity, Signature, Status

KERNEL = "https://raw.githubusercontent.com/torvalds/linux/master"
STATUSES = f"{KERNEL}/drivers/nvme/host/constants.c"
VALUES = f"{KERNEL}/include/linux/nvme.h"
PRINTER = f"{KERNEL}/drivers/nvme/host/core.c"

MEDIA_ERRORS = 0x2
"""NVMe 규격이 정한 분류 번호. 2 = Media and Data Integrity Errors."""

ANCHOR = " (sct 0x"
"""상태 문자열 뒤에 늘 따라오는 글자.

`Internal Error` 같은 흔한 말이 아무 로그에나 걸리면 안 됩니다. 이걸 붙여서
**NVMe 줄에서만** 걸리게 합니다.
"""


def anchored(text: str, code: int) -> str:
    """시그니처 한 줄. **상태 번호까지** 넣습니다.

        Reserved (sct 0x0 / sc 0x17)

    11/23: 전에는 `Reserved (sct 0x` 에서 끊었습니다. 그런데 커널 표에는 **이름이
    같은 상태가 여럿** 있습니다(`Reserved` 가 0x17 과 0x104). 이름에서 끊으면 둘이
    글자까지 같아서 같은 줄에 **둘 다** 걸리고, 어느 코드인지 아무도 모릅니다.
    번호는 커널이 그 괄호 안에 찍어 줍니다 — `NVME_SCT(status)` 와
    `status & NVME_SC_MASK`. 닫는 괄호까지 넣어야 `sc 0x1` 이 `sc 0x17` 에
    안 걸립니다.
    """
    return f"{text}{ANCHOR}{code >> 8 & 0x7:x} / sc 0x{code & 0xFF:x})"

_STATUS = re.compile(r"\[(NVME_SC_\w+)\]\s*=\s*\"((?:[^\"\\]|\\.)*)\"")
_VALUE = re.compile(r"(NVME_SC_\w+)\s*=\s*(0x[0-9a-fA-F]+)")


def _get(url: str, timeout: int = 60) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 — 고정된 https 주소
        return r.read().decode("utf-8", "replace")


def fetch(statuses: str = STATUSES, values: str = VALUES) -> tuple[str, str]:
    """기본값은 커널 master 입니다. **팩이 다른 주소를 줄 수 있습니다.**

    폐쇄망에는 거울(mirror)이 있고, 판이 고정된 커널을 보고 싶을 때도 있습니다.
    주소가 코드 안에만 있으면 그런 데서는 아예 못 씁니다.
    """
    return _get(statuses), _get(values)


def to_records(constants: str, header: str) -> list[IssueRecord]:
    """상태 문자열과 숫자 값을 이름으로 이어 레코드를 만듭니다.

    값을 모르는 상태는 **건너뜁니다.** 분류를 모르면 심각도도 모르고,
    모르는 채로 레코드를 늘리지 않습니다.
    """
    block = constants[constants.find("nvme_statuses[]") :]
    block = block[: block.find("\n};")]
    values = {name: int(raw, 16) for name, raw in _VALUE.findall(header)}

    records: list[IssueRecord] = []
    for name, text in _STATUS.findall(block):
        if name == "NVME_SC_SUCCESS" or name not in values:
            continue
        code = values[name]
        media = (code >> 8) == MEDIA_ERRORS

        records.append(
            IssueRecord(
                id=f"LNX-NVME-{code:04X}",
                title=f"NVMe — {text}",
                status=Status.VERIFIED,  # 문자열도 형식도 커널 소스에서 왔습니다
                severity=Severity.HIGH if media else Severity.MEDIUM,
                decided_by=(Axis.SIGNATURE,),
                signatures=[Signature(source="dmesg", pattern=anchored(text, code))],
                details=(
                    f"NVMe 상태 코드 0x{code:X} ({name}). "
                    + (
                        "분류 2 — 매체·데이터 무결성 오류입니다."
                        if media
                        else f"분류 {code >> 8}."
                    )
                ),
                workaround=(
                    "해당 장치의 SMART 값과 재할당 섹터 수를 봅니다. 늘고 있으면 교체입니다."
                    if media
                    else None
                ),
                references=[
                    Reference(url=STATUSES, type="ADVISORY"),
                    Reference(url=VALUES, type="ADVISORY"),
                ],
                source="Linux NVMe status table",
            )
        )
    return records


# --- 이 상수들이 어디서 왔는지 -------------------------------------------
#
# ANCHOR 는 레코드 105건 **전부**의 시그니처에 붙습니다. 그런데 그 printf 는
# 우리가 받던 두 파일에 없고 core.c 에 있습니다. 받지도 대조하지도 않고
# 있었습니다 — 커널이 형식을 바꾸면 105건이 조용히 안 걸립니다.

from .claims import Claim  # noqa: E402

CLAIMS = (
    Claim(
        what="nvme.ANCHOR",
        url=PRINTER,
        probe="(sct 0x%x / sc 0x%x)",
        why="상태 문자열 뒤에 이 괄호가 붙습니다. 시그니처가 여기서 끝납니다",
    ),
    Claim(
        what="nvme.MEDIA_ERRORS",
        url=VALUES,
        probe="NVME_SCT_MEDIA_ERROR = 0x200",
        why="0x200 >> 8 = 0x2. 윗바이트가 분류(sct)입니다",
    ),
)
