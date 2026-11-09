"""osv.dev에서 레코드 초안을 받아옵니다.

**여기서만 네트워크를 씁니다.** 판정 경로(judge, scan, loader, models)는 네트워크도
LLM도 모릅니다. CI가 그걸 강제합니다 — 이 모듈은 그 경로에 들어가지 않습니다.

받아온 것은 전부 `draft`입니다. 가져왔다고 Known으로 올리지 않습니다.

그리고 **아무 소스나 받지 않습니다.** 소스마다 라이선스가 다르고, 상용 금지나
파생 금지가 섞여 있습니다(docs/sources.md). 허용 목록에 없으면 **거부가 기본**입니다.

**이 규칙은 "통째로 받아 그대로 저장"에만 적용됩니다.** 사람이 읽고 사실만 뽑아
우리 말로 쓰는 건 해당이 없습니다 — 사실에는 저작권이 없습니다. 둘을 안 가르면
없는 문제를 만듭니다.
"""

from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass

from .models import IssueRecord
from .osv import from_osv

API = "https://api.osv.dev/v1/query"

ALLOWED = {
    "GHSA": "CC-BY-4.0",  # GitHub Advisory Database
    "PYSEC": "CC-BY-4.0",
    "GO": "CC-BY-4.0",
    "PSF": "CC-BY-4.0",
    "OSV": "CC-BY-4.0",  # OSS-Fuzz
    "RUSTSEC": "CC0-1.0",
    "GSD": "CC0-1.0",
    "HSEC": "CC0-1.0",
    "RSEC": "Apache-2.0",
    "MAL": "Apache-2.0",  # OpenSSF Malicious Packages
    "BIT": "Apache-2.0",  # Bitnami
    "CURL": "MIT",
    "ALSA": "MIT",  # AlmaLinux
    "ALBA": "MIT",
    "RLSA": "BSD-3-Clause",  # Rocky
}

BLOCKED = {
    "CGA": "CC-BY-NC-ND 4.0 — 상용 금지, 파생 금지 (Chainguard/Wolfi)",
    "USN": "CC-BY-SA 4.0 — 파생물까지 같은 라이선스로 묶입니다 (Ubuntu)",
    "ASA": "CC-BY-SA 4.0 — 같은 이유 (Alpine)",
    "CVE": "라이선스 미확인 — D3에서 정합니다 (CVE 프로그램)",
    "DSA": "라이선스 미확인 (Debian)",
    "DLA": "라이선스 미확인 (Debian)",
}


@dataclass(frozen=True)
class Skipped:
    """안 받은 것과 그 이유. 조용히 버리지 않습니다."""

    id: str
    why: str


def license_of(osv_id: str) -> tuple[str | None, str]:
    """(라이선스, 이유). 라이선스가 None이면 받지 않습니다.

    모르는 접두어는 거부입니다. "아마 괜찮겠지"로 받으면 나중에 50건을 다시 훑습니다.
    """
    prefix = osv_id.split("-")[0].upper()
    if prefix in ALLOWED:
        return ALLOWED[prefix], f"{prefix} — {ALLOWED[prefix]}"
    if prefix in BLOCKED:
        return None, f"{prefix} — {BLOCKED[prefix]}"
    return None, f"{prefix} — 허용 목록에 없습니다. 라이선스를 확인하고 추가하세요"


def usable(record: IssueRecord) -> str | None:
    """판정에 쓸 수 있나. 못 쓰면 이유를 돌려줍니다.

    커널 CVE가 대표적입니다 — 영향 범위가 **커밋 해시**로 돼 있어서
    `uname -r` 값과 대조할 수가 없습니다. 받아놔도 영영 UNKNOWN입니다.
    """
    if not record.affected:
        return "영향 범위가 비어 있습니다"
    if all(a.scheme == "git" for a in record.affected):
        return "영향 범위가 커밋 해시라 설치된 버전과 대조할 수 없습니다"
    return None


def fetch(ecosystem: str, package: str, timeout: int = 60) -> list[dict]:
    """osv.dev에 묻습니다. 한 페이지만 받습니다 — 수천 건을 한 번에 들이지 않습니다."""
    body = json.dumps({"package": {"name": package, "ecosystem": ecosystem}}).encode()
    req = urllib.request.Request(
        API, data=body, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — 고정된 https 주소
        return json.loads(r.read()).get("vulns", [])


def ingest(ecosystem: str, package: str) -> tuple[list[IssueRecord], list[Skipped]]:
    """받아서 거르고 초안으로 돌려줍니다. (받은 것, 안 받은 것)"""
    taken: list[IssueRecord] = []
    skipped: list[Skipped] = []

    for raw in fetch(ecosystem, package):
        osv_id = raw.get("id", "?")
        licence, why = license_of(osv_id)
        if licence is None:
            skipped.append(Skipped(osv_id, why))
            continue

        record = from_osv(raw)
        if (unusable := usable(record)) is not None:
            skipped.append(Skipped(osv_id, unusable))
            continue
        taken.append(record)

    return taken, skipped
