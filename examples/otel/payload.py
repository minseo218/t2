#!/usr/bin/env python3
"""보낼 OTLP 본문을 찍습니다. **시각은 지금**입니다.

파일에 박아 두면 하루만 지나도 "이 기간 감지 없음"이 뜹니다. 받는 쪽이
줄에 찍힌 시각을 쓰기 때문입니다.

    python3 payload.py logs sample.log | curl -XPOST --data-binary @- t2:8420/v1/logs
    python3 payload.py metrics         | curl -XPOST --data-binary @- t2:8420/v1/metrics
    python3 payload.py nohost          # 버려지는 경우
    curl -s t2:8420/episodes | python3 payload.py show      # 들어온 것 보기
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

HOST = "gpu-07"
SOURCE = "dmesg"


def pairs(mapping: dict) -> list[dict]:
    return [{"key": k, "value": {"stringValue": v}} for k, v in mapping.items()]


def now(offset: int = 0) -> str:
    return str(int((datetime.now(UTC).timestamp() - offset) * 1_000_000_000))


def logs(lines: list[str], resource: dict) -> dict:
    return {"resourceLogs": [{
        "resource": {"attributes": pairs(resource)},
        "scopeLogs": [{
            "scope": {"name": "otelcol/filelog"},
            "logRecords": [
                {
                    # 뒤에서부터 1분 간격. 한 묶음이 여러 번 난 것으로 보이게.
                    "timeUnixNano": now(60 * (len(lines) - n)),
                    "observedTimeUnixNano": now(),
                    "severityNumber": 17,
                    "severityText": "ERROR",
                    "body": {"stringValue": line},
                }
                for n, line in enumerate(lines)
            ],
        }],
    }]}


def metrics() -> dict:
    rows = [
        ("DCGM_FI_DEV_XID_ERRORS", 48.0, {"gpu": "3", "Hostname": HOST}),
        ("DCGM_FI_DEV_ECC_DBE_VOL_TOTAL", 4.0, {"gpu": "3", "Hostname": HOST}),
        ("DCGM_FI_DEV_ECC_CURRENT", 1.0, {"gpu": "3", "Hostname": HOST}),
        ("DCGM_FI_DEV_GPU_TEMP", 84.0, {"gpu": "3", "Hostname": HOST}),
    ]
    return {"resourceMetrics": [{
        "resource": {"attributes": pairs({"host.name": HOST, "t2.source": "dcgm"})},
        "scopeMetrics": [{
            "scope": {"name": "otelcol/prometheus"},
            "metrics": [
                {"name": name, "gauge": {"dataPoints": [{
                    "attributes": pairs(labels),
                    "timeUnixNano": now(),
                    "asDouble": value,
                }]}}
                for name, value, labels in rows
            ],
        }],
    }]}


def show() -> int:
    """`/episodes` 나 `/findings` 의 답을 사람이 읽는 표로."""
    body = json.load(sys.stdin)
    rows = body.get("episodes") or body.get("findings") or []
    what = "묶음" if "episodes" in body else "조건"
    head = f"레코드 {body['records']}건과 대조 · " if "records" in body else ""
    print(f"{head}{what} {len(rows)}건")
    for one in rows:
        tail = f"{one['hits']}회" if "hits" in one else one.get("status", "")
        print(f"  {one['host']:<10}{one['record_id']:<14}{one['severity']:<10}"
              f"{tail:<10}{one.get('title') or ''}")
    return 0


def main() -> int:
    what = sys.argv[1] if len(sys.argv) > 1 else "logs"
    if what == "show":
        return show()
    if what == "metrics":
        body = metrics()
    elif what == "nohost":
        # host.name 이 없습니다. T2 는 **지어내지 않고** 버립니다.
        body = logs(["kernel: 호스트를 모르는 줄"], {})
    else:
        path = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).with_name("sample.log")
        lines = [one for one in path.read_text().splitlines() if one.strip()]
        body = logs(lines, {"host.name": HOST, "t2.source": SOURCE})
    json.dump(body, sys.stdout, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
