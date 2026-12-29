"""HTTP 입구. 표준 라이브러리만 씁니다.

의존성을 안 늘립니다. `pip install t2kb` 로 들어온 것이 폐쇄망에서 그대로
떠야 하고, 지금 붙어 있는 건 pyyaml 과 packaging 뿐입니다.

**기본은 127.0.0.1 입니다.** 바깥에 열려면 `--bind` 로 일부러 적어야 합니다.
인증이 없는 입구라 아무 데나 열면 아무나 발생 기록을 넣을 수 있습니다.

    GET  /                 화면 (main) — ?tab= &by= &host= &pack= &verdict= &since= &q=
    GET  /export.csv       그 화면과 같은 조건의 목록 (CSV)
    GET  /second/          두 번째 화면 — 요약 · hosts · metrics · collect · detect · review · settings · report
                           (detect?…&q=&by=record, export.csv, review.json, review.md, intake)
    GET  /second/report.json   보고서 원문 (JSON, ?days=1|7|30)
    GET  /second/report.md     보고서 초안 (Markdown, 같은 재료)
    POST /second/review    결정 (폼) · POST /second/review/scan 지금 다시 점검
    POST /second/note      처리 기록 한 줄 (폼 또는 JSON) — 확인 · 조치 · 영향 · 종료
    GET  /second/notes.json    처리 기록 전부 (?key=)
    GET  /episodes         묶어서 (JSON)
    GET  /findings         스스로 안 풀리는 조건 (JSON)
    GET  /health           살아 있는지
    POST /lines            줄을 받습니다
    POST /metrics          지표 글을 받습니다 (?host=&source=)
    POST /v1/logs          OTLP 로그 (JSON). 수집기가 그대로 꽂힙니다
    POST /v1/metrics       OTLP 지표 (JSON)
    PUT  /standing/<host>  상시 사실을 올립니다 (env.yaml 글 그대로)

**OTLP 는 JSON 인코딩만 받습니다.** protobuf 를 받으려면 의존성이 붙는데,
`pip install t2kb` 로 들어온 것이 폐쇄망에서 그대로 떠야 합니다. 수집기 쪽은
`encoding: json` 한 줄입니다.
"""

from __future__ import annotations

import gzip
import json
import zlib
from datetime import UTC, datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

from ..freshness import age_seconds
from ..unknown import KEPT, level_name, level_of
from .core import Hub, unexpanded
from .store import Via
from . import page as first
from .web.detect import View, export_csv, render
from .web import collect as collect_page
from .web import home as home_page
from .web import hosts as hosts_page
from .web import metrics as metrics_page
from .web import report as report_page
from .web import notes as notes_page
from .web import review as review_page
from .web import source as source_page
from .web import settings as settings_page
from .web.context import Ctx

MAX_FORM = 64 * 1024

SECOND = "/second/"
"""두 번째 화면이 붙는 자리. main 화면(`/`)과 같이 배포해 보고 하나를 버립니다.
안쪽 링크는 전부 상대 주소라 자리만 바꾸면 됩니다."""

SERVER_SCHEMA = 1
"""서버가 내놓는 JSON 의 모양. 바뀌면 올립니다."""

MAX_BODY = 4 * 1024 * 1024


def _view(query: dict) -> View:
    """주소에서 감지 화면의 조건을 읽습니다. 화면과 CSV 가 같이 씁니다."""

    def one(key: str) -> str | None:
        value = (query.get(key) or [None])[0]
        return value.strip() or None if value else None

    by = one("by")
    return View(host=one("host"), pack=one("pack"), verdict=one("verdict"), severity=one("severity"),
                q=one("q"), by=by if by in {"record", "flat"} else None)


def _first_view(query: dict) -> first.View:
    """main 화면(`/`)의 조건."""

    def one(key: str) -> str | None:
        return (query.get(key) or [None])[0] or None

    return first.View(**{key: one(key) for key in first.View.KEYS})


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


AHEAD_SLACK = 300
"""보내는 쪽 시각이 받은 때보다 이만큼(초) 넘게 앞서면 받은 때로 씁니다."""


