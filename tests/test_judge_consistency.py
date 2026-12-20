"""판정이 **자기 말과 어긋나지 않는가.**

12/20 에 엔진을 처음부터 다시 읽으면서 나온 것들입니다. 하나하나는 작은데, 다
"근거가 하는 말과 판정이 하는 말이 다르다" 는 같은 모양입니다 — 근거는 방금이라고
하는데 표시는 오래전이라고 하고, 규칙표는 카드마다 하나라면서 한 카드에 둘을 답니다.

YAML 사례(tests/fixtures/judge/)로 못 적는 것만 여기 둡니다. 사례 파일은 판정과
답의 id 까지만 봐서, 장치·조치·오래된 줄 표시는 거기서 안 잡힙니다.
"""

from __future__ import annotations

from pathlib import Path

from t2.judge import judge
from t2.loader import load_packs
from t2.models import (
    Affected,
    Axis,
    Environment,
    IssueRecord,
    Mask,
    Observation,
    Package,
    Signature,
    Status,
    Verdict,
    VersionMatch,
)
from t2.scan import scan

PACKS = Path(__file__).resolve().parents[1] / "packs"
RECORDS, MASKS, FRESH = load_packs(PACKS)
AT = "2026-12-20T09:00:00+09:00"
PCI = [Mask(name="PCI_ADDR", pattern=r"(?:PCI:)?[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}")]


def _dmesg(text: str, at: str = AT) -> Environment:
    return Environment(observations=[Observation("dmesg", text, at)], collected_at=at)


def _xid(card: str, code: int) -> str:
    return f"NVRM: Xid (PCI:0000:{card}:00): {code}, pid=1"


# ── 오래된 줄 ────────────────────────────────────────────


def test_a_fresh_line_after_many_old_ones_is_fresh() -> None:
    """사흘 전에 여섯 번, 1분 전에 한 번. **지금 일**입니다.

    근거에 싣는 줄은 다섯 개까지라서, 예전에는 여섯째부터 잘린 줄로 "전부 오래전"
    을 셌습니다. 근거 문구는 "08:59 기준" 이라 하고 표시는 "오래전 줄" 이었습니다.
    """
    old = [f"2026-12-17T0{i}:00:00,1+09:00 NVRM: Xid (PCI:0000:3b:00): 79, pid={i}" for i in range(6)]
    new = "2026-12-20T08:59:00,1+09:00 NVRM: Xid (PCI:0000:3b:00): 79, pid=99"
    got = judge(RECORDS, _dmesg("\n".join([*old, new])), MASKS, FRESH)

    xid = next(e for e in got.evidence if e.record_id == "GPU-XID-079")
    assert not xid.old
    assert new in xid.observed, "가장 최근 줄이 근거에서 잘렸습니다"
    assert any("줄 더" in raw for raw in xid.observed), "잘랐으면 몇 줄 더 있는지 말해야 합니다"


# ── 규칙표 ───────────────────────────────────────────────


def test_a_card_gets_one_rule_even_when_that_rule_wins_on_another_card() -> None:
    """3b 는 48 혼자(규칙 20 — 반송), 5e 는 13 과 48(규칙 57 — 지원 문의).

    규칙 57 은 3b 에서도 맞지만 거기서는 20 에 집니다. 예전에는 57 이 5e 에서 이겼다는
    이유로 **두 카드를 다 달고** 나와서, 3b 에 답이 둘 붙었고 20 은 "57 을 접었다" 고
    말하고 있었습니다.
    """
    env = _dmesg("\n".join([_xid("3b", 48), _xid("5e", 13), _xid("5e", 48)]))
    got = judge(RECORDS, env, MASKS, FRESH)

    per_card: dict[str, list[str]] = {}
    for e in got.rules:
        for card in e.devices:
            per_card.setdefault(card, []).append(e.record_id)
    assert per_card == {"0000:3b:00": ["GPU-XPA-20"], "0000:5e:00": ["GPU-XPA-57"]}

    support = next(e for e in got.rules if e.record_id == "GPU-XPA-57")
    assert not any("3b:00" in n for n in support.notes), support.notes
    assert not any("3b:00" in raw for raw in support.observed), support.observed


