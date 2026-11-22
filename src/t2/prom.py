"""모니터링이 내놓은 지표 글을 읽습니다 — dcgm-exporter 같은 것.

**우리가 장비를 긁는 게 아닙니다.** 이미 돌고 있는 수집기가 내놓은 것을 읽습니다 —
받든(`POST /metrics`), 우리가 그 수집기를 읽으러 가든(`t2 serve --scrape`) 똑같이
exporter 가 내놓은 글입니다. 그래서 값에 라벨이 같이 옵니다 — 어느 카드인지, 어느 모델인지. GPU 가 여덟 장
꽂힌 서버에서 "ECC 오류 2건"만으로는 아무것도 못 합니다.

형식은 **dcgm-exporter 소스 주석**에서 가져왔습니다. 기억이 아닙니다.

    internal/pkg/rendermetrics/render_metrics.go
        # HELP FIELD_ID HELP_MSG
        # TYPE FIELD_ID PROM_TYPE
        FIELD_ID{gpu="GPU_INDEX_0",UUID="GPU_UUID", attr...} VALUE

라벨 이름도 같은 파일에서 확인했습니다: `gpu`, `UUID`(설정으로 바뀜), `pci_bus_id`,
`device`, `modelName`, `GPU_I_PROFILE`, `GPU_I_ID`, `GPU_CI_ID`.

**값 뒤에 시각이 없습니다.** 프로메테우스 형식은 시각을 둘 수 있게 해 두었지만
dcgm-exporter 는 안 씁니다. 그래서 `at` 은 **우리가 읽은 때**입니다 — 측정한
때가 아닙니다. 묵은 데이터를 가리는 판단이 여기 걸려 있으므로, 받은 글을
오래 들고 있다가 읽으면 그만큼 어긋납니다.

여기는 네트워크를 안 씁니다. 글을 읽을 뿐입니다 — 긁어 오는 건 server/scrape.py 입니다.
"""

from __future__ import annotations

import math
import re

from .models import MetricSample

_LINE = re.compile(
    r"^(?P<name>[A-Za-z_:][A-Za-z0-9_:]*)"
    r"(?:\{(?P<labels>.*)\})?"
    r"\s+(?P<value>\S+)"
    r"(?:\s+(?P<at>-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?))?\s*$"
)
_LABEL = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)\s*=\s*"((?:[^"\\]|\\.)*)"')

_SPECIAL = {"+inf": math.inf, "-inf": -math.inf, "inf": math.inf, "nan": math.nan}


def _unescape(text: str) -> str:
    """라벨 값의 `\\"`, `\\\\`, `\\n`. 형식이 정한 세 가지뿐입니다."""
    return text.replace(r"\\", "\x00").replace(r"\"", '"').replace(r"\n", "\n").replace("\x00", "\\")


def _value(text: str) -> float | None:
    low = text.lower()
    if low in _SPECIAL:
        return _SPECIAL[low]
    try:
        return float(text)
    except ValueError:
        return None


def samples(text: str, source: str, at: str, keep: set[str] | None = None) -> list[MetricSample]:
    """지표 글 한 장을 샘플들로. `keep` 을 주면 그 이름만 담습니다.

    **이름을 거르는 건 팩이 정합니다.** dcgm-exporter 는 지표를 수백 개 내놓고
    카드마다 한 줄씩이라, 다 담으면 env.yaml 이 수천 줄이 됩니다. 판정에 쓰는
    것만 담습니다.

    못 읽은 줄은 **건너뜁니다.** 주석과 빈 줄은 형식이 그렇게 정했고, 모르는
    모양은 우리가 모르는 것이지 장비가 틀린 게 아닙니다.
    """
    out: list[MetricSample] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        hit = _LINE.match(line)
        if not hit:
            continue
        name = hit.group("name")
        if keep is not None and name not in keep:
            continue
        value = _value(hit.group("value"))
        if value is None or math.isnan(value):
            # NaN 은 "값이 없다"는 뜻입니다. 숫자로 들고 가면 조건이
            # 이상하게 맞거나 안 맞습니다. 없는 것으로 둡니다.
            continue
        entity = {k: _unescape(v) for k, v in _LABEL.findall(hit.group("labels") or "")}
        stamped = hit.group("at")
        out.append(
            MetricSample(
                source=source,
                name=name,
                value=value,
                # 형식이 시각을 두면 그걸 씁니다(밀리초). dcgm-exporter 는 안 둡니다.
                at=_stamp(stamped) if stamped else at,
                entity=entity,
            )
        )
    return out


# 이 아래면 초, 넘으면 밀리초로 봅니다. 프로메테우스 텍스트는 밀리초(정수)로
# 적고 OpenMetrics 는 초(소수 가능)로 적는데, 글만 봐서는 어느 쪽인지 안 적혀
# 있습니다. 지금 초는 1.7e9, 밀리초는 1.7e12 라 사이는 한참 비어 있습니다 —
# 이 경계는 서기 5138년까지 안 겹칩니다.
_MILLIS_FROM = 1e11


def _stamp(text: str) -> str:
    """값 뒤에 붙은 시각. 밀리초(프로메테우스)와 초(OpenMetrics) 둘 다."""
    from datetime import UTC, datetime

    number = float(text)
    seconds = number / 1000 if abs(number) >= _MILLIS_FROM else number
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def declared(raw: dict) -> dict[str, set[str]]:
    """팩의 `components.yaml` 이 적어 둔 {소스: 이름들}."""
    out: dict[str, set[str]] = {}
    for one in raw.get("metrics", []):
        source = one.get("source")
        if not source:
            continue
        out.setdefault(source, set()).update(one.get("names", []))
    return out
