"""**장애가 난 그 시각의 지표**를 봅니다.

지표 화면은 늘 지금까지만 그렸습니다. 범위 버튼이 1시간·6시간·24시간·7일인데
전부 지금 기준이라, 사흘 전 장애의 GPU 온도를 보려면 7일을 켜고 눈으로 그
지점을 찾아야 했습니다. 장애를 보다가 제일 먼저 하는 말이 "그때 온도가
어땠는데" 인데, 그 길이 없었습니다.

여기서 못 박는 것은 셋입니다.

1. 시각을 주면 **그 시각을 가운데** 두고 앞뒤로 그린다.
2. 지나간 때를 보고 있으면 **화면이 그렇다고 말한다** — 제일 오른쪽 값을
   지금 값으로 읽으면 "GPU 멀쩡하네" 하고 덮게 됩니다.
3. 감지 화면에서 **거기로 가는 길**이 있다.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from t2.server.store import Episode, Store
from t2.server.web import metrics
from t2.server.web.detect import gauge_link, gauge_span

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
NOW_MIN = int(NOW.timestamp() // 60)


def at_min(hour: int, minute: int = 0, day: int = 20) -> int:
    return int(datetime(2026, 12, day, hour, minute, tzinfo=UTC).timestamp() // 60)


# ── 어느 구간을 그리는가 ─────────────────────────────────────


def test_without_a_moment_it_ends_now():
    since, until = metrics.window(None, NOW_MIN, 60)
    assert until == NOW_MIN
    assert until - since + 1 == 60


def test_a_moment_sits_in_the_middle():
    """장애 **직전**이 어땠는지가 직후만큼 중요합니다."""
    since, until = metrics.window(at_min(3), NOW_MIN, 60)
    assert until == at_min(3) + 30
    assert abs((at_min(3) - since) - (until - at_min(3))) <= 1


def test_a_recent_moment_does_not_draw_the_future():
    """끝이 지금을 넘으면 폭은 그대로 두고 뒤로 당깁니다."""
    since, until = metrics.window(NOW_MIN - 5, NOW_MIN, 60)
    assert until == NOW_MIN
    assert until - since + 1 == 60


def test_the_width_is_always_the_span():
    for minutes in (60, 360, 1440, 10080):
        since, until = metrics.window(at_min(3), NOW_MIN, minutes)
        assert until - since + 1 == minutes


def test_a_time_we_cannot_read_is_just_now():
    assert metrics.moment("언제였더라") is None
    assert metrics.moment(None) is None
    assert metrics.moment("2026-12-20T03:00:00Z") == at_min(3)


# ── 화면 ────────────────────────────────────────────────────


def page(tmp_path, **kw):
    class Hub:
        store = Store(tmp_path / "m.db")

    class Ctx:
        hub = Hub()
        now = NOW
        nav = None

    for m in range(240):
        when = NOW - timedelta(minutes=239 - m)
        Hub.store.keep_readings("node-a", when.strftime("%Y-%m-%dT%H:%M:00Z"),
                                [("cpu", "", float(m % 90))])
    return metrics.render(Ctx(), **kw)


def test_looking_back_says_so(tmp_path):
    """이걸 안 적으면 제일 오른쪽 값이 지금 값인 줄 압니다."""
    text = page(tmp_path, span="1h", at="2026-12-20T10:00:00Z")
    assert "12-20 10:00 전후" in text
    assert "지금 값이 아닙니다" in text
    assert "지금 보기" in text


def test_looking_now_says_nothing_extra(tmp_path):
    text = page(tmp_path, span="1h")
    assert "지금 값이 아닙니다" not in text


def test_the_moment_gets_a_line(tmp_path):
    text = page(tmp_path, span="1h", at="2026-12-20T10:00:00Z")
    assert 'class="mark"' in text


def test_now_has_no_line(tmp_path):
    assert 'class="mark"' not in page(tmp_path, span="1h")


def test_the_column_is_not_called_now_when_looking_back(tmp_path):
    """지나간 때인데 칸 이름이 "지금" 이면 그 값이 현재인 줄 읽습니다."""
    text = page(tmp_path, span="1h", at="2026-12-20T10:00:00Z")
    assert "<th>그때</th>" in text


def test_range_buttons_keep_the_moment(tmp_path):
    """범위를 바꿔도 보던 때에 머뭅니다."""
    text = page(tmp_path, span="1h", at="2026-12-20T10:00:00Z")
    assert "span=6h" in text
    assert text.count("at=2026-12-20T10") >= 2


def test_a_bad_moment_falls_back_to_now(tmp_path):
    text = page(tmp_path, span="1h", at="언제였더라")
    assert "지금 값이 아닙니다" not in text
    assert 'class="panel g-card"' in text


def spiky(tmp_path, **kw):
    """한가운데만 치솟는 값. 창 끝에서는 멀쩡해 보입니다."""

    class Hub:
        store = Store(tmp_path / "s.db")

    class Ctx:
        hub = Hub()
        now = NOW
        nav = None

    for m in range(120):
        when = NOW - timedelta(minutes=119 - m)
        hot = 85.0 if 58 <= m <= 62 else 61.0
        Hub.store.keep_readings("node-a", when.strftime("%Y-%m-%dT%H:%M:00Z"),
                                [("gpu_temp", "GPU 0", hot)])
    return metrics.render(Ctx(), **kw)


def test_the_big_number_is_the_value_at_that_moment(tmp_path):
    """창 오른쪽 끝 값을 "그때" 라고 적으면 장애 한참 뒤의 멀쩡한 값을
    보고 덮습니다."""
    spike = (NOW - timedelta(minutes=60)).isoformat()
    text = spiky(tmp_path, span="1h", at=spike)
    assert "85.0℃" in text.split("값 표로 보기")[0]


def test_now_still_means_the_latest(tmp_path):
    text = spiky(tmp_path, span="1h")
    assert "61.0℃" in text.split("값 표로 보기")[0]


def test_an_empty_bucket_borrows_its_neighbour():
    """표시한 시각에 값이 없다고 비워 두면 보러 온 그 순간만 못 봅니다."""
    assert metrics._near([None, None, 7.0, None], 0) == 7.0
    assert metrics._near([1.0, None, 9.0], 1) in {1.0, 9.0}
    assert metrics._near([None, None], 1) is None


# ── 거기로 가는 길 ──────────────────────────────────────────


def test_the_span_is_the_narrowest_that_fits():
    assert gauge_span(timedelta(minutes=5)) == "1h"
    assert gauge_span(timedelta(hours=2)) == "6h"
    assert gauge_span(timedelta(hours=10)) == "24h"
    assert gauge_span(timedelta(days=3)) == "7d"


def test_the_link_carries_host_and_moment():
    where = gauge_link("node-7", "2026-12-16T08:44:17Z", "2026-12-16T08:51:45Z")
    assert where.startswith("metrics?")
    assert "host=node-7" in where
    assert "span=1h" in where
    assert "2026-12-16T08%3A44%3A17" in where


def test_no_link_when_the_time_is_unreadable():
    """엉뚱한 때를 열어 주느니 없는 게 낫습니다."""
    assert gauge_link("node-7", "언제였더라") == ""


def test_the_detect_screen_offers_the_way(tmp_path):
    from t2.server.web.detect import render

    e = Episode(host="node-7", record_id="LNX-0029", entity={},
                first_at="2026-12-16T08:44:44Z", last_at="2026-12-16T08:44:44Z",
                hits=1, severity="high", sample="x")
    text = render([e], {"LNX-0029": "ext4 저널이 중단됐습니다"}, ["node-7"], 10, now=NOW)
    assert "그때 지표" in text
    assert 'href="metrics?span=1h&amp;host=node-7&amp;at=2026-12-16T08%3A44%3A44' in text
