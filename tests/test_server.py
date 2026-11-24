"""T2 서버 — 설계에서 **지켜야 하는 선**들.

서버는 판정을 안 바꿉니다. 받아서 걸린 것만 남기고 묶어 보여 줄 뿐입니다.
그래서 여기서 못 박는 것은 판정의 정확도가 아니라 **경계**입니다.

1. 안 걸린 줄은 **안 남습니다.** 그게 "매칭된 줄만 들고 있다"는 약속입니다.
2. 버전만 보는 레코드는 안 남습니다. 상시 사실만으로 걸려서 **줄마다** 쌓입니다.
3. 같은 레코드라도 **장치가 다르면 다른 사건**입니다. 조치할 카드가 다릅니다.
4. 화면에 **"해소"가 없습니다.** 침묵은 끝났다는 뜻이 아닙니다.
5. 화면이 바깥을 안 봅니다. 폐쇄망에 올라갑니다.
6. 걸린 게 없을 때 **몇 건과 대조했는지** 같이 보여줍니다. 커버리지가 침묵에
   숨으면 "해당 없음"이 "괜찮다"로 읽힙니다.
"""

from __future__ import annotations

import json
from dataclasses import replace

import yaml
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from t2.loader import load_masks
from t2.normalize import captured, normalize
from t2.server.core import Hub
from t2.server.page import View, render
from t2.server.store import Store

OOM = "kernel: Out of memory: Killed process 1234 (python3) total-vm:92341820kB"
XID = "NVRM: Xid (PCI:0000:{slot}:00.0): 48, pid={pid}, Double Bit ECC"

PACKS = Path(__file__).resolve().parent.parent / "packs"


def hub(tmp_path: Path) -> Hub:
    return Hub(PACKS, Store(tmp_path / "t.db"))


def at(minutes: int = 0) -> str:
    when = datetime(2026, 11, 16, 3, 12, tzinfo=UTC) + timedelta(minutes=minutes)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


# ── 무엇을 남기고 무엇을 버리는가 ─────────────────────────────


