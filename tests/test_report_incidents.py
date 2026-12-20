"""보고서 화면의 장애별 처리 — 원인 · 영향도 · 조치 방법 · 조치한 시각.

1. 인쇄하는 화면에도 원문(report.json)의 네 칸이 장애마다 나옵니다.
2. 화면과 원문은 같은 덩어리에서 나옵니다. 장애 수가 같습니다.
3. 사람이 적은 것에는 "사람 기록" 표시가 붙습니다. T2 가 확인한 것과 섞이지 않습니다.
4. 아무도 안 적었으면 "미기록" 이고, 적을 곳(감지 화면)을 가리킵니다.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from t2.server.core import Hub
from t2.server.store import Store
from t2.server.web import notes, report, source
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


def page(h: Hub) -> str:
    return report.render(Ctx(h, now=NOW), days=7)


def test_the_printed_page_carries_the_four_columns(tmp_path):
    h = seeded(tmp_path)
    html = page(h)
    assert "2. 장애별 처리" in html
    for label in ("원인", "영향도", "조치 방법", "조치한 시각"):
        assert f'<th scope="row">{label}</th>' in html
    x = source.as_json(Ctx(h, now=NOW), days=7)["장애"][0]
    assert x["record_id"] in html
    assert "nf_conntrack: table full" in html  # 실제로 들어온 줄


def test_page_and_source_count_the_same_incidents(tmp_path):
    h = seeded(tmp_path)
    h.take("gpu-07", "dmesg", "NVRM: Xid (PCI:0000:3b:00.0): 48, pid=1234, Double Bit ECC", at(-5))
    data = source.as_json(Ctx(h, now=NOW), days=7)
    assert len(data["장애"]) >= 2
    assert page(h).count('class="panel flush inc"') == len(data["장애"])


def test_what_people_wrote_is_marked_as_theirs(tmp_path):
    h = seeded(tmp_path)
    key = notes.key_of(h.store.episodes()[0])
    h.store.note_add(key=key, kind="ack", text="", who="민서", at=at(-14), written=at(-14))
    h.store.note_add(key=key, kind="action", text="nf_conntrack_max 262144 → 524288",
                     who="민서", at=at(-10), written=at(-9))
    h.store.note_add(key=key, kind="impact", text="결제 API 5xx 3%", who="민서", at=at(-9), written=at(-9))

    html = page(h)
    assert "nf_conntrack_max 262144 → 524288" in html
    assert "결제 API 5xx 3%" in html
    assert report.PERSON in html
    assert "확인 <span class='when'>" in html
    assert "감지 화면에서 기록" not in html


def test_nothing_written_stays_empty_and_points_to_where_to_write(tmp_path):
    html = page(seeded(tmp_path))
    assert report.EMPTY in html
    assert report.PERSON not in html
    assert 'href="detect?host=k8s-node-1&amp;q=LNX-' in html


def test_what_people_wrote_is_escaped(tmp_path):
    h = seeded(tmp_path)
    key = notes.key_of(h.store.episodes()[0])
    h.store.note_add(key=key, kind="action", text="<script>alert(1)</script>",
                     who="<b>x</b>", at=at(-10), written=at(-10))
    html = page(h)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_no_incidents_says_so(tmp_path):
    html = page(Hub(PACKS, Store(tmp_path / "t.db")))
    assert "2. 장애별 처리" in html
    assert "감지 안됨" in html


def test_a_close_followed_by_new_lines_says_it_came_back(tmp_path):
    """종료를 적은 뒤에도 줄이 왔으면 보고서도 종료로 끝내지 않습니다(notes.current)."""
    h = seeded(tmp_path)
    key = notes.key_of(h.store.episodes()[0])
    h.store.note_add(key=key, kind="closed", text="", who="민서", at=at(-16), written=at(-16))
    assert "종료 뒤 재발" in page(h)

    h.store.note_add(key=key, kind="closed", text="", who="민서", at=at(-5), written=at(-5))
    assert "종료 뒤 재발" not in page(h)
