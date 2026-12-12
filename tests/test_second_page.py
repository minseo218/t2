"""두 번째 화면(/second/)의 감지 화면 — **지켜야 하는 선**들.

엔진·저장의 선은 test_server.py 가 봅니다. 여기는 화면만 봅니다.

1. 화면에 **"해소"가 없습니다.** 침묵은 끝났다는 뜻이 아닙니다.
2. 화면이 바깥을 안 봅니다. 폐쇄망에 올라갑니다.
3. 걸린 게 없을 때 **몇 건과 대조했는지** 같이 보여줍니다.
"""

from __future__ import annotations


from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from t2.server.core import Hub
from t2.server.web.detect import View, render
from t2.server.store import Store

OOM = "kernel: Out of memory: Killed process 1234 (python3) total-vm:92341820kB"
XID = "NVRM: Xid (PCI:0000:{slot}:00.0): 48, pid={pid}, Double Bit ECC"

PACKS = Path(__file__).resolve().parent.parent / "packs"


def hub(tmp_path: Path) -> Hub:
    return Hub(PACKS, Store(tmp_path / "t.db"))


def at(minutes: int = 0) -> str:
    when = datetime(2026, 11, 16, 3, 12, tzinfo=UTC) + timedelta(minutes=minutes)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


# ── 화면 ──────────────────────────────────────────────────


def page(h: Hub, now: datetime | None = None, view: View | None = None) -> str:
    """서버가 넘기는 것을 **그대로** 넘깁니다.

    화면만 따로 부르면 근거 칸과 팩 칸이 테스트에서 통째로 빠집니다 — 실제로
    그 상태로 한 번 놓쳤습니다.
    """
    return render(
        h.store.episodes(),
        h.titles(),
        h.store.hosts(),
        h.record_count,
        now=now,
        findings=h.store.findings(),
        packs=h.packs,
        pack_of=h.pack_of,
        view=view,
        moments=h.store.moments(),
        records=h.by_id,
    )


def test_the_page_never_says_it_is_over(tmp_path):
    """**이 테스트가 이 프로젝트의 선입니다.**

    줄이 안 들어오는 건 끝난 것일 수도, 로그 길이 끊긴 것일 수도, journald 가
    폭주를 억제하고 있는 것일 수도 있습니다(기본값 30초 10000줄). 셋이 똑같이
    조용해 보입니다. 우리가 못 보는 걸 봤다고 적으면 제일 큰 장애에서 제일
    먼저 틀립니다.
    """
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    text = page(h, now=datetime(2026, 11, 16, 9, 0, tzinfo=UTC))
    assert "해소" not in text
    assert "마지막 발생" in text


def test_a_pack_with_no_records_is_not_hidden(tmp_path):
    """레코드 0건인 팩을 숨기면, 안 깔린 것과 구분이 안 됩니다."""
    h = hub(tmp_path)
    empty = [p for p in h.packs if p.records == 0]
    if not empty:
        pytest.skip("레코드 0건인 팩이 없습니다")
    assert "레코드 없음" in page(h)


def test_narrowing_says_what_it_narrowed_to(tmp_path):
    """좁혀 놓고 0건이라고 적으면 **거짓말이 됩니다.** 범위를 같이 적습니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    text = page(h, view=View(host="db-99"))
    assert "db-99" in text
    assert "감지 안됨" in text
    assert "필터가 걸려 있어" in text


def test_episodes_are_split_by_what_the_engine_concluded(tmp_path):
    """아는 문제와 가능성을 한 표에 섞으면, 초안에 걸린 심각 한 건이
    검증된 높음 위로 올라옵니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    text = page(h)
    assert "Known" in text


def test_each_occurrence_says_when_it_happened(tmp_path):
    """처음과 마지막 두 칸은 2건이 1분 안에 난 것과 열 시간에 걸쳐 두 번 난
    것을 **똑같이 적습니다.** 건건이 찍어야 구분이 됩니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    h.take("web-01", "journal", OOM, at(90))
    # 화면은 시각을 **화면 시계의 시간대 하나로** 찍습니다. 여기서는 UTC 로 둡니다.
    text = page(h, now=datetime(2026, 11, 16, 9, 0, tzinfo=UTC))
    assert "11-16 03:12:00" in text
    assert "11-16 04:42:00" in text


def test_everything_at_once_is_said_not_drawn(tmp_path):
    """폭이 0인 축에 막대를 세우면 거짓말이 됩니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    h.take("web-01", "journal", OOM, at())
    text = page(h)
    assert "<svg" not in text
    assert "동시 발생" in text


def test_a_row_says_whether_this_happened_before(tmp_path):
    """한 대만 그러면 그 장비 문제고, 여러 대면 드라이버나 설정 쪽입니다.
    조치가 통째로 갈리는 자리라 화면이 답해야 합니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    h.take("web-02", "journal", OOM, at(-600))
    text = page(h)
    assert "과거 이력" in text
    assert "발생 호스트 2대" in text


def test_the_first_time_is_not_claimed_as_a_fact(tmp_path):
    """허브를 세우기 전의 일은 모릅니다. "처음입니다" 가 사실처럼 읽히면
    안 됩니다 — 어디까지 본 것인지 같이 적습니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    text = page(h)
    assert "첫 발생" in text
    assert "T2 수집 시작 이후 기준" in text