def test_a_line_that_matches_nothing_leaves_nothing(tmp_path):
    """안 걸린 줄은 **지나갑니다.** 여기가 무너지면 로그 수집기가 됩니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", "systemd[1]: Started Daily apt activities.", at())
    assert h.store.count() == 0
    assert h.store.episodes() == []


def test_a_matching_line_is_kept_with_its_verdict(tmp_path):
    h = hub(tmp_path)
    taken = h.take("web-01", "journal", OOM, at())
    assert taken.matched == ["LNX-0001"]
    assert taken.stored == 1
    assert h.store.count() == 1


def test_version_only_records_are_not_piled_up_per_line(tmp_path):
    """버전만 보는 레코드는 **상시 사실만으로** 걸립니다.

    남기면 줄 하나 받을 때마다 그 호스트의 버전 레코드가 전부 쌓입니다.
    그건 발생이 아니라 그 호스트의 성질이라 점검(`t2 scan`)이 할 일입니다.
    """
    h = hub(tmp_path)
    h.store.put_standing(
        "gpu-07",
        "components:\n  nvidia-driver: 535.129.03\n",
        at(),
    )
    for n in range(5):
        h.take("gpu-07", "journal", f"sshd[{n}]: Accepted publickey", at(n))
    assert h.store.count() == 0


def test_logs_inside_an_uploaded_standing_file_are_dropped(tmp_path):
    """누가 통짜 env.yaml 을 올려도 **상시 사실만** 씁니다.

    안 버리면 어제 로그가 오늘 들어오는 줄마다 같이 걸려서, 지나간 장애가
    줄 수만큼 다시 발생합니다.
    """
    h = hub(tmp_path)
    h.store.put_standing(
        "gpu-07",
        "components:\n  kernel: 5.15.0-91-generic\n"
        "observations:\n"
        f"  - source: journal\n    text: {OOM!r}\n",
        at(),
    )
    h.take("gpu-07", "journal", "sshd[1]: Accepted publickey", at())
    assert h.store.count() == 0


def test_signatures_still_match_without_any_standing_facts(tmp_path):
    """상시 사실이 없어도 시그니처는 걸립니다. 없는 건 **버전 축뿐**입니다."""
    h = hub(tmp_path)
    assert h.store.get_standing("새서버") is None
    assert h.take("새서버", "journal", OOM, at()).matched == ["LNX-0001"]


# ── 묶기 ──────────────────────────────────────────────────


def test_the_same_record_on_two_cards_is_two_episodes(tmp_path):
    """GPU 3번과 5번이 둘 다 Xid 48이면 **조치할 카드가 둘**입니다."""
    h = hub(tmp_path)
    h.take("gpu-07", "dmesg", XID.format(slot="3b", pid=1), at(0))
    h.take("gpu-07", "dmesg", XID.format(slot="5e", pid=2), at(1))
    h.take("gpu-07", "dmesg", XID.format(slot="3b", pid=3), at(40))

    episodes = {e.label: e for e in h.store.episodes()}
    assert len(episodes) == 2
    assert episodes["PCI:0000:3b:00.0"].hits == 2
    assert episodes["PCI:0000:5e:00.0"].hits == 1


def _sent(h, lines, start=0):
    return [h.take("gpu-07", "dmesg", line, at(start + n)).matched for n, line in enumerate(lines)]


def test_a_repeat_count_is_counted_across_lines(tmp_path):
    """줄이 하나씩 오면 `times` 가 매번 1입니다. **최근 줄을 같이 봐야** 셉니다.

    11/23 전에는 같은 디스크의 I/O 오류가 몇 번 오든 LNX-0009 가 영영 안 걸렸습니다.
    그리고 다른 디스크에 한 번 난 것은 세지 않습니다(`per: DEVICE`).
    """
    h = hub(tmp_path)
    got = _sent(h, [f"I/O error, dev sda, sector {n}" for n in range(3)])
    assert got == [[], [], ["LNX-0009"]]
    assert _sent(h, ["I/O error, dev sdb, sector 9"], start=3) == [[]]


def test_old_lines_fall_out_of_the_count(tmp_path):
    """팩의 `freshness` 보다 묵은 줄은 같이 세지 않습니다 — 엔진도 그건 "방금" 이 아닙니다."""
    h = hub(tmp_path)
    got = [h.take("gpu-07", "dmesg", "I/O error, dev sda, sector 1", at(n * 30)).matched for n in range(3)]
    assert got == [[], [], []]


def test_a_pair_on_one_card_is_seen_even_across_lines(tmp_path):
    """Xid 171 과 63 은 **다른 줄**입니다. 같은 카드면 드레인 분기, 다른 카드면 아닙니다.

    (11/24 카탈로그 개편 전에는 이 분기가 48 에 있었습니다.)
    """
    h = hub(tmp_path)
    got = _sent(h, [
        "NVRM: Xid (PCI:0000:3b:00): 171, DRAM",
        "NVRM: Xid (PCI:0000:5e:00): 63, row remap",
        "NVRM: Xid (PCI:0000:5e:00): 171, DRAM",
    ])
    assert got == [["GPU-XID-171"], ["GPU-XID-063"], ["GPU-XID-171-WITH-63-64"]]


def test_a_withdrawn_record_is_not_stored(tmp_path):
    """철회된 레코드로 "알려진 문제입니다" 를 남기면 **없는 문제를 보고**하는 것입니다."""
    h = hub(tmp_path)
    withdrawn = {r.id for r in h.records if r.withdrawn}
    assert "GPU-XID-048-WITH-63-64" in withdrawn
    got = _sent(h, ["NVRM: Xid (PCI:0000:3b:00): 63, x", "NVRM: Xid (PCI:0000:3b:00): 48, DBE"])
    assert not withdrawn & {rid for one in got for rid in one}


def test_a_time_window_counts_by_the_time_each_line_came(tmp_path):
    """vector 가 보낸 줄에는 시각이 안 찍혀 있습니다. **받은 줄의 시각**으로 셉니다."""
    from t2.loader import record_from

    h = hub(tmp_path)
    burst = record_from({
        "id": "CE-BURST", "title": "정정 오류가 몰립니다", "status": "verified",
        "decided_by": ["signature"],
        "signatures": [{"source": "dmesg", "pattern": "CE memory read error", "times": 3, "within": "2m"}],
    })
    h.on_symptom = [burst]
    h._shapes = {"dmesg": {"CE memory read error"}}
    line = "EDAC MC0: 1 CE memory read error on CPU_SrcID#0"
    spread = [h.take("gpu-07", "dmesg", line, at(n * 3)).matched for n in range(3)]   # 3분 간격
    assert spread == [[], [], []]
    close = [h.take("gpu-07", "dmesg", line, at(7 + n)).matched for n in range(2)]    # 6분 줄에 이어 1분 간격
    assert close == [[], ["CE-BURST"]]


def test_a_restart_does_not_forget_the_count(tmp_path):
    """최근 줄이 메모리에만 있으면 서버를 다시 띄운 직후 **덜 셉니다.** 파일에 둡니다."""
    h = hub(tmp_path)
    _sent(h, [f"I/O error, dev sda, sector {n}" for n in range(2)])
    again = hub(tmp_path)  # 같은 파일로 새로 띄웁니다
    assert _sent(again, ["I/O error, dev sda, sector 2"], start=2) == [["LNX-0009"]]


def _recent_rows(h) -> list[str]:
    with h.store._db() as db:
        return [r["line"] for r in db.execute("SELECT line FROM recent ORDER BY id")]


def test_only_lines_in_a_known_shape_are_kept_as_recent(tmp_path):
    """최근 줄에도 **안 걸리는 줄은 안 남습니다.** 로그 수집기가 되면 안 됩니다.

    시그니처에 걸리는 줄은 남깁니다 — 아직 아무 레코드도 안 걸렸어도(I/O 오류 첫 번째)
    다음 줄의 판정을 바꾸니까요.
    """
    h = hub(tmp_path)
    h.take("gpu-07", "dmesg", "systemd[1]: Started Daily apt activities.", at(0))
    h.take("gpu-07", "dmesg", "I/O error, dev sda, sector 1", at(0))
    assert _recent_rows(h) == ["I/O error, dev sda, sector 1"]
    assert h.store.count() == 0          # 발생 기록에는 아직 없습니다


def test_recent_lines_are_dropped_once_they_are_stale(tmp_path):
    """`freshness` 가 지난 줄은 지웁니다. 쌓아 두면 그게 로그 보관소입니다."""
    h = hub(tmp_path)
    h.take("gpu-07", "dmesg", "I/O error, dev sda, sector 1", at(0))
    h.take("gpu-07", "dmesg", "I/O error, dev sda, sector 2", at(60))
    assert _recent_rows(h) == ["I/O error, dev sda, sector 2"]


def test_a_recent_line_is_not_stored_again_under_a_new_line(tmp_path):
    """최근 줄을 같이 본다고, 10분 전 줄의 레코드가 **새 줄의 발생으로** 또 쌓이면 안 됩니다."""
    h = hub(tmp_path)
    h.take("gpu-07", "dmesg", XID.format(slot="3b", pid=1), at(0))
    h.take("gpu-07", "dmesg", "NVRM: Xid (PCI:0000:3b:00.0): 79, GPU has fallen off the bus", at(1))
    assert sorted((e.record_id, e.hits) for e in h.store.episodes()) == [
        ("GPU-XID-048", 1),
        ("GPU-XID-079", 1),
    ]


def test_an_episode_spans_from_the_first_line_to_the_last(tmp_path):
    h = hub(tmp_path)
    for n in (0, 5, 35):
        h.take("web-01", "journal", OOM, at(n))
    one = h.store.episodes()[0]
    assert (one.first_at, one.last_at, one.hits) == (at(0), at(35), 3)


def test_hosts_that_only_send_lines_are_still_listed(tmp_path):
    """상시 사실이 없는 호스트를 목록에서 빼면 **절반만 보고 있는 걸** 숨깁니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    assert h.store.hosts() == [("web-01", None)]


