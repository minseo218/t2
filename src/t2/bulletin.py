"""NVIDIA 보안 공지에서 **버전형** 레코드를 만듭니다.

지금까지 모은 표는 전부 "이 로그가 찍히면 이거다"입니다. 이건 다릅니다 —
**"이 버전에 이 결함이 있다"**입니다. 장애가 나기 전에 보는 쪽(`t2 scan`)이 쓰는 레코드고,
지금 그게 2건뿐이라 점검 모드가 비어 있습니다.

소스는 NVIDIA가 GitHub에 내는 CSAF 공지입니다. 2022년치부터 있습니다.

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
import os
import re
import urllib.request
from dataclasses import dataclass, replace

from .models import Affected, Axis, IssueRecord, Package, Reference, Severity, Status

REPO = "https://raw.githubusercontent.com/NVIDIA/product-security/main"
PAGE = "https://github.com/NVIDIA/product-security"

COMPONENT = "nvidia-driver"
PRODUCT = "Tesla"
"""데이터센터 GPU 드라이버. 서버에 깔리는 건 이것입니다."""


@dataclass(frozen=True)
class Product:
    """공지에서 받을 제품 하나.

    공지에는 제품이 153종 있습니다 — Jetson, BlueField, Triton, NeMo까지 전부
    한 저장소에 들어옵니다. 서버 GPU 팩이 쓸 것만 적습니다.
    """

    name: str  # CSAF의 product_name 그대로
    component: str  # 우리 레코드의 구성 요소 이름 (components.yaml과 같아야 합니다)
    label: str  # 레코드 제목에 쓸 말
    branched: bool = False
    """브랜치별로 번호가 따로 도는가.

    드라이버만 그렇습니다. `Linux(R535)`의 "prior to 535.247.01"은 R535 안에서만
    뜻이 있어서 아래 경계가 필요합니다. CUDA는 한 줄기라 필요 없습니다.
    """


RTX = "nvidia-driver-rtx"
"""RTX·Quadro 전문가용 드라이버. **Tesla와 같은 칸에 넣으면 안 됩니다.**

번호가 다릅니다. 같은 공지·같은 브랜치에서 2건을 확인했습니다 —
2022/5353 Linux(R510)은 Tesla 510.73.08 / RTX 510.73.05,
2025/5614 Linux(R570)은 Tesla 570.86.15 / RTX 570.86.16.
합치면 570.86.15 장비가 RTX 범위 `<570.86.16` 에 걸려 오탐이 납니다.
"""

PRODUCTS = (
    Product("Tesla", COMPONENT, "Tesla 드라이버", branched=True),
    # RTX 는 공지마다 표기가 다릅니다. 네 가지 다 받습니다.
    Product("NVIDIA RTX, Quadro, NVS", RTX, "RTX·Quadro 드라이버", branched=True),
    Product("NVIDIA RTX/Quadro, NVS", RTX, "RTX·Quadro 드라이버", branched=True),
    Product("NVIDIA RTX/ Quadro, NVS", RTX, "RTX·Quadro 드라이버", branched=True),
    Product("NVIDIA RTX PRO, RTX, Quadro", RTX, "RTX·Quadro 드라이버", branched=True),
    Product("GeForce, NVIDIA RTX/Quadro, NVS", RTX, "RTX·Quadro 드라이버", branched=True),
    Product("NVIDIA CUDA Toolkit", "cuda", "CUDA 툴킷"),
    Product("CUDA Toolkit", "cuda", "CUDA 툴킷"),
    Product("DCGM", "dcgm", "DCGM"),
    Product("DCGM Exporter", "dcgm-exporter", "DCGM Exporter"),
)
"""**모델별 공지는 여기 없습니다.** `HGX & DGX B300`, `GB200`, `GB300`, `DGX A100`
같은 제품이 실제로 있지만 버전이 VBIOS·HMC·BMC·SBIOS, 즉 **펌웨어**입니다.
수집기가 펌웨어 버전을 안 읽으므로 레코드를 만들어도 영원히 UNKNOWN입니다.
안 걸리는 레코드를 쌓는 것은 양이지 정확도가 아닙니다 → docs/sources.md"""

BY_NAME = {p.name: p for p in PRODUCTS}

_LINUX_BRANCH = re.compile(r"^Linux\(R(\d+)\)$")
"""`Linux(R590)` 만 받습니다. `Linux(R580 vGPU 19)` 나 `Linux(Gaming)` 은 다른 제품입니다."""

_ANY_PLATFORM = re.compile(r"^All\b")
"""`All`, `All platforms`, `All(4.5)`. 브랜치 없는 제품이 쓰는 표기입니다."""

_HAS_LINUX = re.compile(r"(?<![0-9A-Za-z])Linux(?![0-9A-Za-z])")
"""`Windows, Linux` 처럼 묶여 있어도 리눅스가 들어 있으면 받습니다."""

_V = r"(\d+(?:\.\d+)+)"
"""점이 하나는 있어야 버전입니다. `12.6U1`, `12.9 Update 1` 은 여기 안 걸립니다 —
`U1`을 `.1`로 읽는 순간 그게 추론입니다."""

_FORMS: tuple[tuple[re.Pattern[str], bool], ...] = (
    # (식, 위쪽 경계를 포함하는가)
    (re.compile(rf"^All drivers? versions? prior to\s+{_V}$"), False),
    (re.compile(rf"^All versions prior to and including\s+(?:CUDA Toolkit\s+)?v?{_V}$"), True),
    (re.compile(rf"^All versions prior to\s+(?:CUDA Toolkit\s+)?v?{_V}$"), False),
    (re.compile(rf"^All versions up to and including\s+(?:CUDA Toolkit\s+)?v?{_V}$"), True),
    (re.compile(rf"^All versions up to\s+(?:CUDA Toolkit\s+)?v?{_V}$"), False),
)
"""받는 표기는 이것뿐입니다. **`"0 to 13.4.1"` 같은 `A to B` 형식은 안 받습니다** —
공지 하나 안에서 뜻이 갈립니다. DCGM은 `0.0 to 4.5.2`인데 고침이 `4.5.3`이라
위쪽 경계를 포함하는 뜻인데, 같은 공지의 DCGM Exporter는 `0.0 to 4.8.2`인데
고침도 `4.8.2`입니다. 한쪽을 고르면 다른 쪽이 틀립니다.