# ── 혼자인가 ─────────────────────────────────────────────


def _alone_records() -> list[IssueRecord]:
    return [
        IssueRecord(
            id="XID-45",
            title="Xid 45",
            status=Status.VERIFIED,
            decided_by=(Axis.SIGNATURE,),
            signatures=[Signature("dmesg", "Xid (<PCI_ADDR>): 45,")],
            workaround="다른 Xid 와 같이 났으면 그쪽을 따릅니다.",
            alone="작업을 다시 시작합니다.",
        ),
        IssueRecord(  # 45 와 63 이 같이 나야 하는 레코드. 45 만 오면 반쯤 걸립니다
            id="XID-45-WITH-63",
            title="Xid 45 와 63",
            status=Status.VERIFIED,
            decided_by=(Axis.SIGNATURE,),
            all_of=[Signature("dmesg", "Xid (<PCI_ADDR>): 45,")],
            signatures=[Signature("dmesg", "Xid (<PCI_ADDR>): 63,")],
        ),
    ]


def test_a_half_matched_record_does_not_make_the_other_one_not_alone() -> None:
    """45 한 줄만 왔습니다. 반쯤 걸린 레코드는 **다른 일이 난 것**이 아닙니다.

    "혼자인지는 사건 축으로만 셉니다" — 반쯤 걸린 레코드는 사건 축이 안 맞았습니다.
    예전에는 그걸 같이 세서 혼자 난 45 에 "다른 Xid 를 따르라" 가 나왔습니다.
    """
    got = judge(_alone_records(), _dmesg(_xid("3b", 45)), PCI)
    assert got.verdict is Verdict.KNOWN
    assert [(e.record_id, e.action) for e in got.evidence] == [("XID-45", "작업을 다시 시작합니다.")]


def test_another_event_still_makes_it_not_alone() -> None:
    """63 이 같이 오면 혼자가 아닙니다. 위 테스트가 너무 넓게 고치지 않았는지 봅니다."""
    record = IssueRecord(
        id="XID-63",
        title="Xid 63",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature("dmesg", "Xid (<PCI_ADDR>): 63,")],
    )
    got = judge([*_alone_records(), record], _dmesg(f"{_xid('3b', 45)}\n{_xid('3b', 63)}"), PCI)
    acts = {e.record_id: e.action for e in got.evidence}
    assert acts["XID-45"] == "다른 Xid 와 같이 났으면 그쪽을 따릅니다."


# ── 장치마다 ─────────────────────────────────────────────


def test_a_per_device_partial_match_does_not_depend_on_line_order() -> None:
    """같은 줄들을 순서만 바꿔 넣으면 같은 답이어야 합니다.

    5e 는 48 만 있어 반쯤 걸리고(63 이 없음), 3b 는 제외 조건(79)이 보여 아닙니다.
    맞은 장치가 없을 때 예전에는 **먼저 나온 장치**의 결과를 냈습니다 — 3b 줄이
    앞이면 레코드가 사라지고, 5e 줄이 앞이면 Possible 이 됐습니다.
    """
    record = IssueRecord(
        id="R",
        title="48 과 63, 79 는 없어야",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        all_of=[Signature("dmesg", "Xid (<PCI_ADDR>): 48,"), Signature("dmesg", "Xid (<PCI_ADDR>): 63,")],
        none_of=[Signature("dmesg", "Xid (<PCI_ADDR>): 79,")],
        per="PCI_ADDR",
    )
    lines = [_xid("3b", 48), _xid("3b", 79), _xid("5e", 48)]
    first = judge([record], _dmesg("\n".join(lines)), PCI)
    second = judge([record], _dmesg("\n".join(reversed(lines))), PCI)
    assert first.verdict is second.verdict is Verdict.POSSIBLE
    assert [e.record_id for e in first.evidence] == [e.record_id for e in second.evidence] == ["R"]