# ── 가린 값 ───────────────────────────────────────────────


def test_the_first_mask_wins_when_two_share_a_name(tmp_path):
    """팩이 PCI 주소를 좁은 것 → 넓은 것 순으로 두 번 겁니다.

    뒤엣것이 덮으면 `.0` 이 떨어진 짧은 주소가 이겨서, 같은 카드가 두 에피소드로
    갈립니다. `normalize()` 는 먼저 건 것이 이기므로 여기도 같아야 합니다.
    """
    masks = load_masks(PACKS / "nvidia-gpu")
    line = XID.format(slot="3b", pid=1)
    assert captured(line, masks, "dmesg") == {"PCI_ADDR": "PCI:0000:3b:00.0"}
    assert "<PCI_ADDR>" in normalize(line, masks, "dmesg")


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
    assert "조용함" in text


def test_a_line_that_just_arrived_reads_as_still_coming(tmp_path):
    h = hub(tmp_path)
    now = datetime(2026, 11, 16, 3, 13, tzinfo=UTC)
    h.take("web-01", "journal", OOM, at())
    assert "진행중" in page(h, now=now)


def test_an_empty_board_still_says_how_many_records_it_checked(tmp_path):
    """"해당 없음" 세 글자만 보여주면 커버리지가 침묵에 숨습니다."""
    h = hub(tmp_path)
    text = page(h)
    assert "감지 안됨" in text
    assert f"레코드 {h.record_count}건" in text


def test_an_empty_board_still_says_what_it_is_watching(tmp_path):
    """걸린 게 없는 화면이 **무엇을 보고 있는지**는 답해야 합니다.

    "아무 일 없음"과 "아무것도 안 보고 있음"이 똑같이 그려지면, 팩이 통째로
    빠진 채 몇 달이 지나도 아무도 모릅니다.
    """
    h = hub(tmp_path)
    text = page(h)
    for pack in h.packs:
        assert pack.name in text


def test_a_pack_with_no_records_is_not_hidden(tmp_path):
    """레코드 0건인 팩을 숨기면, 안 깔린 것과 구분이 안 됩니다."""
    h = hub(tmp_path)
    empty = [p for p in h.packs if p.records == 0]
    if not empty:
        pytest.skip("레코드 0건인 팩이 없습니다")
    assert "레코드 없음" in page(h, view=View(tab="packs"))


def test_narrowing_says_what_it_narrowed_to(tmp_path):
    """좁혀 놓고 0건이라고 적으면 **거짓말이 됩니다.** 범위를 같이 적습니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    text = page(h, view=View(host="db-99"))
    assert "db-99" in text
    assert "감지 안됨" in text
    assert "필터 적용 중" in text


def test_a_host_filter_leaves_the_other_hosts_out(tmp_path):
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    h.take("web-02", "journal", OOM, at())
    only = page(h, view=View(host="web-01"))
    # 표에는 한 줄만 남습니다.
    assert only.count('data-label="호스트"') == 1
    # 그래도 호스트 목록에는 남습니다 — 어디를 봐야 하는지를 답하는 자리라
    # 늘 전체를 셉니다. 여기서 빼면 다른 장비가 멀쩡해 보입니다.
    assert "web-02" in only


def test_episodes_are_split_by_what_the_engine_concluded(tmp_path):
    """알려진 문제와 추정을 한 표에 섞으면, 초안에 걸린 심각 한 건이
    검증된 높음 위로 올라옵니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    text = page(h)
    assert 'id="v-known"' in text
    assert "알려진 문제" in text


def test_each_occurrence_says_when_it_happened(tmp_path):
    """처음과 마지막 두 칸은 2건이 1분 안에 난 것과 열 시간에 걸쳐 두 번 난
    것을 **똑같이 적습니다.** 건건이 찍어야 구분이 됩니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    h.take("web-01", "journal", OOM, at(90))
    text = page(h)
    assert "11-16 03:12:00" in text
    assert "11-16 04:42:00" in text


def test_two_or_more_draws_the_shape_over_time(tmp_path):
    """몇 건인지보다 **언제 몰렸는지**가 답에 가깝습니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    h.take("web-01", "journal", OOM, at(90))
    assert "<svg" in page(h)


def test_everything_at_once_is_said_not_drawn(tmp_path):
    """폭이 0인 축에 막대를 세우면 거짓말이 됩니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    h.take("web-01", "journal", OOM, at())
    text = page(h)
    assert "<svg" not in text
    assert "같은 시각" in text


def test_one_occurrence_draws_nothing(tmp_path):
    """점 하나짜리 그래프는 아무 말도 안 하면서 자리만 차지합니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    assert "<svg" not in page(h)


def test_a_row_says_whether_this_happened_before(tmp_path):
    """한 대만 그러면 그 장비 문제고, 여러 대면 드라이버나 설정 쪽입니다.
    조치가 통째로 갈리는 자리라 화면이 답해야 합니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    h.take("web-02", "journal", OOM, at(-600))
    text = page(h)
    assert "이전 발생" in text
    assert "호스트 2대에서 났습니다" in text


def test_the_first_time_is_not_claimed_as_a_fact(tmp_path):
    """허브를 세우기 전의 일은 모릅니다. "처음입니다" 가 사실처럼 읽히면
    안 됩니다 — 어디까지 본 것인지 같이 적습니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    text = page(h)
    assert "처음입니다" in text
    assert "수집 시작 이후 기준" in text


def test_history_is_not_cut_down_by_the_host_filter(tmp_path):
    """호스트로 좁혔다고 과거가 줄어들면, 다른 장비에서도 난 사실이 숨습니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    h.take("web-02", "journal", OOM, at(-600))
    text = page(h, view=View(host="web-01"))
    assert "호스트 2대에서 났습니다" in text


def test_a_matched_row_shows_why_and_what_to_do(tmp_path):
    """레코드 id 를 들고 다른 창에서 찾게 하면 새벽에 그걸 안 합니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    text = page(h)
    assert "왜 걸렸나" in text
    assert "조치" in text
    record = h.by_id["LNX-0001"]
    assert record.workaround.strip().splitlines()[0] in text


