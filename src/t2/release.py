"""드라이버 릴리즈 노트에서 레코드를 만듭니다.

**산문은 안 가져옵니다.** 릴리즈 노트의 "Fixed Issues"·"Known Issues" 는
줄마다 사람이 읽어야 증상인지 조치인지 압니다 — 그건 LLM 대기 목록에
그대로 둡니다(docs/sources.md §0-3).

가져오는 건 "Software Versions" 절 하나입니다. 거기만 **목록**이라 칸이
뜻을 정해 줍니다 —

    NVIDIA Data Center GPU Driver: 580.82.07 (Linux)
    Fabric Manager: 580.82.07
    CUDA Toolkit 13: 13.x
    NVFlash: 5.791

여기서 나오는 레코드는 하나입니다: **Fabric Manager 가 드라이버와 다를 때.**
NVIDIA 가 이렇게 적습니다 —

    "For NVIDIA GPU driver releases earlier than 620, the Fabric Manager
     package version must match the driver package version."
    (Fabric Manager User Guide)

릴리즈 노트는 그 말이 **실제로 그런지**를 판마다 확인해 줍니다. 그래서 둘 다
봅니다 — 가이드가 규칙을 말하고, 노트가 숫자를 줍니다.

FM 이 안 뜨면 NVSwitch 패브릭이 안 올라오고, 그러면 SXid 레코드 399건은
걸릴 기회조차 없습니다. 조용히 아무 일도 안 일어나는 쪽이라 더 나쁩니다.
"""

from __future__ import annotations

import html as H
import re
import urllib.request

from .models import Affected, Axis, IssueRecord, Package, Reference, Severity, Status

BASE = "https://docs.nvidia.com/datacenter/tesla/"
INDEX = f"{BASE}index.html"
GUIDE = "https://docs.nvidia.com/datacenter/tesla/fabric-manager-user-guide/"

DRIVER = "nvidia-driver"
FABRIC = "fabric-manager"

UNTIL = 620
"""이 판부터는 규칙이 없습니다. `RULE` 의 "earlier than 620" 그대로입니다."""

RULE = (
    f"For NVIDIA GPU driver releases earlier than {UNTIL}, the Fabric Manager "
    "package version must match the driver package version."
)
"""가이드 원문. `CLAIMS` 가 아직 거기 있는지 매번 봅니다."""

_LINK = re.compile(r'href="([^"]*tesla-release-notes-[^"]*?)/index\.html"')
_ITEM = re.compile(r"<li[^>]*>(.*?)</li>", re.S)
_PAIR = re.compile(r"([^:]{3,60}):\s*([0-9][0-9.]*)")

_LABELS = {
    "NVIDIA Data Center GPU Driver": DRIVER,
    "Fabric Manager": FABRIC,
}
"""노트가 쓰는 이름 → 우리 구성 요소 이름.

**모르는 이름은 버립니다.** `NVFlash` 나 `CUDA Toolkit 13` 은 우리가 수집하지
않습니다. 수집 안 하는 걸 레코드에 적으면 영영 "못 봤다" 가 나옵니다.
"""


def _get(url: str, timeout: int = 60) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 — 고정된 https 주소
        return r.read().decode("utf-8", "replace")


def releases(index_html: str) -> list[str]:
    """색인에 걸린 릴리즈 노트 주소(슬러그). 중복은 없앱니다."""
    return sorted(set(_LINK.findall(index_html)))


def version_of(slug: str) -> str | None:
    """`tesla-release-notes-580-82-07` → `580.82.07`.

    주소에 판이 들어 있습니다. 다만 **이걸 믿고 쓰지는 않습니다** — 확인용입니다.
    실제 숫자는 노트 본문에서 읽습니다.
    """
    got = re.search(r"tesla-release-notes-([0-9][0-9-]*)$", slug)
    if not got:
        return None
    return got.group(1).replace("-", ".")


def software(notes_html: str) -> dict[str, str]:
    """"Software Versions" 절: {구성 요소: 버전}. 모르는 이름은 버립니다."""
    at = notes_html.find('id="versions"')
    if at < 0:
        return {}
    out: dict[str, str] = {}
    for item in _ITEM.findall(notes_html[at : at + 4000]):
        text = " ".join(H.unescape(re.sub(r"<[^>]+>", " ", item)).split())
        got = _PAIR.match(text)
        if got and (name := _LABELS.get(got.group(1).strip())):
            out[name] = got.group(2).rstrip(".")
    return out


