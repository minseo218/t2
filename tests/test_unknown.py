"""미분류 거르기 — 어느 레코드에도 안 걸린 줄 가운데 **장애로 볼 줄**만 남깁니다.

예전 서버의 Unknown 은 "안 걸린 줄 전부" 였습니다. 평소 줄과 새 장애가 같이 버려졌습니다.
여기서 못 박는 선:

1. 오류 신호가 없는 줄은 **여전히 아무것도 안 남깁니다.** 원문도 모양도.
2. 신호가 있어도 **원문은 안 남깁니다.** 호스트 이름·IP·pid 가 빠진 모양만.
3. 레코드 후보가 있던 줄(조건이 덜 찬 줄 포함)은 미분류가 아닙니다. 팩이 아는 모양입니다.
4. 팩의 가족 예시는 **가족에 걸리고 어느 레코드에도 안 걸립니다.** 그래야 예시입니다.
5. 늘 나던 오류는 접고, 모르는 번호는 매일 나도 안 접습니다.
6. 등급은 보낸 쪽이 적은 것만 씁니다. 본문을 보고 등급을 짐작하지 않습니다.
7. 등급이 낮거나 없어도 **팩이 정한 실패 낱말**이 있으면 남깁니다. 갈래는 따로입니다.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from t2.kb import validate_kb
from t2.loader import load_masks
from t2.normalize import normalize
from t2.otel import logs_in
from t2.server.core import Hub
from t2.server.store import Store
from t2.unknown import (
    Gate,
    gates_from,
    level_of,
    load_gates,
    otel_level,
    printk_level,
    shape_of,
    sort_out,
)

PACKS = Path(__file__).resolve().parent.parent / "packs"
XID_999 = "NVRM: Xid (PCI:0000:3b:00.0): 999, pid=4242, name=python, Unrecognized error"
ERR_LINE = "mydrv 0000:5e:00.0: firmware timeout after 3000 ms on gpu-07 from 10.1.2.3 pid 991"


def at(days: int = 0, minutes: int = 0) -> str:
    when = datetime(2026, 12, 14, 3, 0, tzinfo=UTC) + timedelta(days=days, minutes=minutes)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def hub(tmp_path) -> Hub:
    return Hub(PACKS, Store(tmp_path / "t.db"))


# ── ① 등급 ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("given, want", [
    (3, 3), ("3", 3), ("err", 3), ("ERROR", 3), ("Warning", 4), ("warn", 4),
    ("fatal", 2), ("CRITICAL", 2), ("emerg", 0), ("info", 6), ("debug", 7),
    (None, None), ("", None), ("loud", None), (9, None), ("12", None), (True, None),
])
def test_level_words_and_numbers(given, want):
    assert level_of(given) == want


@pytest.mark.parametrize("number, want", [
    (0, None), (1, 7), (5, 7), (9, 6), (13, 4), (17, 3), (20, 3), (21, 2), (24, 2), (25, None),
    ("17", 3), (None, None), ("x", None),
])
def test_otel_severity_numbers_follow_the_spec_ranges(number, want):
    assert otel_level(number) == want


def test_printk_head_is_a_level():
    assert printk_level("<3>i8042: Can't read CTR") == 3
    assert printk_level("i8042: <3> in the middle") is None


def test_otlp_carries_the_senders_level_and_nothing_else():
    """severityNumber → severityText → PRIORITY 순서. 셋 다 없으면 None 입니다."""

    def record(**extra):
        return {"timeUnixNano": "1765000000000000000", "body": {"stringValue": "x"}, **extra}

    payload = {"resourceLogs": [{
        "resource": {"attributes": [{"key": "host.name", "value": {"stringValue": "gpu-07"}}]},
        "scopeLogs": [{"logRecords": [
            record(severityNumber=17, severityText="INFO"),
            record(severityText="WARN"),
            record(attributes=[{"key": "PRIORITY", "value": {"stringValue": "2"}}]),
            record(body={"stringValue": "ERROR in the text is not a level"}),
        ]}],
    }]}
    assert [one.level for one in logs_in(payload).lines] == [3, 4, 2, None]


# ── 팩 선언 ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("raw, words", [
    ({"dmesg": {"level": "loud"}}, "등급 이름"),
    ({"dmesg": {"families": [{"name": "X", "pattern": "x"}]}}, "example"),
    ({"dmesg": {"families": [{"name": "X", "pattern": "(", "example": "x"}]}}, ""),
    ({"dmesg": {"colour": "red"}}, "모르는 칸"),
    ({"pod_log": {"level_from": "(ERROR) "}}, "level"),
    ({"dmesg": {"wording": {"pattern": "failed"}}}, "normal"),
    ({"dmesg": {"wording": {"pattern": "failed", "examples": ["x ok"], "normal": ["y"]}}}, "안 걸립니다"),
    ({"dmesg": {"wording": {"pattern": "failed", "examples": ["x failed"], "normal": ["0 failed"]}}},
     "normal 인데"),
])
def test_a_broken_declaration_fails_loudly(raw, words):
    """조용히 건너뛰면 가족이 영영 안 걸리는데 화면은 멀쩡해 보입니다."""
    with pytest.raises(Exception) as err:
        gates_from(raw, "p")
    assert words in str(err.value)


def test_packs_declare_gates_for_their_own_sources():
    gates = load_gates(PACKS)
    assert {"Xid", "SXid", "커널 BUG"} <= {f.name for f in gates["dmesg"].families}
    assert gates["pod_log"].level_from


FAMILIES = [(source, f) for source, gate in load_gates(PACKS).items() for f in gate.families]


@pytest.mark.parametrize("source, family", FAMILIES, ids=[f"{s}-{f.name}" for s, f in FAMILIES])
def test_every_family_example_is_a_real_unknown(tmp_path, source, family):
    """예시는 **가족에 걸리고 어느 레코드에도 안 걸려야** 합니다.

    레코드에 걸리는 줄을 예시로 두면 이 가족이 실제로 무엇을 받는지 아무도 모릅니다.
    """
    masks = load_masks(PACKS / family.pack)
    assert family.hit(normalize(family.example, masks, source)), "가린 뒤 패턴에 안 걸림"
    h = Hub(PACKS, Store(tmp_path / "t.db"))
    taken = h.take("gpu-07", source, family.example, at())
    assert taken.matched == []
    assert taken.unknown == "family"
    (seen,) = h.store.unknowns(today=at()[:10])
    assert seen.family == family.name


def test_kb_validate_catches_an_example_the_masks_break(tmp_path):
    """패턴이 `<PCI_ADDR>` 를 기다리는데 마스크가 없는 팩이면 영영 안 걸립니다."""
    pack = tmp_path / "packs" / "p"
    (pack / "issues").mkdir(parents=True)
    (pack / "pack.yaml").write_text("name: p\ndescription: x\nmaintainers: [a]\n", encoding="utf-8")
    (pack / "components.yaml").write_text(
        "unknown:\n  dmesg:\n    families:\n"
        "      - name: Xid\n        pattern: 'Xid \\(<PCI_ADDR>\\): (?P<code>\\d+)'\n"
        "        example: 'NVRM: Xid (PCI:0000:3b:00.0): 999, x'\n",
        encoding="utf-8",
    )
    errors = [m.message for m in validate_kb(tmp_path / "packs").errors]
    assert any("example" in m for m in errors)


def test_repo_packs_pass_validation():
    errors = [f"{m.path}: {m.message}" for m in validate_kb(PACKS).errors]
    assert errors == []


# ── 거르기 ────────────────────────────────────────────────────────────


def test_a_quiet_line_still_leaves_nothing(hub):
    """**신호가 없으면 지나갑니다.** 여기가 무너지면 T2 가 로그 수집기가 됩니다."""
    for level in (None, 4, 6):
        taken = hub.take("web-01", "journal", "systemd[1]: Started Daily apt activities.", at(),
                         level=level)
        assert taken.unknown == ""
    assert hub.store.count() == 0
    assert hub.store.unknowns(today=at()[:10]) == []


def test_an_error_line_keeps_only_its_shape(hub):
    """등급이 err 면 남깁니다. 호스트 이름·IP·pid·숫자는 빠집니다."""
    taken = hub.take("gpu-07", "dmesg", ERR_LINE, at(), level=3)
    assert taken.unknown == "level"
    (seen,) = hub.store.unknowns(today=at()[:10])
    assert seen.kind == "level" and seen.level == 3
    for leak in ("gpu-07", "10.1.2.3", "991", "3000", "0000:5e:00.0"):
        assert leak not in seen.shape
    assert "firmware timeout after" in seen.shape


def test_a_short_host_name_is_not_scrubbed_out_of_words(hub):
    """`db` 같은 두 글자 이름을 지우면 `mongodb` 가 `mongo<ID1>` 이 됩니다."""
    hub.take("db", "journal", "mongodb[812]: WiredTiger error: checkpoint failed", at(), level=3)
    (seen,) = hub.store.unknowns(today=at()[:10])
    assert "mongodb" in seen.shape and "<ID" not in seen.shape


def test_the_same_error_with_other_numbers_is_one_shape(hub):
    for n, pid in enumerate((991, 17, 30211)):
        hub.take("gpu-07", "dmesg", ERR_LINE.replace("991", str(pid)), at(minutes=n), level=3)
    (seen,) = hub.store.unknowns(today=at()[:10])
    assert seen.count == 3


def test_an_unknown_xid_is_kept_by_its_number(hub):
    """모르는 Xid 는 등급이 없어도 남고, **번호마다 따로** 셉니다."""
    hub.take("gpu-07", "dmesg", XID_999, at())
    hub.take("gpu-07", "dmesg", XID_999.replace("999", "998"), at())
    shapes = sorted((s.code, s.shape) for s in hub.store.unknowns(today=at()[:10]))
    assert [c for c, _ in shapes] == ["998", "999"]
    assert "Xid (<PCI_ADDR>): 999," in shapes[1][1]
    assert "4242" not in shapes[1][1]


def test_a_known_xid_is_not_an_unknown(hub):
    taken = hub.take("gpu-07", "dmesg", XID_999.replace("999", "48"), at())
    assert taken.matched and taken.unknown == ""
    assert hub.store.unknowns(today=at()[:10]) == []


def test_a_line_a_record_almost_took_is_not_an_unknown(tmp_path):
    """시그니처는 걸렸는데 `times` 가 안 찬 줄은 팩이 아는 모양입니다. 가족에 걸려도 안 남깁니다."""
    pack = tmp_path / "packs" / "p"
    (pack / "issues").mkdir(parents=True)
    (pack / "components.yaml").write_text(
        "freshness:\n  dmesg: 10m\n"
        "unknown:\n  dmesg:\n    families:\n"
        "      - name: IO\n        pattern: 'I/O error'\n        example: 'I/O error, dev sda'\n",
        encoding="utf-8",
    )
    (pack / "issues" / "P-1.yaml").write_text(
        "id: P-1\ntitle: 반복되는 I/O 오류\nstatus: verified\nseverity: high\n"
        "decided_by: [signature]\nsignatures:\n  - source: dmesg\n    pattern: 'I/O error, dev'\n"
        "    times: 3\nreferences: [https://example.test/a]\n",
        encoding="utf-8",
    )
    h = Hub(tmp_path / "packs", Store(tmp_path / "t.db"))
    taken = h.take("db-01", "dmesg", "blk: I/O error, dev sda, sector 1", at(), level=3)
    assert taken.matched == [] and taken.unknown == ""
    assert h.store.unknowns(today=at()[:10]) == []


def test_vllm_level_is_read_from_the_line(hub):
    """vLLM 은 줄 안에 등급을 찍습니다. 받는 길이 안 실어 와도 팩이 읽는 법을 압니다."""
    line = "(EngineCore_DP0 pid=123) {lv} 12-20 10:00:00 [core.py:12] Engine loop stopped"
    assert hub.take("gpu-07", "pod_log", line.format(lv="INFO"), at()).unknown == ""
    assert hub.take("gpu-07", "pod_log", line.format(lv="ERROR"), at()).unknown == "level"
    (seen,) = hub.store.unknowns(today=at()[:10])
    assert "pid=<N>" in seen.shape and "<TIME>" in seen.shape


THIN = "device-mapper: thin: 253:4: switching pool to out-of-data-space (queue IO) mode"
RM_INIT = "NVRM: GPU 0000:01:00.0: RmInitAdapter failed! (0x62:0x25:2015)"


@pytest.mark.parametrize("source, line, level", [
    ("dmesg", THIN, 6),        # 커널이 DMINFO 로 찍습니다
    ("dmesg", RM_INIT, 4),     # 드라이버가 등급 없이 찍어 커널 기본값이 붙습니다
    ("dmesg", RM_INIT, None),
    ("pod_log", "torch.OutOfMemoryError: CUDA out of memory. Tried to allocate 2.00 GiB.", None),
])
def test_a_failure_with_a_low_level_is_kept(hub, source, line, level):
    """12/29 실험에서 앞의 둘이 미분류에서 빠졌습니다. 그러면 AI 까지 못 갑니다."""
    assert hub.take("gpu-07", source, line, at(), level=level).unknown == "wording"
    (seen,) = hub.store.unknowns(today=at()[:10])
    assert seen.kind == "wording" and seen.level == level


@pytest.mark.parametrize("line", [
    "device-mapper: thin: 253:4: switching pool to write mode",
    "EXT4-fs (sda1): re-mounted. Opts: errors=remount-ro. Quota mode: none.",
    "RAS: Correctable Errors collector initialized.",
    "Scanning for low memory corruption every 60 seconds",
    "Kernel command line: BOOT_IMAGE=/vmlinuz root=/dev/sda1 panic=10 loglevel=3",
    "NVRM: loading NVIDIA UNIX Open Kernel Module for x86_64  595.71.05  Release Build",
])
def test_everyday_lines_with_scary_words_still_pass(hub, line):
    assert hub.take("gpu-07", "dmesg", line, at(), level=6).unknown == ""
    assert hub.store.unknowns(today=at()[:10]) == []


def test_an_everyday_phrase_does_not_hide_a_real_failure(hub):
    """`errors=remount-ro` 만 지우고 봅니다. 줄을 통째로 버리지 않습니다."""
    line = "EXT4-fs (sda1): journal replay failed, mounted with errors=remount-ro"
    assert hub.take("gpu-07", "dmesg", line, at(), level=6).unknown == "wording"


def test_the_same_shape_at_err_becomes_a_level_unknown(hub):
    hub.take("gpu-07", "dmesg", THIN, at(), level=6)
    hub.take("gpu-07", "dmesg", THIN, at(minutes=1), level=3)
    hub.take("gpu-07", "dmesg", THIN, at(minutes=2), level=6)
    (seen,) = hub.store.unknowns(today=at()[:10])
    assert (seen.kind, seen.level, seen.count) == ("level", 3, 3)


def test_wording_seen_on_three_days_is_routine(hub):
    for day in range(3):
        hub.take("gpu-07", "dmesg", THIN, at(days=day), level=6)
    (seen,) = hub.store.unknowns(today=at(days=2)[:10])
    assert seen.routine


def test_a_sent_level_beats_the_text():
    """보낸 쪽이 info 라고 했으면 줄 안의 ERROR 낱말보다 그게 이깁니다."""
    gate = Gate(source="pod_log", level_from=r"(?P<level>ERROR|INFO) ")
    assert sort_out(gate, "pod_log", "ERROR boom", "ERROR boom", level=6) is None
    assert sort_out(gate, "pod_log", "ERROR boom", "ERROR boom").kind == "level"


def test_shape_keeps_words_with_numbers_and_masks_the_rest():
    shape = shape_of("eth0 i8042 nvme0n1: took 1234ms at 0x7ffe12 ffff8881deadbeef 10:00:00.123")
    assert shape.startswith("eth0 i8042 nvme0n1: took <N>ms at <HEX> <HEX> <TIME>")


def test_shape_does_not_eat_a_mac_as_a_time():
    shape = shape_of("link aa:bb:cc:11:22:33 down")
    assert "11:22" not in shape and "<TIME>" not in shape


# ── ③ 기준선 ──────────────────────────────────────────────────────────


def test_an_error_seen_on_three_days_is_routine(hub):
    for day in (0, 2, 4):
        hub.take("gpu-07", "dmesg", ERR_LINE, at(days=day), level=3)
    (seen,) = hub.store.unknowns(today=at(days=4)[:10])
    assert seen.days == 3 and seen.routine


def test_old_days_fall_out_of_the_baseline(hub):
    for day in (0, 1, 2):
        hub.take("gpu-07", "dmesg", ERR_LINE, at(days=day), level=3)
    (seen,) = hub.store.unknowns(today=at(days=12)[:10])
    assert seen.days == 0 and not seen.routine


def test_an_unknown_xid_every_day_is_still_shown(hub):
    """모르는 Xid 가 매일 나면 매일 나는 장애입니다. 접지 않습니다."""
    for day in range(5):
        hub.take("gpu-07", "dmesg", XID_999, at(days=day))
    (seen,) = hub.store.unknowns(today=at(days=4)[:10])
    assert seen.days == 5 and not seen.routine


def test_repeats_in_a_day_are_flagged(hub):
    for n in range(3):
        hub.take("gpu-07", "dmesg", ERR_LINE, at(minutes=n), level=3)
    (seen,) = hub.store.unknowns(today=at()[:10])
    assert seen.today == 3 and seen.repeated


def test_new_shapes_stop_at_the_cap(tmp_path):
    store = Store(tmp_path / "t.db")
    kept = [store.unknown_seen(host="h", source="s", shape=f"x{n}", kind="level", level=3,
                               at=at(), day=at()[:10], cap=2) for n in range(3)]
    assert kept == [True, True, False]
    assert store.unknown_seen(host="h", source="s", shape="x0", kind="level", level=3,
                              at=at(), day=at()[:10], cap=2)
    assert [s.count for s in sorted(store.unknowns(today=at()[:10]), key=lambda s: s.shape)] == [2, 1]


def test_a_full_cap_makes_room_by_dropping_stale_shapes(tmp_path):
    """상한이 차면 14일 넘게 안 본 모양부터 비웁니다. 최근 모양은 안 지웁니다."""
    store = Store(tmp_path / "t.db")

    def seen(shape, days_ago):
        return store.unknown_seen(host="h", source="s", shape=shape, kind="level", level=3,
                                  at=at(days=-days_ago), day=at(days=-days_ago)[:10], cap=2)

    assert seen("old", 20) and seen("recent", 1)
    assert seen("new", 0)
    assert {s.shape for s in store.unknowns(today=at()[:10])} == {"recent", "new"}
    assert not seen("newer", 0)


def test_the_worst_level_seen_is_kept(hub):
    hub.take("gpu-07", "dmesg", ERR_LINE, at(), level=3)
    hub.take("gpu-07", "dmesg", ERR_LINE, at(minutes=1), level=2)
    hub.take("gpu-07", "dmesg", ERR_LINE, at(minutes=2), level=3)
    (seen,) = hub.store.unknowns(today=at()[:10])
    assert seen.level == 2


# ── 쌓인 줄 다시 대조 ─────────────────────────────────────────────────


def small_pack(root: Path, *records: tuple[str, str, str]) -> Path:
    """레코드 (id, 시그니처, 상태) 몇 건짜리 팩. 부를 때마다 처음부터 다시 씁니다."""
    import shutil

    shutil.rmtree(root, ignore_errors=True)
    (root / "p" / "issues").mkdir(parents=True)
    for rid, pattern, status in records:
        (root / "p" / "issues" / f"{rid}.yaml").write_text(json.dumps({
            "id": rid, "title": "시험", "status": status, "severity": "high",
            "decided_by": ["signature"],
            "signatures": [{"source": "dmesg", "pattern": pattern}],
            "references": ["https://example.test/a"],
        }), encoding="utf-8")
    return root


def shapes(hub: Hub) -> list[str]:
    return sorted(u.shape for u in hub.unknowns(today=at()[:10]))


@pytest.mark.parametrize("status", ["draft", "verified"])
def test_a_new_record_takes_the_stored_shape_off_the_list(tmp_path, status):
    """팩을 갈고 서버를 다시 띄우면, 전에 쌓인 모양도 빠집니다. 레코드를 빼면 다시 나옵니다."""
    store = Store(tmp_path / "t.db")
    before = Hub(small_pack(tmp_path / "packs"), store)
    before.take("gpu-07", "dmesg", ERR_LINE, at(), level=3)
    before.take("gpu-07", "dmesg", "otherdrv: queue stuck", at(), level=3)
    assert len(shapes(before)) == 2

    after = Hub(small_pack(tmp_path / "packs", ("P-1", "firmware timeout after", status)), store)
    assert shapes(after) == ["otherdrv: queue stuck"]
    assert store.episodes() == []                 # 지난 줄을 발생으로 지어내지 않습니다

    assert len(shapes(Hub(small_pack(tmp_path / "packs"), store))) == 2


def test_a_record_for_another_source_does_not_hide_a_shape(tmp_path):
    store = Store(tmp_path / "t.db")
    Hub(small_pack(tmp_path / "packs"), store).take("gpu-07", "journal", ERR_LINE, at(), level=3)
    after = Hub(small_pack(tmp_path / "packs", ("P-1", "firmware timeout after", "verified")), store)
    assert len(shapes(after)) == 1                # 레코드는 dmesg, 줄은 journal


def test_a_signature_with_a_number_does_not_guess(tmp_path):
    """모양에는 숫자가 없습니다. 7번 레코드가 생겼다고 8번이었을지 모르는 줄을 빼지 않습니다."""
    store = Store(tmp_path / "t.db")
    Hub(small_pack(tmp_path / "packs"), store).take("h-01", "dmesg", "mydrv: error code 8", at(), level=3)
    after = Hub(small_pack(tmp_path / "packs", ("P-1", "error code 7", "verified")), store)
    assert shapes(after) == ["mydrv: error code <N>"]


def test_a_known_number_takes_its_family_shape_off(tmp_path):
    """가족은 번호를 들고 있어서 그 번호의 레코드가 생기면 빠집니다. 옆 번호는 남습니다."""
    store = Store(tmp_path / "t.db")
    before = Hub(PACKS, store)
    before.take("gpu-07", "dmesg", XID_999, at())
    before.take("gpu-07", "dmesg", XID_999.replace("999", "998"), at())
    after = Hub(small_pack(tmp_path / "packs", ("P-1", "Xid (<PCI_ADDR>): 999,", "verified")), store)
    (left,) = after.unknowns(today=at()[:10])
    assert left.code == "998"


def test_a_line_still_missed_after_the_record_comes_back(tmp_path):
    """모양은 공백을 줄인 것이라 레코드에 걸려 보여도 원문은 안 걸릴 수 있습니다. 또 오면 보여야 합니다."""
    store = Store(tmp_path / "t.db")
    line = "mydrv: link  down"
    Hub(small_pack(tmp_path / "packs"), store).take("h-01", "dmesg", line, at(), level=3)
    after = Hub(small_pack(tmp_path / "packs", ("P-1", "link down", "verified")), store)
    assert shapes(after) == []
    assert after.take("h-01", "dmesg", line, at(minutes=5), level=3).unknown == "level"
    assert shapes(after) == ["mydrv: link down"]


# ── 받는 길과 화면 ────────────────────────────────────────────────────


@pytest.fixture
def live(tmp_path):
    import threading
    from urllib.request import Request, urlopen

    from t2.server.app import serve

    h = Hub(PACKS, Store(tmp_path / "t.db"))
    httpd = serve(h, "127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def call(method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode() if body is not None else None
        request = Request(base + path, data=data, method=method)
        if data:
            request.add_header("Content-Type", "application/json")
        with urlopen(request, timeout=5) as answer:
            return answer.read().decode("utf-8")

    try:
        yield call, h
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_lines_take_a_level_and_count_unknowns(live):
    call, h = live
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    answer = json.loads(call("POST", "/lines", {"host": "gpu-07", "source": "dmesg", "lines": [
        {"line": ERR_LINE, "at": now, "level": "3"},
        {"line": "eth0: Link is Up - 10Gbps/Full", "at": now, "level": 6},
        {"line": XID_999, "at": now},
    ]}))
    assert answer["unknown"] == 2 and answer["stored"] == 0
    (heard,) = h.store.heards()
    assert heard["lines"] == 3 and heard["unknowns"] == 2

    listed = json.loads(call("GET", "/unknowns?host=gpu-07"))["unknowns"]
    assert {u["kind"] for u in listed} == {"family", "level"}
    assert all("10.1.2.3" not in u["shape"] for u in listed)

    page = call("GET", "/second/detect")
    assert 'id="unknown"' in page and "미분류" in page
    assert "레코드 없는 번호" in page and "Xid 999" in page
    assert "처음 보는 오류" in page
    assert "10.1.2.3" not in page


def test_worded_failures_stand_after_the_leveled_ones(live):
    call, _ = live
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    answer = json.loads(call("POST", "/lines", {"host": "gpu-07", "source": "dmesg", "lines": [
        {"line": ERR_LINE, "at": now, "level": 3}, {"line": THIN, "at": now, "level": 6},
    ]}))
    assert answer["unknown"] == 2
    page = call("GET", "/second/detect")
    assert "실패라고 적힌 줄 1" in page
    assert page.index("firmware timeout") < page.index("out-of-data-space")


def test_the_first_screen_counts_unknowns_and_points_to_the_list(live):
    """기존 화면은 목록을 안 그립니다. 판정 칸의 수와 감지 화면으로 가는 한 줄만 씁니다."""
    call, _ = live
    assert "미분류 0" in call("GET", "/") and "레코드에 없는 오류" not in call("GET", "/")
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    call("POST", "/lines", {"host": "gpu-07", "source": "dmesg", "lines": [{"line": XID_999, "at": now}]})
    page = call("GET", "/")
    assert "미분류 1" in page and "미분류 1건 · 레코드에 없는 오류" in page
    assert 'href="second/detect?verdict=unknown#unknown"' in page
    assert "미분류 0" in call("GET", "/?host=web-01")


def test_the_unknown_section_hides_when_narrowed_to_a_pack(live):
    call, _ = live
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    call("POST", "/lines", {"host": "gpu-07", "source": "dmesg", "lines": [{"line": XID_999, "at": now}]})
    assert 'id="unknown"' in call("GET", "/second/detect?verdict=unknown")
    assert 'id="unknown"' not in call("GET", "/second/detect?pack=linux")
    assert 'id="unknown"' not in call("GET", "/second/detect?verdict=known")
