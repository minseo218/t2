"""운영 대시보드 — **지켜야 하는 선**들.

1. 지표가 안 오면 **못 보는 레코드**로 셉니다. 원인을 이슈와 설정으로 가릅니다.
2. 긁기가 실패하면 "끊김" 입니다. 로그에만 찍고 화면이 모르면 안 됩니다.
3. 줄이 들어온 사실은 남기되 **내용은 안 남깁니다.**
4. 버전 검토는 사람의 결정을 남깁니다. 범위 밖으로 나갔다가 다시 들어오거나,
   "필요 없다" 고 한 뒤 호스트가 늘면 다시 미확인입니다.
5. 첫 점검에서 본 것은 "새로 걸림" 이 아닙니다.
6. 다른 사이트에서 쏜 폼은 받지 않습니다. 누가 정했는지 없이는 정하지 않습니다.
7. 화면마다 바깥을 가리키는 태그가 없습니다.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.request import HTTPRedirectHandler, Request, build_opener

import pytest

from t2.server.app import serve
from t2.server.core import Hub
from t2.server.review import Reviewer
from t2.server.scrape import Scraper, Target
from t2.server.store import Store
from t2.server.watch import watch
from t2.server.web.context import Ctx

PACKS = Path(__file__).resolve().parent.parent / "packs"
NOW = datetime(2026, 11, 23, 9, 0, tzinfo=UTC)


def at(minutes: int = 0) -> str:
    return (NOW + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def hub(tmp_path: Path) -> Hub:
    return Hub(PACKS, Store(tmp_path / "t.db"))


# ── 수집 ─────────────────────────────────────────────────────

DEFAULT_DCGM = 'DCGM_FI_DEV_GPU_TEMP{gpu="0"} 41\nDCGM_FI_DEV_ROW_REMAP_FAILURE{gpu="0"} 0\n'
NEWEST_DCGM = 'DCGM_FI_DEV_GPU_TEMP_CELSIUS{gpu="0"} 41\nDCGM_FI_DEV_ROW_REMAP_FAILED{gpu="0"} 0\n'


def test_a_metric_that_never_arrives_blinds_its_record(tmp_path):
    """기본 설정의 exporter 는 DBE 를 안 냅니다. **GPU-0003 이 영영 안 걸립니다.**"""
    h = hub(tmp_path)
    h.take_metrics("gpu-01", DEFAULT_DCGM, "dcgm", at())
    w = watch(h, NOW)
    assert "GPU-0003" in w.blind["gpu-01"]
    (gap,) = [g for g in w.gaps if g.name == "DCGM_FI_DEV_ECC_DBE_VOL_TOTAL"]
    assert gap.cause == "default-off" and gap.kind == "설정"
    assert gap.line.startswith("DCGM_FI_DEV_ECC_DBE_VOL_TOTAL")


def test_a_metric_under_another_name_is_an_exporter_version_issue(tmp_path):
    """같은 값이 다른 이름으로 오면 **설정을 켜는 걸로 안 풀립니다.** 판 차이입니다."""
    h = hub(tmp_path)
    taken = h.take_metrics("gpu-03", NEWEST_DCGM, "dcgm", at())
    assert "DCGM_FI_DEV_ROW_REMAP_FAILURE" in taken.missing
    (one,) = h.store.scrapes()
    assert one.also == {"DCGM_FI_DEV_ROW_REMAP_FAILURE": "DCGM_FI_DEV_ROW_REMAP_FAILED"}
    (gap,) = [g for g in watch(h, NOW).gaps if g.name == "DCGM_FI_DEV_ROW_REMAP_FAILURE"]
    assert gap.cause == "renamed" and gap.kind == "이슈"
    assert gap.arrived_as == {"gpu-03": "DCGM_FI_DEV_ROW_REMAP_FAILED"}


def test_an_unsupported_name_is_said_to_be_unfixable_by_settings(tmp_path):
    h = hub(tmp_path)
    h.take_metrics("gpu-01", DEFAULT_DCGM, "dcgm", at())
    (gap,) = [g for g in watch(h, NOW).gaps if g.name == "DCGM_FI_DEV_GPU_TEMP_MARGIN_CELSIUS"]
    assert gap.cause == "unsupported" and gap.kind == "제약"


def test_a_failed_scrape_is_recorded_as_down(tmp_path):
    """못 긁은 걸 로그에만 찍으면 화면은 **끊긴 줄 모릅니다.**"""
    h = hub(tmp_path)
    target = Target(url="http://127.0.0.1:9/metrics", host="gpu-04", every=60, timeout=1)
    why = Scraper(h, [target], log=open("/dev/null", "w")).once(target)  # noqa: SIM115
    assert why
    (row,) = h.store.targets()
    assert row["error"] and row["fails"] == 1
    (feed,) = [m for host in watch(h, NOW).hosts for m in host.metrics]
    assert feed.state == "down"


def test_a_scrape_that_stopped_long_ago_reads_as_late(tmp_path):
    h = hub(tmp_path)
    h.take_metrics("gpu-05", DEFAULT_DCGM, "dcgm", at(-120))
    (feed,) = [m for host in watch(h, NOW).hosts for m in host.metrics]
    assert feed.state == "late"


def test_lines_are_counted_not_kept(tmp_path, live):
    """안 걸린 줄은 안 남깁니다. **몇 줄이 언제 왔는지만** 셉니다."""
    call, h = live
    body = {"host": "web-01", "source": "dmesg", "lines": ["eth0: Link is Up", "audit: ok"]}
    status, _ = call("POST", "/lines", json.dumps(body).encode(), {"Content-Type": "application/json"})
    assert status == 200
    assert h.store.count() == 0
    (row,) = h.store.heards()
    assert (row["host"], row["source"], row["lines"], row["hits"]) == ("web-01", "dmesg", 2, 0)


# ── 버전 검토 ────────────────────────────────────────────────

DRIVER = "components:\n  nvidia-driver: 535.129.03\n"


def reviewer(tmp_path) -> tuple[Hub, Reviewer]:
    h = hub(tmp_path)
    r = Reviewer(h)
    h.reviewer = r
    return h, r


def test_the_first_review_is_a_baseline_not_news(tmp_path):
    """첫날 수백 건이 전부 "새로 걸림" 이면 그 말이 아무 뜻이 없어집니다."""
    h, r = reviewer(tmp_path)
    h.store.put_standing("gpu-01", DRIVER, at())
    r.run(at())
    ctx = Ctx(h, NOW)
    assert ctx.active
    assert not any(ctx.is_new(row) for row in ctx.active)


def test_a_new_host_after_not_needed_reopens_the_item(tmp_path):
    """"필요 없다" 는 그때 본 호스트에 대한 결정입니다. 새 호스트는 아무도 안 봤습니다."""
    h, r = reviewer(tmp_path)
    h.store.put_standing("gpu-01", DRIVER, at())
    r.run(at())
    key = h.store.reviews()[0]["key"]
    assert r.decide([key], "not_needed", "당직", "") == 1
    h.store.put_standing("gpu-02", DRIVER, at(60))
    r.run(at(60))
    row = {x["key"]: x for x in h.store.reviews()}[key]
    assert row["state"] == "open"
    assert sorted(row["hosts"]) == ["gpu-01", "gpu-02"]


def test_an_upgrade_moves_items_out_of_range_and_a_downgrade_brings_them_back(tmp_path):
    h, r = reviewer(tmp_path)
    h.store.put_standing("gpu-01", DRIVER, at())
    r.run(at())
    key = h.store.reviews()[0]["key"]
    r.decide([key], "needed", "당직", "다음 점검 때")
    h.store.put_standing("gpu-01", "components:\n  nvidia-driver: 99999.0\n", at(10))
    r.run(at(10))
    assert {x["key"]: x for x in h.store.reviews()}[key]["gone_at"] == at(10)
    h.store.put_standing("gpu-01", DRIVER, at(20))
    r.run(at(20))
    back = {x["key"]: x for x in h.store.reviews()}[key]
    assert back["gone_at"] is None and back["state"] == "open"


def test_every_decision_is_logged_with_who(tmp_path):
    h, r = reviewer(tmp_path)
    h.store.put_standing("gpu-01", DRIVER, at())
    r.run(at())
    key = h.store.reviews()[0]["key"]
    r.decide([key], "needed", "민서", "12월")
    (log,) = h.store.review_logs()
    assert (log["who"], log["before"], log["after"], log["note"]) == ("민서", "open", "needed", "12월")


# ── HTTP ──────────────────────────────────────────────────────


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


@pytest.fixture
def live(tmp_path):
    h = hub(tmp_path)
    h.reviewer = Reviewer(h)
    httpd = serve(h, "127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    opener = build_opener(_NoRedirect)

    def call(method, path, body=None, headers=None):
        request = Request(base + path, data=body, method=method, headers=headers or {})
        try:
            with opener.open(request, timeout=10) as answer:
                return answer.status, answer.read().decode("utf-8")
        except Exception as exc:  # noqa: BLE001 — HTTPError 도 답입니다 (303 포함)
            code = getattr(exc, "code", 0)
            read = getattr(exc, "read", lambda: b"")
            call.headers = dict(getattr(exc, "headers", {}) or {})
            return code, read().decode("utf-8")

    try:
        yield call, h
    finally:
        httpd.shutdown()
        httpd.server_close()


PAGES = ["/", "/hosts", "/collect", "/detect", "/review", "/settings", "/settings?tab=records",
         "/settings?tab=packs", "/settings?tab=targets", "/settings?tab=server", "/report"]


def test_every_page_answers_and_fetches_nothing_from_outside(live):
    call, h = live
    call("PUT", "/standing/gpu-01", DRIVER.encode())
    h.reviewer.run()
    call("POST", "/metrics?host=gpu-01&source=dcgm", DEFAULT_DCGM.encode())
    for path in PAGES:
        status, text = call("GET", path)
        assert status == 200, (path, text[:300])
        for bad in ("<script", "<link", "@import", "src=", 'href="http', "url(http"):
            assert bad not in text, (path, bad)


def test_the_detect_page_never_says_it_is_over(live):
    call, h = live
    h.take("web-01", "dmesg", "Out of memory: Killed process 1 (python)", at(-600))
    status, text = call("GET", "/detect")
    assert status == 200
    assert "해소" not in text
    assert "마지막 발생" in text


def test_the_old_address_goes_to_the_detect_page(live):
    call, _ = live
    status, _ = call("GET", "/?host=web-01")
    assert status == 303
    assert call.headers.get("Location") == "detect?host=web-01"


def test_a_form_from_another_site_is_refused(live):
    call, h = live
    call("PUT", "/standing/gpu-01", DRIVER.encode())
    h.reviewer.run()
    key = h.store.reviews()[0]["key"]
    body = f"key={key}&state=needed&who=x".encode()
    status, _ = call("POST", "/review", body, {"Origin": "http://evil.example",
                                               "Content-Type": "application/x-www-form-urlencoded"})
    assert status == 403
    assert h.store.reviews()[0]["state"] == "open"


def test_a_decision_needs_a_name(live):
    call, h = live
    call("PUT", "/standing/gpu-01", DRIVER.encode())
    h.reviewer.run()
    key = h.store.reviews()[0]["key"]
    status, _ = call("POST", "/review", f"key={key}&state=needed".encode(),
                     {"Content-Type": "application/x-www-form-urlencoded"})
    assert status == 400


def test_a_decision_redirects_back_and_remembers_the_name(live):
    call, h = live
    call("PUT", "/standing/gpu-01", DRIVER.encode())
    h.reviewer.run()
    key = h.store.reviews()[0]["key"]
    body = f"key={key}&state=needed&who=%EB%AF%BC%EC%84%9C&back=g-nvidia-driver-535-129-03".encode()
    status, _ = call("POST", "/review", body, {"Content-Type": "application/x-www-form-urlencoded"})
    assert status == 303
    assert call.headers["Location"] == "review?saved=1&as=needed#g-nvidia-driver-535-129-03"
    assert "t2who=" in call.headers.get("Set-Cookie", "")
    assert h.store.reviews()[0]["state"] == "needed"


def test_a_redirect_never_leaves_the_site(live):
    call, h = live
    call("PUT", "/standing/gpu-01", DRIVER.encode())
    h.reviewer.run()
    key = h.store.reviews()[0]["key"]
    body = f"key={key}&state=needed&who=x&page=//evil.example/&back=%0d%0aX".encode()
    status, _ = call("POST", "/review", body, {"Content-Type": "application/x-www-form-urlencoded"})
    assert status == 303
    assert call.headers["Location"] == "review?saved=1&as=needed"


def test_review_export_has_stable_keys(live):
    call, h = live
    call("PUT", "/standing/gpu-01", DRIVER.encode())
    h.reviewer.run()
    status, text = call("GET", "/review.json")
    data = json.loads(text)
    assert status == 200 and data["schema"] == 1 and data["items"]
    one = data["items"][0]
    assert one["key"] == f"{one['record_id']}|{one['component']}|{one['installed']}"
    assert one["hosts"] == ["gpu-01"]


def test_the_detect_page_stacks_by_severity(tmp_path):
    """급한 것이 위입니다. **심각이 높음보다 먼저** 섭니다."""
    from t2.server.page import render

    h = hub(tmp_path)
    h.take("db-01", "dmesg", "mce: [Hardware Error]: Machine check events logged", at())
    h.take("web-01", "dmesg", "Out of memory: Killed process 1 (python)", at())
    text = render(h.store.episodes(), h.titles(), h.store.hosts(), h.record_count, now=NOW,
                  packs=h.packs, pack_of=h.pack_of, records=h.by_id, moments=h.store.moments())
    assert text.index('id="sev-critical"') < text.index('id="sev-high"')


# ── 수신 이력 ────────────────────────────────────────────────


def test_arrivals_are_kept_as_a_24_hour_strip(tmp_path):
    """마지막 한 번만 들고 있으면 "새벽에 한 시간 끊겼다" 를 아무도 모릅니다."""
    h = hub(tmp_path)
    h.take_metrics("gpu-01", DEFAULT_DCGM, "dcgm", at(-300))
    h.take_metrics("gpu-01", DEFAULT_DCGM, "dcgm", at())
    (feed,) = [m for host in watch(h, NOW).hosts for m in host.metrics]
    assert len(feed.history) == 48
    states = [s for s, _ in feed.history]
    assert states.count("none") == 46  # 받은 칸 둘, 나머지는 회색으로 남습니다
    assert set(states) - {"none"} == {"partial"}


def test_a_name_the_exporter_cannot_enable_does_not_paint_the_feed_amber(tmp_path):
    """켤 수 없는 이름까지 노랑으로 칠하면 모든 길이 늘 노랑이라 경고가 배경음이 됩니다.
    **이름은 그대로 안 온다고 세고**, 레코드도 못 보는 것으로 셉니다."""
    h = hub(tmp_path)
    full = "".join(
        f'{n}{{gpu="0"}} 0\n' for n in sorted(h.wants["dcgm"]) if n != "DCGM_FI_DEV_GPU_TEMP_MARGIN_CELSIUS"
    )
    h.take_metrics("gpu-02", full, "dcgm", at())
    w = watch(h, NOW)
    (feed,) = [m for host in w.hosts for m in host.metrics]
    assert feed.state == "ok"
    assert feed.missing == ["DCGM_FI_DEV_GPU_TEMP_MARGIN_CELSIUS"]
    assert "GPU-0009" in w.blind["gpu-02"]


def test_with_no_metric_feed_at_all_the_metric_records_are_blind(tmp_path):
    """지표 길이 하나도 없는 설치에서 "못 보는 레코드 0건" 은 거짓말입니다."""
    h = hub(tmp_path)
    w = watch(h, NOW)
    assert {"GPU-0003", "GPU-0009", "GPU-0010", "GPU-0015"} <= w.blind_records


def test_scrape_errors_are_said_in_plain_words():
    from t2.server.watch import plain_error

    said = plain_error("<urlopen error [Errno 61] Connection refused>")
    assert said.startswith("연결 거부") and "Errno 61" in said
