"""첫 화면의 **구간 고르기**와 상단 배지 — 지켜야 하는 선들.

1. 멈춤 단추는 없습니다. 멈춘 화면은 지금을 보여주는 척하며 과거에 섭니다.
   대신 구간을 고르고, 고른 구간은 **주소와 조건 줄에 적힙니다.**
2. 구간을 고르면 화면이 스스로 갱신하지 않습니다.
3. 상단 배지의 숫자는 **눌러서 그 목록으로** 갑니다. 숫자만 보여주고 어디서
   보는지 안 알려주면 읽은 사람이 탭을 뒤지며 같은 숫자를 다시 찾습니다.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from t2.server.core import Hub
from t2.server.page import View, render
from t2.server.page import draw, words
from t2.server.store import Store

PACKS = Path(__file__).resolve().parent.parent / "packs"
NOW = datetime(2026, 12, 12, 10, 0, tzinfo=UTC)
XID = "NVRM: Xid (PCI:0000:3b:00.0): 48, pid=1234, Double Bit ECC"


def hub(tmp_path: Path) -> Hub:
    return Hub(PACKS, Store(tmp_path / "t.db"))


def at(minutes: int) -> str:
    return (NOW + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def results(text: str) -> str:
    """목록 칸만. 호스트 고르기 칸은 좁히기와 **상관없이** 전부 들고 있습니다."""
    return text.split('<div id="results">', 1)[-1]


def page(h: Hub, view: View | None = None, now: datetime | None = None) -> str:
    return render(
        h.store.episodes(), h.titles(), h.store.hosts(), h.record_count,
        now=now or NOW, findings=h.store.findings(), packs=h.packs,
        pack_of=h.pack_of, view=view, moments=h.store.moments(), records=h.by_id,
    )


# ── 구간 ─────────────────────────────────────────────────────


def test_the_pause_button_is_gone(tmp_path):
    assert "일시정지" not in page(hub(tmp_path))


def test_the_range_is_picked_to_the_minute(tmp_path):
    text = page(hub(tmp_path))
    assert 'name="start"' in text and 'name="end"' in text
    # 날짜만 고르는 칸이면 분을 못 고릅니다.
    assert text.count('type="datetime-local"') == 2


def test_a_picked_range_is_written_in_the_address(tmp_path):
    v = View(start="2026-12-12T08:00", end="2026-12-12T09:30")
    assert "start=2026-12-12T08%3A00" in v.link()
    assert "end=2026-12-12T09%3A30" in v.link()


def test_a_picked_range_shows_up_as_a_condition(tmp_path):
    v = View(start="2026-12-12T08:00", end="2026-12-12T09:30")
    names = [name for name, _, _ in v.scope()]
    assert "구간" in names
    assert "2026-12-12 08:00 ~ 2026-12-12 09:30" in page(hub(tmp_path), view=v)


def test_one_end_of_the_range_is_enough(tmp_path):
    assert words.picked("2026-12-12T08:00", None).endswith("부터")
    assert words.picked(None, "2026-12-12T09:30").endswith("까지")
    assert "구간" in [name for name, _, _ in View(start="2026-12-12T08:00").scope()]


def test_a_picked_range_beats_the_period_box(tmp_path):
    """둘 다 걸어 두고 한쪽만 듣는 화면은 0건이 왜 0건인지 못 읽게 만듭니다."""
    v = View(since="1h", start="2026-12-12T08:00")
    names = [name for name, _, _ in v.scope()]
    assert "구간" in names and "기간" not in names


def test_a_picked_range_stops_the_page_refreshing(tmp_path):
    h = hub(tmp_path)
    assert 'data-refresh="30"' in page(h)
    picked = page(h, view=View(start="2026-12-12T08:00"))
    assert 'data-refresh="0"' in picked
    # 스크립트가 없는 화면도 같이 멈춰야 합니다.
    assert "http-equiv=\"refresh\"" not in picked


def test_only_what_happened_in_the_range_is_shown(tmp_path):
    h = hub(tmp_path)
    h.take("gpu-07", "dmesg", XID, at(-120))
    h.take("gpu-08", "dmesg", XID, at(-10))

    whole = results(page(h))
    assert "gpu-07" in whole and "gpu-08" in whole

    narrow = results(page(h, view=View(start="2026-12-12T09:30", end="2026-12-12T10:00")))
    assert "gpu-08" in narrow
    assert "gpu-07" not in narrow


def test_a_range_with_no_timezone_is_read_as_the_screen_reads_it(tmp_path):
    """브라우저는 시간대를 안 적어 보냅니다. UTC 로 읽으면 아홉 시간 어긋납니다."""
    seoul = datetime(2026, 12, 12, 19, 0, tzinfo=UTC).astimezone()
    got = words.moment("2026-12-12T08:00", seoul)
    assert got is not None and got.utcoffset() == seoul.utcoffset()


# ── 상단 배지 ────────────────────────────────────────────────


def test_the_live_count_links_to_those_incidents():
    pill, _ = draw.status(None, 2, 5, 0)
    assert "진행중인 장애 2건" in pill
    assert 'href="./?since=live"' in pill


def test_the_other_counts_link_somewhere_too():
    assert 'href="./"' in draw.status(None, 0, 5, 0)[0]
    assert 'href="./?tab=collect"' in draw.status(None, 0, 0, 3)[0]


def test_nothing_to_see_is_not_a_link():
    pill, _ = draw.status(None, 0, 0, 0)
    assert "감지된 장애 없음" in pill
    assert "href" not in pill


def test_the_link_drops_the_filters_that_were_on():
    """상단 바는 전체로 센 수입니다. 조건을 들고 가면 눌러서 나온 목록이 그
    수보다 적어집니다."""
    pill, _ = draw.status(None, 2, 5, 0)
    assert "host=" not in pill and "pack=" not in pill
