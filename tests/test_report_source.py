"""보고서 **원문** — 지켜야 하는 선들.

1. 모르는 칸을 채우지 않습니다. 조치한 시각과 사업 영향은 비워서 내보냅니다.
2. 조용해졌다고 끝났다고 적지 않습니다.
3. 네 칸이 늘 있습니다. 비어 있어도 칸은 있어야 보고서를 쓰는 사람이
   무엇을 더 적어야 하는지 압니다.
4. 원문은 화면이 요약하기 전의 글을 그대로 들고 있습니다.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from t2.server.core import Hub
from t2.server.store import Store
from t2.server.web import source
from t2.server.web.context import Ctx

PACKS = Path(__file__).resolve().parent.parent / "packs"
NOW = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
XID = "NVRM: Xid (PCI:0000:3b:00.0): 48, pid=1234, Double Bit ECC"


def hub(tmp_path: Path) -> Hub:
    return Hub(PACKS, Store(tmp_path / "t.db"))


def at(minutes: int) -> str:
    return (NOW + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def one(tmp_path: Path, *minutes: int) -> Ctx:
    h = hub(tmp_path)
    for m in (minutes or (-90, -80, -5)):
        h.take("gpu-07", "dmesg", XID, at(m))
    return Ctx(h, now=NOW)


# ── 안 채우는 것 ─────────────────────────────────────────────


def test_the_time_of_the_fix_is_left_empty(tmp_path):
    """T2 는 누가 언제 무엇을 했는지 모릅니다. 비워서 내보냅니다."""
    x = source.as_json(one(tmp_path), days=7)["장애"][0]
    assert x["조치한_시각"] == {"한_일": None, "시각": None, "적은_사람": None}


def test_business_impact_is_left_empty(tmp_path):
    x = source.as_json(one(tmp_path), days=7)["장애"][0]
    assert x["영향도"]["사업_영향"] is None


def test_quiet_is_never_written_as_over(tmp_path):
    """줄이 끊긴 것과 끝난 것은 다릅니다."""
    ctx = one(tmp_path, -600, -500)
    data = source.as_json(ctx, days=7)
    assert data["장애"][0]["영향도"]["지금"] == "quiet"
    # 머리말은 "해소로 적지 마세요" 라고 경고합니다. 장애 본문만 봅니다.
    body = source.as_markdown(ctx, days=7).split("---", 1)[1]
    for word in ("해소", "복구 완료", "정상화", "끝났"):
        assert word not in body


def test_the_limits_are_written_at_the_top(tmp_path):
    data = source.as_json(one(tmp_path), days=7)
    assert data["읽기_전에"]
    assert "## 이 글을 쓰기 전에" in source.as_markdown(one(tmp_path), days=7)


# ── 채우는 것 ────────────────────────────────────────────────


def test_the_four_sections_are_always_there(tmp_path):
    x = source.as_json(one(tmp_path), days=7)["장애"][0]
    for key in ("원인", "영향도", "조치_방법", "조치한_시각"):
        assert key in x
    text = source.as_markdown(one(tmp_path), days=7)
    for head in ("### 1. 장애 원인", "### 2. 장애 영향도",
                 "### 3. 조치 방법", "### 4. 조치한 시각"):
        assert head in text


def test_the_cause_says_what_it_matched_on(tmp_path):
    """규칙표 레코드는 all/none 으로 적힙니다. 그것도 근거입니다."""
    x = source.as_json(one(tmp_path), days=7)["장애"][0]
    assert x["원인"]["무엇을_보고"]
    assert x["원인"]["실제로_들어온_줄"]


def test_the_fix_comes_from_the_record_not_from_us(tmp_path):
    ctx = one(tmp_path)
    x = source.as_json(ctx, days=7)["장애"][0]
    record = ctx.hub.by_id[x["record_id"]]
    assert x["조치_방법"]["레코드가_적어_둔_것"] == record.workaround


def test_how_long_it_ran_is_counted(tmp_path):
    x = source.as_json(one(tmp_path, -90, -80, -5), days=7)["장애"][0]
    assert x["영향도"]["이어진_시간"] == "1시간 25분"
    assert x["영향도"]["건수"] == 3


def test_the_grounds_travel_with_it(tmp_path):
    x = source.as_json(one(tmp_path), days=7)["장애"][0]
    assert x["근거"]["판정_때_레코드"]
    assert x["근거"]["지금_레코드와"] == "same"


def test_nothing_found_still_says_what_it_checked(tmp_path):
    ctx = Ctx(hub(tmp_path), now=NOW)
    data = source.as_json(ctx, days=7)
    assert data["장애"] == []
    assert data["대조한_것"]["레코드"] > 0
    assert "감지된 장애 없음" in source.as_markdown(ctx, days=7)


def test_the_window_is_honoured(tmp_path):
    h = hub(tmp_path)
    h.take("gpu-07", "dmesg", XID, at(-60 * 24 * 20))
    ctx = Ctx(h, now=NOW)
    assert source.as_json(ctx, days=1)["장애"] == []
    assert source.as_json(ctx, days=30)["장애"]


def test_it_is_json_that_a_machine_can_read(tmp_path):
    text = source.json_text(one(tmp_path), days=7)
    back = json.loads(text)
    assert back["schema"] == source.SCHEMA
    assert back["장애"][0]["key"].count("|") == 2