def fetch_index(url: str = INDEX) -> str:
    return _get(url)


def fetch_notes(slug: str, base: str = BASE) -> str:
    return _get(f"{base}{slug}/index.html")


def confirmed(pairs: list[dict[str, str]]) -> list[str]:
    """노트가 실제로 "FM = 드라이버" 였던 판들. 아니면 그 판은 안 셉니다.

    **규칙을 믿고 쓰지 않습니다.** 가이드가 그렇게 적혀 있어도, 숫자가 다른
    판이 하나라도 있으면 그건 다른 이야기입니다. 본 것만 셉니다.
    """
    return [
        one[DRIVER]
        for one in pairs
        if one.get(DRIVER) and one.get(FABRIC) and one[DRIVER] == one[FABRIC]
    ]


def to_records(pairs: list[dict[str, str]], guide: str = GUIDE) -> list[IssueRecord]:
    """레코드 **한 건**. 드라이버 판마다 찍지 않습니다.

    판마다 찍으면 134건이 되는데 장비 한 대는 그중 하나만 맞습니다. 그리고
    아직 안 나온 판은 영영 못 봅니다. "같아야 한다" 를 그대로 적습니다.
    """
    seen = confirmed(pairs)
    if not seen:
        # 노트에서 한 판도 확인을 못 했으면 레코드를 안 만듭니다.
        # 규칙만 보고 쓰면 그게 추론입니다.
        return []

    return [
        IssueRecord(
            id="GPU-FM-VERSION-MISMATCH",
            title="Fabric Manager 버전이 드라이버와 다릅니다",
            status=Status.VERIFIED,  # 규칙도 숫자도 문서에서 그대로 왔습니다
            # 조치는 패키지를 맞춰 깔고 서비스를 올리는 것입니다. 급한 정도는
            # **무엇을 해야 하는가**로 매기므로 리셋·재부팅보다 아래입니다.
            severity=Severity.MEDIUM,
            decided_by=(Axis.VERSION,),
            affected_all=[
                Affected(package=Package(name=FABRIC), differs_from=DRIVER),
                # 가이드 문장의 앞 절 "earlier than 620" 입니다. 빠져 있어서 620 이후
                # 드라이버에서도 판이 다르면 걸렸습니다(12/20, 골든셋 만들다 봄).
                Affected(package=Package(name=DRIVER), versions=f"<{UNTIL}"),
            ],
            details=(
                "Fabric Manager 는 드라이버와 **같은 판**이어야 합니다. "
                "다르면 FM 서비스가 뜨다가 중단되고, NVSwitch 패브릭이 안 올라옵니다. "
                "멀티 GPU 작업이 통신을 못 하는데 로그에는 SXid 하나 안 남습니다 — "
                f"FM 이 아예 안 떴기 때문입니다. 릴리즈 노트에서 {len(seen)}개 판이 "
                "둘을 같은 번호로 내는 것을 확인했습니다 "
                f"({', '.join(seen[:3])}{' 외' if len(seen) > 3 else ''})."
            ),
            workaround=(
                "FM 패키지를 드라이버와 같은 판으로 맞춰 깔고 "
                "nvidia-fabricmanager 를 다시 올립니다."
            ),
            vendor={"Fabric Manager User Guide": RULE},
            references=[
                Reference(url=guide, type="ADVISORY"),
                Reference(url=INDEX, type="ADVISORY"),
            ],
            source="NVIDIA driver release notes",
        )
    ]


# --- 이 상수들이 어디서 왔는지 -------------------------------------------

from .claims import Claim  # noqa: E402

CLAIMS = (
    Claim(
        what="FM·드라이버 버전 일치 규칙",
        url=GUIDE,
        probe="Fabric Manager package version must match the driver package version",
        why="이 레코드 전체가 이 한 문장입니다. 문장이 바뀌면 레코드도 바뀌어야 합니다",
    ),
)
