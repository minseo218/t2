"""점검(t2 scan). 장애가 나기 전에 보는 모드입니다.

제일 중요한 검사는 맨 아래에 있습니다 — **점검은 로그를 요구하지 않습니다.**
judge를 그대로 쓰면 아직 나지도 않은 장애의 로그를 내놓으라고 하게 됩니다.
"""

from t2.judge import judge
from t2.models import (
    Affected,
    Applies,
    Axis,
    Environment,
    IssueRecord,
    Mask,
    MetricCheck,
    MetricSample,
    Observation,
    Package,
    Signature,
    Status,
    Verdict,
)
from t2.scan import diff, scan, snapshot, upgrade_options


def hardware_record() -> IssueRecord:
    """버전과 무관한 사건. 점검으로는 할 말이 없는 레코드입니다."""
    return IssueRecord(
        id="GPU-0001",
        title="Xid 79",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="dmesg", pattern="Xid (PCI:<PCI_ADDR>): 79")],
    )


def driver_record(status: Status = Status.VERIFIED) -> IssueRecord:
    """버전과 시그니처 둘 다 보는 레코드(기본)."""
    return IssueRecord(
        id="GPU-0002",
        title="ECC 보고 누락",
        status=status,
        affected=[Affected(package=Package(name="nvidia-driver"), versions=">=535.0,<550.54")],
        signatures=[Signature(source="dmesg", pattern="Xid (PCI:<PCI_ADDR>): 48")],
    )


def imported_record() -> IssueRecord:
    """osv.dev에서 가져온 모양. 시그니처가 없고 버전만 봅니다."""
    return IssueRecord(
        id="CVE-2024-0001",
        title="kubelet 권한 상승",
        status=Status.VERIFIED,
        decided_by=(Axis.VERSION,),
        affected=[
            Affected(
                package=Package(name="kubernetes", ecosystem="Kubernetes"),
                versions=">=1.28.0,<1.28.5",
            )
        ],
    )


NOW = "2026-11-05T09:00:00+09:00"
THREE_HOURS_AGO = "2026-11-05T06:14:00+09:00"


def ecc_record() -> IssueRecord:
    """지표로만 판정합니다. 버전과도 로그와도 무관합니다."""
    return IssueRecord(
        id="GPU-0003",
        title="ECC 복구 불가 오류 누적",
        status=Status.VERIFIED,
        decided_by=(Axis.METRIC,),
        metrics=[MetricCheck(name="ecc_dbe", condition="> 0")],
    )


def node(**components: str) -> Environment:
    """점검 시점의 환경. 아무 일도 안 났으므로 로그가 없습니다."""
    return Environment(components=components)


def test_version_only_record_applies() -> None:
    """버전만 보는 레코드는 점검으로 끝까지 판정됩니다."""
    result = scan([imported_record()], node(kubernetes="1.28.2"))

    assert [f.applies for f in result.findings] == [Applies.YES]
    assert result.findings[0].pending == ()


def test_out_of_range_is_not_reported() -> None:
    """범위 밖이면 목록에 넣지 않습니다. 매일 도는 점검에 "아닌 것"까지 실으면 안 읽힙니다."""
    result = scan([imported_record()], node(kubernetes="1.28.5"))

    assert result.findings == []


def test_signature_record_is_conditional_not_confirmed() -> None:
    """사건 축이 남은 레코드는 "해당"이 아니라 "조건부"입니다.

    버전은 맞지만 증상이 나야 확정됩니다. 무엇을 보고 있어야 하는지 같이 알려줍니다.
    """
    result = scan([driver_record()], node(**{"nvidia-driver": "535.129.03"}))

    (found,) = result.findings
    assert found.applies is Applies.CONDITIONAL
    assert found.pending == (Axis.SIGNATURE,)
    assert found.watch == ["dmesg: Xid (PCI:<PCI_ADDR>): 48"]


def test_event_only_record_is_invisible_to_scan() -> None:
    """시그니처로만 판정하는 레코드는 점검에 아예 나오지 않습니다.

    "확인 못 함"으로도 싣지 않습니다. 영영 확인되지 않을 것을 매일 보고하게 됩니다.
    """
    result = scan([hardware_record()], node(**{"nvidia-driver": "535.129.03"}))

    assert result.findings == []
    assert result.checked == 0