def test_a_host_with_nothing_says_so(tmp_path):
    h = hub(tmp_path)
    h.store.put_standing("idle-01", "components: {}", at())
    assert "감지 안됨" in page(h)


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
    # 스크립트는 **박아 넣은 것만** 있습니다. 받아오는 스크립트는 없습니다.
    assert text.count("<script") == 1
    assert "<script>" in text
    assert "fetch(location.href" in text  # 자기 자신만 다시 읽습니다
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
    assert "<script>alert" not in text
    assert "&lt;script&gt;alert" in text


# ── HTTP ──────────────────────────────────────────────────


@pytest.fixture
def live(tmp_path):
    """진짜 소켓에 띄웁니다. 핸들러를 직접 부르면 HTTP 가 안 끼어듭니다."""
    import threading
    from urllib.request import Request, urlopen

    from t2.server.app import serve

    httpd = serve(hub(tmp_path), "127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def call(method: str, path: str, body: bytes | None = None):
        request = Request(base + path, data=body, method=method)
        if body:
            request.add_header("Content-Type", "application/json")
        try:
            with urlopen(request, timeout=5) as answer:
                return answer.status, answer.read()
        except Exception as exc:  # HTTPError 도 답입니다
            return getattr(exc, "code", 0), getattr(exc, "read", lambda: b"")()

    try:
        yield call
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_health_says_how_many_records_are_loaded(live):
    status, body = live("GET", "/health")
    assert status == 200
    assert json.loads(body)["records"] > 0


def test_lines_without_a_host_are_refused(live):
    status, _ = live("POST", "/lines", json.dumps({"source": "journal"}).encode())
    assert status == 400


def test_a_line_goes_in_and_comes_back_grouped(live):
    status, body = live(
        "POST",
        "/lines",
        json.dumps({"host": "web-01", "source": "journal", "at": at(), "line": OOM}).encode(),
    )
    assert status == 200
    assert json.loads(body)["stored"] == 1

    status, body = live("GET", "/episodes")
    episodes = json.loads(body)["episodes"]
    assert [(e["record_id"], e["hits"]) for e in episodes] == [("LNX-0001", 1)]
    # 받는 쪽에 팩이 없을 수 있습니다. id 만 주면 거기서 번역을 다시 해야 합니다.
    assert episodes[0]["title"]


def test_standing_facts_can_be_uploaded_and_are_used(live):
    status, _ = live(
        "PUT", "/standing/gpu-07", b"components:\n  nvidia-driver: 535.129.03\n"
    )
    assert status == 200
    status, body = live("GET", "/episodes")
    assert status == 200


# ── 상시 사실만 뜨기 ──────────────────────────────────────


def test_collect_standing_leaves_the_logs_behind(tmp_path, capsys, monkeypatch):
    """`--standing` 은 **로그를 빼고** 올립니다.

    상시 사실은 장애 중에 안 바뀌니 서버가 멀쩡할 때 미리 뜨면 됩니다. 로그까지
    같이 보내면 이미 로그 길로 나가는 글을 한 벌 더 복사하는 셈입니다.
    """
    from t2 import cli

    class Taken:
        components = {"kernel": "6.8.0-40-generic"}
        hardware: dict = {}
        observations = [{"source": "dmesg", "at": at(), "text": OOM}]
        metrics = [{"source": "dcgm", "name": "X", "value": 1.0, "at": at()}]
        missed: list = []

    monkeypatch.setattr("t2.collect.collect", lambda packs, runner=None: Taken())

    out = tmp_path / "standing.yaml"
    assert cli.main(["collect", "--packs", str(PACKS), "--standing", "--out", str(out)]) == 0
    # 머리말 주석에 "--metrics" 라는 말이 나오므로 **글자가 아니라 칸**을 봅니다.
    body = yaml.safe_load(out.read_text(encoding="utf-8"))
    assert "observations" not in body
    assert "metrics" not in body
    assert body["components"] == {"kernel": "6.8.0-40-generic"}


# ── 지표 — 사건과 상태를 가릅니다 ──────────────────────────

SCRAPE = """# HELP T_MARGIN margin
T_MARGIN{{gpu="0"}} {margin}
T_LATCH{{gpu="0"}} {latch}
"""


def two_kinds(tmp_path: Path) -> Path:
    """게이지 하나, 래치 하나. 레코드가 **자기 종류를 선언**합니다."""
    pack = tmp_path / "packs" / "p"
    (pack / "issues").mkdir(parents=True)
    (pack / "components.yaml").write_text(
        "metrics:\n  - source: dcgm\n    names: [T_MARGIN, T_LATCH]\n", encoding="utf-8"
    )
    (pack / "issues" / "M-GAUGE.yaml").write_text(
        "id: M-GAUGE\ntitle: 온도 여유가 없습니다\nstatus: verified\nseverity: high\n"
        "decided_by: [metric]\nmetrics:\n  - name: T_MARGIN\n    condition: '<= 0'\n"
        "    kind: gauge\nreferences: [https://example.test/a]\n",
        encoding="utf-8",
    )
    (pack / "issues" / "M-LATCH.yaml").write_text(
        "id: M-LATCH\ntitle: 리맵이 실패했습니다\nstatus: verified\nseverity: high\n"
        "decided_by: [metric]\nmetrics:\n  - name: T_LATCH\n    condition: '> 0'\n"
        "    kind: latched\nreferences: [https://example.test/b]\n",
        encoding="utf-8",
    )
    return tmp_path / "packs"


def test_a_gauge_is_an_event_and_a_latch_is_a_state(tmp_path):
    """같은 스크랩인데 **놓이는 자리가 다릅니다.**"""
    h = Hub(two_kinds(tmp_path), Store(tmp_path / "t.db"))
    h.take_metrics("gpu-07", SCRAPE.format(margin=-2, latch=1), "dcgm", at())

    assert [e.record_id for e in h.store.episodes()] == ["M-GAUGE"]
    assert [f.record_id for f in h.store.findings()] == ["M-LATCH"]


def test_a_state_seen_again_is_not_a_second_incident(tmp_path):
    """ECC 가 꺼져 있는 걸 15초마다 쌓으면 하루에 5760건이 됩니다.

    그건 5760번 일어난 게 아니라 하루 종일 그랬던 것입니다.
    """
    h = Hub(two_kinds(tmp_path), Store(tmp_path / "t.db"))
    for n in range(20):
        h.take_metrics("gpu-07", SCRAPE.format(margin=5, latch=1), "dcgm", at(n))

    (one,) = h.store.findings()
    assert (one.first_at, one.last_at) == (at(0), at(19))  # 처음과 마지막만 움직입니다
    assert h.store.count() == 0


def test_a_gauge_that_comes_back_stops_being_recorded(tmp_path):
    """**여기가 수치 축의 값입니다.** 시그니처는 끝을 못 보는데 수치는 봅니다."""
    h = Hub(two_kinds(tmp_path), Store(tmp_path / "t.db"))
    h.take_metrics("gpu-07", SCRAPE.format(margin=-2, latch=0), "dcgm", at(0))
    h.take_metrics("gpu-07", SCRAPE.format(margin=-1, latch=0), "dcgm", at(1))
    h.take_metrics("gpu-07", SCRAPE.format(margin=7, latch=0), "dcgm", at(2))  # 식었습니다

    (one,) = h.store.episodes()
    assert one.hits == 2
    assert one.last_at == at(1)  # 돌아온 뒤로는 안 쌓입니다


def test_a_known_record_does_not_hide_the_others(tmp_path):
    """`judge()` 는 확실한 답이 있으면 나머지를 접습니다 — 장애의 답은 하나여야
    하니 맞습니다. 그런데 **점검 칸은 답이 아니라 걸려 있는 상태들**이고,
    서로 경쟁하지 않습니다. 접으면 DBE 가 난 카드에서 "ECC 가 꺼져 있다"가
    통째로 사라집니다.
    """
    h = Hub(PACKS, Store(tmp_path / "t.db"))
    scrape = (
        'DCGM_FI_DEV_ECC_DBE_VOL_TOTAL{gpu="3"} 2\n'
        'DCGM_FI_DEV_ECC_MODE{gpu="3"} 0\n'
    )
    h.take_metrics("gpu-07", scrape, "dcgm", at())
    assert sorted(f.record_id for f in h.store.findings()) == ["GPU-0003", "GPU-0015"]


def test_a_draft_record_is_marked_not_hidden(tmp_path):
    """초안은 Known 이 안 됩니다. 숨기지도 않지만 확정처럼 보이게 두지도 않습니다."""
    h = Hub(PACKS, Store(tmp_path / "t.db"))
    h.take_metrics("gpu-07", 'DCGM_FI_DEV_ECC_MODE{gpu="3"} 0\n', "dcgm", at())
    (one,) = h.store.findings()
    assert (one.record_id, one.status) == ("GPU-0015", "draft")
    assert "초안" in render([], h.titles(), [], h.record_count, findings=[one])


def test_two_cards_are_two_findings(tmp_path):
    h = Hub(two_kinds(tmp_path), Store(tmp_path / "t.db"))
    h.take_metrics(
        "gpu-07",
        'T_LATCH{gpu="0"} 1\nT_LATCH{gpu="5"} 1\n',
        "dcgm",
        at(),
    )
    assert sorted(f.label for f in h.store.findings()) == ["0", "5"]


def test_records_must_say_which_kind_they_are(tmp_path):
    """안 적으면 엔진이 게이지와 래치를 똑같이 봅니다. `verify` 가 막습니다."""
    from t2.loader import load_packs
    from t2.verify import unkinded_metrics

    pack = tmp_path / "packs" / "p"
    (pack / "issues").mkdir(parents=True)
    (pack / "issues" / "M-NOKIND.yaml").write_text(
        "id: M-NOKIND\ntitle: 종류를 안 적었습니다\nstatus: verified\n"
        "decided_by: [metric]\nmetrics:\n  - name: T_X\n    condition: '> 0'\n"
        "references: [https://example.test/c]\n",
        encoding="utf-8",
    )
    records, _, _ = load_packs(tmp_path / "packs")
    (problem,) = unkinded_metrics(records)
    assert problem.record_id == "M-NOKIND"
    assert "gauge" in problem.detail and "latched" in problem.detail


# ── 빨라진 길이 같은 답을 내는가 ──────────────────────────


def test_masking_once_gives_the_same_answer_as_masking_per_record(tmp_path):
    """가린 글을 레코드마다 다시 만들지 않습니다. **답이 달라지면 안 됩니다.**

    줄 하나를 레코드 907건마다 다시 가리면 `re.sub` 가 11000번 넘게 돕니다.
    가리는 건 마스크와 소스만 보고 하는 일이라 레코드와 무관합니다 — 한 번
    만들어 돌려씁니다. 이 테스트가 그 전제를 지킵니다.
    """
    from t2.judge import judge, masked, match
    from t2.loader import load_packs
    from t2.models import Environment, Observation

    records, masks, fresh = load_packs(PACKS)
    env = Environment(
        observations=[Observation(source="journal", text=OOM, at=at())],
        collected_at=at(),
    )
    shared = masked(env, masks)
    alone = [match(r, env, masks, fresh) for r in records]           # 레코드마다
    together = [match(r, env, masks, fresh, shared) for r in records]  # 한 번 만들어
    assert alone == together

    result = judge(records, env, masks, fresh)
    assert [e.record_id for e in result.evidence] == ["LNX-0001"]


def test_skipping_version_only_records_does_not_change_the_line_verdict(tmp_path):
    """줄을 볼 때는 사건 축을 가진 레코드만 봅니다.

    버전만 보는 레코드는 상시 사실만으로 걸려 `context` 로 가는데 서버는 그걸
    안 남깁니다. 안 쓸 것을 줄마다 계산하면 폭주할 때 그만큼 못 받습니다.
    **대신 판정이 달라지면 안 됩니다.**
    """
    from t2.judge import judge
    from t2.models import Environment, Observation

    h = Hub(PACKS, Store(tmp_path / "t.db"))
    h.store.put_standing("gpu-07", "components:\n  nvidia-driver: 535.129.03\n", at())
    env = replace(
        h.standing_env("gpu-07"),
        observations=[Observation(source="journal", text=OOM, at=at())],
        collected_at=at(),
    )
    whole = judge(h.records, env, h.masks, h.freshness)
    trimmed = judge(h.on_symptom, env, h.masks, h.freshness)
    assert whole.verdict is trimmed.verdict
    assert [e.record_id for e in whole.evidence] == [e.record_id for e in trimmed.evidence]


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


def test_a_scrape_with_none_of_our_names_is_not_silent(tmp_path):
    """**이게 이 변경의 본론입니다.**

    레코드가 거는 지표가 애초에 안 오면 그 레코드는 영영 안 걸립니다. 그런데
    발생 기록에는 아무것도 안 남으니 화면이 멀쩡해 보입니다. 오탐이 아니라
    미탐이고, 조용해서 더 위험합니다.
    """
    h = Hub(PACKS, Store(tmp_path / "t.db"))
    taken = h.take_metrics("gpu-node-01", LIVE_DCGM, "dcgm", at())

    assert taken.stored == 0
    assert "DCGM_FI_DEV_ECC_MODE" in taken.missing
    assert "DCGM_FI_DEV_ECC_DBE_VOL_TOTAL" in taken.missing

    (one,) = h.store.scrapes()
    assert (one.host, one.source, one.seen) == ("gpu-node-01", "dcgm", 0)
    assert sorted(one.missing) == one.missing  # 보기 좋게 정렬해 둡니다


def test_the_page_says_which_metrics_never_arrive(tmp_path):
    h = Hub(PACKS, Store(tmp_path / "t.db"))
    h.take_metrics("gpu-node-01", LIVE_DCGM, "dcgm", at())
    text = render(
        [], h.titles(), [], h.record_count, scrapes=h.store.scrapes(),
        view=View(tab="collect"),
    )
    assert "누락" in text
    assert "DCGM_FI_DEV_ECC_MODE" in text
    # 장애 탭에도 한 줄로 알립니다 — 못 보고 있다는 사실이 숨으면 안 됩니다.
    assert "누락" in render([], h.titles(), [], h.record_count, scrapes=h.store.scrapes())


def test_a_scrape_that_has_everything_says_nothing_alarming(tmp_path):
    """다 오면 조용해야 합니다. 안 그러면 경고가 배경음이 됩니다."""
    h = Hub(PACKS, Store(tmp_path / "t.db"))
    full = "".join(
        f'{name}{{gpu="0"}} 0\n' for name in sorted(h.wants.get("dcgm", set()))
    )
    taken = h.take_metrics("gpu-07", full, "dcgm", at())
    assert taken.missing == []
    for tab in (None, "collect", "hosts"):
        text = render([], h.titles(), [], h.record_count, scrapes=h.store.scrapes(),
                      view=View(tab=tab))
        assert "누락" not in text


def test_the_scrape_summary_is_overwritten_not_piled_up(tmp_path):
    h = Hub(PACKS, Store(tmp_path / "t.db"))
    for n in range(5):
        h.take_metrics("gpu-node-01", LIVE_DCGM, "dcgm", at(n))
    (one,) = h.store.scrapes()
    assert one.at == at(4)


def test_the_dbe_record_counts_the_driver_session_not_the_card_lifetime():
    """`ECC_DBE_AGG_TOTAL` 로 바꾸고 싶어지는 자리입니다. **바꾸면 안 됩니다.**

    기본 설정에서 `VOL` 은 주석 처리돼 안 들어오는데 `AGG` 는 들어옵니다.
    그래서 바꾸고 싶어집니다. 그런데 헤더가 둘을 갈라 적습니다 —
    311 volatile / 313 persistent, "monotonically increasing".

    `VOL` 은 드라이버 세션을 세고 `AGG` 는 카드 평생을 셉니다. 바꾸면 3년 전에
    나고 교체까지 끝난 카드가 영원히 걸립니다. 조치도 안 맞습니다 — "지금
    작업에서 빼라" 를 3년 전 이력에 대고 할 수 없습니다.

    안 들어오는 건 exporter 설정에서 고칩니다. docs/decisions.md 2026-11-17.
    """
    from t2.loader import load_packs

    records, _, _ = load_packs(PACKS)
    (dbe,) = [r for r in records if r.id == "GPU-0003"]
    names = [m.name for m in dbe.metrics]
    assert names == ["DCGM_FI_DEV_ECC_DBE_VOL_TOTAL"]
    assert not any("AGG" in n for n in names)


# ── 화면 — 쓰기 편하게 ─────────────────────────────────────


def test_the_page_refreshes_itself(tmp_path):
    """장애를 잡는 화면인데 사람이 새로고침을 눌러야 새 장애가 보이면 안 됩니다.
    스크립트가 꺼져 있어도 meta refresh 가 같은 일을 합니다."""
    text = page(hub(tmp_path))
    assert 'data-refresh="30"' in text
    assert '<noscript><meta http-equiv="refresh"' in text


def test_a_host_that_only_sends_metrics_is_still_a_host(tmp_path):
    """지표만 보낸 호스트를 0대로 세면, 아래 지표 칸과 숫자가 서로 어긋납니다."""
    h = hub(tmp_path)
    h.take_metrics("gpu-node-01", 'DCGM_FI_DEV_ECC_MODE{gpu="0"} 1\n', "dcgm", at())
    text = render(
        [], h.titles(), h.store.hosts(), h.record_count,
        scrapes=h.store.scrapes(), view=View(tab="hosts"),
    )
    assert "gpu-node-01" in text
    assert "연결된 호스트 없음" not in text


def test_a_missing_metric_says_what_it_blinds_and_how_to_fix_it(tmp_path):
    """지표 이름만 늘어놓으면 왜 문제인지, 무엇을 하라는 건지 모릅니다."""
    h = Hub(PACKS, Store(tmp_path / "t.db"))
    h.take_metrics("gpu-node-01", LIVE_DCGM, "dcgm", at())
    text = render(
        [], h.titles(), h.store.hosts(), h.record_count,
        scrapes=h.store.scrapes(), records=h.by_id, view=View(tab="collect"),
    )
    assert "감지 불가 레코드" in text
    assert "해결:" in text
    assert "GPU-0015" in text  # ECC_MODE 를 보는 레코드


def test_search_narrows_and_says_so(tmp_path):
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    h.take("db-01", "journal", OOM, at())
    text = page(h, view=View(q="db-01"))
    assert text.count('data-label="호스트"') == 1
    assert "검색 <b>db-01</b>" in text
    assert "모두 지우기" in text


def test_the_period_filter_drops_old_episodes_but_keeps_hosts(tmp_path):
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    now = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)
    text = page(h, now=now, view=View(since="1h"))
    assert 'data-label="호스트"' not in text
    assert "필터 적용 중" in text
    assert "web-01" in text  # 호스트 표에는 그대로 섭니다
    assert 'data-label="호스트"' in page(h, now=now, view=View(since="24h"))


