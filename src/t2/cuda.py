"""CUDA 툴킷이 요구하는 **최소 드라이버 버전**.

지금까지의 레코드는 전부 "구성 요소 하나"를 봅니다 — 이 드라이버에 결함이 있다,
이 로그가 찍혔다. 이건 다릅니다. **둘이 맞물려야** 문제입니다. CUDA 만 보거나
드라이버만 봐서는 아무 말도 못 합니다.

    CUDA 12.x 인데 드라이버가 525 미만  →  CUDA 가 안 돕니다

출처는 CUDA 툴킷 릴리즈노트의 표입니다.

    https://docs.nvidia.com/cuda/cuda-toolkit-release-notes/index.html
    Table 3  CUDA Toolkit and Minimum Required Driver Version ...
             | CTK Version | Min     | Max  |
             | 13.x        | >= 580  | N/A  |
             | 12.x        | >= 525  | < 580 |

**Min 칸만 씁니다.** "12.x 에 드라이버 525 미만"은 해석의 여지가 없습니다 —
CUDA 가 안 돕니다. Max 는 다릅니다. 그 표는 *마이너 버전 호환*이 유지되는
구간을 말하는 것이지, 그 위 드라이버에서 못 돈다는 말이 아닙니다. 모르는 것을
문제라고 적지 않습니다.

여기도 판정 경로가 아닙니다. 네트워크는 수입할 때만 씁니다.
"""

from __future__ import annotations

import html
import re
import urllib.request

from .models import Affected, Axis, IssueRecord, Package, Reference, Severity, Status

PAGE = "https://docs.nvidia.com/cuda/cuda-toolkit-release-notes/index.html"
CAPTION = "Minimum Required Driver Version"

COMPONENT = "cuda"
DRIVER = "nvidia-driver"

_ROW = re.compile(r"<tr.*?</tr>", re.S)
_CELL = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.S)
_CTK = re.compile(r"^(\d+)\.x$")
_MIN = re.compile(r">=\s*(\d+)")


def _text(raw: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", raw)).split())


def fetch(url: str = PAGE, timeout: int = 60) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 — 고정된 https 주소
        return r.read().decode("utf-8", "replace")


def rows(page: str) -> list[tuple[str, str]]:
    """표에서 (CTK 메이저, 최소 드라이버 메이저). 그 표가 없으면 빈 목록."""
    for table in re.findall(r"<table.*?</table>", page, re.S):
        caption = re.search(r"<caption[^>]*>(.*?)</caption>", table, re.S)
        if not caption or CAPTION not in _text(caption.group(1)):
            continue
        out: list[tuple[str, str]] = []
        for row in _ROW.findall(table):
            cells = [_text(c) for c in _CELL.findall(row)]
            if len(cells) < 2:
                continue
            ctk = _CTK.match(cells[0])
            least = _MIN.search(cells[1])
            if ctk and least:
                out.append((ctk.group(1), least.group(1)))
        return out
    return []


def to_records(page: str, reference: str = PAGE) -> list[IssueRecord]:
    """표 한 줄을 레코드 한 건으로.

    **둘 다 맞아야** 걸립니다(`affected_all`). CUDA 만 맞으면 멀쩡한 장비이고,
    드라이버만 낮으면 그 CUDA 를 안 쓰는 장비입니다.
    """
    records: list[IssueRecord] = []
    for major, least in rows(page):
        records.append(
            IssueRecord(
                id=f"GPU-CUDA-{major}X-DRIVER",
                title=f"CUDA {major}.x 에 드라이버 {least} 미만",
                status=Status.VERIFIED,  # 표를 옮긴 것뿐입니다. 추론 0
                severity=Severity.HIGH,  # CUDA 가 안 돕니다. 올려야 풀립니다
                decided_by=(Axis.VERSION,),
                affected_all=[
                    Affected(
                        package=Package(name=COMPONENT),
                        versions=f">={major}.0,<{int(major) + 1}.0",
                        scheme="pep440",
                    ),
                    Affected(
                        package=Package(name=DRIVER),
                        versions=f"<{least}",
                        scheme="pep440",
                    ),
                ],
                details=(
                    f"CUDA 툴킷 릴리즈노트가 CUDA {major}.x 에 드라이버 {least} 이상을 요구합니다. "
                    "낮으면 CUDA 가 돌지 않습니다. 표의 Min 칸입니다."
                ),
                workaround=f"드라이버를 {least} 이상으로 올립니다.",
                references=[Reference(url=reference, type="ADVISORY")],
                source="NVIDIA CUDA release notes",
            )
        )
    return records


from .claims import Claim  # noqa: E402

CLAIMS = (
    Claim(
        what="cuda 표 제목",
        url=PAGE,
        probe=CAPTION,
        why="이 제목으로 표를 찾습니다. 바뀌면 레코드가 통째로 안 만들어집니다",
    ),
    Claim(
        what="cuda 표의 Min 칸",
        url=PAGE,
        probe="Driver Range for Minor Version Compatibility",
        why="Min 만 씁니다. Max 는 마이너 호환 구간이지 못 돈다는 말이 아닙니다",
    ),
)
