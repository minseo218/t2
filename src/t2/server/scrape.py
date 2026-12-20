"""돌고 있는 exporter 를 **서버가 긁어 옵니다** — OpenMetrics/Prometheus 글 그대로.

노드에 T2 것을 아무것도 두지 않으려고 만들었습니다. 지표를 보내 주는 쪽을
우리가 만들면 그게 곧 에이전트입니다 — 깔아야 하고, 올려야 하고, 버전이
갈립니다. 대신 이미 표준으로 돌고 있는 exporter(dcgm-exporter,
node-exporter, …)의 `/metrics` 를 **판정하는 쪽이 주기적으로 읽습니다.**
프로메테우스가 하는 것과 같은 방향이고, 노드 쪽은 손댈 게 없습니다.

    t2 serve --scrape targets.yaml

`targets.yaml` 은 이렇게 생겼습니다.

    schema: 1
    every: 60          # 기본 주기(초)
    timeout: 10
    targets:
      - url: http://10.0.0.11:9400/metrics
        host: gpu-07   # 생략하면 URL 의 호스트 이름
        source: dcgm   # 생략하면 dcgm
        every: 30      # 생략하면 위의 기본

**한 대상에 스레드 하나**입니다. 대상끼리 기다리지 않게 하려고요 — 하나가
안 뜨면 그 하나만 늦고, 나머지는 제 주기로 돕니다.

**못 긁어도 서버는 안 죽습니다.** 긁기는 판정의 입력이지 서버의 조건이
아닙니다. 실패는 같은 사유가 이어지는 동안 한 번만 찍습니다 — 1분마다
도는 것이 하루 종일 안 되면 로그가 1440줄이 됩니다.

네트워크는 표준 라이브러리로만 씁니다. `pip install t2kb` 가 폐쇄망에서
그대로 떠야 해서 의존성을 안 늘립니다.
"""

from __future__ import annotations

import sys
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlparse

from .store import Via

# 프로메테우스 텍스트도 받게 둡니다. OpenMetrics 를 먼저 적어서, 둘 다 낼 수
# 있는 exporter 는 OpenMetrics 로 내놓게 합니다.
ACCEPT = (
    "application/openmetrics-text;version=1.0.0,"
    "text/plain;version=0.0.4;q=0.9,*/*;q=0.1"
)

DEFAULT_EVERY = 60
DEFAULT_TIMEOUT = 10
MAX_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class Target:
    """긁을 곳 하나."""

    url: str
    host: str
    source: str = "dcgm"
    every: int = DEFAULT_EVERY
    timeout: int = DEFAULT_TIMEOUT


def targets_from(raw: dict) -> list[Target]:
    """`targets.yaml` 을 읽은 것을 대상들로.

    **host 를 생략하면 URL 의 호스트 이름**입니다. 주소로 긁는데 이름을 또
    적게 하면 둘이 어긋났을 때 아무도 모릅니다. 이름이 따로 있는 곳만 적으면
    됩니다.
    """
    if not isinstance(raw, dict):
        raise ValueError("대상 파일의 맨 위는 매핑이어야 합니다")
    every = int(raw.get("every") or DEFAULT_EVERY)
    timeout = int(raw.get("timeout") or DEFAULT_TIMEOUT)
    items = raw.get("targets") or []
    if not isinstance(items, list):
        raise ValueError("targets 는 배열이어야 합니다")

    out: list[Target] = []
    for one in items:
        if isinstance(one, str):
            one = {"url": one}
        if not isinstance(one, dict) or not one.get("url"):
            raise ValueError("각 대상에 url 이 있어야 합니다")
        url = str(one["url"])
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            raise ValueError(f"http 나 https 여야 합니다: {url}")
        host = str(one.get("host") or parsed.hostname or "")
        if not host:
            raise ValueError(f"host 를 못 정했습니다: {url}")
        out.append(
            Target(
                url=url,
                host=host,
                source=str(one.get("source") or "dcgm"),
                every=int(one.get("every") or every),
                timeout=int(one.get("timeout") or timeout),
            )
        )
    return out


def load_targets(path) -> list[Target]:
    from pathlib import Path

    import yaml

    text = Path(path).read_text(encoding="utf-8")
    return targets_from(yaml.safe_load(text) or {})


def fetch(target: Target) -> str:
    """한 번 긁습니다. 못 긁으면 올립니다 — 부르는 쪽이 정합니다."""
    request = urllib.request.Request(
        target.url, headers={"Accept": ACCEPT, "User-Agent": "t2"}
    )
    with urllib.request.urlopen(request, timeout=target.timeout) as response:
        body = response.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError(f"글이 {MAX_BYTES} 바이트를 넘습니다")
    return body.decode("utf-8")


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Scraper:
    """대상마다 스레드 하나. `start()` 하고 `stop()` 합니다."""

    def __init__(self, hub, targets: list[Target], log=None) -> None:
        self.hub = hub
        self.targets = targets
        self._log = log if log is not None else sys.stderr
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    # ── 돌리기 ───────────────────────────────────────────────

    def start(self) -> None:
        for target in self.targets:
            thread = threading.Thread(
                target=self._loop, args=(target,), name=f"scrape:{target.host}", daemon=True
            )
            thread.start()
            self._threads.append(thread)

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=timeout)

    # ── 한 대상 ──────────────────────────────────────────────

    def _loop(self, target: Target) -> None:
        said: str | None = None
        while not self._stop.is_set():
            why = self.once(target)
            # 같은 사유가 이어지는 동안은 한 번만 찍습니다. 풀리면 풀렸다고
            # 한 줄 찍습니다 — 안 찍으면 언제 돌아왔는지 아무도 모릅니다.
            if why != said:
                if why:
                    print(f"  긁기 실패 {target.host} {target.url}: {why}", file=self._log)
                elif said:
                    print(f"  긁기 돌아옴 {target.host} {target.url}", file=self._log)
                said = why
            self._stop.wait(target.every)

    def once(self, target: Target) -> str | None:
        """한 번 긁어서 넣습니다. 된 것은 None, 안 된 것은 사유.

        **결과를 저장소에도 남깁니다.** 로그에만 찍으면 화면은 끊긴 줄 모르고,
        그러면 "감지 안됨" 이 "아무 일 없음" 처럼 읽힙니다.
        """
        why = self._once(target)
        try:
            self.hub.store.tried(
                url=target.url,
                host=target.host,
                source=target.source,
                every=target.every,
                at=_now(),
                error=why,
            )
        except Exception:  # noqa: BLE001 — 남기기가 실패해도 긁기는 계속합니다
            pass
        return why

    def _once(self, target: Target) -> str | None:
        try:
            text = fetch(target)
        except urllib.error.HTTPError as exc:
            return f"HTTP {exc.code}"
        except (urllib.error.URLError, OSError, ValueError, UnicodeDecodeError) as exc:
            return str(exc) or exc.__class__.__name__
        try:
            self.hub.take_metrics(target.host, text, target.source, _now(),
                                  via=Via(route="scrape", agent=target.url))
        except Exception as exc:  # noqa: BLE001 — 판정이 터져도 서버는 삽니다
            return f"읽다가: {exc}"
        return None
