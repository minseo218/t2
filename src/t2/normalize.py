"""정규화. 장비마다 달라지는 자리를 가립니다.

엔진은 무엇을 가릴지 모릅니다. 팩이 준 마스크를 적용할 뿐입니다.
레코드의 시그니처는 처음부터 가려진 형태로 저장하고, 로그는 대조 직전에 가립니다.

    레코드: Xid (<PCI_ADDR>): 79
    로그:   NVRM: Xid (PCI:0000:17:00.0): 79  →  NVRM: Xid (<PCI_ADDR>): 79

    마스크가 'PCI:' 접두어까지 가립니다. 드라이버 판에 따라 그 접두어가 있기도
    없기도 해서, 같이 가려야 둘이 같은 모양이 됩니다.

여기에도 LLM이 없습니다. 같은 입력이면 같은 결과가 나옵니다.
"""

from __future__ import annotations

import re

from .models import Mask


def for_source(masks: list[Mask], source: str | None) -> list[Mask]:
    """그 소스에 걸리는 마스크만. 소스를 안 적은 마스크는 전부에 걸립니다.

    소스마다 가려야 할 것이 다릅니다. dmesg의 Xid 번호는 의미라 가리면 안 되고,
    DCGM 메시지의 숫자는 장비마다 달라서 가려야 합니다.
    """
    return [m for m in masks if not m.fields and (m.source is None or m.source == source)]


def field_rules(masks: list[Mask], source: str | None) -> list[Mask]:
    """줄에서 칸을 뽑는 규칙만. 가리는 데는 안 씁니다."""
    return [m for m in masks if m.fields and (m.source is None or m.source == source)]


def fields_of(text: str, masks: list[Mask], source: str | None) -> dict[str, str]:
    """줄 하나에서 뽑은 칸들. 먼저 적은 규칙이 이깁니다."""
    out: dict[str, str] = {}
    for rule in field_rules(masks, source):
        hit = re.search(rule.pattern, text)
        if hit:
            for name, value in hit.groupdict().items():
                if value is not None:
                    out.setdefault(name, value.strip())
    return out


def compile_masks(masks: list[Mask]) -> list[tuple[re.Pattern[str], str]]:
    """팩이 적은 순서대로 컴파일합니다. 순서가 결과를 바꾸므로 정렬하지 않습니다."""
    return [(re.compile(m.pattern), m.placeholder) for m in masks]


def normalize(text: str, masks: list[Mask], source: str | None = None) -> str:
    out = text
    for pattern, placeholder in compile_masks(for_source(masks, source)):
        out = pattern.sub(placeholder, out)
    return out


def unnormalized(pattern: str, masks: list[Mask], source: str | None = None) -> list[str]:
    """시그니처에 아직 가려지지 않은 값이 남아 있으면 무엇인지 돌려줍니다.

    CI가 이걸로 레코드를 검사합니다. 시그니처에 실제 PCI 주소가 박혀 있으면
    그 레코드는 그 장비에서만 걸립니다. 50건을 쓴 뒤에 알면 전부 고쳐야 합니다.
    """
    return [m.name for m in for_source(masks, source) if re.search(m.pattern, pattern)]


def captured(text: str, masks: list[Mask], source: str | None = None) -> dict[str, str]:
    """마스크가 **가린 값**을 돌려줍니다. `{"PCI_ADDR": "0000:3b:00"}`.

    대조는 가린 형태로 하지만, 가린 값 자체가 **어느 장비인지**를 말해 줍니다.
    GPU가 여덟 장 꽂힌 서버에서 3번 카드의 Xid 48과 5번 카드의 Xid 48은
    조치할 카드가 다르니 **다른 사건**입니다. 가린 값을 버리면 둘이 한 덩이로
    뭉쳐서 "Xid 48이 두 번 났다"가 됩니다.

    `normalize()` 와 같은 마스크를 같은 순서로 보되 바꾸지 않고 **읽기만** 합니다.
    판정에는 안 쓰입니다 — 사건을 가르는 데만 씁니다.
    """
    out: dict[str, str] = {}
    working = text
    for pattern, placeholder in compile_masks(for_source(masks, source)):
        hit = pattern.search(working)
        if hit:
            # **먼저 건 마스크가 이깁니다.** `normalize()` 가 글을 고쳐 가며
            # 차례로 적용하니, 앞 마스크가 가린 자리는 뒤 마스크에 안 걸립니다.
            # 같은 이름을 좁은 것부터 넓은 것 순으로 두 번 거는 팩이 있어서
            # (PCI 주소의 `.0` 유무), 덮어쓰면 넓은 쪽이 이겨 버립니다.
            out.setdefault(placeholder.strip("<>"), hit.group(0))
            working = pattern.sub(placeholder, working)
    return out


def device_of(text: str, masks: list[Mask], source: str | None = None) -> dict[str, str]:
    """`captured()` 에서 **어느 장치인지** 말하는 값만 남깁니다. 서버가 사건을 가를 때 씁니다.

    부팅 후 경과 시간 `[2210331.120443]`, pid, 커널 주소, 줄에 찍힌 시각은 줄마다
    바뀝니다. 그 값으로 가르면 같은 장애가 줄 수만큼 다른 사건이 됩니다(12/20,
    conntrack 4줄이 4건). 팩이 `keyed: false` 나 `time: true` 로 적은 마스크는 뺍니다.

    `captured()` 는 그대로 둡니다. 판정은 거기서 줄의 시각(`line_time`)을 읽습니다.
    """
    drop = {m.placeholder.strip("<>") for m in for_source(masks, source) if m.time or not m.keyed}
    return {k: v for k, v in captured(text, masks, source).items() if k not in drop}
