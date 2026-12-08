"""판정이 나면 바깥 수집기로 보냅니다. **받는 일을 막지 않습니다.**

보내는 건 줄을 받는 길 위에서 하면 안 됩니다. 수집기가 죽어 있거나 느리면
그만큼 T2 가 줄을 못 받고, 그러면 바깥 도구를 붙인 대가로 **대조가
멈춥니다.** 그래서 큐에 넣기만 하고 스레드 하나가 따로 보냅니다.

    take() ─넣기만─▶ 큐(상한 있음) ─▶ 보내는 스레드 ─▶ 수집기

큐가 차면 **새로 온 것부터 버립니다.** 세고, `/health` 에 적습니다. 조용히
버리면 "바깥에 안 보이는 것"과 "애초에 안 걸린 것"이 같아 보입니다.

**못 보낸 것은 다시 안 보냅니다.** 발생 기록은 T2 안에 그대로 남아 있어서
화면과 `/episodes` 로 볼 수 있습니다. 바깥 사본을 맞추겠다고 재시도 큐를
들면, 수집기가 한나절 죽어 있다 살아날 때 한나절치가 한꺼번에 나갑니다.
"""

from __future__ import annotations

import json
import os
import queue
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime

from ..otel import Gauge, Report, logs_out, metrics_out

BATCH = 100
"""한 번에 보내는 판정 수."""

LINGER = 2.0
"""더 모을지 기다리는 초. 한 건씩 보내면 수집기 쪽 요청 수가 건수만큼입니다."""

DEPTH = 5000
"""큐 상한. 넘으면 새로 온 것부터 버립니다."""

TICK = 60.0
"""숫자를 보내는 간격(초)."""

TIMEOUT = 5.0


def headers_from(text: str | None) -> dict[str, str]:
    """`OTEL_EXPORTER_OTLP_HEADERS` 의 `a=b,c=d` 를 사전으로. 규격에 있는 모양입니다."""
    out: dict[str, str] = {}
    for part in (text or "").split(","):
        if "=" not in part:
            continue
        key, _, value = part.partition("=")
        key, value = key.strip(), value.strip()
        if key:
            out[key] = value
    return out


def endpoint_from(cli: str | None = None) -> str | None:
    """어디로 보낼지. **안 적으면 안 보냅니다** — 기본은 꺼져 있습니다."""
    return (
        cli
        or os.environ.get("T2_OTEL_ENDPOINT")
        or os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
        or None
    )


class Sender:
    """판정을 모아 OTLP 로 보냅니다."""

    def __init__(
        self,
        endpoint: str,
        *,
        headers: dict[str, str] | None = None,
        gauges: Callable[[], list[Gauge]] | None = None,
        service: str = "t2",
        post: Callable[[str, bytes, dict[str, str]], None] | None = None,
    ) -> None:
        # 규격대로 **밑동만** 받습니다(`http://collector:4318`). 뒤에 길이
        # 붙은 주소를 주는 일이 잦아서 떼어 냅니다 — 안 떼면 보내는 곳이
        # `/v1/logs/v1/logs` 가 되고, 수집기는 404 만 돌려주면서 조용합니다.
        base = endpoint.rstrip("/")
        for tail in ("/v1/logs", "/v1/metrics", "/v1/traces"):
            if base.endswith(tail):
                base = base[: -len(tail)]
                break
        self.base = base
        self.headers = {"Content-Type": "application/json", **(headers or {})}
        self.gauges = gauges
        self.service = service
        # 테스트가 망 없이 세울 수 있게 보내는 동작을 바깥에서 끼울 수 있습니다.
        self._post = post or _http_post
        self._q: queue.Queue[Report] = queue.Queue(maxsize=DEPTH)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.sent = 0
        self.dropped = 0
        self.failed = 0
        self.last_error: str | None = None
        self.last_sent_at: str | None = None

    # ── 넣는 쪽 ──────────────────────────────────────────────

    def report(self, one: Report) -> None:
        """판정 하나를 큐에 넣습니다. **절대 기다리지 않습니다.**"""
        try:
            self._q.put_nowait(one)
        except queue.Full:
            with self._lock:
                self.dropped += 1

    # ── 보내는 쪽 ────────────────────────────────────────────

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="t2-otlp", daemon=True)
        self._thread.start()

    def stop(self, wait: float = 3.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=wait)
            self._thread = None

    def _run(self) -> None:
        next_tick = 0.0
        while not self._stop.is_set():
            batch = self._drain()
            if batch:
                self._send("/v1/logs", logs_out(batch, service=self.service), len(batch))
            now = datetime.now(UTC).timestamp()
            if self.gauges is not None and now >= next_tick:
                next_tick = now + TICK
                try:
                    rows = self.gauges()
                except Exception as exc:  # 숫자를 못 세도 받는 쪽은 계속 돕니다
                    rows, self.last_error = [], f"숫자를 못 셌습니다: {exc}"
                if rows:
                    self._send("/v1/metrics", metrics_out(rows, service=self.service), 0)
        rest = self._drain(block=False)
        if rest:
            self._send("/v1/logs", logs_out(rest, service=self.service), len(rest))

    def _drain(self, block: bool = True) -> list[Report]:
        batch: list[Report] = []
        if block:
            try:
                batch.append(self._q.get(timeout=LINGER))
            except queue.Empty:
                return []
        while len(batch) < BATCH:
            try:
                batch.append(self._q.get_nowait())
            except queue.Empty:
                break
        return batch

    def _send(self, path: str, payload: dict, counted: int) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self._post(self.base + path, body, self.headers)
        except Exception as exc:
            with self._lock:
                self.failed += 1
                self.last_error = f"{type(exc).__name__}: {exc}"
            return
        with self._lock:
            self.sent += counted
            self.last_error = None
            self.last_sent_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    # ── 보여 주는 쪽 ─────────────────────────────────────────

    def state(self) -> dict:
        with self._lock:
            return {
                "endpoint": self.base,
                "queued": self._q.qsize(),
                "sent": self.sent,
                "dropped": self.dropped,
                "failed": self.failed,
                "last_sent_at": self.last_sent_at,
                "last_error": self.last_error,
            }


def _http_post(url: str, body: bytes, headers: dict[str, str]) -> None:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:
        if answer.status >= 300:
            raise urllib.error.HTTPError(url, answer.status, "거부됨", answer.headers, None)
