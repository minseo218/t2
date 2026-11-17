"""KB 레코드의 오프라인 일관성과 외부 근거 URL을 검증합니다.

판정 경로에서는 네트워크를 사용하지 않습니다. 외부 접속은 명시적으로
``t2 verify --online``을 실행했을 때만 일어납니다.
"""

from __future__ import annotations

import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .models import IssueRecord, Status

DCGM_FIELDS = "https://raw.githubusercontent.com/NVIDIA/DCGM/master/dcgmlib/dcgm_fields.h"
_RAW_VENDOR_CODE = re.compile(r"\b(?:DCGM_FR_|DCGM_ERROR_|WORKFLOW_)[A-Z0-9_]+\b")


@dataclass(frozen=True)
class Problem:
    record_id: str
    kind: str
    detail: str


@dataclass(frozen=True)
class Unreached:
    url: str
    detail: str


def overlapping(records: list[IssueRecord]) -> list[Problem]:
    """부분 문자열 판정에서 한 시그니처가 다른 시그니처를 삼키는지 찾습니다."""
    signatures = [
        (record.id, signature.source, signature.pattern)
        for record in records
        for signature in (*record.signatures, *record.all_of)
    ]
    found: list[Problem] = []
    seen: set[tuple[str, str, str]] = set()
    for record_id, source, pattern in signatures:
        for other_id, other_source, other in signatures:
            if record_id == other_id or source != other_source or pattern == other:
                continue
            if other.startswith(pattern):
                key = (record_id, other_id, pattern)
                if key not in seen:
                    seen.add(key)
                    found.append(
                        Problem(
                            record_id,
                            "시그니처 겹침",
                            f"{pattern!r}가 {other_id}의 {other!r}에도 걸립니다",
                        )
                    )
    return found


def offline(records: list[IssueRecord]) -> list[Problem]:
    """네트워크 없이 안전하게 확인할 수 있는 레코드 불변식을 검사합니다."""
    found = overlapping(records)
    for record in records:
        if not record.references:
            found.append(Problem(record.id, "근거 없음", "references가 비어 있습니다"))
        if record.status is Status.VERIFIED:
            if record.provenance is None:
                found.append(Problem(record.id, "출처 없음", "verified 레코드에 provenance가 없습니다"))
            if record.known_when is None:
                found.append(Problem(record.id, "판정 계약 없음", "known_when이 없습니다"))
        for where, value in (("조치", record.workaround), ("설명", record.details)):
            if value and (matched := _RAW_VENDOR_CODE.search(value)):
                found.append(
                    Problem(
                        record.id,
                        "원문 코드 노출",
                        f"{where}에 벤더 내부 코드 {matched.group(0)!r}가 남아 있습니다",
                    )
                )
    return found


def provenance_urls(records: list[IssueRecord]) -> dict[str, list[str]]:
    """같은 원본을 한 번만 확인할 수 있도록 URL별 레코드 ID를 모읍니다."""
    urls: dict[str, list[str]] = {}
    for record in records:
        if record.provenance and record.provenance.url:
            urls.setdefault(record.provenance.url, []).append(record.id)
    return urls


def _probe(url: str, timeout: int = 20) -> tuple[str, str | None]:
    request = urllib.request.Request(
        url,
        headers={"Range": "bytes=0-0", "User-Agent": "t2-kb-verifier/0.1"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            response.read(1)
    except urllib.error.HTTPError as exc:
        if exc.code in {404, 410}:
            return "gone", f"HTTP {exc.code}"
        return "unreached", f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return "unreached", " ".join(str(exc).split())[:160]
    return "ok", None


def _get_text(url: str, timeout: int = 30, max_bytes: int = 8 * 1024 * 1024) -> str | None:
    """온라인 검증용 원문을 받습니다. 실패는 레코드 오류로 바꾸지 않습니다."""
    request = urllib.request.Request(url, headers={"User-Agent": "t2-kb-verifier/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return response.read(max_bytes + 1)[:max_bytes].decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None


def _pack_dirs(packs_dir: Path | None) -> list[Path]:
    if packs_dir is None or not packs_dir.is_dir():
        return []
    return [path for path in sorted(packs_dir.iterdir()) if path.is_dir()]


def ungrounded(
    packs_dir: Path | None,
    get: Callable[[str], str | None],
) -> list[Problem]:
    """팩 수집 명령·마스크의 선언된 원문 글자가 여전히 존재하는지 봅니다."""
    from .claims import from_pack, unproven

    claims = [claim for pack in _pack_dirs(packs_dir) for claim in from_pack(pack)]
    return [
        Problem(claim.what, "근거가 사라짐", f"{detail} — {claim.why}".rstrip(" —"))
        for claim, detail in unproven(claims, get)
    ]


def unknown_metrics(
    records: list[IssueRecord], get: Callable[[str], str | None]
) -> list[Problem]:
    """판정에 쓰는 DCGM 지표가 공식 필드 헤더에 실제로 선언됐는지 봅니다."""
    wanted = sorted({metric.name for record in records for metric in record.metrics})
    if not wanted or (body := get(DCGM_FIELDS)) is None:
        return []
    found: list[Problem] = []
    for name in wanted:
        if name not in body:
            owner = next(record.id for record in records if any(m.name == name for m in record.metrics))
            found.append(Problem(owner, "없는 지표 이름", f"{name!r}가 DCGM 필드 목록에 없습니다"))
    return found


def online(
    records: list[IssueRecord],
    *,
    packs_dir: Path | None = None,
    extra_urls: tuple[str, ...] = (),
    workers: int = 8,
    get: Callable[[str], str | None] = _get_text,
) -> tuple[list[Problem], list[Unreached]]:
    """URL 생존, 수집 규칙의 원문, 공식 지표 이름을 함께 확인합니다.

    404/410만 레코드 오류로 취급합니다. 타임아웃, 429, 5xx 등 외부 장애는
    대조하지 못했다고 보고하되 CI 실패 원인으로 만들지 않습니다.
    """
    urls = provenance_urls(records)
    for url in extra_urls:
        urls.setdefault(url, ["engine"])
    problems: list[Problem] = []
    unreached: list[Unreached] = []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        results = dict(zip(urls, pool.map(_probe, urls)))
    for url, (status, detail) in results.items():
        if status == "gone":
            for record_id in urls[url]:
                problems.append(Problem(record_id, "근거 URL 사라짐", f"{url} — {detail}"))
        elif status == "unreached":
            unreached.append(Unreached(url, detail or "알 수 없는 외부 오류"))
    cache: dict[str, str | None] = {}

    def cached(url: str) -> str | None:
        if url not in cache:
            cache[url] = get(url)
        return cache[url]

    problems.extend(ungrounded(packs_dir, cached))
    problems.extend(unknown_metrics(records, cached))
    return problems, unreached