def test_missing_version_is_a_real_need() -> None:
    """버전은 사건 없이도 수집할 수 있으므로, 없으면 요구하는 게 맞습니다."""
    result = scan([imported_record()], node(cuda="12.2"))

    (found,) = result.findings
    assert found.applies is Applies.UNCHECKED
    assert found.needs == ["kubernetes 버전이 수집되지 않았습니다"]


def test_withdrawn_record_is_skipped() -> None:
    """철회된 레코드는 지우지 않지만 새 점검에 쓰지 않습니다."""
    record = IssueRecord(
        id="CVE-2024-0001",
        title="철회됨",
        status=Status.VERIFIED,
        decided_by=(Axis.VERSION,),
        withdrawn="2026-10-01T00:00:00Z",
        affected=[Affected(package=Package(name="kubernetes"), versions=">=1.28.0,<1.28.5")],
    )
    result = scan([record], node(kubernetes="1.28.2"))

    assert result.findings == []
    assert result.checked == 0


def test_draft_is_reported_but_marked() -> None:
    """초안도 보여줍니다. 다만 검증 상태를 같이 실어서 사람이 구분하게 합니다."""
    result = scan([driver_record(Status.DRAFT)], node(**{"nvidia-driver": "535.129.03"}))

    (found,) = result.findings
    assert found.status is Status.DRAFT


def test_scan_never_asks_for_logs_that_cannot_exist_yet() -> None:
    """점검이 존재하는 이유입니다.

    같은 입력을 judge에 넣으면 판정 보류가 나면서 dmesg를 내놓으라고 합니다.
    장애가 나기 전이라 있을 수 없는 로그입니다. scan은 요구하지 않습니다.
    """
    records = [hardware_record(), driver_record()]
    env = node(**{"nvidia-driver": "535.129.03"})

    verdict = judge(records, env, [])
    assert verdict.verdict is Verdict.INCOMPLETE
    assert any("dmesg" in need for need in verdict.needs)

    result = scan(records, env)
    assert all("dmesg" not in need for f in result.findings for need in f.needs)


# ---- 피로도 줄이기: 조치별 묶기, 해소 버전, 어제와의 차이 ----


def many(fixed: str, n: int) -> list[IssueRecord]:
    return [
        IssueRecord(
            id=f"DRV-{i:04d}",
            title=f"드라이버 결함 {i}",
            status=Status.VERIFIED,
            decided_by=(Axis.VERSION,),
            affected=[
                Affected(package=Package(name="nvidia-driver"), versions=f">=535.0,<{fixed}")
            ],
            workaround=f"드라이버를 {fixed} 이상으로 올립니다.",
        )
        for i in range(1, n + 1)
    ]


def test_upgrade_option_is_computed_not_guessed() -> None:
    """"올리면 해소됩니다"는 추측이 아니라 같은 비교를 후보 버전으로 다시 돌린 결과입니다."""
    records = many("550.54", 3) + many("545.23", 2)
    records[3] = IssueRecord(  # id 충돌을 피합니다
        id="DRV-9001", title="이른 수정", status=Status.VERIFIED,
        decided_by=(Axis.VERSION,),
        affected=[Affected(package=Package(name="nvidia-driver"), versions=">=535.0,<545.23")],
    )
    result = scan(records, node(**{"nvidia-driver": "535.129.03"}))

    (option,) = upgrade_options(result.findings, node(**{"nvidia-driver": "535.129.03"}))
    assert option.to == "550.54"
    assert option.resolves == option.of  # 550.54면 전부 해소됩니다


def test_upgrade_option_needs_more_than_one_record() -> None:
    """한 건이면 레코드에 적힌 조치로 충분합니다. 요약을 만들 이유가 없습니다."""
    env = node(**{"nvidia-driver": "535.129.03"})
    result = scan(many("550.54", 1), env)

    assert upgrade_options(result.findings, env) == []


