"""OpenTelemetry 로 주고받습니다. **변환만 합니다** — 망은 안 탑니다.

OTLP/HTTP 의 **JSON 인코딩**만 씁니다. protobuf 를 쓰면 의존성이 하나 더
붙고, 그러면 `pip install t2kb` 로 들어온 것이 폐쇄망에서 그대로 안 뜹니다.
JSON 은 규격에 있는 인코딩이고 수집기가 전부 받습니다.

두 방향입니다.

    받기   수집기 → T2      /v1/logs · /v1/metrics 로 들어옵니다
    내기   T2 → 수집기      판정이 난 것만 나갑니다

**받기가 본론입니다.** 이미 도는 OpenTelemetry Collector 에 내보낼 곳 한
줄만 더 적으면 T2 가 붙습니다. 장비마다 뭘 더 깔지 않고, T2 쪽 전용
수집기도 안 만듭니다.

**원본 줄은 안 내보냅니다.** 나가는 건 마스크를 씌운 형태입니다. 원본은
어느 장비인지를 그대로 들고 있어서 바깥 도구로 넘기면 그게 거기 쌓입니다.
무엇이 걸렸는지는 레코드 번호와 가린 값으로 말해집니다.

이 파일은 사전 하나입니다. 들어온 것을 서버가 이미 쓰는 모양으로 바꾸고,
나갈 것을 OTLP 모양으로 바꿉니다. 판정은 건드리지 않습니다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

SCOPE = "t2"
"""나가는 로그·지표에 적히는 계측 이름."""

SCHEMA_URL = "https://opentelemetry.io/schemas/1.27.0"

HOST_KEYS = ("host.name", "host.id", "k8s.node.name")
"""호스트 이름을 찾는 순서. 의미 규약에 있는 이름들입니다."""

SOURCE_KEY = "t2.source"
"""어느 수집 소스인지. **보내는 쪽이 적습니다** — 추측하지 않습니다."""

DEFAULT_SOURCE = "kernel"

# 판정과 심각도를 OTel 의 severityNumber 로 옮깁니다. 바깥 도구는 이 숫자
# 하나로 거릅니다 — 우리 말(known·critical)을 모르기 때문입니다. 원래 값은
# 속성에 그대로 같이 넣으니 잃는 건 없습니다.
SEVERITY_NUMBER = {
    "critical": (21, "FATAL"),
    "high": (17, "ERROR"),
    "medium": (13, "WARN"),
    "low": (9, "INFO"),
    "info": (9, "INFO"),
}

_PROM_NAME = re.compile(r"[^a-zA-Z0-9_:]")
_PROM_LABEL = re.compile(r"[^a-zA-Z0-9_]")


# ── 시각 ────────────────────────────────────────────────────────────────


def iso(nanos) -> str | None:
    """OTLP 의 나노초를 T2 가 쓰는 시각 글로. 못 읽으면 None 입니다."""
    try:
        value = int(nanos)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    return datetime.fromtimestamp(value / 1_000_000_000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def nanos(at: str | None) -> str:
    """T2 의 시각 글을 OTLP 의 나노초로. OTLP 는 uint64 를 **글로** 적습니다."""
    if not at:
        return str(int(datetime.now(UTC).timestamp() * 1_000_000_000))
    try:
        when = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
    except ValueError:
        return str(int(datetime.now(UTC).timestamp() * 1_000_000_000))
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return str(int(when.timestamp() * 1_000_000_000))


# ── 속성 ────────────────────────────────────────────────────────────────


def value_of(any_value) -> str | None:
    """OTLP 의 AnyValue 하나를 글로. 배열·중첩은 안 폅니다."""
    if not isinstance(any_value, dict):
        return None
    if "stringValue" in any_value:
        return str(any_value["stringValue"])
    if "intValue" in any_value:
        return str(any_value["intValue"])
    if "doubleValue" in any_value:
        return str(any_value["doubleValue"])
    if "boolValue" in any_value:
        return "true" if any_value["boolValue"] else "false"
    return None


def attrs(raw) -> dict[str, str]:
    """`[{"key": ..., "value": {...}}]` 를 사전으로."""
    out: dict[str, str] = {}
    for one in raw or []:
        if not isinstance(one, dict):
            continue
        key = one.get("key")
        text = value_of(one.get("value"))
        if key and text is not None:
            out[str(key)] = text
    return out


def _pairs(mapping: dict[str, str]) -> list[dict]:
    return [{"key": k, "value": {"stringValue": v}} for k, v in mapping.items()]


def _host_in(*levels: dict[str, str]) -> str | None:
    for level in levels:
        for key in HOST_KEYS:
            if level.get(key):
                return level[key]
    return None


# ── 받기 ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Line:
    """줄 하나. 서버의 `/lines` 가 받는 것과 같은 모양입니다."""

    host: str
    source: str
    line: str
    at: str
    level: int | None = None
    """보낸 쪽이 붙인 등급(syslog 숫자, 작을수록 나쁨). 안 실려 왔으면 None.

    판정에는 안 씁니다. 어느 레코드에도 안 걸린 줄을 미분류로 남길지 가르는 데만
    씁니다(`t2.unknown`). journald 수집기는 PRIORITY 를 여기로 옮겨 실어 보냅니다."""


@dataclass(frozen=True)
class Scrape:
    """한 호스트 몫의 지표. **글은 Prometheus 모양**입니다.

    OTLP 지표를 서버가 이미 읽는 글로 바꿔 놓습니다. 그래야 받는 길이
    하나로 남습니다 — exporter 를 직접 긁어 온 것과 OTel 로 온 것이 같은
    코드를 지납니다.
    """

    host: str
    source: str
    text: str
    at: str


@dataclass(frozen=True)
class Taken:
    """바꿔 놓은 것과, **못 바꾼 것의 이유**."""

    lines: list[Line] = field(default_factory=list)
    scrapes: list[Scrape] = field(default_factory=list)
    dropped: dict[str, int] = field(default_factory=dict)

    def drop(self, why: str) -> None:
        self.dropped[why] = self.dropped.get(why, 0) + 1


def logs_in(payload: dict, *, host: str | None = None, source: str | None = None,
            at: str | None = None) -> Taken:
    """OTLP 로그 한 묶음을 줄 목록으로.

    `host` 와 `source` 는 **글에 없을 때만** 씁니다. 수집기가 적어 보낸 것이
    늘 이깁니다 — 한 수집기가 여러 노드 것을 모아 보내기 때문입니다.
    """
    out = Taken()
    for group in (payload or {}).get("resourceLogs") or []:
        if not isinstance(group, dict):
            continue
        res = attrs((group.get("resource") or {}).get("attributes"))
        for scope in group.get("scopeLogs") or []:
            if not isinstance(scope, dict):
                continue
            for record in scope.get("logRecords") or []:
                if not isinstance(record, dict):
                    out.drop("모양이 아님")
                    continue
                own = attrs(record.get("attributes"))
                where = _host_in(own, res) or host
                if not where:
                    out.drop("호스트를 모름")
                    continue
                text = value_of(record.get("body"))
                if not text:
                    # 글이 아닌 본문(구조화 로그)은 안 받습니다. 대조는 줄을
                    # 보고 하는데, 사전을 글로 펴면 우리가 모양을 지어내는
                    # 셈이라 **보낸 쪽이 모르는 줄**이 대조에 들어갑니다.
                    out.drop("본문이 글이 아님")
                    continue
                when = (
                    iso(record.get("timeUnixNano"))
                    or iso(record.get("observedTimeUnixNano"))
                    or at
                )
                if not when:
                    out.drop("시각을 모름")
                    continue
                out.lines.append(Line(
                    host=where,
                    source=own.get(SOURCE_KEY) or res.get(SOURCE_KEY) or source or DEFAULT_SOURCE,
                    line=text,
                    at=when,
                    level=_level_in(record, own),
                ))
    return out


def _level_in(record: dict, own: dict[str, str]) -> int | None:
    """로그 한 건의 등급. **보낸 쪽이 적은 것만** 읽습니다.

    severityNumber 가 먼저입니다 — 규격의 숫자라 말이 갈리지 않습니다. 없으면
    severityText, 그것도 없으면 journald 필드 이름 그대로 온 PRIORITY 를 봅니다.
    셋 다 없으면 None 입니다. 본문을 보고 짐작하지 않습니다.
    """
    from .unknown import level_of, otel_level

    found = otel_level(record.get("severityNumber"))
    if found is None:
        found = level_of(record.get("severityText"))
    if found is None:
        found = level_of(own.get("PRIORITY") or own.get("priority"))
    return found


def _prom_line(name: str, labels: dict[str, str], value) -> str | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    safe = _PROM_NAME.sub("_", name)
    if not labels:
        return f"{safe} {number}"
    inside = ",".join(
        '{}="{}"'.format(
            _PROM_LABEL.sub("_", k),
            str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n"),
        )
        for k, v in sorted(labels.items())
    )
    return f"{safe}{{{inside}}} {number}"


def _points(metric: dict) -> tuple[list[dict], str | None]:
    for kind in ("gauge", "sum"):
        body = metric.get(kind)
        if isinstance(body, dict):
            return list(body.get("dataPoints") or []), kind
    # 히스토그램·요약은 안 받습니다. 레코드가 거는 건 전부 한 값짜리라
    # 버킷을 평평하게 펴 봤자 대조에 쓰이지 않습니다.
    return [], None


def metrics_in(payload: dict, *, host: str | None = None, source: str | None = None,
               at: str | None = None) -> Taken:
    """OTLP 지표 한 묶음을 **호스트별 Prometheus 글**로.

    이름의 `.` 과 `-` 는 `_` 로 바꿉니다. Prometheus 이름에 못 쓰는 글자라
    안 바꾸면 뒤에서 읽다가 통째로 버려집니다. `DCGM_FI_DEV_XID_ERRORS`
    처럼 exporter 가 내놓은 이름 그대로 온 것은 바뀌는 데가 없습니다.
    """
    out = Taken()
    rows: dict[tuple[str, str], list[str]] = {}
    stamps: dict[tuple[str, str], str] = {}
    for group in (payload or {}).get("resourceMetrics") or []:
        if not isinstance(group, dict):
            continue
        res = attrs((group.get("resource") or {}).get("attributes"))
        where = _host_in(res) or host
        if not where:
            out.drop("호스트를 모름")
            continue
        which = res.get(SOURCE_KEY) or source or "dcgm"
        for scope in group.get("scopeMetrics") or []:
            if not isinstance(scope, dict):
                continue
            for metric in scope.get("metrics") or []:
                if not isinstance(metric, dict) or not metric.get("name"):
                    continue
                points, kind = _points(metric)
                if kind is None:
                    out.drop("게이지·합계가 아님")
                    continue
                for point in points:
                    if not isinstance(point, dict):
                        continue
                    raw = point.get("asDouble", point.get("asInt"))
                    row = _prom_line(metric["name"], attrs(point.get("attributes")), raw)
                    if row is None:
                        out.drop("값이 숫자가 아님")
                        continue
                    key = (where, which)
                    rows.setdefault(key, []).append(row)
                    when = iso(point.get("timeUnixNano"))
                    if when:
                        stamps[key] = max(stamps.get(key, when), when)
    for (where, which), lines in rows.items():
        out.scrapes.append(Scrape(
            host=where,
            source=which,
            text="\n".join(lines) + "\n",
            at=stamps.get((where, which)) or at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        ))
    return out


# ── 내기 ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Report:
    """내보낼 판정 하나.

    `sample` 은 **마스크를 씌운 형태**입니다. 원본 줄은 안 나갑니다.
    """

    host: str
    record_id: str
    verdict: str
    severity: str
    at: str
    kind: str = "occurrence"
    """`occurrence` 는 일어난 것, `finding` 은 스스로 안 풀리는 조건."""
    title: str = ""
    pack: str = ""
    status: str = "verified"
    source: str = ""
    entity: dict[str, str] = field(default_factory=dict)
    sample: str = ""


def log_record(one: Report) -> dict:
    number, text = SEVERITY_NUMBER.get(one.severity, (9, "INFO"))
    body = one.title or one.record_id
    if one.entity:
        body += " (" + ", ".join(f"{k}={v}" for k, v in sorted(one.entity.items())) + ")"
    marks = {
        "t2.record_id": one.record_id,
        "t2.verdict": one.verdict,
        "t2.severity": one.severity,
        "t2.status": one.status,
        "t2.kind": one.kind,
    }
    if one.pack:
        marks["t2.pack"] = one.pack
    if one.source:
        marks[SOURCE_KEY] = one.source
    if one.title:
        marks["t2.title"] = one.title
    if one.sample:
        marks["t2.sample"] = one.sample
    for key, value in sorted(one.entity.items()):
        marks[f"t2.entity.{key.lower()}"] = value
    when = nanos(one.at)
    return {
        "timeUnixNano": when,
        "observedTimeUnixNano": when,
        "severityNumber": number,
        "severityText": text,
        "body": {"stringValue": body},
        "attributes": _pairs(marks),
    }


def logs_out(reports: list[Report], *, service: str = SCOPE) -> dict:
    """내보낼 판정들을 OTLP 로그 한 묶음으로. 호스트마다 자원 하나입니다."""
    by_host: dict[str, list[Report]] = {}
    for one in reports:
        by_host.setdefault(one.host, []).append(one)
    return {
        "resourceLogs": [
            {
                "resource": {"attributes": _pairs({
                    "service.name": service,
                    "host.name": host,
                })},
                "scopeLogs": [{
                    "scope": {"name": SCOPE},
                    "logRecords": [log_record(one) for one in mine],
                }],
                "schemaUrl": SCHEMA_URL,
            }
            for host, mine in sorted(by_host.items())
        ]
    }


@dataclass(frozen=True)
class Gauge:
    """내보낼 숫자 하나."""

    name: str
    value: float
    labels: dict[str, str] = field(default_factory=dict)


def metrics_out(gauges: list[Gauge], *, at: str | None = None,
                service: str = SCOPE) -> dict:
    """숫자들을 OTLP 지표 한 묶음으로.

    **로그만 내보내면 알림을 못 겁니다.** 바깥 도구에서 "critical 이 N 건
    이상이면" 을 거는 건 숫자지 로그가 아닙니다.
    """
    when = nanos(at)
    return {
        "resourceMetrics": [{
            "resource": {"attributes": _pairs({"service.name": service})},
            "scopeMetrics": [{
                "scope": {"name": SCOPE},
                "metrics": [
                    {
                        "name": one.name,
                        "gauge": {"dataPoints": [{
                            "attributes": _pairs(one.labels),
                            "timeUnixNano": when,
                            "asDouble": float(one.value),
                        }]},
                    }
                    for one in gauges
                ],
            }],
            "schemaUrl": SCHEMA_URL,
        }]
    }
