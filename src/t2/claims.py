"""어댑터가 쓰는 **상수마다 출처를 적어 둡니다.**

레코드를 늘릴 때마다 손으로 다듬는 건 지속되지 않습니다. 그래서 다듬는 대신
**선언**합니다 — "이 상수는 이 파일의 이 글자에서 왔다". `t2 verify --online`이
그 파일을 받아 글자가 아직 있는지 봅니다.

한 번 적어 두면 레코드를 몇 건 늘리든 추가 비용이 없습니다. 사람이 기억할 일도
없습니다. 글자가 사라지면 그때 말해 줍니다.

**왜 필요한가.** 11/10에 두 가지가 나왔습니다.

- `xid.ACTIONS` 에 분류표에 없는 이름 6개가 있었습니다. 다른 분류의 문장 **안에**
  나오는 단어를 분류인 양 적어 둔 것입니다.
- `nvme.ANCHOR` 는 레코드 105건 **전부의 시그니처에 붙는** 글자인데, 우리가 받는
  두 파일 어디에도 없었습니다. 그 printf 는 `core.c` 에 있고 받지도 않고
  있었습니다. 커널이 형식을 바꾸면 105건이 **조용히** 안 걸립니다.

둘 다 "문서에서 왔다"고 생각했지만 아니었습니다. 생각은 못 믿고 글자는 믿습니다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Claim:
    """상수 하나와 그 근거."""

    what: str  # 우리 쪽 이름 — nvme.ANCHOR
    url: str  # 받아서 볼 파일
    probe: str  # 거기 있어야 하는 글자
    why: str = ""  # 왜 이 글자인지 (사람이 읽습니다)


def unproven(claims: list[Claim], get) -> list[tuple[Claim, str]]:
    """근거가 사라진 것들. (주장, 왜)

    받지 못한 파일은 **문제로 세지 않습니다.** 네트워크가 끊긴 것을 레코드
    탓으로 돌리면, 비행기에서 돌렸다고 레코드가 틀린 게 됩니다.
    """
    bodies: dict[str, tuple[str, str] | None] = {}
    out: list[tuple[Claim, str]] = []
    for claim in claims:
        if claim.url not in bodies:
            got = get(claim.url)
            bodies[claim.url] = _readable(got) if got is not None else None
        body = bodies[claim.url]
        if body is None:
            continue
        probe = _flat(claim.probe)
        if not any(probe in form for form in body):
            out.append((claim, f"{claim.probe!r} 가 {claim.url} 에 없습니다"))
    return out


def _readable(text: str) -> tuple[str, str]:
    """본문을 두 모양으로. 글자 그대로와, 태그를 **지운** 것.

    문서 페이지는 한 문장을 태그로 잘라 둡니다 —
    `<span>(</span><span>0000</span><span>:</span>...`. 태그를 공백으로 바꾸면
    `( 0000 : 03 ...` 이 되어 원문과 안 맞습니다. 지워야 붙습니다.

    둘 다 보는 이유는 소스 파일에는 `<` 가 흔하기 때문입니다 — C 헤더의
    `#include <linux/nvme.h>` 를 태그로 보면 뒷부분이 통째로 사라집니다.
    """
    flat = _flat(text)
    if "<" not in text:
        return (flat, flat)
    return (flat, _flat(re.sub(r"<[^>]+>", "", text)))


def _flat(text: str) -> str:
    """공백을 한 칸으로 접습니다.

    C 소스는 탭으로 줄을 맞춥니다 — `NVME_SCT_MEDIA_ERROR\t\t= 0x200`.
    글자 그대로 찾으면 못 찾고, 그러면 **멀쩡한 근거를 사라졌다고** 말합니다.
    거짓 경보는 진짜 경보를 묻습니다.
    """
    return " ".join(text.split())


FILE = "grounds.yaml"


def from_pack(pack_dir) -> list[Claim]:
    """팩이 선언한 근거. 마스크와 수집 명령은 **팩 소유**라 팩이 적습니다.

    엔진은 "근거를 받아 글자가 있는지 본다"까지만 압니다. 무엇이 근거인지는
    분야마다 다릅니다 — GPU 팩은 NVIDIA 문서를, 리눅스 팩은 커널 소스를 봅니다.
    """
    import yaml

    path = pack_dir / FILE
    if not path.is_file():
        return []
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return [
        Claim(
            what=f"{pack_dir.name}: {g['what']}",
            url=g["url"],
            probe=g["probe"],
            why=g.get("why", ""),
        )
        for g in raw.get("grounds", [])
    ]