def _settle(at: str | None, now: str) -> tuple[str, bool]:
    """(쓸 시각, 앞서서 바꿨는가). 보내는 쪽이 적은 시각을 **미래로는** 안 믿습니다.

    시계가 몇 시간 앞선 노드가 보낸 줄은 그 시각까지 "최근" 이라 장애가 끝나도
    `진행중` 으로 남습니다(12/20, 마지막 칸이 20:30 이던 node-7). 늦게 온 줄은
    그대로 둡니다 — 파이프라인이 밀린 것이지 시계가 틀린 게 아닙니다.
    """
    if not at:
        return now, False
    ahead = age_seconds(now, at)  # `at` 에서 볼 때 `now` 가 몇 초 전인가 = 앞선 정도
    if ahead is not None and ahead > AHEAD_SLACK:
        return now, True
    return at, False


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

    def _via(self, route: str) -> Via:
        """어느 길로 들어왔는지 + 보낸 쪽이 적어 보낸 이름.

        `User-Agent` 는 보내는 쪽이 적는 글이라 **증명이 아닙니다.** 그래도
        otelcol 과 vector 와 curl 을 가르는 건 이것뿐이고, 수집기를 바꿔
        끼웠는지는 화면에서 이걸로 압니다. 길면 자릅니다 — 화면에 한 줄로
        들어가야 하고, 긴 글을 그대로 두면 표가 밀립니다.
        """
        said = (self.headers.get("User-Agent") or "").strip()
        return Via(route=route, agent=said[:80])

    def _body(self) -> bytes | None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._oops(400, "Content-Length 를 못 읽었습니다")
            return None
        if length > MAX_BODY:
            self._oops(413, f"본문이 {MAX_BODY} 바이트를 넘습니다")
            return None
        raw = self.rfile.read(length) if length else b""
        return self._unpacked(raw)

    def _unpacked(self, raw: bytes) -> bytes | None:
        """압축해서 온 본문을 풉니다.

        **수집기는 기본으로 gzip 을 켭니다.** OpenTelemetry Collector 의
        otlphttp 내보내기가 그렇습니다. 안 풀면 "JSON 을 못 읽었습니다" 로
        떨어지는데, 보내는 쪽은 아무것도 안 바꿨으니 왜 안 되는지가 안
        보입니다. 설정에 `compression: none` 을 적게 하는 것보다 받는 쪽이
        푸는 게 맞습니다 — 기본값으로 꽂히는 게 요지였습니다.

        푼 뒤의 크기도 **같은 한도로 막습니다.** 안 그러면 작게 눌러 보낸
        것이 풀리면서 메모리를 먹습니다.
        """
        how = (self.headers.get("Content-Encoding") or "").strip().lower()
        if not how or how == "identity" or not raw:
            return raw
        try:
            if how == "gzip":
                opened = gzip.decompress(raw)
            elif how == "deflate":
                opened = zlib.decompress(raw)
            else:
                self._oops(415, f"{how} 로 압축한 본문은 못 읽습니다")
                return None
        except (OSError, zlib.error) as exc:
            self._oops(400, f"압축을 못 풀었습니다: {exc}")
            return None
        if len(opened) > MAX_BODY:
            self._oops(413, f"푼 본문이 {MAX_BODY} 바이트를 넘습니다")
            return None
        return opened

    def _html(self, page: str, extra: list[tuple[str, str]] | None = None) -> None:
        body = page.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in extra or []:
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _see_other(self, where: str, extra: list[tuple[str, str]] | None = None) -> None:
        """POST 뒤에는 GET 으로 돌려보냅니다. 새로고침이 결정을 두 번 넣지 않게."""
        self.send_response(303)
        self.send_header("Location", where)
        self.send_header("Content-Length", "0")
        for key, value in extra or []:
            self.send_header(key, value)
        self.end_headers()

    def _ctx(self) -> Ctx:
        ctx = Ctx(self.hub)
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie") or "")
        except Exception:  # noqa: BLE001 — 깨진 쿠키는 없는 것으로 봅니다
            pass
        if "t2who" in cookie:
            ctx.who = unquote(cookie["t2who"].value)[:40]
        return ctx

    def do_GET(self) -> None:
        try:
            self._get()
        except Exception as exc:  # noqa: BLE001 — 화면 하나가 터져도 서버는 삽니다
            self._oops(500, f"화면을 그리다 실패했습니다: {exc.__class__.__name__}: {exc}")

    def _get(self) -> None:
        url = urlparse(self.path)
        query = parse_qs(url.query)
        if url.path == "/":
            return self._first_page(query)
        if url.path == "/export.csv":
            return self._first_export(query)
        if url.path == SECOND.rstrip("/"):
            return self._see_other(SECOND.strip("/").split("/")[-1] + "/" + (f"?{url.query}" if url.query else ""))
        if url.path in {"/health", "/episodes", "/findings", "/unknowns"}:
            return self._api(url)
        if not url.path.startswith(SECOND):
            return self._oops(404, f"없는 주소입니다: {url.path} — 화면은 / 에 있습니다 (두 번째 화면 {SECOND})")
        path = "/" + url.path[len(SECOND):]

        def one(key: str) -> str | None:
            return (query.get(key) or [None])[0] or None

        auto = None
        if one("auto"):
            try:
                auto = max(10, min(600, int(one("auto"))))
            except ValueError:
                auto = None
        here = path.lstrip("/") or "./"
        if url.query:
            here += "?" + url.query

        if path == "/":
            return self._html(home_page.render(self._ctx(), span=one("span") or "24h", auto=auto, here=here,
                                               verdict=one("v")))
        if path == "/hosts":
            return self._html(hosts_page.render(self._ctx(), auto=auto, here=here))
        if path == "/metrics":
            return self._html(metrics_page.render(self._ctx(), span=one("span") or "6h", host=one("host"),
                                                  at=one("at"), auto=auto, here=here))
        if path == "/detect":
            return self._page(query, auto=auto, here=here)
        if path == "/export.csv":
            text = export_csv(self.hub.store.episodes(), self.hub.store.findings(), self.hub.titles(),
                              _view(query), self.hub.pack_of)
            return self._send(200, text.encode("utf-8"), "text/csv; charset=utf-8")
        if path == "/collect":
            return self._html(collect_page.render(self._ctx(), auto=auto, here=here,
                                                  view=one("view"), kind=one("kind"), tab=one("tab")))
        if path == "/review":
            saved = one("saved")
            return self._html(review_page.render(
                self._ctx(), state=one("state") or "open", severity=one("severity"),
                host=one("host"), saved=int(saved) if saved and saved.isdigit() else None,
                auto=auto, here=here, saved_as=one("as"), tab=one("tab")))
        if path == "/review.json":
            return self._send(200, review_page.json_text(self._ctx()).encode("utf-8"),
                              "application/json; charset=utf-8")
        if path == "/review.md":
            return self._send(200, review_page.as_markdown(self._ctx()).encode("utf-8"),
                              "text/markdown; charset=utf-8")
        if path == "/settings":
            flat = {k: v[0] for k, v in query.items() if v}
            return self._html(settings_page.render(self._ctx(), tab=one("tab") or "hosts",
                                                   query=flat, auto=auto, here=here))
        if path == "/report":
            try:
                days = int(one("days") or 7)
            except ValueError:
                days = 7
            return self._html(report_page.render(self._ctx(), days=days, here=here))
        if path in {"/report.json", "/report.md"}:
            try:
                days = int(one("days") or 7)
            except ValueError:
                days = 7
            if path == "/report.json":
                return self._send(200, source_page.json_text(self._ctx(), days=days).encode("utf-8"),
                                  "application/json; charset=utf-8")
            return self._send(200, source_page.as_markdown(self._ctx(), days=days).encode("utf-8"),
                              "text/markdown; charset=utf-8")
        if path == "/intake":
            return self._json(200, self._intake())
        if path == "/notes.json":
            return self._json(200, {"schema": SERVER_SCHEMA, "kinds": notes_page.KINDS,
                                    "notes": self.hub.store.notes(one("key"))})
        self._oops(404, "그런 길은 없습니다")

    def _api(self, url) -> None:
        if url.path == "/health":
            body = {"schema": SERVER_SCHEMA, "ok": True,
                    "records": self.hub.record_count}
            # 내보내기는 **조용히 실패할 수 있는 유일한 자리**입니다. 큐에
            # 넣기만 하고 돌아오니, 수집기가 죽어 있어도 받는 쪽은 멀쩡해
            # 보입니다. 그래서 여기에 적습니다.
            if self.hub.out is not None:
                body["otlp"] = self.hub.out.state()
            return self._json(200, body)
        if url.path == "/episodes":
            host = (parse_qs(url.query).get("host") or [None])[0]
            return self._json(200, self._episodes(host))
        if url.path == "/findings":
            host = (parse_qs(url.query).get("host") or [None])[0]
            return self._json(200, self._findings(host))
        if url.path == "/unknowns":
            # 미분류를 바깥(입구 B 의 LLM 등)이 가져가는 자리. **가린 모양만** 나갑니다.
            host = (parse_qs(url.query).get("host") or [None])[0]
            rows = [u for u in self._unknowns() if not host or u.host == host]
            return self._json(200, {"schema": SERVER_SCHEMA, "unknowns": [
                {"host": u.host, "source": u.source, "shape": u.shape, "kind": u.kind,
                 "family": u.family, "code": u.code, "level": level_name(u.level) or None,
                 "first_at": u.first_at, "last_at": u.last_at, "count": u.count,
                 "days": u.days, "today": u.today, "routine": u.routine, "repeated": u.repeated}
                for u in rows
            ]})

    def _first_page(self, query: dict) -> None:
        """화면 한 장. **좁히기는 주소에만 있습니다** — 서버는 기억 안 합니다.

        걸러서 넘기지 않고 **전부** 넘깁니다. 화면이 "다른 팩에는 몇 건"
        까지 답해야 하는데, 이미 걸러진 것만 주면 그 수를 못 만듭니다.
        """

        view = _first_view(query)
        page = first.render(
            self.hub.store.episodes(),
            self.hub.titles(),
            self.hub.store.hosts(),
            self.hub.record_count,
            findings=self.hub.store.findings(),
            scrapes=self.hub.store.scrapes(),
            heards=self.hub.store.heards(),
            packs=self.hub.packs,
            pack_of=self.hub.pack_of,
            view=view,
            moments=self.hub.store.moments(),
            records=self.hub.by_id,
            standing=(self.hub.store.get_standing(view.host)
                      if view.tab == "hosts" and view.host else None),
            unknowns=sum(1 for u in self._unknowns()
                         if not u.routine and (not view.host or u.host == view.host)),
        )
        self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")

    def _first_export(self, query: dict) -> None:
        """화면에 보이는 목록 그대로 CSV. 같은 주소 조건을 씁니다."""
        body = first.export_csv(
            self.hub.store.episodes(),
            self.hub.titles(),
            self.hub.store.hosts(),
            self.hub.record_count,
            findings=self.hub.store.findings(),
            scrapes=self.hub.store.scrapes(),
            packs=self.hub.packs,
            pack_of=self.hub.pack_of,
            view=_first_view(query),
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

    def _page(self, query: dict, auto: int | None = None, here: str = "detect") -> None:
        """화면 한 장. **좁히기는 주소에만 있습니다** — 서버는 기억 안 합니다.

        걸러서 넘기지 않고 **전부** 넘깁니다. 화면이 "다른 팩에는 몇 건"
        까지 답해야 하는데, 이미 걸러진 것만 주면 그 수를 못 만듭니다.
        """

        def one(key: str) -> str | None:
            return (query.get(key) or [None])[0] or None

        view = _view(query)
        ctx = self._ctx()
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
            nav=ctx.nav,
            blind=len(ctx.watch.blind_records),
            auto=auto,
            here=here,
            notes=self.hub.store.notes(),
            who=ctx.who,
            unknowns=self._unknowns(),
        )
        self._html(page)

    def _unknowns(self) -> list:
        """미분류 모양. 그 뒤에 생긴 레코드에 걸리는 것은 빠져 있습니다(`Hub.unknowns`).
        기준선의 "오늘" 은 쌓을 때와 같이 UTC 날짜입니다."""
        return self.hub.unknowns(today=datetime.now(UTC).date().isoformat())

    do_HEAD = do_GET

    def do_POST(self) -> None:
        url = urlparse(self.path)
        if url.path in {SECOND + "review", SECOND + "review/scan"}:
            return self._review_post("/" + url.path[len(SECOND):])
        if url.path == SECOND + "note":
            return self._note_post()
        if url.path == "/metrics":
            return self._metrics(url)
        if url.path in {"/v1/logs", "/v1/metrics"}:
            return self._otlp(url)
        if url.path != "/lines":
            return self._oops(404, "그런 길은 없습니다")
        body = self._body()
        if body is None:
            return
        try:
            payload = json.loads(body or b"{}")
        except json.JSONDecodeError as exc:
            return self._oops(400, f"JSON 을 못 읽었습니다: {exc}")

        host = payload.get("host")
        source = payload.get("source")
        if not host or not source:
            return self._oops(400, "host 와 source 가 있어야 합니다")
        raw = unexpanded(str(host))
        if raw:
            return self._oops(400, f"호스트 이름에 안 펴진 설정 변수가 있습니다: {raw}")

        items = payload.get("lines")
        if items is None:
            if "line" not in payload:
                return self._oops(400, "line 또는 lines 가 있어야 합니다")
            items = [{"line": payload["line"], "at": payload.get("at")}]
        if not isinstance(items, list):
            return self._oops(400, "lines 는 배열이어야 합니다")

        via = self._via("lines")
        taken, stored, ahead = [], 0, 0
        unknowns = overflow = 0
        now = _now()
        for one in items:
            if isinstance(one, str):
                one = {"line": one}
            if not isinstance(one, dict) or "line" not in one:
                return self._oops(400, "lines 의 각 항목에 line 이 있어야 합니다")
            # 시각을 안 주면 **받은 때**입니다. 찍힌 때가 아니라서 파이프라인이
            # 밀리면 그만큼 어긋납니다. 보내는 쪽이 주는 게 낫습니다.
            when, moved = _settle(one.get("at"), now)
            ahead += moved
            # 등급(`level`)은 있으면 씁니다. 3·"3"·"err" 모두 읽고, 못 읽으면 없는 것입니다.
            result = self.hub.take(host, source, one["line"], when, via=via,
                                   level=level_of(one.get("level")))
            stored += result.stored
            unknowns += result.unknown in KEPT
            overflow += result.unknown == "overflow"
            if result.matched:
                taken.append({"matched": result.matched,
                              "verdict": result.verdict.value,
                              "entity": result.entity})
        # 줄이 들어오긴 한다는 것만 남깁니다 — 건수와 시각. 내용은 안 남깁니다.
        self.hub.store.heard(
            host=host, source=source, at=_now(), lines=len(items), hits=len(taken), via=via,
            unknowns=unknowns, overflow=overflow,
        )
        self._json(200, {
            "schema": SERVER_SCHEMA,
            "received": len(items),
            "stored": stored,
            "records": self.hub.record_count,
            "hits": taken,
            "unknown": unknowns,
            **({"clock_ahead": ahead} if ahead else {}),
        })

    def _otlp(self, url) -> None:
        """OTLP 로 온 것. **이미 도는 수집기가 그대로 꽂힙니다.**

            exporters:
              otlphttp/t2:
                endpoint: http://t2:8420
                encoding: json

        장비마다 뭘 더 깔지 않고, T2 전용 수집기도 안 만듭니다. 들어온 것은
        `/lines` · `/metrics` 로 온 것과 **같은 코드**를 지납니다 — 받는 길이
        둘이면 판정이 둘이 됩니다.

        호스트와 소스는 글에 적힌 것이 먼저입니다(`host.name` · `t2.source`).
        한 수집기가 여러 노드 것을 모아 보내기 때문에, 주소에 붙인 `?host=`
        를 먼저 쓰면 전부 한 호스트로 뭉갭니다. 주소의 값은 글에 없을 때만
        씁니다.

        OTLP 는 **일부만 받아도 200** 입니다(partialSuccess). 못 읽은 건을
        400 으로 돌려주면 수집기가 묶음째 다시 보내고, 그러면 읽은 건이
        두 번 쌓입니다.
        """
        from ..otel import logs_in, metrics_in

        query = parse_qs(url.query)
        host = (query.get("host") or [None])[0]
        source = (query.get("source") or [None])[0]
        body = self._body()
        if body is None:
            return
        try:
            payload = json.loads(body or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            return self._oops(400, f"JSON 을 못 읽었습니다: {exc}")
        if not isinstance(payload, dict):
            return self._oops(400, "OTLP 는 객체 하나입니다")

        now = _now()
        via = self._via("otlp")
        if url.path == "/v1/logs":
            taken = logs_in(payload, host=host, source=source, at=now)
            # 줄이 들어오긴 한다는 것만 남깁니다 — 호스트·소스마다 건수와
            # 적중 수. `/lines` 와 같습니다. 내용은 안 남깁니다.
            heard: dict[tuple[str, str], list[int]] = {}
            for one in taken.lines:
                if unexpanded(one.host):
                    # 여기선 400 을 못 냅니다 — 묶음째 다시 와서 멀쩡한 줄이
                    # 두 번 쌓입니다. 규격대로 이 줄만 빼고 이유를 돌려줍니다.
                    taken.drop("호스트 이름이 안 펴짐")
                    continue
                when, _ = _settle(one.at, now)
                result = self.hub.take(one.host, one.source, one.line, when, via=via,
                                       level=one.level)
                seen = heard.setdefault((one.host, one.source), [0, 0, 0, 0])
                seen[0] += 1
                if result.matched:
                    seen[1] += 1
                seen[2] += result.unknown in KEPT
                seen[3] += result.unknown == "overflow"
            for (where, which), (count, hits, unknowns, overflow) in heard.items():
                self.hub.store.heard(host=where, source=which, at=now,
                                     lines=count, hits=hits, via=via,
                                     unknowns=unknowns, overflow=overflow)
        else:
            taken = metrics_in(payload, host=host, source=source, at=now)
            for one in taken.scrapes:
                if unexpanded(one.host):
                    taken.drop("호스트 이름이 안 펴짐")
                    continue
                when, _ = _settle(one.at, now)
                self.hub.take_metrics(one.host, one.text, one.source, when, via=via)

        answer: dict = {}
        if taken.dropped:
            # 규격의 partialSuccess 입니다. 수집기가 로그에 그대로 찍습니다.
            answer["partialSuccess"] = {
                "rejectedLogRecords" if url.path == "/v1/logs" else "rejectedDataPoints":
                    str(sum(taken.dropped.values())),
                "errorMessage": ", ".join(
                    f"{why} {count}건" for why, count in sorted(taken.dropped.items())
                ),
            }
        # 답은 규격 그대로 — 다 받았으면 빈 객체입니다. 우리 쪽 숫자를 더
        # 얹으면 모르는 칸을 거부하는 수집기가 보낸 것을 실패로 셉니다.
        return self._json(200, answer)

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
        at, _ = _settle((query.get("at") or [None])[0], _now())
        if not host:
            return self._oops(400, "host= 가 있어야 합니다")
        raw = unexpanded(host)
        if raw:
            return self._oops(400, f"호스트 이름에 안 펴진 설정 변수가 있습니다: {raw}")
        body = self._body()
        if body is None:
            return
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            return self._oops(400, "UTF-8 이 아닙니다")

        taken = self.hub.take_metrics(host, text, source, at, via=self._via("push"))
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

    def do_PUT(self) -> None:
        path = urlparse(self.path).path
        if not path.startswith("/standing/"):
            return self._oops(404, "그런 길은 없습니다")
        host = unquote(path[len("/standing/"):]).strip("/")
        if not host:
            return self._oops(400, "호스트 이름이 있어야 합니다")
        raw = unexpanded(host)
        if raw:
            return self._oops(400, f"호스트 이름에 안 펴진 설정 변수가 있습니다: {raw}")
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
        # 버전이 막 올라왔습니다. 하루를 기다리지 않고 검토를 한 번 돌립니다.
        reviewer = getattr(self.hub, "reviewer", None)
        if reviewer is not None and getattr(reviewer, "_thread", None) is not None:
            reviewer.soon()
        self._json(200, {"schema": SERVER_SCHEMA, "host": host, "ok": True})

    # ── 버전 검토 결정 ───────────────────────────────────────

    def _same_origin(self) -> bool:
        """다른 사이트가 이 서버로 폼을 쏘지 못하게. **같은 곳에서 온 것만** 받습니다.

        Origin 이 있으면 그걸, 없으면 Referer 를 봅니다. 둘 다 없으면(curl 등)
        받습니다 — 브라우저가 남의 사이트에서 쏜 폼에는 Origin 이 붙습니다.
        """
        host = (self.headers.get("Host") or "").lower()
        for header in ("Origin", "Referer"):
            value = self.headers.get(header)
            if value:
                if value == "null":
                    return False
                return urlparse(value).netloc.lower() == host
        return True

    def _review_post(self, path: str) -> None:
        if not self._same_origin():
            return self._oops(403, "다른 곳에서 온 요청은 받지 않습니다")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._oops(400, "Content-Length 를 못 읽었습니다")
        if length > MAX_FORM:
            return self._oops(413, "폼이 너무 큽니다")
        raw = self.rfile.read(length).decode("utf-8", "replace") if length else ""
        form = parse_qs(raw)
        ctx = Ctx(self.hub)
        reviewer = ctx.reviewer
        if path == "/review/scan":
            reviewer.run()
            return self._see_other("../review")
        state = (form.get("state") or [""])[0]
        who = (form.get("who") or [""])[0].strip()[:40]
        note = (form.get("note") or [""])[0].strip()[:200]
        keys = [k for k in form.get("key", []) if k][:2000]
        if state not in {"open", "needed", "not_needed"} or not keys:
            return self._oops(400, "무엇을 어떻게 정할지가 없습니다")
        if state != "open" and not who:
            return self._oops(400, "담당자 이름이 있어야 합니다 — 누가 정했는지 남깁니다")
        done = reviewer.decide(keys, state, who, note)
        target = review_page.back_link((form.get("page") or [""])[0], (form.get("back") or [""])[0], done, state)
        cookie = []
        if who:
            cookie = [("Set-Cookie", f"t2who={quote(who)}; Path=/; Max-Age=31536000; SameSite=Lax")]
        return self._see_other(target, cookie)

    def _note_post(self) -> None:
        """처리 기록 한 줄. 화면의 폼이면 창으로 돌려보내고, JSON 이면 JSON 으로 답합니다.

        다른 도구(티켓·메신저 봇)가 조치를 넣을 수 있게 JSON 도 받습니다. 그래서
        보고서 원문의 사람 칸이 화면을 안 거쳐도 찹니다.
        """
        if not self._same_origin():
            return self._oops(403, "다른 곳에서 온 요청은 받지 않습니다")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._oops(400, "Content-Length 를 못 읽었습니다")
        if length > MAX_FORM:
            return self._oops(413, "폼이 너무 큽니다")
        raw = self.rfile.read(length).decode("utf-8", "replace") if length else ""
        as_json = "json" in (self.headers.get("Content-Type") or "")
        if as_json:
            try:
                got = json.loads(raw or "{}")
            except ValueError:
                return self._json(400, {"ok": False, "error": "JSON 을 못 읽었습니다"})
            if not isinstance(got, dict):
                return self._json(400, {"ok": False, "error": "JSON 객체 하나를 보내세요"})

            def field(name: str) -> str:
                value = got.get(name)
                return "" if value is None else str(value)
        else:
            form = parse_qs(raw)

            def field(name: str) -> str:
                return (form.get(name) or [""])[0]

        key = field("key").strip()
        kind = field("kind").strip()
        text = field("text").strip()[: notes_page.MAX_TEXT]
        who = field("who").strip()[: notes_page.MAX_WHO]
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        at_given = field("at").strip()
        at = notes_page.when_ok(at_given) if at_given else now
        why = notes_page.check(key, kind, text, who)
        if why is None and at is None:
            why = f"시각을 읽지 못했습니다: {at_given!r} (ISO 8601)"
        if why:
            return self._json(400, {"ok": False, "error": why}) if as_json else self._oops(400, why)
        n = self.hub.store.note_add(key=key, kind=kind, text=text, who=who, at=at, written=now)
        if as_json:
            return self._json(201, {"ok": True, "id": n, "key": key, "kind": kind, "at": at})
        back = field("back")
        # 우리가 만든 주소만 받습니다. 받은 글을 그대로 Location 에 넣으면 남의 사이트로 보내는 데 쓰입니다.
        if not back.startswith("detect") or any(c in back for c in "\r\n\\") or "//" in back:
            back = "detect"
        return self._see_other(back, [("Set-Cookie", f"t2who={quote(who)}; Path=/; Max-Age=31536000; SameSite=Lax")])

    def _intake(self) -> dict:
        """들어오는 길의 상태. 바깥 모니터링이 "T2 가 볼 숫자를 받고 있나" 를 물을 때."""
        w = Ctx(self.hub).watch
        return {
            "schema": SERVER_SCHEMA,
            "hosts": [
                {
                    "host": h.name,
                    "standing_at": h.standing_at,
                    "standing": h.standing,
                    "metrics": [
                        {"source": m.source, "state": m.state, "why": m.why, "at": m.at,
                         "missing": m.missing, "also": m.also, "url": m.url, "error": m.error}
                        for m in h.metrics
                    ],
                    "lines": [
                        {"source": x.source, "last_at": x.last_at, "lines": x.lines, "hits": x.hits}
                        for x in h.lines
                    ],
                }
                for h in w.hosts
            ],
            "gaps": [
                {"source": g.source, "name": g.name, "cause": g.cause, "kind": g.kind,
                 "hosts": g.hosts, "records": [r.id for r in g.records], "arrived_as": g.arrived_as}
                for g in w.gaps
            ],
            "blind_records": sorted(w.blind_records),
        }

    # ── 조회 ─────────────────────────────────────────────────

    def _grounds(self, item) -> dict:
        """이 판정이 **어느 레코드 판**으로 났는지.

        `still` 은 그 뒤로 레코드가 바뀌었는지입니다. 바뀌었다면 지금 팩으로
        다시 돌려도 같은 결론이 난다는 보장이 없습니다 — 바깥 도구가 그걸
        알아야 보고서를 다시 세울지 말지 정할 수 있습니다.
        """
        sha = getattr(item, "sha", "") or ""
        here = self.hub.record_sha.get(item.record_id)
        if not sha:
            still = "unknown"
        elif here is None:
            still = "gone"
        elif here == sha:
            still = "same"
        else:
            still = "changed"
        record = self.hub.by_id.get(item.record_id)
        return {
            "pack": getattr(item, "pack", "") or self.hub.pack_of.get(item.record_id, ""),
            "record_sha": sha,
            "still": still,
            "versions": getattr(item, "packs", 1),
            "references": [r.url for r in (record.references if record else [])],
        }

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
                    "source": f.source,
                    "via": {"route": f.via.route, "agent": f.via.agent},
                    "grounds": self._grounds(f),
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
                    "source": e.source,
                    "via": {"route": e.via.route, "agent": e.via.agent},
                    "grounds": self._grounds(e),
                }
                for e in self.hub.store.episodes(host)
            ],
        }


def serve(hub: Hub, bind: str = "127.0.0.1", port: int = 8420) -> ThreadingHTTPServer:
    """서버 하나. 돌리는 건 부르는 쪽이 합니다 — 테스트가 따로 세울 수 있게."""
    handler = type("BoundHandler", (Handler,), {"hub": hub})
    return ThreadingHTTPServer((bind, port), handler)