`driver`/`drivers`, `version`/`versions` 를 다 받는 건 관대해서가 아니라 공지에 오타가
있기 때문입니다 — `All driver version prior to 570.172.08`(2025/5670),
`All drivers versions prior to 470.103.01`(2022/5312). 복수형만 받던 때는
이 세 줄이 **아무 말 없이 빠졌습니다.**

`"up to X"`(including 없음)를 **미포함**으로 읽는 근거도 문서에 있습니다:
`All versions up to CUDA Toolkit 12.8`의 고침이 `CUDA Toolkit 12.8`입니다.
기억이 아니라 같은 공지가 말해 줍니다. `_contradicts`가 이걸 건건이 다시 봅니다.
"""

_FIXED = re.compile(rf"^(?:CUDA Toolkit\s+)?v?{_V}$")
"""고침 버전은 **통째로 버전일 때만** 읽습니다. `12.6U1`을 `12.6`으로 자르면
고침이 영향 범위 안에 있다고 잘못 읽고 멀쩡한 레코드를 버립니다."""

SEVERITY = {
    "CRITICAL": Severity.CRITICAL,
    "HIGH": Severity.HIGH,
    "MEDIUM": Severity.MEDIUM,
    "LOW": Severity.LOW,
}


def _get(url: str, timeout: int = 60) -> str:
    # 공지 **목록**은 GitHub API 라 비인증이면 시간당 60회입니다. 매일 도는
    # 배치는 그 한도를 다른 것과 나눠 쓰다 조용히 실패합니다. 토큰이 있으면
    # 5000회가 되므로, 있으면 씁니다. 없으면 지금처럼 돕니다.
    request = urllib.request.Request(url)  # noqa: S310 — 고정된 https 주소
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token and url.startswith(API):
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=timeout) as r:  # noqa: S310
        return r.read().decode("utf-8", "replace")


API = "https://api.github.com/repos/NVIDIA/product-security/contents"


def bulletins(year: int, api: str = API) -> list[str]:
    """그 해의 공지 번호. 디렉터리 이름이 곧 번호입니다."""
    listing = json.loads(_get(f"{api}/{year}"))
    return sorted(e["name"] for e in listing if e.get("type") == "dir" and e["name"].isdigit())


def fetch(year: int, bulletin: str, repo: str = REPO) -> dict:
    return json.loads(_get(f"{repo}/{year}/{bulletin}/{bulletin}.json"))


def fetch_year(
    year: int, pause: float = 0.4, api: str = API, repo: str = REPO
) -> tuple[list[IssueRecord], list[str]]:
    """그 해 공지를 전부 받아 (레코드, 못 읽은 것). 하나가 깨져도 나머지는 받습니다.

    공지가 수십 개라 조금씩 쉬면서 받습니다. 한꺼번에 치면 막힙니다.

    주소는 **팩이 줄 수 있습니다.** 기본값은 NVIDIA 저장소입니다 — 폐쇄망
    거울을 쓰려면 주소가 코드 밖에 있어야 합니다.

    **못 읽은 것을 같이 돌려줍니다.** 버전 표기를 모른다고 조용히 버리면
    공지 한 건이 통째로 사라진 걸 아무도 모릅니다.
    """
    import time

    out: list[IssueRecord] = []
    missed: list[str] = []
    for number in bulletins(year, api):
        try:
            doc = fetch(year, number, repo)
            out += to_records(doc, year, number)
            missed += [f"{year}/{number} {why}" for why in unreadable(doc)]
        except Exception:  # noqa: BLE001, S112 — 공지 하나가 나머지를 막으면 안 됩니다
            continue
        time.sleep(pause)
    return out, missed


def bound(text: str) -> tuple[str, bool] | None:
    """영향 버전 문구 → (위쪽 경계, 포함 여부). 못 읽으면 None.

    **추측하지 않습니다.** 모르는 표기는 None이고, 부르는 쪽이 그걸 보고합니다.
    조용히 버리면 공지 한 건이 통째로 사라진 걸 아무도 모릅니다.
    """
    clean = " ".join((text or "").split())
    for form, inclusive in _FORMS:
        hit = form.match(clean)
        if hit:
            return hit.group(1), inclusive
    return None


def _as_version(text: str) -> str | None:
    hit = _FIXED.match(" ".join((text or "").split()))
    return hit.group(1) if hit else None


def _spec(branch: str | None, upper: str, inclusive: bool) -> str:
    """버전 범위 식. 아래 경계가 **브랜치**입니다.

    없으면 550 드라이버가 R535 범위에 걸립니다. CUDA는 한 줄기라 없습니다.
    """
    return (f">={branch}," if branch else "") + f"{'<=' if inclusive else '<'}{upper}"


def _contradicts(branch: str | None, upper: str, inclusive: bool, fixes: list[str]) -> str | None:
    """고침 버전이 영향 범위 **안에** 있으면 우리가 범위를 잘못 읽은 것입니다.

    고쳐 놓은 버전이 아직 영향받는다는 말은 공지가 할 리 없습니다. 그러니
    둘 중 하나가 틀렸고, 어느 쪽인지 모를 때 레코드를 내보내면 안 됩니다.

    **브랜치 경계를 꼭 넣고 비교합니다.** 공지 하나에 브랜치가 여럿이면 고침도
    여럿입니다. 경계 없이 보면 R580의 고침 `580.178.04`가 R595 범위 `<595.91.07`
    안에 들어가서, 멀쩡한 R595 범위를 모순이라고 지웁니다.
    """
    from .models import VersionMatch
    from .versions import version_state

    spec = _spec(branch, upper, inclusive)
    for raw in fixes:
        got = _as_version(raw)
        if not got:
            continue  # 통째로 버전이 아니면 모릅니다. 모르는 걸로 레코드를 버리지 않습니다
        if version_state(got, spec, "pep440") is VersionMatch.AFFECTED:
            return f"고침 {got}이(가) 영향 범위({spec}) 안에 있습니다"
    return None


def linux_products(csaf: dict) -> dict[str, tuple[Product, str | None, str, bool]]:
    """{product_id: (제품, 브랜치, 위쪽 경계, 경계 포함)} — 리눅스에서 도는 것만."""
    found: dict[str, tuple[Product, str | None, str, bool]] = {}

    def walk(node: dict, arch: str | None = None) -> None:
        for branch in node.get("branches", []):
            kind, name = branch.get("category"), branch.get("name", "")
            here_arch = name if kind == "architecture" else arch
            entry = branch.get("product")
            if kind == "product_version" and entry and here_arch:
                # 이 공지에서는 분기 이름이 제품("Tesla")이고, product.name 이 버전 문구입니다.
                product = BY_NAME.get(name)
                read = bound(entry.get("name") or "")
                if product and read:
                    upper, inclusive = read
                    if product.branched:
                        hit = _LINUX_BRANCH.match(here_arch)
                        if hit:
                            found[entry["product_id"]] = (product, hit.group(1), upper, inclusive)
                    elif _ANY_PLATFORM.match(here_arch) or _HAS_LINUX.search(here_arch):
                        found[entry["product_id"]] = (product, None, upper, inclusive)
            walk(branch, here_arch)

    walk(csaf.get("product_tree", {}))
    return found


def _in_scope(product: Product, arch: str) -> bool:
    """이 플랫폼이 우리가 보는 범위인가. 윈도우 전용은 아닙니다."""
    if product.branched:
        return bool(_LINUX_BRANCH.match(arch or ""))
    return bool(_ANY_PLATFORM.match(arch or "") or _HAS_LINUX.search(arch or ""))


def unreadable(csaf: dict) -> list[str]:
    """받기로 한 제품인데 **버전 표기를 못 읽은** 항목. 조용히 사라지지 않게 합니다.

    `known_affected`에 실제로 들어간 것만 셉니다. `fixed` 쪽 버전은 애초에 안 읽고,
    윈도우 플랫폼은 받기로 한 적이 없습니다. 둘을 같이 보고하면 진짜 빠진 것이 묻힙니다.
    """
    affected: set[str] = set()
    for vuln in csaf.get("vulnerabilities", []):
        affected |= set((vuln.get("product_status") or {}).get("known_affected", []))

    out: list[str] = []

    def walk(node: dict, arch: str | None = None) -> None:
        for branch in node.get("branches", []):
            kind, name = branch.get("category"), branch.get("name", "")
            here_arch = name if kind == "architecture" else arch
            entry = branch.get("product")
            if kind == "product_version" and entry and entry.get("product_id") in affected:
                product = BY_NAME.get(name)
                raw = " ".join((entry.get("name") or "").split())
                if product and _in_scope(product, here_arch or "") and not bound(raw):
                    out.append(f"{name} [{here_arch}] {raw}")
            walk(branch, here_arch)

    walk(csaf.get("product_tree", {}))
    return out


def _fix_versions(csaf: dict, status: dict) -> list[str]:
    """이 취약점이 고쳐졌다고 적힌 버전 문구들."""
    names: dict[str, str] = {}

    def walk(node: dict) -> None:
        for branch in node.get("branches", []):
            entry = branch.get("product")
            if entry:
                names[entry["product_id"]] = entry.get("name") or ""
            walk(branch)

    walk(csaf.get("product_tree", {}))
    ids = [*status.get("fixed", []), *status.get("first_fixed", [])]
    return [names[pid] for pid in ids if pid in names]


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
        status = vuln.get("product_status") or {}
        affected_ids = status.get("known_affected", [])
        fixes = _fix_versions(csaf, status)
        ranges = {products[pid] for pid in affected_ids if pid in products}
        ranges = {r for r in ranges if not _contradicts(r[1], r[2], r[3], fixes)}
        if not cve or not ranges:
            continue

        # 공지가 등급을 말하면 **그대로** 씁니다. 여럿이면 제일 높은 것.
        # 기본값에서 시작해 "더 높은 것만" 받으면 LOW가 영영 안 들어옵니다 —
        # 공지에 LOW가 42건 있는데 전부 보통으로 올라가 있었습니다. 우리가 올린 것입니다.
        graded = [
            got
            for score in vuln.get("scores", [])
            if (got := SEVERITY.get(((score.get("cvss_v3") or {}).get("baseSeverity") or "").upper()))
        ]
        worst = min(graded, key=lambda s: s.rank) if graded else Severity.MEDIUM

        notes = [n.get("text", "") for n in vuln.get("notes", []) if n.get("category") == "summary"]
        labels = sorted({p.label for p, _, _, _ in ranges})
        records.append(
            IssueRecord(
                id=f"GPU-{cve}",
                title=f"{cve} — {', '.join(labels)} 결함 (공지 {bulletin})",
                status=Status.VERIFIED,  # 버전도 심각도도 공지에서 그대로 왔습니다
                severity=worst,
                decided_by=(Axis.VERSION,),
                aliases=[cve],
                affected=[
                    # 드라이버는 아래 경계가 **브랜치**입니다.
                    # 없으면 550 드라이버가 R535 범위에 걸립니다. CUDA는 한 줄기라 없습니다.
                    Affected(
                        package=Package(name=product.component),
                        versions=_spec(branch, upper, inclusive),
                        scheme="pep440",
                        # RTX 드라이버는 Tesla 드라이버 **대신** 깔립니다.
                        alternative_to=COMPONENT if product.component == RTX else None,
                    )
                    for product, branch, upper, inclusive in sorted(
                        ranges, key=lambda r: (r[0].component, r[1] or "", r[2])
                    )
                ],
                # **자르지 않습니다.** 300자에서 끊으면 영향 범위나 조건을 말하는
                # 뒷문장이 사라지는데, 읽는 사람은 그게 전부인 줄 압니다.
                details=(notes[0] if notes else f"{cve}. 자세한 내용은 참조의 공지를 보세요."),
                workaround=f"{', '.join(labels)} 버전을 공지가 말한 것 이상으로 올립니다.",
                references=[
                    Reference(url=f"{PAGE}/tree/main/{year}/{bulletin}", type="ADVISORY"),
                    Reference(url=f"{REPO}/{year}/{bulletin}/{bulletin}.json", type="ADVISORY"),
                ],
                source="NVIDIA security bulletin",
                license="CVE Terms of Use (MITRE 저작권 표시 필요)",
            )
        )
    return records


LABELS = {p.component: p.label for p in PRODUCTS}
"""구성 요소 → 제목에 쓸 말. 합칠 때 제목을 **다시 만듭니다.**"""


def merge(records: list[IssueRecord]) -> list[IssueRecord]:
    """같은 CVE 가 여러 공지에 나오면 **한 레코드로 합칩니다.**

    11/11에 CVE-2022-42265 에서 드러났습니다. 2022/5415 는 R515(515.86.01에서
    고침), 2024/5520 은 R470(470.239.06에서 고침) 으로 같은 결함을 따로 냈습니다.
    레코드 id 는 CVE 하나라 **나중 것이 먼저 것을 덮어썼습니다.** 팩에는 R470
    범위만 남아서, 515.65.01 장비는 아무 말도 못 들었습니다.

    범위는 OR 라 둘을 **그냥 이어 붙이면** 맞습니다 — 한 공지 안에서 브랜치가
    여럿일 때 이미 그 모양입니다. 등급은 높은 쪽을 따릅니다.
    """
    order: list[str] = []
    groups: dict[str, list[IssueRecord]] = {}
    for record in records:
        if record.id not in groups:
            order.append(record.id)
            groups[record.id] = []
        groups[record.id].append(record)

    out: list[IssueRecord] = []
    for rid in order:
        group = groups[rid]
        if len(group) == 1:
            out.append(group[0])
            continue

        seen: set[tuple] = set()
        affected: list[Affected] = []
        for one in group:
            for a in one.affected:
                key = (a.package.name, a.versions, a.scheme, a.alternative_to)
                if key not in seen:
                    seen.add(key)
                    affected.append(a)
        affected.sort(key=lambda a: (a.package.name, a.versions))

        urls: list[Reference] = []
        known: set[str] = set()
        for one in group:
            for ref in one.references:
                if ref.url not in known:
                    known.add(ref.url)
                    urls.append(ref)

        # 제목은 **다시 만듭니다.** 공지마다 제품이 달라서 한쪽 제목만 쓰면
        # 다른 쪽 제품이 제목에서 사라집니다.
        cve = group[0].aliases[0] if group[0].aliases else rid
        labels = sorted({LABELS[a.package.name] for a in affected if a.package.name in LABELS})
        numbers = sorted({n for one in group if (n := _bulletin_of(one))})
        worst = min((one.severity for one in group), key=lambda s: s.rank)

        out.append(
            replace(
                group[0],
                title=f"{cve} — {', '.join(labels)} 결함 (공지 {', '.join(numbers)})",
                severity=worst,
                affected=affected,
                references=urls,
                workaround=f"{', '.join(labels)} 버전을 공지가 말한 것 이상으로 올립니다.",
            )
        )
    return out


def _bulletin_of(record: IssueRecord) -> str | None:
    """레코드가 어느 공지에서 왔는지. 참조 URL 끝이 공지 번호입니다."""
    for ref in record.references:
        if (got := re.search(r"/tree/main/\d{4}/(\d+)$", ref.url)) is not None:
            return got.group(1)
    return None


# --- 이 상수들이 어디서 왔는지 -------------------------------------------
#
# 공지는 해마다 파일이 달라서 한 URL 을 못 박습니다. 대신 읽는 **표기**가
# 아직 쓰이는지를 `unreadable()` 이 매번 보고합니다 — 못 읽은 것은 이유와
# 같이 나옵니다. 여기 적는 건 플랫폼 표기 하나입니다.

from .claims import Claim  # noqa: E402

SAMPLE = f"{REPO}/2026/5861/5861.json"

CLAIMS = (
    Claim(
        what="bulletin 리눅스 브랜치 표기",
        url=SAMPLE,
        probe="Linux(R580)",
        why="색인(md)에는 플랫폼이 없습니다. 공지 본문에만 이 표기가 있습니다",
    ),
)
