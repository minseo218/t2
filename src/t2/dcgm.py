"""NVIDIA DCGM 오류표에서 레코드 초안을 만듭니다.

`NVIDIA/DCGM`(Apache-2.0)의 두 파일을 읽습니다.

    dcgmlib/src/dcgm_errors.c   코드 · 조치 분류 · 분야
    dcgmlib/dcgm_errors.h       메시지 틀

Xid 카탈로그와 같은 모양이라 같은 방식입니다 — **표에서 사실만 가져오고 추론은
하지 않습니다.** 그래서 나온 레코드는 `verified`입니다(docs/judging.md).

한 가지 다릅니다. 메시지에 `%u`, `%d` 같은 **형식 지정자**가 들어 있습니다.

    "Detected more than %u PCIe replays per minute for GPU %u : %d"
    실제:  "Detected more than 8 PCIe replays per minute for GPU 0 : 12"

숫자가 장비마다 달라지므로 자리표시자로 바꿔 둡니다. 팩의 `dcgm` 소스 마스크가
로그 쪽 숫자를 같은 자리표시자로 가려서 양쪽이 만납니다.

`%s`는 못 가립니다 — 임의의 문자열이라 정규식으로 집을 수가 없습니다. 그런 메시지는
**그 앞까지만** 시그니처로 씁니다. 부분 문자열 대조라 앞부분만으로도 걸립니다.

여기도 판정 경로가 아닙니다. 네트워크는 수입할 때만 씁니다.
"""

from __future__ import annotations

import re
import urllib.request

from .models import Axis, IssueRecord, Reference, Severity, Signature, Status

REPO = "https://raw.githubusercontent.com/NVIDIA/DCGM/master"
TABLE = f"{REPO}/dcgmlib/src/dcgm_errors.c"
MESSAGES = f"{REPO}/dcgmlib/dcgm_errors.h"
DOC = "https://docs.nvidia.com/datacenter/dcgm/latest/user-guide/dcgm-diagnostics.html"

SOURCE = "dcgm"
MIN_PATTERN = 25
"""이보다 짧은 조각은 시그니처로 안 씁니다. 짧으면 엉뚱한 데 걸립니다."""

# DCGM이 정한 조치 분류를 우리 심각도로. **우리가 판단하지 않습니다.**
SEVERITY = {
    "DCGM_ERROR_ISOLATE": Severity.CRITICAL,  # 그 GPU를 빼라
    "DCGM_ERROR_RESET": Severity.HIGH,
    "DCGM_ERROR_TRIAGE": Severity.HIGH,
    "DCGM_ERROR_CONFIG": Severity.LOW,  # 설정을 고치면 됨
    "DCGM_ERROR_MONITOR": Severity.LOW,  # 지켜보기
}

ACTIONS = {
    "DCGM_ERROR_ISOLATE": "해당 GPU를 작업에서 빼고 점검합니다.",
    "DCGM_ERROR_RESET": "GPU를 리셋합니다.",
    "DCGM_ERROR_TRIAGE": "원인을 더 봐야 합니다. nvidia-bug-report를 받아둡니다.",
    "DCGM_ERROR_CONFIG": "DCGM과 시스템 설정을 확인합니다. 설정으로 해결되는 경우입니다.",
    "DCGM_ERROR_MONITOR": "지켜봅니다. 지금 당장 할 일은 없습니다.",
}

_ENTRY = re.compile(r"DCGM_ERROR_TABLE_ENTRY\(\s*(DCGM_FR_\w+)\s*,\s*(\w+)\s*,\s*(\w+)\s*\)")
_MESSAGE = re.compile(r'#define\s+(DCGM_FR_\w+?)_MSG\s+"((?:[^"\\]|\\.)*)"')
_NUMERIC = re.compile(r"%[-+ #0-9.]*(?:l{0,2}|h{0,2}|z)[diufFeEgGxXou]")


def _get(url: str, timeout: int = 60) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 — 고정된 https 주소
        return r.read().decode("utf-8", "replace")


def fetch(table: str = TABLE, messages: str = MESSAGES) -> tuple[str, str]:
    return _get(table), _get(messages)


def signature_of(message: str) -> str | None:
    """메시지 틀을 대조할 수 있는 모양으로. 못 쓰면 None.

    숫자 자리는 `<NUM>`으로 바꾸고, `%s`가 나오면 거기서 자릅니다.
    """
    head = message.split("%s")[0] if "%s" in message else message
    pattern = _NUMERIC.sub("<NUM>", head).strip()
    if "%" in pattern:  # 아직 모르는 지정자가 남았으면 쓰지 않습니다
        return None
    return pattern if len(pattern) >= MIN_PATTERN else None


def to_records(table: str, messages: str, reference: str = DOC) -> list[IssueRecord]:
    msgs = dict(_MESSAGE.findall(messages))
    records: list[IssueRecord] = []

    for code, bucket, category in _ENTRY.findall(table):
        if bucket == "DCGM_ERROR_UNKNOWN":
            continue  # OK / UNKNOWN / UNRECOGNIZED — 오류가 아닙니다
        message = msgs.get(code)
        if message is None:
            continue
        pattern = signature_of(message)
        if pattern is None:
            continue

        short = code.removeprefix("DCGM_FR_")
        area = category.removeprefix("DCGM_FR_EC_").replace("_", " ").lower()
        records.append(
            IssueRecord(
                id=f"GPU-DCGM-{short}",
                title=f"DCGM {short}",
                status=Status.VERIFIED,  # 추론 0 — 모듈 설명 참고
                severity=SEVERITY.get(bucket, Severity.MEDIUM),
                decided_by=(Axis.SIGNATURE,),
                signatures=[Signature(source=SOURCE, pattern=pattern)],
                details=f"DCGM 진단·헬스 검사가 보고하는 오류입니다. 분야: {area}.",
                workaround=ACTIONS.get(bucket),
                references=[Reference(url=reference, type="ADVISORY")],
                source="NVIDIA DCGM",
                license="Apache-2.0",
            )
        )
    return records