def test_nothing_changed_means_no_diff() -> None:
    """같은 레코드, 같은 환경이면 보낼 게 없습니다. 크론이 조용해야 하는 이유입니다."""
    env = node(**{"nvidia-driver": "535.129.03"})
    result = scan(many("550.54", 3), env)

    assert diff(snapshot(result), result).empty


def test_upgrade_shows_up_as_gone() -> None:
    """드라이버를 올리면 걸리던 게 사라집니다. 사라진 것도 알려줄 가치가 있습니다."""
    records = many("550.54", 3)
    before = scan(records, node(**{"nvidia-driver": "535.129.03"}))
    after = scan(records, node(**{"nvidia-driver": "550.54"}))

    d = diff(snapshot(before), after)
    assert [c.record_id for c in d.gone] == ["DRV-0001", "DRV-0002", "DRV-0003"]
    assert not d.appeared


def test_first_run_hides_nothing() -> None:
    """처음 실행이면 전부 새로 걸린 것으로 봅니다. 조용히 넘기지 않습니다."""
    result = scan(many("550.54", 3), node(**{"nvidia-driver": "535.129.03"}))

    d = diff(None, result)
    assert d.first_run
    assert len(d.appeared) == 3


# ---- 보이면 본다. 못 보면, 상시 축만 요구한다 ----

