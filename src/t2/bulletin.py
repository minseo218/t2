"""NVIDIA 보안 공지에서 **버전형** 레코드를 만듭니다.

지금까지 모은 표는 전부 "이 로그가 찍히면 이거다"입니다. 이건 다릅니다 —
**"이 버전에 이 결함이 있다"**입니다. 장애가 나기 전에 보는 쪽(`t2 scan`)이 쓰는 레코드고,
지금 그게 2건뿐이라 점검 모드가 비어 있습니다.

소스는 NVIDIA가 2026년 10월부터 GitHub에 내는 CSAF 공지입니다.

    https://github.com/NVIDIA/product-security

**색인(`CVE_index.md`)은 쓰지 않습니다.** 거기엔 플랫폼 칸이 없어서
`591.59` 같은 **윈도우 드라이버 번호**를 리눅스 `550.54.15`와 견주게 됩니다.
공지 본문(CSAF)에만 `Linux(R590)` 같은 아키텍처가 붙어 있습니다.

브랜치도 같이 봐야 합니다. `Linux(R535)`의 "prior to 535.247.01"은 **R535 안에서만**
뜻이 있습니다. 그래서 범위에 아래 경계를 넣습니다 — `>=535,<535.247.01`.
그러면 550 드라이버는 안 걸립니다. 커널에서 계열을 본 것과 같은 이유입니다.

여기도 판정 경로가 아닙니다. 네트워크는 수입할 때만 씁니다.
"""

from __future__ import annotations

import json
import re
import urllib.request

from .models import Affected, Axis, IssueRecord, Package, Reference, Severity, Status

REPO = "https://raw.githubusercontent.com/NVIDIA/product-security/main"
PAGE = "https://github.com/NVIDIA/product-security"

COMPONENT = "nvidia-driver"
PRODUCT = "Tesla"
"""데이터센터 GPU 드라이버. 서버에 깔리는 건 이것입니다."""

_LINUX_BRANCH = re.compile(r"^Linux\(R(\d+)\)$")
"""`Linux(R590)` 만 받습니다. `Linux(R580 vGPU 19)` 나 `Linux(Gaming)` 은 다른 제품입니다."""

_PRIOR_TO = re.compile(r"[Aa]ll driver versions prior to\s+([\d.]+)")

SEVERITY = {
    "CRITICAL": Severity.CRITICAL,
    "HIGH": Severity.HIGH,
    "MEDIUM": Severity.MEDIUM,
    "LOW": Severity.LOW,
}


def _get(url: str, timeout: int = 60) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 — 고정된 https 주소
        return r.read().decode("utf-8", "replace")


API = "https://api.github.com/repos/NVIDIA/product-security/contents"


def bulletins(year: int) -> list[str]:
    """그 해의 공지 번호. 디렉터리 이름이 곧 번호입니다."""
    listing = json.loads(_get(f"{API}/{year}"))
    return sorted(e["name"] for e in listing if e.get("type") == "dir" and e["name"].isdigit())


def fetch(year: int, bulletin: str) -> dict:
    return json.loads(_get(f"{REPO}/{year}/{bulletin}/{bulletin}.json"))


def fetch_year(year: int, pause: float = 0.4) -> list[IssueRecord]:
    """그 해 공지를 전부 받아 레코드로. 하나가 깨져도 나머지는 받습니다.

    공지가 수십 개라 조금씩 쉬면서 받습니다. 한꺼번에 치면 막힙니다.
    """
    import time

    out: list[IssueRecord] = []
    for number in bulletins(year):
        try:
            out += to_records(fetch(year, number), year, number)
        except Exception:  # noqa: BLE001, S112 — 공지 하나가 나머지를 막으면 안 됩니다
            continue
        time.sleep(pause)
    return out


def linux_products(csaf: dict) -> dict[str, tuple[str, str]]:
    """{product_id: (브랜치, 영향 버전)} — 리눅스 Tesla 행만."""
    found: dict[str, tuple[str, str]] = {}

    def walk(node: dict, arch: str | None = None, product: str | None = None) -> None:
        for branch in node.get("branches", []):
            kind, name = branch.get("category"), branch.get("name", "")
            here_arch = name if kind == "architecture" else arch
            here_product = name if kind == "product_name" else product
            entry = branch.get("product")
            if kind == "product_version" and entry and here_arch:
                # 이 공지에서는 분기 이름이 제품("Tesla")이고, product.name 이 버전 문구입니다.
                match = _LINUX_BRANCH.match(here_arch)
                prior = _PRIOR_TO.search(entry.get("name") or "")
                if match and prior and PRODUCT in name:
                    found[entry["product_id"]] = (match.group(1), prior.group(1))
            walk(branch, here_arch, here_product)

    walk(csaf.get("product_tree", {}))
    return found


def to_records(csaf: dict, year: int, bulletin: str) -> list[IssueRecord]:
    """공지 하나에서 CVE마다 레코드 하나. 브랜치가 여럿이면 범위가 여럿입니다.

    버전 축은 "하나라도 영향 범위 안이면" 이므로, 장비가 어느 브랜치를 쓰든 맞습니다.
    """
    products = linux_products(csaf)
    if not products:
        return []

    records: list[IssueRecord] = []
    for vuln in csaf.get("vulnerabilities", []):
        cve = vuln.get("cve")
        affected_ids = (vuln.get("product_status") or {}).get("known_affected", [])
        ranges = {products[pid] for pid in affected_ids if pid in products}
        if not cve or not ranges:
            continue

        worst = Severity.MEDIUM
        for score in vuln.get("scores", []):
            got = SEVERITY.get(((score.get("cvss_v3") or {}).get("baseSeverity") or "").upper())
            if got and got.rank < worst.rank:
                worst = got

        notes = [n.get("text", "") for n in vuln.get("notes", []) if n.get("category") == "summary"]
        records.append(
            IssueRecord(
                id=f"GPU-{cve}",
                title=f"{cve} — Tesla 드라이버 결함 (공지 {bulletin})",
                status=Status.VERIFIED,  # 버전도 심각도도 공지에서 그대로 왔습니다
                severity=worst,
                decided_by=(Axis.VERSION,),
                aliases=[cve],
                affected=[
                    # 아래 경계가 **브랜치**입니다. 없으면 550 드라이버가 R535 범위에 걸립니다.
                    Affected(
                        package=Package(name=COMPONENT),
                        versions=f">={branch},<{fixed}",
                        scheme="pep440",
                    )
                    for branch, fixed in sorted(ranges)
                ],
                details=(notes[0][:300] if notes else f"{cve}. 자세한 내용은 참조의 공지를 보세요."),
                workaround="드라이버를 공지가 말한 버전 이상으로 올립니다.",
                references=[
                    Reference(url=f"{PAGE}/tree/main/{year}/{bulletin}", type="ADVISORY"),
                    Reference(url=f"{REPO}/{year}/{bulletin}/{bulletin}.json", type="ADVISORY"),
                ],
                source="NVIDIA security bulletin",
                license="CVE Terms of Use (MITRE 저작권 표시 필요)",
            )
        )
    return records