def test_history_is_not_cut_down_by_the_host_filter(tmp_path):
    """호스트로 좁혔다고 과거가 줄어들면, 다른 장비에서도 난 사실이 숨습니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    h.take("web-02", "journal", OOM, at(-600))
    text = page(h, view=View(host="web-01"))
    assert "발생 호스트 2대" in text


def test_a_matched_row_shows_why_and_what_to_do(tmp_path):
    """레코드 id 를 들고 다른 창에서 찾게 하면 새벽에 그걸 안 합니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    text = page(h)
    assert "판정 기준" in text
    assert "조치" in text
    record = h.by_id["LNX-0001"]
    assert record.workaround.strip().splitlines()[0] in text


def test_the_page_fetches_nothing_from_outside(tmp_path):
    """폐쇄망에 올라갑니다. CDN 한 줄이 섞이면 화면이 깨집니다.

    **주소가 글로 적히는 건 받아오는 게 아닙니다.** 레코드의 출처는 보여줘야
    하는 근거라 그대로 찍되, 누를 수 있게는 두지 않습니다 — 폐쇄망에서 눌러도
    안 열리고, 그러면 화면이 깨진 것으로 읽힙니다. 그래서 막아야 할 것은
    "http" 라는 글자가 아니라 **바깥을 가리키는 태그**입니다.
    """
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    text = page(h)
    # 스크립트는 페이지 안에 적힌 것만 됩니다. 속성 붙은 <script ...> 는 바깥 것입니다.
    assert "<script " not in text
    assert "@import" not in text
    assert "<link" not in text
    assert "src=" not in text
    assert 'href="http' not in text
    assert "url(http" not in text


def test_a_log_line_cannot_inject_markup(tmp_path):
    """원본 줄을 그대로 보여주는 화면이라 **반드시** 막아야 합니다."""
    h = hub(tmp_path)
    nasty = OOM + " <script>alert(1)</script>"
    h.take("web-01", "journal", nasty, at())
    text = page(h)
    assert "<script>alert(1)" not in text
    assert "&lt;script&gt;" in text


# ── 호스트 ──────────────────────────────────────────────


def test_a_host_that_only_sends_metrics_is_still_a_host(tmp_path):
    """지표만 보낸 호스트를 0대로 세면, 아래 지표 칸과 숫자가 서로 어긋납니다."""
    h = hub(tmp_path)
    h.take_metrics("gpu-node-01", 'DCGM_FI_DEV_ECC_CURRENT{gpu="0"} 1\n', "dcgm", at())
    from t2.server.web import hosts
    from t2.server.web.context import Ctx

    text = hosts.render(Ctx(h))
    assert "gpu-node-01" in text
    assert "등록된 호스트 없음" not in text


# ── 지표 — 사건과 상태를 가릅니다 ──────────────────────────

SCRAPE = """# HELP T_MARGIN margin
T_MARGIN{{gpu="0"}} {margin}
T_LATCH{{gpu="0"}} {latch}
"""


# ── 지표가 안 오는 걸 조용히 넘기지 않습니다 ────────────────


LIVE_DCGM = """# HELP DCGM_FI_DEV_SM_CLOCK SM clock frequency (in MHz).
DCGM_FI_DEV_SM_CLOCK{gpu="0",UUID="GPU-aaaa"} 1980
DCGM_FI_DEV_GPU_TEMP{gpu="0",UUID="GPU-aaaa"} 41
DCGM_FI_DEV_ECC_DBE_AGG_TOTAL{gpu="0",UUID="GPU-aaaa"} 0
"""
"""진짜 dcgm-exporter 가 기본 설정으로 내보내는 모양.

**팩이 보는 이름이 하나도 없습니다.** 지어낸 게 아니라 실제로 돌고 있는
exporter 에서 받아 본 것입니다 — `DCGM_FI_DEV_ECC_DBE_VOL_TOTAL` 은
`etc/default-counters.csv` 에서 주석 처리되어 있고, `ECC_MODE` 는 그 파일에
아예 없습니다.
"""


def test_the_page_says_which_metrics_never_arrive(tmp_path):
    h = Hub(PACKS, Store(tmp_path / "t.db"))
    h.take_metrics("gpu-node-01", LIVE_DCGM, "dcgm", at())
    text = render(
        [], h.titles(), [], h.record_count, scrapes=h.store.scrapes()
    )
    assert "지표 미수집" in text
    assert "DCGM_FI_DEV_ECC_CURRENT" in text


def test_a_scrape_that_has_everything_says_nothing_alarming(tmp_path):
    """다 오면 조용해야 합니다. 안 그러면 경고가 배경음이 됩니다."""
    h = Hub(PACKS, Store(tmp_path / "t.db"))
    full = "".join(
        f'{name}{{gpu="0"}} 0\n' for name in sorted(h.wants.get("dcgm", set()))
    )
    taken = h.take_metrics("gpu-07", full, "dcgm", at())
    assert taken.missing == []
    text = render([], h.titles(), [], h.record_count, scrapes=h.store.scrapes())
    assert "지표 미수집" not in text