MASKS = [Mask(name="PCI_ADDR", pattern=r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-9a-f]")]
XID79 = "NVRM: Xid (PCI:0000:17:00.0): 79, GPU has fallen off the bus"


def test_scan_catches_a_failure_nobody_noticed() -> None:
    """로그가 있으면 점검도 시그니처를 봅니다.

    새벽에 찍히고 아무도 못 본 장애를 아침 점검이 잡아냅니다.
    요구하지 않는 것과 보지 않는 것은 다릅니다.
    """
    env = Environment(observations=[Observation(source="dmesg", text=XID79)])
    result = scan([hardware_record()], env, MASKS)

    (found,) = result.findings
    assert found.applies is Applies.YES
    assert found.pending == ()


def test_log_without_the_signature_says_nothing() -> None:
    """로그를 봤는데 없으면 할 말이 없습니다. 조건부로도 끌어오지 않습니다.

    그랬다가는 모든 노드가 모든 시그니처 레코드를 영원히 달고 다닙니다.
    """
    env = Environment(observations=[Observation(source="dmesg", text="아무 일도 없었습니다")])

    assert scan([hardware_record()], env, MASKS).findings == []


def test_metric_record_needs_no_log_at_all() -> None:
    """지표는 사건이 없어도 읽힙니다. 로그가 아예 없어도 점검이 끝까지 판정합니다."""
    env = Environment(
        collected_at=NOW,
        metrics=[MetricSample(source="dcgm", name="ecc_dbe", value=3, at=NOW)],
    )
    result = scan([ecc_record()], env, [], {"dcgm": "1m"})

    (found,) = result.findings
    assert found.applies is Applies.YES


def test_stale_metric_is_unknown_not_zero() -> None:
    """모니터링이 멈췄을 때 그때 값이 0이었다고 지금 0이라고 하지 않습니다."""
    env = Environment(
        collected_at=NOW,
        metrics=[MetricSample(source="dcgm", name="ecc_dbe", value=0, at=THREE_HOURS_AGO)],
    )
    result = scan([ecc_record()], env, [], {"dcgm": "1m"})

    (found,) = result.findings
    assert found.applies is Applies.UNCHECKED
    (need,) = found.needs
    assert "마지막 수집" in need and "11-05 06:14" in need
    assert "dcgm 수집을 확인하세요" in need  # 수집기가 아니라 모니터링 쪽을 보라는 신호


def test_fresh_enough_when_the_pack_allows_it() -> None:
    """같은 값도 팩이 허용치를 넓게 잡으면 멀쩡합니다. 숫자는 팩이 정합니다."""
    env = Environment(
        collected_at=NOW,
        metrics=[MetricSample(source="dcgm", name="ecc_dbe", value=3, at=THREE_HOURS_AGO)],
    )

    assert scan([ecc_record()], env, [], {"dcgm": "4h"}).findings[0].applies is Applies.YES


def test_source_time_beats_environment_time() -> None:
    """dmesg는 방금, DCGM은 3시간 전 — 환경 시각 하나로는 표현이 안 됩니다."""
    env = Environment(
        collected_at=NOW,
        metrics=[MetricSample(source="dcgm", name="ecc_dbe", value=3)],  # at 없음 → 환경 시각
    )

    assert scan([ecc_record()], env, [], {"dcgm": "1m"}).findings[0].applies is Applies.YES


def test_target_mode_asks_only_for_what_it_was_given() -> None:
    """`--target 이름=버전`은 "버전만 줄 테니 그것만 보라"는 뜻입니다.

    안 준 지표를 내놓으라고 하면, 배포 전 게이트가 영영 통과하지 못합니다.
    """
    records = [ecc_record(), imported_record()]
    env = node(kubernetes="1.28.9")  # 범위 밖 + 지표 없음

    assert scan(records, env).findings  # 그냥 돌리면 지표를 요구합니다
    assert scan(records, env, axes=frozenset({Axis.VERSION})).findings == []


# --- 검증 안 된 레코드를 확정된 것과 섞지 않습니다 -------------------------

def test_a_draft_record_is_not_shown_as_applying() -> None:
    """판정은 draft 를 Known 으로 안 올립니다. 점검만 섞으면 같은 레코드가
    어디서 보느냐에 따라 달라 보입니다.

    숨기지는 않습니다 — 따로 놓습니다.
    """
    import io
    from contextlib import redirect_stdout

    from t2.cli import _report
    from t2.models import Applies, Finding, ScanResult, Severity, Status

    result = ScanResult(
        findings=[
            Finding(
                record_id="SURE",
                title="확인된 것",
                applies=Applies.YES,
                status=Status.VERIFIED,
                severity=Severity.HIGH,
                workaround="고칩니다",
            ),
            Finding(
                record_id="UNSURE",
                title="아직 못 믿는 것",
                applies=Applies.YES,
                status=Status.DRAFT,
                severity=Severity.HIGH,
                workaround="고칩니다",
            ),
        ],
        checked=2,
    )

    out = io.StringIO()
    with redirect_stdout(out):
        _report(result, Environment(), show_all=False)
    text = out.getvalue()

    # "해당" 줄은 확인된 것만 셉니다.
    assert "해당 1건" in text
    assert "아직 검증 안 된 레코드 1건" in text
    # 숨기지 않습니다 — 이름은 나옵니다.
    assert "UNSURE" in text


def test_the_unverified_block_says_it_is_not_used_for_judging() -> None:
    """적어 두지 않으면 "걸렸는데 왜 판정에 안 나오지?" 가 됩니다."""
    import io
    from contextlib import redirect_stdout

    from t2.cli import _report
    from t2.models import Applies, Finding, ScanResult, Severity, Status

    result = ScanResult(
        findings=[
            Finding(
                record_id="UNSURE",
                title="t",
                applies=Applies.YES,
                status=Status.DRAFT,
                severity=Severity.LOW,
            )
        ],
        checked=1,
    )
    out = io.StringIO()
    with redirect_stdout(out):
        _report(result, Environment(), show_all=False)
    assert "판정에는 안 씁니다" in out.getvalue()


def test_an_unverified_record_does_not_block_a_deploy() -> None:
    """draft 는 원본 대조를 안 거친 것입니다.

    그걸로 배포를 막으면 **우리가 아직 못 믿는 말 때문에 남의 일이 멈춥니다.**
    화면에는 보여주되 게이트는 확인된 것만 봅니다.
    """
    from t2.cli import _gate, _exit_code
    from t2.models import Applies, Finding, Severity, Status

    draft_only = [
        Finding(record_id="D", title="t", applies=Applies.YES, status=Status.DRAFT,
                severity=Severity.HIGH)
    ]
    assert _exit_code(_gate(draft_only)) == 0

    with_sure = [
        *draft_only,
        Finding(record_id="S", title="t", applies=Applies.YES, status=Status.VERIFIED,
                severity=Severity.HIGH),
    ]
    assert _exit_code(_gate(with_sure)) == 1


# --- 뭘 보고 있어야 하나 ---------------------------------------------------

def test_the_watch_list_covers_required_signatures() -> None:
    """`signatures`(택일)만 보던 때는 `all` 로만 쓰인 레코드가 "볼 게 없다"고
    나왔습니다.

    Xid 48 분기 레코드가 그 모양이라, 정작 **Xid 48 을 봐야 한다**는 말을
    못 했습니다.
    """
    from t2.models import IssueRecord, Signature, Status
    from t2.scan import _watch

    record = IssueRecord(
        id="R",
        title="t",
        status=Status.VERIFIED,
        all_of=[Signature(source="dmesg", pattern="Xid 48,")],
        none_of=[Signature(source="dmesg", pattern="Xid 63,")],
    )
    watched = _watch(record)
    assert any("Xid 48," in w for w in watched)


def test_the_watch_list_says_which_one_excludes() -> None:
    """"이게 보이면 이 레코드" 라고만 하고 제외 조건을 빼면 보고 있어도 틀립니다."""
    from t2.models import IssueRecord, Signature, Status
    from t2.scan import _watch

    record = IssueRecord(
        id="R",
        title="t",
        status=Status.VERIFIED,
        all_of=[Signature(source="dmesg", pattern="Xid 48,")],
        none_of=[Signature(source="dmesg", pattern="Xid 63,")],
    )
    (excluded,) = [w for w in _watch(record) if "Xid 63," in w]
    assert "아닙니다" in excluded


def test_the_watch_list_says_how_many_times() -> None:
    """한 번이면 일시적인데 반복되면 진짜인 것들이 있습니다.

    횟수를 빼면 한 번 보고 "이 레코드다" 라고 합니다.
    """
    from t2.models import IssueRecord, Signature, Status
    from t2.scan import _watch

    record = IssueRecord(
        id="R",
        title="t",
        status=Status.VERIFIED,
        signatures=[Signature(source="dmesg", pattern="I/O error", times=3)],
    )
    (one,) = _watch(record)
    assert "3번 이상" in one


def test_no_record_in_the_packs_has_an_empty_watch_list() -> None:
    """시그니처가 있는데 볼 게 없다고 나오면, 사람이 뭘 봐야 할지 모릅니다."""
    from pathlib import Path

    from t2.loader import load_pack
    from t2.scan import _watch

    for pack in sorted(p for p in (Path(__file__).resolve().parents[1] / "packs").iterdir()
                       if (p / "issues").is_dir()):
        records, _, _ = load_pack(pack)
        blind = [r.id for r in records if (r.signatures or r.all_of) and not _watch(r)]
        assert not blind, f"{pack.name}: 볼 게 없다고 나오는 레코드 — {blind[:5]}"


def test_the_upgrade_count_only_counts_what_we_trust() -> None:
    """위에서 "해당 N건" 을 확인된 것으로 셌는데 여기서 draft 까지 세면
    **두 숫자가 안 맞습니다.**

    그리고 아직 못 믿는 레코드를 근거로 "올리면 N건 해소" 라고 하면, 올려 놓고
    숫자가 안 맞는 걸 보게 됩니다.
    """
    import io
    from contextlib import redirect_stdout

    from t2.cli import _report
    from t2.models import (
        Affected,
        Applies,
        Environment,
        Finding,
        Package,
        ScanResult,
        Severity,
        Status,
    )

    def one(rid: str, status: Status) -> Finding:
        return Finding(
            record_id=rid,
            title=rid,
            applies=Applies.YES,
            status=status,
            severity=Severity.HIGH,
            matched=[Affected(package=Package(name="nvidia-driver"), versions="<550.0")],
            workaround="올립니다",
        )

    result = ScanResult(
        findings=[
            one("A", Status.VERIFIED),
            one("B", Status.VERIFIED),
            one("C", Status.DRAFT),
        ],
        checked=3,
    )
    out = io.StringIO()
    with redirect_stdout(out):
        _report(result, Environment(components={"nvidia-driver": "535.1"}), show_all=False)
    text = out.getvalue()

    assert "해당 2건" in text
    assert "3건 중" not in text, "draft 까지 세고 있습니다"
