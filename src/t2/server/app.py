"""HTTP 입구. 표준 라이브러리만 씁니다.

의존성을 안 늘립니다. `pip install t2kb` 로 들어온 것이 폐쇄망에서 그대로
떠야 하고, 지금 붙어 있는 건 pyyaml 과 packaging 뿐입니다.

**기본은 127.0.0.1 입니다.** 바깥에 열려면 `--bind` 로 일부러 적어야 합니다.
인증이 없는 입구라 아무 데나 열면 아무나 발생 기록을 넣을 수 있습니다.

    GET  /                 화면 (?tab= &by= &host= &pack= &verdict= &since= &q=)
    GET  /export.csv       화면과 같은 조건의 목록 (CSV)
    GET  /episodes         묶어서 (JSON)
    GET  /findings         스스로 안 풀리는 조건 (JSON)
    GET  /health           살아 있는지
    POST /lines            줄을 받습니다 (?host=&source= 로도, 본문은 배열도)
    POST /metrics          지표 글을 받습니다 (?host=&source=)
    PUT  /standing/<host>  상시 사실을 올립니다 (env.yaml 글 그대로)
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from .core import Hub
from .page import View, export_csv, render

SERVER_SCHEMA = 1
"""서버가 내놓는 JSON 의 모양. 바뀌면 올립니다."""

MAX_BODY = 4 * 1024 * 1024


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# 줄과 시각을 **어느 이름으로 보내든** 받습니다. 수집기마다 다릅니다 —
# journald 를 읽으면 MESSAGE, Fluent Bit 의 http 출력은 date, Elastic 쪽은
# @timestamp 입니다. 이름을 맞추라고 하면 수집기마다 변환 규칙을 하나씩 더
# 쓰게 되고, 그 규칙이 틀리면 줄이 통째로 버려집니다. 조용히요.
_LINE_KEYS = ("line", "message", "MESSAGE", "msg", "log")
_AT_KEYS = ("at", "date", "time", "timestamp", "@timestamp", "__REALTIME_TIMESTAMP")


def _pick(one: dict, keys: tuple[str, ...]):
    """적힌 이름 중 **먼저 나오는 것**을 씁니다. 빈 값은 없는 것으로 봅니다."""
    for key in keys:
        value = one.get(key)
        if isinstance(value, str) and value.strip():
            return value
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value
    return None


def _at(value) -> str | None:
    """숫자로 온 시각을 글자로. 글자면 그대로 둡니다.

    **단위가 안 적혀 옵니다.** 초, 밀리초, 마이크로초가 다 돌아다닙니다 —
    journald 는 마이크로초(`__REALTIME_TIMESTAMP`), Fluent Bit 은 초입니다.
    자릿수로 가릅니다. 지금은 이만큼 떨어져 있어서 섞일 일이 없습니다.

        초        1.77e9
        밀리초     1.77e12
        마이크로초  1.77e15

    틀리면 1970년이나 먼 미래로 찍히는데, 묵은 데이터를 가리는 판단이 여기
    걸려 있어 **조용히** 어긋납니다. 그래서 테스트로 묶어 두었습니다.
    """
    if value is None or isinstance(value, str):
        return value or None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if abs(number) >= 1e14:
        number /= 1e6
    elif abs(number) >= 1e11:
        number /= 1e3
    try:
        return datetime.fromtimestamp(number, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None


def _view(query: dict) -> View:
    """주소의 조건. 화면과 CSV 가 같은 것을 씁니다."""

    def one(key: str) -> str | None:
        return (query.get(key) or [None])[0] or None

    return View(**{key: one(key) for key in View.KEYS})


class Handler(BaseHTTPRequestHandler):
    hub: Hub  # 아래 serve() 가 꽂아 줍니다

    server_version = "t2"
    sys_version = ""

    # ── 내보내기 ──────────────────────────────────────────────

    def _send(self, code: int, body: bytes, kind: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def _oops(self, code: int, why: str) -> None:
        self._json(code, {"schema": SERVER_SCHEMA, "error": why})

    def log_message(self, fmt: str, *args) -> None:
        """줄마다 한 줄씩 찍으면 로그가 로그를 낳습니다. 조용히 둡니다."""

    # ── 받기 ─────────────────────────────────────────────────

    def _body(self) -> bytes | None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._oops(400, "Content-Length 를 못 읽었습니다")
            return None
        if length > MAX_BODY:
            self._oops(413, f"본문이 {MAX_BODY} 바이트를 넘습니다")
            return None
        return self.rfile.read(length) if length else b""

    def do_GET(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        if url.path == "/health":
            return self._json(200, {"schema": SERVER_SCHEMA, "ok": True,
                                    "records": self.hub.record_count})
        if url.path == "/episodes":
            host = (parse_qs(url.query).get("host") or [None])[0]
            return self._json(200, self._episodes(host))
        if url.path == "/findings":
            host = (parse_qs(url.query).get("host") or [None])[0]
            return self._json(200, self._findings(host))
        if url.path == "/":
            return self._page(parse_qs(url.query))
        if url.path == "/export.csv":
            return self._export(parse_qs(url.query))
        self._oops(404, f"없는 주소입니다: {url.path} — 화면은 / 에 있습니다")

    def _page(self, query: dict) -> None:
        """화면 한 장. **좁히기는 주소에만 있습니다** — 서버는 기억 안 합니다.

        걸러서 넘기지 않고 **전부** 넘깁니다. 화면이 "다른 팩에는 몇 건"
        까지 답해야 하는데, 이미 걸러진 것만 주면 그 수를 못 만듭니다.
        """

        view = _view(query)
        page = render(
            self.hub.store.episodes(),
            self.hub.titles(),
            self.hub.store.hosts(),
            self.hub.record_count,
            findings=self.hub.store.findings(),
            scrapes=self.hub.store.scrapes(),
            packs=self.hub.packs,
            pack_of=self.hub.pack_of,
            view=view,
            moments=self.hub.store.moments(),
            records=self.hub.by_id,
            standing=(self.hub.store.get_standing(view.host)
                      if view.tab == "hosts" and view.host else None),
        )
        self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")

    def _export(self, query: dict) -> None:
        """화면에 보이는 목록 그대로 CSV. 같은 주소 조건을 씁니다."""
        body = export_csv(
            self.hub.store.episodes(),
            self.hub.titles(),
            self.hub.store.hosts(),
            self.hub.record_count,
            findings=self.hub.store.findings(),
            scrapes=self.hub.store.scrapes(),
            packs=self.hub.packs,
            pack_of=self.hub.pack_of,
            view=_view(query),
            records=self.hub.by_id,
        ).encode("utf-8")
        stamp = datetime.now().strftime("%Y%m%d-%H%M")
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="t2-{stamp}.csv"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    do_HEAD = do_GET

    def do_POST(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        if url.path == "/metrics":
            return self._metrics(url)
        if url.path != "/lines":
            return self._oops(404, "없는 주소입니다")
        body = self._body()
        if body is None:
            return
        try:
            payload = json.loads(body or b"{}")
        except json.JSONDecodeError as exc:
            return self._oops(400, f"JSON 을 못 읽었습니다: {exc}")

        # **본문이 배열이어도 받습니다.** 표준 수집기는 레코드 배열만 던집니다 —
        # Fluent Bit, Fluentd, Filebeat, Promtail 어느 것도 바깥에
        # {host, source, lines} 껍데기를 씌워 주지 못합니다. Vector 만
        # payload_prefix 로 할 수 있는데, 그것 하나를 쓰자고 나머지를 못 쓰게
        # 하면 "이미 도는 수집기를 그대로 쓴다"가 말뿐이 됩니다.
        if isinstance(payload, list):
            payload = {"lines": payload}
        if not isinstance(payload, dict):
            return self._oops(400, "본문은 객체나 배열이어야 합니다")

        # 그래서 host 와 source 를 **주소에서도 받습니다.** /metrics 가 이미
        # 그렇게 받습니다. 본문에 적힌 것이 있으면 그쪽이 이깁니다 — 한
        # 수집기가 여러 호스트의 줄을 모아 보낼 수 있어서입니다.
        query = parse_qs(url.query)
        host = payload.get("host") or (query.get("host") or [None])[0]
        source = payload.get("source") or (query.get("source") or [None])[0]
        if not host or not source:
            return self._oops(400, "host 와 source 가 있어야 합니다 (본문이나 주소에)")

        items = payload.get("lines")
        if items is None:
            if _pick(payload, _LINE_KEYS) is None:
                return self._oops(400, "line 또는 lines 가 있어야 합니다")
            items = [payload]
        if not isinstance(items, list):
            return self._oops(400, "lines 는 배열이어야 합니다")

        taken, stored = [], 0
        for one in items:
            if isinstance(one, str):
                one = {"line": one}
            line = _pick(one, _LINE_KEYS) if isinstance(one, dict) else None
            if line is None:
                return self._oops(400, "lines 의 각 항목에 line 이 있어야 합니다")
            # 시각을 안 주면 **받은 때**입니다. 찍힌 때가 아니라서 파이프라인이
            # 밀리면 그만큼 어긋납니다. 보내는 쪽이 주는 게 낫습니다.
            result = self.hub.take(
                host, source, str(line), _at(_pick(one, _AT_KEYS)) or _now()
            )
            stored += result.stored
            if result.matched:
                taken.append({"matched": result.matched,
                              "verdict": result.verdict.value,
                              "entity": result.entity})
        self._json(200, {
            "schema": SERVER_SCHEMA,
            "received": len(items),
            "stored": stored,
            "records": self.hub.record_count,
            "hits": taken,
        })

    def _metrics(self, url) -> None:
        """지표 글 한 장. **JSON 이 아니라 받은 글 그대로** 보냅니다.

            curl -s http://node:9400/metrics \
              | curl -XPOST --data-binary @- 't2:8420/metrics?host=gpu-07'

        우리가 장비를 긁는 게 아니라 이미 돌고 있는 수집기가 내놓은 것을
        받아 읽습니다. 한 번 더 감싸게 하면 보내는 쪽이 일을 더 합니다.

        **보내는 쪽을 아예 안 두려면** `t2 serve --scrape` 로 서버가 exporter 를
        읽으러 가게 합니다 — 들어오는 글은 여기로 오는 것과 같습니다.
        """
        query = parse_qs(url.query)
        host = (query.get("host") or [None])[0]
        source = (query.get("source") or ["dcgm"])[0]
        at = (query.get("at") or [None])[0] or _now()
        if not host:
            return self._oops(400, "host= 가 있어야 합니다")
        body = self._body()
        if body is None:
            return
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            return self._oops(400, "UTF-8 이 아닙니다")

        taken = self.hub.take_metrics(host, text, source, at)
        return self._json(200, {
            "schema": SERVER_SCHEMA,
            "stored": taken.stored,
            "matched": taken.matched,
            "stale": taken.stale,
            # 팩이 보겠다고 했는데 글에 없던 이름. 보내는 쪽이 바로 알아야
            # 합니다 — 이게 비어 있지 않으면 그 레코드들은 영영 안 걸립니다.
            "missing": taken.missing,
            "records": self.hub.record_count,
        })

    def do_PUT(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if not path.startswith("/standing/"):
            return self._oops(404, "없는 주소입니다")
        host = unquote(path[len("/standing/"):]).strip("/")
        if not host:
            return self._oops(400, "호스트 이름이 있어야 합니다")
        body = self._body()
        if body is None:
            return
        if not body.strip():
            return self._oops(400, "본문이 비었습니다")
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            return self._oops(400, "UTF-8 이 아닙니다")
        self.hub.store.put_standing(host, text, _now())
        self._json(200, {"schema": SERVER_SCHEMA, "host": host, "ok": True})

    # ── 조회 ─────────────────────────────────────────────────

    def _findings(self, host: str | None) -> dict:
        """스스로 안 풀리는 조건. **에피소드와 섞지 않습니다** — 사건이 아닙니다."""
        titles = self.hub.titles()
        return {
            "schema": SERVER_SCHEMA,
            "findings": [
                {
                    "host": f.host,
                    "record_id": f.record_id,
                    "title": titles.get(f.record_id),
                    "entity": f.entity,
                    "severity": f.severity,
                    "status": f.status,
                    "first_at": f.first_at,
                    "last_at": f.last_at,
                    "sample": f.sample,
                }
                for f in self.hub.store.findings(host)
            ],
        }

    def _episodes(self, host: str | None) -> dict:
        titles = self.hub.titles()
        return {
            "schema": SERVER_SCHEMA,
            "records": self.hub.record_count,
            "episodes": [
                {
                    "host": e.host,
                    "record_id": e.record_id,
                    "title": titles.get(e.record_id),
                    "entity": e.entity,
                    "severity": e.severity,
                    "first_at": e.first_at,
                    "last_at": e.last_at,
                    "hits": e.hits,
                    "sample": e.sample,
                }
                for e in self.hub.store.episodes(host)
            ],
        }


def serve(hub: Hub, bind: str = "127.0.0.1", port: int = 8420) -> ThreadingHTTPServer:
    """서버 하나. 돌리는 건 부르는 쪽이 합니다 — 테스트가 따로 세울 수 있게."""
    handler = type("BoundHandler", (Handler,), {"hub": hub})
    return ThreadingHTTPServer((bind, port), handler)
