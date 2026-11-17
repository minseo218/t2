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

from dataclasses import replace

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
_NEXT = re.compile(r'#define\s+(DCGM_FR_\w+?)_NEXT\s+"((?:[^"\\]|\\.)*)"')
"""`_NEXT` 는 DCGM 구조체의 `suggestion` 칸입니다 — **그 오류에서 뭘 하라는지**.

헤더에 52개가 있고 그중 21개가 실제 내용입니다. 우리는 분류(`severity` 칸)만
옮기고 이걸 통째로 버리고 있었습니다. 분류로 매긴 일반적인 조치보다 훨씬 구체적입니다.
DCGM 은 Apache-2.0 이라 원문을 그대로 실어도 됩니다."""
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
    hints = {
        code: " ".join(text.split())
        for code, text in _NEXT.findall(messages)
        if text.strip() and text.strip() != "N/A"
    }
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
                details=(
                    f"DCGM 진단·헬스 검사가 보고하는 오류입니다. 분야: {area}."
                    # DCGM 이 이 오류에 직접 적어 둔 조치. 분류로 매긴 일반적인 문장보다
                    # 구체적이라 같이 싣습니다. 원문 그대로입니다 — Apache-2.0 이라 됩니다.
                    # 조치 칸에 넣지 않는 이유는 점검의 **조치별 묶기** 때문입니다.
                    # 원문을 거기 넣으면 한 줄짜리 묶음이 50개가 넘게 생깁니다.
                    + (f" DCGM 권장 조치: {hints[code]}" if code in hints else "")
                ),
                workaround=ACTIONS.get(bucket),
                references=[Reference(url=reference, type="ADVISORY")],
                source="NVIDIA DCGM",
                license="Apache-2.0",
            )
        )
    return narrowed(records)


def narrowed(records: list[IssueRecord]) -> list[IssueRecord]:
    """짧은 시그니처가 긴 것 **안에** 들어가면, 짧은 쪽이 긴 쪽을 제외합니다.

    대조는 부분문자열입니다. DCGM 의 두 메시지가 이렇습니다 —

        GPU      "Only %d NvLinks are up out of the expected %d"
        NVSwitch "NvSwitch %u - Only %d NvLinks are up out of the expected %d"

    앞의 것이 뒤의 것 안에 통째로 들어갑니다. 그래서 **NVSwitch 링크가 내려가면
    GPU 레코드도 같이 걸립니다.** 오류는 안 나고, 엉뚱한 쪽을 보러 갑니다.

    고르는 건 우리가 아니라 글자입니다 — 어느 쪽이 더 구체적인지는 길이가
    말해 줍니다. 추론이 아닙니다.
    """
    out: list[IssueRecord] = []
    for record in records:
        mine = {s.pattern for s in record.signatures}
        longer = [
            Signature(source=SOURCE, pattern=p)
            for other in records
            if other.id != record.id
            for p in (s.pattern for s in other.signatures)
            if any(m != p and m in p for m in mine)
        ]
        out.append(replace(record, none_of=[*record.none_of, *longer]) if longer else record)
    return out


# --- 이 상수들이 어디서 왔는지 -------------------------------------------

from .claims import Claim  # noqa: E402

CLAIMS = (
    Claim(
        what="dcgm 표 항목 매크로",
        url=TABLE,
        probe="DCGM_ERROR_TABLE_ENTRY(",
        why="코드·분류·분야를 이 매크로에서 읽습니다",
    ),
    Claim(
        what="dcgm 권장 조치 매크로",
        url=MESSAGES,
        probe="_NEXT",
        why="구조체의 suggestion 칸입니다. 설명에 그대로 싣습니다",
    ),
)
