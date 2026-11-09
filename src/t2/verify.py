"""레코드가 주장하는 것이 **원본에 실제로 있는지** 대조합니다.

수입과 판정 사이에 이게 빠져 있었습니다. 그래서 이런 것들이 조용히 지나갔습니다.

- 지표 이름이 DCGM의 **폐기 예정 별칭**이라 영영 안 걸림
- Xid 시그니처가 `): 8`이라 `): 80` 로그에 **오탐**
- 시그니처 형식을 기억으로 써서 문서 형식과 안 맞음

**양보다 정확도입니다.** 대조가 안 되면 레코드를 늘리지 않습니다.

여기도 판정 경로가 아닙니다. `--online`일 때만 네트워크를 씁니다.
"""

from __future__ import annotations

import re
import urllib.error
import urllib.request
from dataclasses import dataclass

from .models import IssueRecord, Signature

MIN_PROBE = 12
"""이보다 짧은 조각으로는 원본 대조를 하지 않습니다. 짧으면 아무 데나 걸립니다."""


@dataclass(frozen=True)
class Problem:
    record_id: str
    kind: str
    detail: str


def probe_of(sig: Signature) -> str:
    """마스크 자리를 뺀 **글자 그대로인 조각** 중 가장 긴 것."""
    return max(re.split(r"<[A-Z_]+>", sig.pattern), key=len).strip()


def overlapping(records: list[IssueRecord]) -> list[Problem]:
    """한 시그니처가 다른 시그니처의 **앞부분과 같으면** 오탐이 납니다.

    Xid 8의 `): 8,`과 Xid 80의 `): 80,`이 그랬습니다. 부분 문자열로 대조하므로
    짧은 쪽이 긴 쪽의 로그에 같이 걸립니다. 레코드가 늘수록 손으로는 못 찾습니다.
    """
    seen = [
        (r.id, sig.source, sig.pattern)
        for r in records
        for sig in (*r.signatures, *r.all_of)
    ]
    out: list[Problem] = []
    for rid, source, pattern in seen:
        for other_id, other_source, other in seen:
            if rid == other_id or source != other_source or pattern == other:
                continue
            if other.startswith(pattern):
                out.append(
                    Problem(rid, "겹침", f"{pattern!r} 가 {other_id} 의 {other!r} 에 같이 걸립니다")
                )
    return out


def unsourced(records: list[IssueRecord]) -> list[Problem]:
    """출처가 없는 레코드. **어디서 왔는지 말 못 하면 레코드가 아닙니다.**"""
    return [
        Problem(r.id, "출처 없음", "references가 비어 있습니다")
        for r in records
        if not r.references
    ]


def _get(url: str, timeout: int = 30) -> str | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310
            return r.read().decode("utf-8", "replace")
    except (urllib.error.URLError, ValueError, TimeoutError):
        return None


def unconfirmed(records: list[IssueRecord], get=_get) -> list[Problem]:
    """출처 URL을 열어서 **시그니처 글자가 거기 실제로 있는지** 봅니다.

    없으면 그 레코드는 "출처가 있다"고 말할 자격이 없습니다. 죽은 URL도 여기서 걸립니다.

    **표에서 만든 레코드는 건너뜁니다.** 시그니처가 표의 코드 칸과 문서의 메시지 형식을
    조합해 만든 것이라 어느 한 쪽에 글자 그대로 있지 않습니다. 그쪽은 `drifted()`가
    표를 다시 받아 대조합니다. 대조하는 대상이 다른 것이지 안 하는 게 아닙니다.
    """
    out: list[Problem] = []
    pages: dict[str, str | None] = {}

    for record in records:
        if record.source:
            continue  # 표에서 온 것 — drifted()가 봅니다
        probes = [p for p in (probe_of(s) for s in record.signatures) if len(p) >= MIN_PROBE]
        if not probes or not record.references:
            continue

        bodies: list[str] = []
        for ref in record.references:
            if ref.url not in pages:
                pages[ref.url] = get(ref.url)
            body = pages[ref.url]
            if body is None:
                out.append(Problem(record.id, "URL 죽음", ref.url))
            else:
                bodies.append(body)

        for probe in probes:
            if not any(probe in body for body in bodies):
                out.append(Problem(record.id, "원본에 없음", f"{probe!r} 를 출처에서 못 찾았습니다"))
    return out


def check(records: list[IssueRecord], get=None) -> list[Problem]:
    """오프라인 검사부터. `get`을 주면 원본 대조까지 합니다."""
    found = overlapping(records) + unsourced(records)
    if get is not None:
        found += unconfirmed(records, get)
    return found


def drifted(
    records: list[IssueRecord], masks=None, fetch_xid=None, fetch_dcgm=None
) -> list[Problem]:
    """표에서 만든 레코드가 **지금 표에도 있는지** 다시 받아 대조합니다.

    표는 갱신됩니다. 코드가 빠지거나 조치 분류가 바뀌면 우리 레코드가 낡은 것을
    말하게 됩니다. 사람이 안 보니까 **조용히** 낡습니다.
    """
    from .normalize import normalize

    out: list[Problem] = []
    tables: dict[str, set[str]] = {}

    def patterns(made):
        # 수입할 때 팩의 마스크를 적용했으므로 대조도 같은 모양으로 해야 합니다.
        return {normalize(s.pattern, masks or [], s.source) for r in made for s in r.signatures}

    if fetch_xid is not None:
        tables["NVIDIA Xid Catalog"] = patterns(fetch_xid())
    if fetch_dcgm is not None:
        tables["NVIDIA DCGM"] = patterns(fetch_dcgm())

    for record in records:
        if record.source not in tables:
            continue
        for sig in record.signatures:
            if sig.pattern not in tables[record.source]:
                out.append(
                    Problem(record.id, "표에서 사라짐", f"{sig.pattern!r} 가 지금 표에 없습니다")
                )
    return out
