"""처리 기록 — 사람이 적는 칸.

1. 적은 것은 보고서 원문의 사람 칸(조치한 시각·사업 영향·사람이 적은 것)으로 갑니다.
2. 아무도 안 적었으면 그 칸은 여전히 비어 있습니다(test_report_source.py 와 같은 선).
3. 사람이 '종료' 를 적어도 T2 의 '지금' 은 그대로입니다.
4. 화면 폼과 JSON 둘 다 받습니다. 돌아갈 주소는 우리가 만든 것만 받습니다.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

import pytest

from t2.server.core import Hub
from t2.server.store import Store
from t2.server.web import notes, source
from t2.server.web.context import Ctx

PACKS = Path(__file__).resolve().parent.parent / "packs"
NOW = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
LINE = "[2210331.120443] nf_conntrack: nf_conntrack: table full, dropping packet"


def at(minutes: int) -> str:
    return (NOW + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def seeded(tmp_path: Path) -> Hub:
    h = Hub(PACKS, Store(tmp_path / "t.db"))
    for m in (-30, -20, -15):
        h.take("k8s-node-1", "dmesg", LINE, at(m))
    return h


def key_of(h: Hub) -> str:
    return notes.key_of(h.store.episodes()[0])


def test_people_fill_the_report_columns(tmp_path):
    h = seeded(tmp_path)
    key = key_of(h)
    h.store.note_add(key=key, kind="ack", text="", who="민서", at=at(-14), written=at(-14))
    h.store.note_add(key=key, kind="action", text="nf_conntrack_max 262144 → 524288",
                     who="민서", at=at(-10), written=at(-9))
    h.store.note_add(key=key, kind="impact", text="결제 API 5xx 3%", who="민서", at=at(-9), written=at(-9))

    x = source.as_json(Ctx(h, now=NOW), days=7)["장애"][0]
    assert x["key"] == key
    assert x["조치한_시각"] == {"한_일": "nf_conntrack_max 262144 → 524288",
                             "시각": at(-10), "적은_사람": "민서"}
    assert x["영향도"]["사업_영향"] == "결제 API 5xx 3%"
    assert x["사람이_적은_것"]["인지"]["누가"] == "민서"
    assert len(x["사람이_적은_것"]["조치"]) == 1

    md = source.as_markdown(Ctx(h, now=NOW), days=7)
    assert "- 확인: " in md and "nf_conntrack_max 262144" in md and "(사람이 적은 것)" in md


def test_nothing_written_leaves_the_columns_empty(tmp_path):
    x = source.as_json(Ctx(seeded(tmp_path), now=NOW), days=7)["장애"][0]
    assert x["조치한_시각"] == {"한_일": None, "시각": None, "적은_사람": None}
    assert x["사람이_적은_것"] == {"인지": None, "조치": [], "영향": [], "종료": None}


def test_closed_by_a_person_does_not_change_what_t2_says(tmp_path):
    h = seeded(tmp_path)
    key = key_of(h)
    h.store.note_add(key=key, kind="closed", text="재기동 후 정상", who="민서", at=at(-1), written=at(-1))
    x = source.as_json(Ctx(h, now=NOW), days=7)["장애"][0]
    assert x["영향도"]["지금"] == "quiet"
    assert x["사람이_적은_것"]["종료"]["메모"] == "재기동 후 정상"


def test_check_refuses_what_cannot_be_stored():
    assert notes.check("", "ack", "", "민서")
    assert notes.check("a|b|c", "fixed", "", "민서")
    assert notes.check("a|b|c", "ack", "", "")
    assert notes.check("a|b|c", "action", "", "민서")
    assert notes.check("a|b|c", "ack", "", "민서") is None


# ── HTTP ──────────────────────────────────────────────────


class _Stay(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # 돌려보내는 곳을 보려고 따라가지 않습니다
        return None


@pytest.fixture
def live(tmp_path):
    from t2.server.app import serve

    h = seeded(tmp_path)
    httpd = serve(h, "127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    opener = build_opener(_Stay)

    def call(method: str, path: str, body: bytes | None = None, kind: str | None = None,
             headers: dict | None = None):
        request = Request(base + path, data=body, method=method)
        if kind:
            request.add_header("Content-Type", kind)
        for k, v in (headers or {}).items():
            request.add_header(k, v)
        try:
            with opener.open(request, timeout=5) as answer:
                return answer.status, answer.read(), dict(answer.headers)
        except Exception as exc:  # HTTPError 도 답입니다
            return (getattr(exc, "code", 0), getattr(exc, "read", lambda: b"")(),
                    dict(getattr(exc, "headers", {}) or {}))

    try:
        yield call, h, base
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_a_tool_can_post_a_note_as_json(live):
    call, h, _ = live
    key = key_of(h)
    body = json.dumps({"key": key, "kind": "action", "text": "conntrack 상한 두 배",
                       "who": "bot", "at": "2026-12-20T18:50:00+09:00"}).encode()
    status, raw, _ = call("POST", "/second/note", body, "application/json")
    assert status == 201, raw
    assert json.loads(raw)["at"] == "2026-12-20T18:50:00+09:00"

    status, raw, _ = call("GET", "/second/notes.json?key=" + key.replace("|", "%7C"))
    assert status == 200
    rows = json.loads(raw)["notes"][key]
    assert [r["kind"] for r in rows] == ["action"]


def test_a_bad_note_is_refused_with_the_reason(live):
    call, h, _ = live
    body = json.dumps({"key": key_of(h), "kind": "fixed", "who": "bot"}).encode()
    status, raw, _ = call("POST", "/second/note", body, "application/json")
    assert status == 400
    assert "kind" in json.loads(raw)["error"]


def test_the_form_goes_back_to_the_window_and_remembers_the_name(live):
    call, h, base = live
    form = urlencode({"key": key_of(h), "kind": "ack", "who": "민서", "back": "detect#ev-1"}).encode()
    status, _, headers = call("POST", "/second/note", form, "application/x-www-form-urlencoded",
                              {"Origin": base})
    assert status == 303
    assert headers["Location"].endswith("detect#ev-1")
    assert "t2who=" in headers.get("Set-Cookie", "")

    status, page, _ = call("GET", "/second/detect")
    text = page.decode()
    assert "처리 기록" in text and "<b>확인</b>" in text


def test_a_form_from_another_site_is_refused(live):
    call, h, _ = live
    form = urlencode({"key": key_of(h), "kind": "ack", "who": "x"}).encode()
    status, _, _ = call("POST", "/second/note", form, "application/x-www-form-urlencoded",
                        {"Origin": "http://evil.example"})
    assert status == 403


def test_back_cannot_point_outside(live):
    call, h, base = live
    form = urlencode({"key": key_of(h), "kind": "ack", "who": "민서", "back": "//evil.example/x"}).encode()
    status, _, headers = call("POST", "/second/note", form, "application/x-www-form-urlencoded",
                              {"Origin": base})
    assert status == 303
    assert "evil" not in headers["Location"]


def test_the_list_says_before_ack_until_someone_writes(tmp_path):
    """진행중인데 아무도 안 적은 장애는 `확인 전`. "판정이 불확실" 로 읽히지 않게 사람 쪽 말을 씁니다."""
    from t2.server.web import detect

    x = seeded(tmp_path).store.episodes()[0]
    mark = notes.PAGE.set(({}, "", "detect"))
    try:
        assert "확인 전" in detect._handled(x, "live")
        assert "미확인" not in detect._handled(x, "live")
        assert detect._handled(x, "quiet") == ""          # 조용해지면 표시도 없습니다
    finally:
        notes.PAGE.reset(mark)

    mark = notes.PAGE.set(({notes.key_of(x): [{"kind": "ack", "who": "민서"}]}, "", "detect"))
    try:
        assert "확인 · 민서" in detect._handled(x, "live")
    finally:
        notes.PAGE.reset(mark)


def test_a_line_after_closed_reopens_the_incident(tmp_path):
    """종료를 적은 뒤에 같은 장치에서 다시 나면 `종료` 로 덮지 않습니다. 재발을 놓치면 안 됩니다.

    줄은 -30 · -20 · -15 분에 왔습니다. 종료를 -16 분에 적었으니 -15 분 줄은 종료 뒤입니다.
    """
    from t2.server.web import detect

    h = seeded(tmp_path)
    key = key_of(h)
    h.store.note_add(key=key, kind="ack", text="", who="민서", at=at(-25), written=at(-25))
    h.store.note_add(key=key, kind="action", text="상한 올림", who="민서", at=at(-24), written=at(-24))
    h.store.note_add(key=key, kind="closed", text="정상", who="민서", at=at(-16), written=at(-16))
    x = h.store.episodes()[0]

    def tag(cls: str) -> str:
        mark = notes.PAGE.set((h.store.notes(), "", "detect"))
        try:
            return detect._handled(x, cls)
        finally:
            notes.PAGE.reset(mark)

    assert "재발 · 확인 전" in tag("live") and "flag" in tag("live")
    assert "재발" in tag("quiet") and "종료" not in tag("quiet")      # 조용해져도 아무도 안 봤으면 남깁니다

    page = notes.box(key, h.store.notes()[key], first_at=x.first_at, state=("live", "진행중"),
                     last_at=x.last_at)
    assert "종료 뒤 재발" in page and "종료 기록 있음" not in page
    assert '<option value="ack" selected>' in page                   # 다음 칸은 다시 확인부터

    rep = source.as_json(Ctx(h, now=NOW), days=7)["장애"][0]
    assert rep["영향도"]["종료_뒤_다시_남"] is True
    assert rep["사람이_적은_것"]["종료"]["메모"] == "정상"              # 적은 것은 그대로 둡니다
    assert "종료 뒤에 다시 났습니다" in source.as_markdown(Ctx(h, now=NOW), days=7)

    h.store.note_add(key=key, kind="ack", text="", who="지훈", at=at(-14), written=at(-14))
    assert "재발 · 확인 · 지훈" in tag("live")

    h.store.note_add(key=key, kind="closed", text="", who="지훈", at=at(-5), written=at(-5))
    assert tag("live") == ' <span class="tag">종료</span>'
    assert source.as_json(Ctx(h, now=NOW), days=7)["장애"][0]["영향도"]["종료_뒤_다시_남"] is False


def test_closed_after_the_last_line_stays_closed():
    rows = [{"kind": "ack", "at": "2026-12-20T14:25:00+09:00"},
            {"kind": "closed", "at": "2026-12-20T14:40:00+09:00"}]
    assert notes.current(rows, "2026-12-20T05:29:32Z") == (rows, False)   # 14:29 KST 가 마지막 줄
    assert notes.current(rows, "2026-12-20T05:41:00Z") == ([], True)      # 14:41 KST 에 다시 옴
    assert notes.current(rows, None) == (rows, False)                     # 시각을 모르면 종료를 믿습니다
