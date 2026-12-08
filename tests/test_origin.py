"""판정 근거 — **그때 무엇으로 그 판정이 났는지.**

보고서가 "11/16 에 Xid 48 이 났다" 까지만 말하면, 한 달 뒤에 같은 결론이
다시 나오는지를 아무도 확인 못 합니다. 레코드는 팩 갱신으로 바뀌니까 지금
파일을 읽는 것으로는 그때를 못 되짚습니다.

여기서 못 박는 것:

1. 판정이 설 때 **레코드 파일 해시와 팩 이름**이 같이 남습니다.
2. 레코드가 바뀌어도 **남은 해시는 안 바뀝니다** — 그래서 달라진 걸 압니다.
3. 예전 파일은 **그대로 열립니다.** 칸이 늘어도 쌓인 기록은 안 건드립니다.
4. 근거를 안 적던 시절 기록은 화면이 **"안 적힘" 이라고 적습니다** — 같다고
   하지 않습니다.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from t2.server.core import Hub
from t2.server.store import Store

PACKS = Path(__file__).resolve().parent.parent / "packs"
XID = "NVRM: Xid (PCI:0000:3b:00.0): 48, pid=1234, Double Bit ECC"
AT = "2026-11-16T03:12:00Z"


def hub(tmp_path) -> Hub:
    (tmp_path / "db").mkdir(parents=True, exist_ok=True)
    return Hub(PACKS, Store(tmp_path / "db" / "t2.sqlite3"))


def test_a_verdict_records_which_record_file_it_came_from(tmp_path):
    h = hub(tmp_path)
    h.take("gpu-07", "dmesg", XID, AT)
    eps = [e for e in h.store.episodes() if e.record_id == "GPU-XID-048"]
    assert eps, "Xid 48 이 안 걸렸습니다"
    one = eps[0]
    assert len(one.sha) == 64, one.sha
    assert one.sha == h.record_sha["GPU-XID-048"]
    assert one.pack == "nvidia-gpu"


def test_the_kept_hash_is_the_one_from_judgement_time_not_from_now(tmp_path):
    h = hub(tmp_path)
    h.take("gpu-07", "dmesg", XID, AT)
    then = h.store.episodes()[0].sha
    # 팩이 갱신돼 레코드 내용이 바뀐 상황.
    h.record_sha["GPU-XID-048"] = "0" * 64
    again = [e for e in h.store.episodes() if e.record_id == "GPU-XID-048"][0]
    assert again.sha == then, "쌓인 기록이 지금 파일을 따라갔습니다"
    assert again.sha != h.record_sha["GPU-XID-048"]


def test_two_pack_versions_in_one_group_are_counted(tmp_path):
    h = hub(tmp_path)
    h.take("gpu-07", "dmesg", XID, AT)
    h.record_sha["GPU-XID-048"] = "0" * 64
    h.take("gpu-07", "dmesg", XID, "2026-11-16T04:12:00Z")
    one = [e for e in h.store.episodes() if e.record_id == "GPU-XID-048"][0]
    assert one.packs == 2, one.packs
    assert one.sha == "0" * 64, "마지막 건의 근거를 보여야 합니다"


def test_a_finding_keeps_its_grounds_too(tmp_path):
    h = hub(tmp_path)
    h.store.note(
        host="gpu-07", record_id="GPU-0003", entity={}, at=AT,
        severity="medium", sample="ecc off", sha="a" * 64, pack="nvidia-gpu",
    )
    got = h.store.findings()[0]
    assert got.sha == "a" * 64
    assert got.pack == "nvidia-gpu"


def test_an_old_file_without_the_columns_still_opens(tmp_path):
    path = tmp_path / "old.sqlite3"
    db = sqlite3.connect(path)
    db.executescript(
        "CREATE TABLE occurrence (id INTEGER PRIMARY KEY AUTOINCREMENT, host TEXT NOT NULL,"
        " record_id TEXT NOT NULL, entity TEXT NOT NULL DEFAULT '', at TEXT NOT NULL,"
        " source TEXT NOT NULL, line TEXT NOT NULL, severity TEXT NOT NULL, verdict TEXT NOT NULL);"
        "INSERT INTO occurrence (host, record_id, entity, at, source, line, severity, verdict)"
        f" VALUES ('gpu-07', 'GPU-XID-048', '', '{AT}', 'dmesg', '{XID}', 'critical', 'known');"
    )
    db.commit()
    db.close()

    store = Store(path)
    one = store.episodes()[0]
    assert one.hits == 1, "예전 기록이 사라졌습니다"
    assert one.sha == "", "모르는 것을 아는 척하면 안 됩니다"
    # 새 줄은 근거를 달고 들어갑니다.
    store.add(
        host="gpu-07", record_id="LNX-0001", entity={}, at=AT, source="dmesg",
        line="oom", severity="high", verdict="known", sha="b" * 64, pack="linux",
    )
    added = [e for e in store.episodes() if e.record_id == "LNX-0001"][0]
    assert added.sha == "b" * 64


def test_the_report_says_whether_the_record_still_says_the_same_thing(tmp_path):
    from t2.server.web.context import Ctx
    from t2.server.web.report import MOVED, SAME, _origin

    h = hub(tmp_path)
    h.take("gpu-07", "dmesg", XID, AT)
    ctx = Ctx(hub=h, now=datetime(2026, 11, 16, 5, 0, tzinfo=UTC))
    found = [e for e in h.store.episodes() if e.record_id == "GPU-XID-048"]

    page = _origin(ctx, found)
    assert SAME in page
    assert h.record_sha["GPU-XID-048"][:12] in page
    assert "nvidia-gpu" in page

    h.record_sha["GPU-XID-048"] = "0" * 64
    assert MOVED in _origin(ctx, found)


def test_a_record_with_no_grounds_is_not_called_unchanged(tmp_path):
    from t2.server.web.context import Ctx
    from t2.server.web.report import BLANK, SAME, _origin

    h = hub(tmp_path)
    h.store.add(
        host="gpu-07", record_id="GPU-XID-048", entity={}, at=AT, source="dmesg",
        line=XID, severity="critical", verdict="known",
    )
    ctx = Ctx(hub=h, now=datetime(2026, 11, 16, 5, 0, tzinfo=UTC))
    page = _origin(ctx, h.store.episodes())
    assert BLANK in page
    assert SAME not in page


def test_the_report_carries_the_record_source_url(tmp_path):
    from t2.server.web.context import Ctx
    from t2.server.web.report import _origin

    h = hub(tmp_path)
    h.take("gpu-07", "dmesg", XID, AT)
    ctx = Ctx(hub=h, now=datetime(2026, 11, 16, 5, 0, tzinfo=UTC))
    page = _origin(ctx, [e for e in h.store.episodes() if e.record_id == "GPU-XID-048"])
    urls = [r.url for r in h.by_id["GPU-XID-048"].references]
    assert urls, "레코드에 원문 주소가 없습니다"
    assert urls[0] in page


def test_the_json_says_whether_the_record_still_says_the_same_thing(tmp_path):
    import json
    import urllib.request

    from t2.server.app import serve

    h = hub(tmp_path)
    h.take("gpu-07", "dmesg", XID, AT)
    srv = serve(h, port=0)
    import threading

    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        got = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/episodes").read())
    finally:
        srv.shutdown()
    one = [e for e in got["episodes"] if e["record_id"] == "GPU-XID-048"][0]
    assert one["grounds"]["still"] == "same"
    assert one["grounds"]["pack"] == "nvidia-gpu"
    assert len(one["grounds"]["record_sha"]) == 64
    assert one["grounds"]["references"], "원문 주소가 안 나갑니다"