# ── 버전 축 ──────────────────────────────────────────────


def test_a_version_out_of_range_is_not_reported_as_affected() -> None:
    """`differs_from` 이 맞고 `affected` 는 범위 밖. 축은 안 맞음이고, 대조 결과도 범위 밖입니다.

    예전에는 축은 "안 맞음" 인데 `version` 칸은 "범위 안" 이었습니다.
    """
    record = IssueRecord(
        id="FM",
        title="FM 이 드라이버와 다르고 드라이버가 500 미만",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE, Axis.VERSION),
        signatures=[Signature("dmesg", "Xid (<PCI_ADDR>): 48,")],
        affected_all=[Affected(Package("fabric-manager"), differs_from="nvidia-driver")],
        affected=[Affected(Package("nvidia-driver"), versions="<500")],
    )
    env = Environment(
        components={"fabric-manager": "535.1", "nvidia-driver": "535.2"},
        observations=[Observation("dmesg", _xid("3b", 48), AT)],
        collected_at=AT,
    )
    got = judge([record], env, PCI)
    assert got.verdict is Verdict.POSSIBLE
    assert got.evidence[0].version is VersionMatch.NOT_AFFECTED


def _cuda_record(**rtx) -> IssueRecord:
    return IssueRecord(
        id="CUDA",
        title="CUDA 12 에 낮은 RTX 드라이버",
        status=Status.VERIFIED,
        decided_by=(Axis.VERSION,),
        affected_all=[
            Affected(Package("cuda"), versions=">=12.0,<13.0"),
            Affected(Package("nvidia-driver-rtx"), **rtx),
        ],
    )


def test_an_and_condition_on_a_component_this_machine_does_not_have_is_a_no() -> None:
    """Tesla 장비입니다. RTX 드라이버 **대신** Tesla 드라이버가 깔려 있습니다.

    "CUDA 12 이면서 RTX 드라이버가 525 미만" 은 이 장비에 해당할 수 없습니다. 예전에는
    "nvidia-driver-rtx 버전을 읽지 못했습니다: None" 을 요구했습니다.
    """
    record = _cuda_record(versions="<525", alternative_to="nvidia-driver")
    env = Environment(components={"cuda": "12.2", "nvidia-driver": "520.61.05"}, collected_at=AT)
    result = scan([record], env)
    assert result.findings == []


def test_an_unsupported_scheme_inside_an_and_condition_is_a_record_problem() -> None:
    """모르는 비교 체계는 **레코드 쪽 문제**입니다. 더 수집해도 안 풀리니 요구하지 않습니다."""
    record = _cuda_record(versions=">=1.0", scheme="debian")
    env = Environment(components={"cuda": "12.2", "nvidia-driver-rtx": "1:520-1"}, collected_at=AT)
    result = scan([record], env)
    assert any("비교하지 못합니다" in p for p in result.problems), result.problems
    assert all(not f.needs for f in result.findings), [f.needs for f in result.findings]


# ── 같은 소스를 나눠 받았을 때 ─────────────────────────────


def test_the_newest_chunk_says_how_fresh_a_source_is() -> None:
    """dmesg 를 두 번 떴고, 나중 것이 **앞에** 왔습니다. 수집은 멎지 않았습니다.

    예전에는 마지막 덩어리의 시각을 "떠온 때" 로 써서, 방금 뜬 Xid 79 에 "묵었습니다 (3시간 전)"
    이 붙었습니다. 같은 판정의 `stale` 은 멎지 않았다고 하고 있었습니다.
    """
    env = Environment(
        observations=[
            Observation("dmesg", "NVRM: Xid (PCI:0000:3b:00): 79, pid=1", AT),
            Observation("dmesg", "usb 1-1: new high-speed USB device", "2026-12-20T06:00:00+09:00"),
        ],
        collected_at=AT,
    )
    got = judge(RECORDS, env, MASKS, FRESH)
    assert got.stale == []
    xid = next(e for e in got.evidence if e.record_id == "GPU-XID-079")
    assert not any("묵었습니다" in n for n in xid.notes), xid.notes