def test_the_header_shows_everything_even_when_narrowed(tmp_path):
    """필터를 걸어 둔 채 다른 장비에 불이 나도 상단 바는 알려야 합니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    now = datetime(2026, 11, 16, 3, 13, tzinfo=UTC)
    text = page(h, now=now, view=View(host="db-99"))
    assert "진행중인 장애 1건" in text
    assert "<title>(1) T2" in text


def test_an_unknown_path_says_where_the_page_is(tmp_path):
    import threading
    import urllib.error
    import urllib.request

    from t2.server.app import serve

    server = serve(hub(tmp_path), port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/nope")
        assert "화면은 / 에 있습니다" in err.value.read().decode("utf-8")
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/?q=x&since=1h") as res:
            assert "검색 <b>x</b>" in res.read().decode("utf-8")
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/?tab=hosts") as res:
            assert 'href="?tab=hosts" aria-current="page"' in res.read().decode("utf-8")
    finally:
        server.shutdown()


def test_incidents_are_split_into_categories(tmp_path):
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    text = page(h)
    assert 'id="cats"' in text
    assert ">Linux<" in text
    only_gpu = page(h, view=View(pack="nvidia-gpu"))
    assert 'data-label="호스트"' not in only_gpu
    assert "분류 <b>GPU</b>" in only_gpu


def test_each_tab_renders(tmp_path):
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    for tab, expect in (("hosts", "web-01"), ("collect", "받은 지표 없음"), ("packs", "레코드")):
        text = page(h, view=View(tab=tab))
        assert expect in text
        assert 'aria-current="page"' in text


# ── 문제별 보기 · 호스트 상세 · 알림 · 내보내기 ───────────────


def test_the_problem_view_puts_one_record_on_one_row(tmp_path):
    """같은 문제가 여러 대에서 나면 한 줄입니다. 장비 문제인지 설정 문제인지가
    여기서 갈립니다."""
    h = hub(tmp_path)
    for host in ("web-01", "web-02", "web-03"):
        h.take(host, "journal", OOM, at())
    text = page(h, view=View(by="record"))
    assert text.count('data-row="rec|LNX-0001"') == 1
    assert "<b>3대</b>" in text
    assert "호스트별" in text
    # 건별 보기는 행마다 다른 장비 목록을 되풀이하지 않고 문제별 보기로 보냅니다.
    each = page(h)
    assert each.count('data-label="호스트"') == 3
    assert "호스트별로 보기" in each
    assert "?by=record&amp;q=LNX-0001" in each


def test_a_host_page_shows_its_versions_and_history(tmp_path):
    h = hub(tmp_path)
    h.take("gpu-07", "journal", OOM, at())
    h.store.put_standing(
        "gpu-07", "components:\n  nvidia-driver: '535.129.03'\nresource:\n  k8s.node.name: gpu-07\n", at()
    )
    text = render(
        h.store.episodes(), h.titles(), h.store.hosts(), h.record_count,
        findings=h.store.findings(), packs=h.packs, pack_of=h.pack_of,
        view=View(tab="hosts", host="gpu-07"), records=h.by_id,
        standing=h.store.get_standing("gpu-07"),
    )
    assert "535.129.03" in text
    assert "k8s.node.name" in text
    assert "장애 이력" in text
    assert "LNX-0001" in text


def test_a_host_page_without_versions_says_what_that_costs(tmp_path):
    h = hub(tmp_path)
    h.take("gpu-07", "journal", OOM, at())
    text = page(h, view=View(tab="hosts", host="gpu-07"))
    assert "버전 기준 레코드가 이 호스트에 적용되지 않습니다" in text


def test_the_page_carries_overall_counts_for_alerts(tmp_path):
    """새 장애 알림은 **좁히기와 상관없이** 전체 수가 늘었는지로 정합니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    now = datetime(2026, 11, 16, 3, 13, tzinfo=UTC)
    text = page(h, now=now, view=View(host="nobody"))
    assert 'data-live="1" data-total="1"' in text
    assert 'id="sound"' in text


