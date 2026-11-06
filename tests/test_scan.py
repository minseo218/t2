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