# ── 판정 서버 ────────────────────────────────────────────


def test_the_server_does_not_store_a_line_only_the_version_agrees_with(tmp_path) -> None:
    """48 은 왔는데 같이 와야 할 63 이 아직 없습니다. 드라이버는 범위 안입니다.

    판정에서는 버전만 맞은 것은 답이 아닙니다. 서버는 "축 하나라도 맞으면" 남기고
    있어서, 증상은 반만 맞았는데 버전 덕에 발생으로 쌓였습니다.
    """
    from t2.server.core import Hub
    from t2.server.store import Store

    pack = tmp_path / "packs" / "gpu"
    (pack / "issues").mkdir(parents=True)
    (pack / "normalize.yaml").write_text(
        "masks:\n  - name: PCI_ADDR\n"
        "    pattern: '(?:PCI:)?[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}'\n",
        encoding="utf-8",
    )
    (pack / "components.yaml").write_text("freshness:\n  dmesg: 10m\n", encoding="utf-8")
    (pack / "issues" / "R.yaml").write_text(
        "id: R\ntitle: 48 과 63, 특정 드라이버에서\nstatus: verified\n"
        "decided_by: [signature, version]\n"
        "affected:\n  - {component: nvidia-driver, versions: '>=535.0,<550.54'}\n"
        "all:\n  - {source: dmesg, pattern: 'Xid (<PCI_ADDR>): 48,'}\n"
        "signatures:\n  - {source: dmesg, pattern: 'Xid (<PCI_ADDR>): 63,'}\n",
        encoding="utf-8",
    )
    hub = Hub(tmp_path / "packs", Store(tmp_path / "t.db"))
    hub.store.put_standing("gpu-07", "components:\n  nvidia-driver: 535.129.03\n", AT)

    assert hub.take("gpu-07", "dmesg", _xid("3b", 48), AT).matched == []
    # 63 이 오면 1분 전의 48 과 같이 봐서 증상이 다 맞습니다. 그때 남습니다.
    assert hub.take("gpu-07", "dmesg", _xid("3b", 63), "2026-12-20T09:01:00+09:00").matched == ["R"]


def test_one_condition_seen_out_of_range_settles_an_and() -> None:
    """드라이버 580 장비. CUDA 호환 레코드 셋은 "드라이버가 450·525·580 **미만**" 이라야 합니다.

    cuda 를 못 받았어도 드라이버가 이미 범위 밖이라 셋 다 아닙니다. 예전에는 앞 칸(cuda)을
    못 보면 거기서 멈춰 "cuda 버전을 수집하세요" 를 세 번 요구했고, 점검 종료 코드가 영영
    2(수집부터 고침)였습니다. 컨테이너에만 CUDA 가 있는 노드는 cuda 를 못 받는 게 정상입니다.
    """
    pairs = [r for r in RECORDS if r.id.startswith("GPU-CUDA-") and r.affected_all]
    assert len(pairs) >= 3
    env = Environment(components={"nvidia-driver": "580.82.07"}, collected_at=AT)
    assert scan(pairs, env).findings == []
    # 드라이버가 범위 안이면 그때는 cuda 를 요구하는 게 맞습니다.
    low = Environment(components={"nvidia-driver": "520.61.05"}, collected_at=AT)
    asked = {f.record_id: f.needs for f in scan(pairs, low).findings}
    assert asked["GPU-CUDA-12X-DRIVER"] == ["cuda 버전이 수집되지 않았습니다"]
