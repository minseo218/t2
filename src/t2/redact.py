"""**바깥으로 보내기 전에** 로그에서 신원을 지웁니다.

`normalize` 와 다릅니다. 그건 **비교용**이라 뜻을 지켜야 합니다 — Xid 번호를
가리면 레코드가 안 걸립니다. 이건 **전송용**이라 신원을 지워야 합니다. 뜻이 조금
상해도 괜찮지만 호스트명이 새면 안 됩니다. 목적이 반대라 같은 코드를 쓸 수 없습니다.

W2 에서 릴리즈노트와 GitHub 이슈를 읽으려면 LLM 이 필요하고, 그러려면 로그가
바깥으로 나갑니다. 그 전에 이걸 거칩니다.

**호스트명이 어떻게 생겼는지 추측하지 않습니다.** 환경이 자기 이름을 이미
말해 줬습니다 — `resource.host.name`, 수집한 UUID, 지표 라벨. 아는 값을 지웁니다.
추측으로 지우면 멀쩡한 글자를 지워 뜻이 깨지고, 추측이 틀리면 신원이 샙니다.

모양으로만 알 수 있는 것은 모양으로 지웁니다 — IP, MAC, 이메일. 이건 추측이
아니라 형식입니다.

**같은 값은 같은 자리표시자**가 됩니다. `<HOST1>` 이 두 줄에 나오면 같은
호스트라는 뜻입니다. 관계는 남기고 신원은 지웁니다. 자리표시자에서 원본으로는
돌아갈 수 없습니다 — 되돌릴 표를 만들지 않습니다.

네트워크는 안 씁니다. 판정 경로도 아닙니다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# 모양으로 아는 것들. 추측이 아니라 형식입니다.
SHAPES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("MAC", re.compile(r"\b(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}\b")),
    # IPv6 먼저. IPv4 를 먼저 돌리면 `::ffff:10.0.0.1` 의 뒷부분만 지워집니다.
    ("IP6", re.compile(r"\b(?:[0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{0,4}(?:%\w+)?\b")),
    ("IP4", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")),
    ("GPUUUID", re.compile(r"\bGPU-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b")),
    ("UUID", re.compile(r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b")),
    # /home/minseo, /Users/minseo — 경로에 사람 이름이 박힙니다.
    ("USER", re.compile(r"(?<=/home/)[^/\s:]+|(?<=/Users/)[^/\s:]+")),
)

_PCI = re.compile(r"\b[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}(?:\.[0-9a-fA-F])?\b")
"""PCI 주소는 **신원이 아닙니다** — 어느 슬롯인지일 뿐이고, 어느 카드 이야기인지
알려면 남아 있어야 합니다. IPv6 모양에 걸리므로 먼저 빼 둡니다."""


@dataclass
class Redacted:
    """지운 결과와 **무엇을 몇 번 지웠는지.**

    보고가 없으면 사람이 보내기 전에 확인할 수가 없습니다. 지운 척만 하는
    도구가 제일 위험합니다.
    """

    text: str
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def known_values(env) -> list[str]:
    """환경이 **스스로 말한** 신원들. 추측이 아닙니다.

    호스트명, 지표 라벨의 호스트·UUID, 리소스 속성. 길이 순으로 돌려줍니다 —
    짧은 것부터 지우면 긴 이름의 일부만 지워져 나머지가 남습니다.
    """
    found: set[str] = set()
    for value in (env.resource or {}).values():
        if value:
            found.add(str(value))
    for sample in env.metrics:
        for key, value in sample.entity.items():
            # 카드 번호(`gpu="3"`)는 신원이 아닙니다. 이름·식별자만 봅니다.
            if value and key.lower() in {"hostname", "host", "uuid", "device", "pod", "node"}:
                found.add(str(value))
    return sorted((v for v in found if len(v) >= 3), key=len, reverse=True)


def redact(text: str, known: list[str] | None = None) -> Redacted:
    """한 덩어리를 지웁니다. 아는 값 먼저, 그다음 모양."""
    counts: dict[str, int] = {}
    seen: dict[str, str] = {}

    def name(kind: str, value: str) -> str:
        """같은 값은 같은 자리표시자. 관계는 남기고 신원은 지웁니다."""
        if value not in seen:
            seen[value] = f"<{kind}{sum(1 for v in seen.values() if v.startswith(f'<{kind}'))+1}>"
        return seen[value]

    # PCI 주소를 잠깐 빼 둡니다. 신원이 아닌데 IPv6 모양에 걸립니다.
    kept: list[str] = []

    def stash(hit: re.Match[str]) -> str:
        kept.append(hit.group(0))
        return f"\x00{len(kept) - 1}\x00"

    text = _PCI.sub(stash, text)

    for value in known or []:
        if value and value in text:
            counts["KNOWN"] = counts.get("KNOWN", 0) + text.count(value)
            text = text.replace(value, name("ID", value))

    for kind, shape in SHAPES:
        def swap(hit: re.Match[str], kind: str = kind) -> str:
            counts[kind] = counts.get(kind, 0) + 1
            return name(kind, hit.group(0))

        text = shape.sub(swap, text)

    text = re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], text)
    return Redacted(text, counts)
