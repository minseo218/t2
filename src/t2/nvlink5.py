"""Xid 144~150(NVLink5)의 서브코드·레지스터를 풀어 조치를 찾습니다.

이 일곱 코드만 다릅니다. 다른 Xid는 번호 하나가 곧 조치인데, 여기는 **번호가
조치를 말해 주지 않습니다.** 카탈로그의 조치 분류가 `WORKFLOW_NVLINK5_ERR`,
즉 "메시지를 디코드해서 정하라"입니다. 그래서 레코드가 할 수 있는 말이
"디코드가 필요합니다"까지였습니다.

디코드에 필요한 것은 카탈로그의 `XID 144-150 Decode` 시트(95줄)와 로그 한 줄입니다.
추론은 없습니다 — 표를 찾는 것뿐입니다.

메시지 형식은 **커널 모듈 소스에서** 가져왔습니다. 카탈로그 산문에는 레지스터가
일곱 개라고 적혀 있는데 실제로 찍히는 건 여섯 개입니다. 소스가 맞습니다.

    kernel-open/nvidia/nv-tracepoint.h
        TP_printk("Xid (PCI:%s): %u, %s", ...)
    src/nvidia/interface/events/gpu/nvlink/nvlink_events.c
        "%s %s XC%01u i%01u Link %02d (0x%08x 0x%08x 0x%08x 0x%08x 0x%08x 0x%08x)"
         ^subcode
            ^severity          ^link  ^intrInfo ^errorStatus ^debugData[0..3]

합치면 이렇게 찍힙니다.

    Xid (PCI:0000:3b:00): 145, RLW_REMAP Fatal XC0 i0 Link 05 (0x00000021 0x00000004 ...)

**드라이버 버전에 따라 해석이 다릅니다.** R575 미만은 서브코드가 IntrInfo[9:5]에,
R575 이상은 IntrInfo[6:0]에 들어갑니다. 표에도 마스크가 두 벌 있습니다.
버전을 모르면 **두 벌 다 보고, 답이 갈리면 갈린다고 말합니다.** 하나를 고르지 않습니다.

여기도 판정 경로가 아닙니다. 네트워크는 표를 받을 때만 씁니다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

XIDS = range(144, 151)
"""이 디코드가 적용되는 Xid. 카탈로그 시트 이름 그대로입니다."""

V2_FROM = 575
"""서브코드 자리가 바뀐 드라이버 브랜치. 표의 칸 이름이 `V1(<R575)/V2(>=R575)` 입니다."""

MASK_BITS = 32


@dataclass(frozen=True)
class Row:
    """디코드 표 한 줄."""

    xid: int
    subcodes: tuple[str, ...]
    """V1/V2 이름이 다르면 표가 `NETIR/NETIR_INT` 처럼 빗금으로 적어 둡니다. 둘 다 받습니다."""
    mask_v1: str
    mask_v2: str
    """`------000000----------0000100001`. `-`는 안 보는 자리, 0/1은 맞아야 하는 자리입니다.
    왼쪽 끝이 31번 비트입니다."""
    err_status: tuple[int, ...] = ()
    """빈 칸이면 ErrStatus를 안 봅니다. `0x0/0xFFFFFFFF` 처럼 둘인 줄도 있습니다."""
    immediate: str = ""
    investigatory: str = ""
    action2: str = ""
    """같은 줄인데 **IntrInfo가 다르면 조치가 달라지는** 경우. 표에 3줄 있습니다.

    Xid 145 `RLW_RXPIPE` 가 그렇습니다 — 기본은 `IGNORE` 인데 Action 2 조건에
    맞으면 `RESET_GPU` 입니다. 무시와 리셋이 갈리는 자리입니다.
    """
    action2_v1: str = ""
    action2_v2: str = ""
    """Action 2 조건도 **같은 IntrInfo에 거는 비트마스크**입니다.

    기본 마스크와 **배타적**입니다. 145 RLW_RXPIPE 는 24번 자리가 기본 0,
    Action 2 는 1이라 한 값이 둘 다 맞을 수 없습니다. 그래서 이 마스크를 안 보면
    조치가 틀리는 게 아니라 **아무것도 안 걸립니다** — 표에는 "리셋" 이라고
    적혀 있는데 "모르겠다" 고 답하게 됩니다.
    """
    severity: str = ""
    """표의 원문입니다 — `Fatal`, `Link Fatal`, `Non-fatal`. 우리가 고쳐 쓰지 않습니다."""
    hw_sw: str = ""
    impact: str = ""
    reported: str = ""
    """메시지에 찍힌 심각도가 이것일 때만 이 줄입니다. 비면 가리지 않습니다.

    11/24 개편 때 생긴 칸(`Reported Severity`)입니다. 같은 서브코드·같은 마스크라도
    메시지가 `Fatal` 이냐 `Nonfatal` 이냐로 조치가 갈리는 줄이 있어서, 카탈로그가
    그걸 따로 적기 시작했습니다. 표는 가리지 않는 줄을 `-` 로 적습니다.
    """


@dataclass(frozen=True)
class Event:
    """로그 한 줄에서 읽어낸 것."""

    xid: int
    subcode: str
    intr_info: int
    err_status: int
    link: str = ""
    raw: str = ""
    reported: str = ""
    """메시지에 찍힌 심각도 낱말 그대로 — `Fatal`, `Nonfatal`, `Link-Fatal`."""


@dataclass(frozen=True)
class Match:
    """걸린 줄 하나. **어느 조건으로 걸렸는지**까지 들고 있어야 조치가 정해집니다."""

    row: Row
    by_action2: bool = False

    @property
    def immediate(self) -> str:
        return self.row.action2 if self.by_action2 else self.row.immediate

    @property
    def investigatory(self) -> str:
        return self.row.investigatory

    @property
    def xid(self) -> int:
        return self.row.xid

    @property
    def severity(self) -> str:
        return self.row.severity

    @property
    def hw_sw(self) -> str:
        return self.row.hw_sw

    @property
    def impact(self) -> str:
        return self.row.impact


@dataclass(frozen=True)
class Decoded:
    """디코드 결과. 여러 줄이 걸리면 **고르지 않고 다 돌려줍니다.**"""

    event: Event
    rows: list[Match] = field(default_factory=list)
    version: str | None = None
    """어느 해석을 썼는지. `v1`, `v2`, 또는 모르면 `None`."""
    note: str | None = None

    @property
    def settled(self) -> bool:
        return len(self.rows) == 1


MESSAGE = re.compile(
    r"Xid\s+\((?:PCI:)?[^)]*\):\s*(\d+),\s+"  # Xid (PCI:0000:3b:00): 145,
    r"(?P<subcode>.+?)\s+"  # RLW_REMAP  /  MSE degraded (공백이 들어갑니다)
    r"(?P<sev>\S+)\s+XC\d+\s+i\d+\s+Link\s+(?P<link>\d+)\s+"  # Fatal XC0 i0 Link 05
    r"\((?P<regs>0x[0-9a-fA-F]+(?:\s+0x[0-9a-fA-F]+)+)\)"  # (0x.. 0x.. ...)
)
"""서브코드 자리를 `.+?`로 둔 이유가 있습니다 — **공백이 들어갑니다.**
소스의 `_nvlinkMseLegacyXidErrorNameToString` 이 `"MSE degraded"` 를 돌려줍니다.
`XC\\d+` 를 닻으로 삼고 그 앞 한 낱말을 심각도로 떼면 둘 다 읽힙니다.

