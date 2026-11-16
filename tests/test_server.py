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

import yaml
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from t2.loader import load_masks
from t2.normalize import captured, normalize
from t2.server.core import Hub
from t2.server.page import render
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


def page(h: Hub, now: datetime | None = None) -> str:
    return render(
        h.store.episodes(), h.titles(), h.store.hosts(), h.record_count, now=now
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
    assert "걸린 것 없음" in text
    assert f"레코드 {h.record_count}건" in text


def test_the_page_fetches_nothing_from_outside(tmp_path):
    """폐쇄망에 올라갑니다. CDN 한 줄이 섞이면 화면이 깨집니다."""
    h = hub(tmp_path)
    h.take("web-01", "journal", OOM, at())
    assert "http://" not in page(h)
    assert "https://" not in page(h)


def test_a_log_line_cannot_inject_markup(tmp_path):
    """원본 줄을 그대로 보여주는 화면이라 **반드시** 막아야 합니다."""
    h = hub(tmp_path)
    nasty = OOM + " <script>alert(1)</script>"
    h.take("web-01", "journal", nasty, at())
    text = page(h)
    assert "<script>" not in text
    assert "&lt;script&gt;" in text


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
