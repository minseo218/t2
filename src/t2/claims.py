"""팩 수집 규칙에 사용한 상수와 명령의 원문 근거를 대조합니다."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import yaml


@dataclass(frozen=True)
class Claim:
    """팩이 사용하는 상수 또는 명령 한 개와 그 근거."""

    what: str
    url: str
    probe: str
    why: str = ""


def _flat(text: str) -> str:
    return " ".join(text.split())


def _readable(text: str) -> tuple[str, str]:
    flat = _flat(text)
    if "<" not in text:
        return flat, flat
    return flat, _flat(re.sub(r"<[^>]+>", "", text))


def unproven(
    claims: list[Claim], get: Callable[[str], str | None]
) -> list[tuple[Claim, str]]:
    """원문은 받았지만 선언한 글자를 더는 찾을 수 없는 근거를 반환합니다."""
    bodies: dict[str, tuple[str, str] | None] = {}
    found: list[tuple[Claim, str]] = []
    for claim in claims:
        if claim.url not in bodies:
            body = get(claim.url)
            bodies[claim.url] = _readable(body) if body is not None else None
        body = bodies[claim.url]
        if body is not None and not any(_flat(claim.probe) in form for form in body):
            found.append((claim, f"{claim.probe!r}가 {claim.url}에 없습니다"))
    return found


def from_pack(pack_dir: Path) -> list[Claim]:
    """팩의 ``grounds.yaml``을 현재 레코드 스키마와 독립적으로 읽습니다."""
    path = pack_dir / "grounds.yaml"
    if not path.is_file():
        return []
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return [
        Claim(
            what=f"{pack_dir.name}: {item['what']}",
            url=item["url"],
            probe=item["probe"],
            why=item.get("why", ""),
        )
        for item in raw.get("grounds", [])
    ]