심각도 문자열은 `\\S+`로 둡니다. 호출부가 넘기는 값이라 고정이 아닙니다 —
모양을 모르는 자리에 모양을 지어내지 않습니다."""


def parse(line: str) -> Event | None:
    """Xid 144~150 한 줄을 읽습니다. 다른 줄이면 None."""
    hit = MESSAGE.search(line)
    if not hit:
        return None
    xid = int(hit.group(1))
    if xid not in XIDS:
        return None
    regs = [int(r, 16) for r in hit.group("regs").split()]
    if len(regs) < 2:
        return None
    return Event(
        xid=xid,
        subcode=" ".join(hit.group("subcode").split()),
        intr_info=regs[0],
        err_status=regs[1],
        link=hit.group("link"),
        raw=line.strip(),
        reported=hit.group("sev"),
    )


def fits(mask: str, value: int) -> bool:
    """비트마스크 한 벌이 IntrInfo 값에 맞는가.

    왼쪽 끝이 31번 비트입니다. 길이가 32가 아니면 **맞다고 하지 않습니다** —
    표 모양이 바뀐 것이라 조용히 넘어가면 안 됩니다.
    """
    if len(mask) != MASK_BITS:
        return False
    for i, want in enumerate(mask):
        if want == "-":
            continue
        if want != str((value >> (MASK_BITS - 1 - i)) & 1):
            return False
    return True


def _hits(row: Row, event: Event, v2: bool) -> Match | None:
    """이 줄이 이 사건에 걸리나. 걸리면 **어느 조건으로** 걸렸는지까지 돌려줍니다."""
    if row.xid != event.xid:
        return None
    # 대소문자를 안 봅니다. 표는 `MSE Degraded`, 소스는 `MSE degraded` 입니다.
    # 글자 그대로 맞춰 두면 이 한 줄이 아무 말 없이 안 걸립니다.
    if event.subcode.lower() not in {s.lower() for s in row.subcodes}:
        return None
    # 표가 심각도로 가르는 줄이면 메시지의 심각도와 맞아야 합니다. 글자 모양은
    # 표(`Link-Fatal`)와 소스가 다를 수 있어 낱말만 견줍니다.
    if row.reported and event.reported and _word(row.reported) != _word(event.reported):
        return None
    if row.err_status and event.err_status not in row.err_status:
        return None
    if fits(row.mask_v2 if v2 else row.mask_v1, event.intr_info):
        return Match(row)
    # 기본 마스크에 안 맞아도 끝이 아닙니다. 표가 Action 2 조건을 따로 적어 둔
    # 줄이 있고, 그 마스크는 기본 마스크와 배타적입니다. 여기서 멈추면
    # 표에 "리셋"이라고 적힌 로그에 "모르겠다"고 답하게 됩니다.
    alt = row.action2_v2 if v2 else row.action2_v1
    if row.action2 and alt and fits(alt, event.intr_info):
        return Match(row, by_action2=True)
    return None


def is_v2(driver: str | None) -> bool | None:
    """R575 이상인가. 버전을 못 읽으면 None — 찍지 않습니다."""
    if not driver:
        return None
    hit = re.match(r"\s*(\d+)", driver)
    return int(hit.group(1)) >= V2_FROM if hit else None


def _specific(found: list[Match]) -> list[Match]:
    """메시지 심각도까지 맞춘 줄이 있으면 **그 줄만** 남깁니다.

    11/24 판 표는 같은 값에 "심각도를 안 가리는 줄(`-`)" 과 "Fatal 일 때만인 줄" 을
    같이 둡니다. 메시지가 Fatal 이면 둘 다 걸리는데, 표가 Fatal 을 따로 적은 건 그때는
    그 줄이라는 뜻입니다. 안 고르면 "두 줄이 걸려 조치를 못 정합니다" 가 됩니다.
    """
    sharp = [m for m in found if m.row.reported]
    return sharp or found


def decode(event: Event, table: list[Row], driver: str | None = None) -> Decoded:
    """표에서 이 사건에 맞는 줄을 찾습니다.

    버전을 알면 그 해석만 봅니다. 모르면 **두 벌 다 보고**, 답이 갈리면
    갈린다고 적습니다. 반반이면 반반이라고 말하는 게 맞습니다.
    """
    v2 = is_v2(driver)
    if v2 is not None:
        label = "v2" if v2 else "v1"
        found = _specific([m for m in (_hits(r, event, v2) for r in table) if m])
        return Decoded(event, found, label, _why(found))

    by_v1 = _specific([m for m in (_hits(r, event, False) for r in table) if m])
    by_v2 = _specific([m for m in (_hits(r, event, True) for r in table) if m])
    if by_v1 and by_v2 and _answer(by_v1) != _answer(by_v2):
        return Decoded(
            event,
            by_v2,
            None,
            "드라이버 버전을 몰라 해석이 갈립니다 — "
            f"R575 미만이면 {_answer(by_v1)}, 이상이면 {_answer(by_v2)}",
        )
    found = by_v2 or by_v1
    return Decoded(
        event,
        found,
        "v2" if by_v2 else ("v1" if by_v1 else None),
        _why(found),
    )


def _why(found: list[Match]) -> str | None:
    """결과에 붙일 한 줄. 못 찾았거나, **Action 2 조건으로 걸렸을 때**입니다.

    Action 2 로 걸린 걸 말 안 하면 기본 조치와 구분이 안 갑니다. 표에서 같은
    줄이고 조치만 다른 것이라, 왜 다른지 보여야 사람이 표를 다시 볼 수 있습니다.
    """
    if not found:
        return "표에 맞는 줄이 없습니다"
    if any(m.by_action2 for m in found):
        return "Action 2 조건(IntrInfo)에 걸려 기본 조치가 아닙니다"
    return None


def _answer(rows: list[Match]) -> str:
    return ", ".join(sorted({r.immediate for r in rows})) or "없음"


# --- 표 읽기 ---------------------------------------------------------------
#
# 표는 Xid 카탈로그 엑셀의 두 번째 시트입니다. 장애가 났을 때 네트워크가
# 있으리라는 보장이 없으므로, 받아서 **팩 안에 두고** 그걸 읽습니다.

DECODE_SHEET = ("XID 144-150 Decode",)
"""시트 **이름**. 11/24 에 순서가 바뀌어 2번에서 3번으로 밀렸습니다 — 번호로 읽으면
Xid 표를 디코드 표로 읽습니다."""
FILE = "nvlink5.yaml"


def _word(text: str) -> str:
    """`Link-Fatal` 과 `Link Fatal` 과 `link fatal` 을 같은 것으로."""
    return re.sub(r"[^a-z]", "", text.lower())


DECODE_COLUMNS = {
    "xid": ("Xid",),
    "subcodes": ("Subcode",),
    "mask_v1": ("(V1(<R575)) IntrInfo",),
    "mask_v2": ("(V2(>=R575)) IntrInfo",),
    "err_status": ("Error Status",),
    "immediate": ("Tenant In-Operation Action", "Data Center Recovery Action"),
    "action2_v1": ("(V1(<R575)) Decode for action 2",),
    "action2_v2": ("(V2(>=R575)) Decode for action 2",),
    "action2": ("Action 2",),
    "investigatory": ("Tenant Investigatory Action", "Investigatory"),
    "severity": ("Severity",),
    "reported": ("Reported Severity",),
    "hw_sw": ("HW/SW",),
    "impact": ("Local/Remote",),
}
"""칸 이름 → 머리글이 이렇게 시작하면 그 칸. 번호로 읽지 않습니다 — 11/24 에
`Reported Severity` 가 끼면서 HW/SW·Local/Remote 가 한 칸씩 밀렸습니다."""

DECODE_REQUIRED = ("xid", "subcodes", "mask_v1", "mask_v2", "immediate")


def _statuses(cell: str) -> tuple[int, ...]:
    """`0x00000000/0xFFFFFFFF` 처럼 둘인 칸이 있습니다. 빈 칸은 안 봅니다."""
    return tuple(int(part, 16) for part in re.findall(r"0x[0-9a-fA-F]+", cell))


def to_rows(sheet: list[list[str]]) -> list[Row]:
    """디코드 시트를 표 줄들로. 머리글로 칸을 찾고, 빈 줄은 건너뜁니다.

    필수 칸을 못 찾으면 **멈춥니다.** 빈 칸으로 넘어가면 마스크 없는 줄이 생기고,
    그 줄은 아무것도 안 맞아서 "표에 맞는 줄이 없습니다" 가 조용히 나옵니다.
    """
    if not sheet:
        return []
    flat = [" ".join(str(h).split()) for h in sheet[0]]
    at: dict[str, int] = {}
    for key, names in DECODE_COLUMNS.items():
        for name in names:
            hit = next((i for i, h in enumerate(flat) if h.lower().startswith(name.lower())), None)
            if hit is not None and hit not in at.values():
                at[key] = hit
                break
    missing = [k for k in DECODE_REQUIRED if k not in at]
    if missing:
        raise ValueError(
            f"144-150 디코드 표에서 칸을 못 찾았습니다: {', '.join(missing)} (머리글: {flat[:14]}). "
            "표 모양이 바뀌었을 수 있습니다 — 묵은 모양으로 읽지 않고 멈춥니다."
        )

    out: list[Row] = []
    for raw in sheet[1:]:
        def cell(key: str) -> str:
            i = at.get(key)
            return " ".join(str(raw[i]).split()) if i is not None and i < len(raw) else ""

        if not cell("xid").isdigit():
            continue
        reported = cell("reported")
        out.append(
            Row(
                xid=int(cell("xid")),
                subcodes=tuple(s for s in cell("subcodes").split("/") if s),
                mask_v1=cell("mask_v1"),
                mask_v2=cell("mask_v2"),
                err_status=_statuses(cell("err_status")),
                immediate=cell("immediate"),
                investigatory=cell("investigatory"),
                action2=cell("action2"),
                action2_v1=cell("action2_v1"),
                action2_v2=cell("action2_v2"),
                severity=cell("severity"),
                hw_sw=cell("hw_sw"),
                impact=cell("impact"),
                reported="" if reported in ("", "-") else reported,
            )
        )
    return out


def dump(table: list[Row]) -> str:
    """팩에 둘 모양으로. 표를 그대로 옮긴 것이라 손댈 것이 없습니다."""
    import yaml

    body = {
        "source": "NVIDIA Xid Catalog — XID 144-150 Decode",
        "rows": [
            {
                "xid": r.xid,
                "subcodes": list(r.subcodes),
                "mask_v1": r.mask_v1,
                "mask_v2": r.mask_v2,
                "err_status": [f"0x{v:08x}" for v in r.err_status],
                "immediate": r.immediate,
                "investigatory": r.investigatory,
                "action2": r.action2,
                "action2_v1": r.action2_v1,
                "action2_v2": r.action2_v2,
                "severity": r.severity,
                "hw_sw": r.hw_sw,
                "impact": r.impact,
                **({"reported": r.reported} if r.reported else {}),
            }
            for r in table
        ],
    }
    head = "# NVIDIA Xid 카탈로그의 'XID 144-150 Decode' 시트를 그대로 옮긴 것입니다.\n# t2 ingest 가 씁니다. 손으로 고치지 마세요.\n"
    return head + yaml.safe_dump(body, allow_unicode=True, sort_keys=False, width=120)


def load(path) -> list[Row]:
    """팩에 둔 표를 읽습니다. 없으면 빈 목록 — 디코드를 못 한다고 말할 수 있게."""
    import yaml

    if not path.is_file():
        return []
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return [
        Row(
            xid=int(r["xid"]),
            subcodes=tuple(r.get("subcodes", [])),
            mask_v1=r.get("mask_v1", ""),
            mask_v2=r.get("mask_v2", ""),
            err_status=tuple(int(v, 16) for v in r.get("err_status", [])),
            immediate=r.get("immediate", ""),
            investigatory=r.get("investigatory", ""),
            action2=r.get("action2", ""),
            action2_v1=r.get("action2_v1", ""),
            action2_v2=r.get("action2_v2", ""),
            severity=r.get("severity", ""),
            hw_sw=r.get("hw_sw", ""),
            impact=r.get("impact", ""),
            reported=r.get("reported", ""),
        )
        for r in raw.get("rows", [])
    ]


# --- 이 상수들이 어디서 왔는지 -------------------------------------------
#
# 메시지 형식은 카탈로그 산문이 아니라 **커널 모듈 소스**에서 가져왔습니다.
# 카탈로그는 레지스터가 일곱 개라고 하는데 실제로 찍히는 건 여섯 개입니다.

from .claims import Claim  # noqa: E402

TRACEPOINT = "https://raw.githubusercontent.com/NVIDIA/open-gpu-kernel-modules/main/kernel-open/nvidia/nv-tracepoint.h"
EVENTS = "https://raw.githubusercontent.com/NVIDIA/open-gpu-kernel-modules/main/src/nvidia/interface/events/gpu/nvlink/nvlink_events.c"

CLAIMS = (
    Claim(
        what="nvlink5 줄 머리",
        url=TRACEPOINT,
        probe='TP_printk("Xid (PCI:%s): %u, %s"',
        why="번호 뒤 쉼표가 여기서 옵니다",
    ),
    Claim(
        what="nvlink5 본문 형식",
        url=EVENTS,
        probe='"%s %s XC%01u i%01u Link %02d (0x%08x 0x%08x 0x%08x 0x%08x 0x%08x 0x%08x)',
        why="서브코드·심각도·링크 뒤에 레지스터 여섯 개. 일곱이 아닙니다",
    ),
    Claim(
        what="nvlink5 공백 든 서브코드",
        url=EVENTS,
        probe='return "MSE degraded";',
        why="표는 'MSE Degraded'. 글자 그대로 맞추면 이 줄이 조용히 안 걸립니다",
    ),
)
