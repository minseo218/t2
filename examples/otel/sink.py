#!/usr/bin/env python3
"""T2 가 내보낸 것을 받아 그대로 찍는 작은 서버. **설치할 게 없습니다.**

진짜 수집기를 띄우기 전에 "나가긴 하는가"부터 봅니다. 수집기를 먼저 세우면
안 보일 때 원인이 둘입니다 — T2 가 안 보낸 것인지, 수집기가 안 받은 것인지.

    python3 examples/otel/sink.py            # 4318 에서 기다립니다
    t2 serve --otel http://127.0.0.1:4318    # 다른 창에서

표준 라이브러리만 씁니다. 폐쇄망에서도 그대로 돕니다.
"""

from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def _attrs(raw) -> dict:
    out = {}
    for one in raw or []:
        value = one.get("value") or {}
        out[one.get("key")] = next(iter(value.values()), None)
    return out


class Sink(BaseHTTPRequestHandler):
    server_version = "otlp-sink"

    def log_message(self, *args) -> None:
        pass

    def do_POST(self) -> None:
        size = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(size)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError as exc:
            print(f"!! JSON 을 못 읽었습니다: {exc}", flush=True)
            return
        if self.path.endswith("/v1/logs"):
            self._logs(payload)
        elif self.path.endswith("/v1/metrics"):
            self._metrics(payload)
        else:
            print(f"?? 모르는 길: {self.path}", flush=True)

    def _logs(self, payload: dict) -> None:
        for group in payload.get("resourceLogs") or []:
            host = _attrs((group.get("resource") or {}).get("attributes")).get("host.name")
            for scope in group.get("scopeLogs") or []:
                for row in scope.get("logRecords") or []:
                    marks = _attrs(row.get("attributes"))
                    print(
                        f"[판정] {host}  {marks.get('t2.verdict'):<9}"
                        f"{marks.get('t2.severity'):<9}{marks.get('t2.record_id'):<14}"
                        f"{(row.get('body') or {}).get('stringValue')}",
                        flush=True,
                    )
                    print(f"        팩 {marks.get('t2.pack')}  "
                          f"상태 {marks.get('t2.status')}  "
                          f"소스 {marks.get('t2.source')}", flush=True)
                    if marks.get("t2.sample"):
                        print(f"        {marks['t2.sample']}", flush=True)

    def _metrics(self, payload: dict) -> None:
        for group in payload.get("resourceMetrics") or []:
            for scope in group.get("scopeMetrics") or []:
                for metric in scope.get("metrics") or []:
                    for point in (metric.get("gauge") or {}).get("dataPoints") or []:
                        labels = _attrs(point.get("attributes"))
                        shown = " ".join(f"{k}={v}" for k, v in sorted(labels.items()))
                        print(f"[숫자] {metric.get('name'):<14}"
                              f"{point.get('asDouble')}  {shown}", flush=True)


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 4318
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Sink)
    print(f"OTLP 를 {port} 에서 기다립니다. 보내는 쪽은:", flush=True)
    print(f"  t2 serve --otel http://127.0.0.1:{port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