def test_export_matches_what_the_screen_shows(tmp_path):
    from t2.server.page import export_csv

    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    h.take("db-01", "journal", OOM, at())
    args = dict(findings=h.store.findings(), packs=h.packs, pack_of=h.pack_of, records=h.by_id)
    full = export_csv(h.store.episodes(), h.titles(), h.store.hosts(), h.record_count, **args)
    assert full.startswith("﻿구분,")
    assert full.count("LNX-0001") == 2
    only = export_csv(h.store.episodes(), h.titles(), h.store.hosts(), h.record_count,
                      view=View(host="db-01"), **args)
    assert "db-01" in only and "web-01" not in only
    assert 'href="export.csv?host=db-01"' in page(h, view=View(host="db-01"))


def test_export_is_served_as_a_download(tmp_path):
    import threading
    import urllib.request

    from t2.server.app import serve

    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    server = serve(h, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/export.csv?q=web") as res:
            assert res.headers["Content-Type"].startswith("text/csv")
            assert "attachment" in res.headers["Content-Disposition"]
            assert "web-01" in res.read().decode("utf-8-sig")
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/?tab=hosts&host=web-01") as res:
            assert "장애 이력" in res.read().decode("utf-8")
    finally:
        server.shutdown()


# ── 아무 수집기나 꽂히는가 ────────────────────────────────────
#
# Vector 만 바깥에 {host, source, lines} 껍데기를 씌울 수 있습니다. 나머지
# 표준 수집기는 레코드 배열만 던집니다. 그걸 못 받으면 "이미 도는 수집기를
# 그대로 쓴다"가 말뿐이 됩니다.


def _hits(body):
    return [x["matched"] for x in json.loads(body)["hits"]]


def test_a_bare_array_with_host_in_the_url(live):
    """배열 본문 + 주소의 host·source. 이게 표준 수집기들의 모양입니다."""
    status, body = live(
        "POST", "/lines?host=gpu-07&source=dmesg",
        json.dumps([{"line": OOM}]).encode(),
    )
    assert status == 200
    assert json.loads(body)["stored"] == 1
    assert _hits(body) == [["LNX-0001"]]


def test_the_body_wins_over_the_url(live):
    """한 수집기가 여러 호스트의 줄을 모아 보낼 수 있습니다."""
    live("POST", "/lines?host=wrong&source=dmesg",
         json.dumps({"host": "gpu-07", "source": "dmesg",
                     "lines": [{"line": OOM}]}).encode())
    status, body = live("GET", "/episodes")
    assert {e["host"] for e in json.loads(body)["episodes"]} == {"gpu-07"}


def test_other_names_for_the_line_and_the_time(live):
    """journald 는 MESSAGE, Fluent Bit 의 http 출력은 date 로 보냅니다."""
    status, body = live(
        "POST", "/lines?host=gpu-07&source=dmesg",
        json.dumps([{"MESSAGE": OOM, "date": 1767225600.0}]).encode(),
    )
    assert status == 200
    assert _hits(body) == [["LNX-0001"]]
    _, found = live("GET", "/episodes")
    assert json.loads(found)["episodes"][0]["first_at"].startswith("2026-01-01")


def test_microseconds_are_not_read_as_seconds(live):
    """journald 는 마이크로초로 적습니다. 초로 읽으면 수만 년 뒤가 됩니다."""
    live("POST", "/lines?host=gpu-07&source=dmesg",
         json.dumps([{"MESSAGE": OOM,
                      "__REALTIME_TIMESTAMP": 1767225600000000}]).encode())
    _, body = live("GET", "/episodes")
    assert json.loads(body)["episodes"][0]["first_at"].startswith("2026-01-01")


def test_no_host_anywhere_is_still_refused(live):
    """주소에서도 받게 됐다고 아무거나 받지는 않습니다."""
    status, _ = live("POST", "/lines?source=dmesg",
                     json.dumps([{"line": OOM}]).encode())
    assert status == 400


# ── 수집기가 실제로 보내는 모양 ───────────────────────────────
#
# 문서에 "붙는다"고 적어 놓고 안 돌려 보면, 나중에 누가 믿고 갔다가 헤맵니다.
# 각 수집기가 **실제로 내보내는 본문**을 그대로 먹여 봅니다. 설정 파일이
# 맞는지는 이걸로 못 밝히지만, T2 쪽이 받는지는 밝힙니다.


@pytest.mark.parametrize(
    "what, body",
    [
        # Fluent Bit — [OUTPUT] Name http, Format json, json_date_format epoch
        ("fluent-bit", [{"date": 1767225600.0, "MESSAGE": OOM}]),
        # Fluentd — out_http, json_array true, time_type unixtime
        ("fluentd", [{"time": 1767225600, "message": OOM}]),
        # Vector — 껍데기 없이 그냥 보낼 때. journald 소스는 message 와
        # timestamp 로 적습니다. 이게 되니 payload_prefix 가 필요 없습니다.
        ("vector", [{"timestamp": "2026-01-01T00:00:00Z", "message": OOM}]),
        # Vector — payload_prefix 로 껍데기까지 씌울 때 (옛 설정)
        ("vector-wrapped", {"host": "gpu-07", "source": "dmesg",
                            "lines": [{"line": OOM, "at": "2026-01-01T00:00:00Z"}]}),
        # 줄만 달랑 오는 경우 (스크립트, curl)
        ("plain", [OOM]),
    ],
)
def test_what_each_collector_actually_sends(live, what, body):
    status, answer = live(
        "POST", "/lines?host=gpu-07&source=dmesg", json.dumps(body).encode()
    )
    assert status == 200, f"{what}: {answer!r}"
    got = json.loads(answer)
    assert got["stored"] == 1, f"{what}: {got}"
    assert [x["matched"] for x in got["hits"]] == [["LNX-0001"]], f"{what}: {got}"


def test_loki_push_is_refused_loudly(live):
    """Promtail·Alloy 는 **Loki 모양**으로 보냅니다. 아직 못 읽습니다.

    못 읽는 건 괜찮습니다. **조용히 200 을 돌려주는 게 문제**입니다 — 보내는
    쪽은 잘 가고 있다고 믿는데 화면에는 아무것도 안 뜹니다.
    """
    body = {"streams": [{"stream": {"host": "gpu-07"},
                         "values": [["1767225600000000000", OOM]]}]}
    status, _ = live("POST", "/lines?host=gpu-07&source=dmesg",
                     json.dumps(body).encode())
    assert status == 400
