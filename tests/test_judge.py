import pytest

from t2.judge import judge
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
from t2.versions import version_state

MASKS = [
    Mask(name="PCI_ADDR", pattern=r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-9a-f]"),
    Mask(name="PCI_ADDR", pattern=r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}"),
]
XID79 = "NVRM: Xid (PCI:0000:65:00.0): 79, GPU has fallen off the bus"


def hardware_record(status: Status = Status.VERIFIED) -> IssueRecord:
    """버전과 무관한 사건. 시그니처만으로 판정합니다."""
    return IssueRecord(
        id="GPU-0001",
        title="Xid 79",
        status=status,
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="dmesg", pattern="Xid (PCI:<PCI_ADDR>): 79")],
    )


def driver_record(status: Status = Status.VERIFIED) -> IssueRecord:
    """드라이버 버그. 시그니처와 버전 둘 다 봅니다 (기본)."""
    return IssueRecord(
        id="GPU-0002",
        title="ECC 보고 누락",
        status=status,
        affected=[Affected(package=Package(name="nvidia-driver"), versions=">=535.0,<550.54")],
        signatures=[Signature(source="dmesg", pattern="Xid (PCI:<PCI_ADDR>): 48")],
    )


def env(driver: str | None = "535.129.03", log: str = XID79) -> Environment:
    return Environment(
        components={} if driver is None else {"nvidia-driver": driver},
        observations=[Observation(source="dmesg", text=log)],
    )


# --- 정규화 -------------------------------------------------------------


def test_signature_matches_a_different_pci_address() -> None:
    """레코드는 17:00에서 쓰였고 로그는 65:00입니다. 가린 뒤 비교하므로 걸립니다."""
    assert judge([hardware_record()], env(), MASKS).verdict is Verdict.KNOWN


def test_without_masks_the_same_signature_does_not_match() -> None:
    """정규화가 없으면 못 찾습니다. 마스크가 일하고 있다는 확인입니다."""
    assert judge([hardware_record()], env(), []).verdict is Verdict.UNKNOWN


# --- 판정 축 ------------------------------------------------------------


def test_signature_only_record_ignores_unreadable_version() -> None:
    """Xid 79가 날 때는 드라이버가 죽어 버전을 못 읽는 일이 흔합니다.

    버전을 축으로 쓰지 않는 레코드는 거기에 영향받지 않아야 합니다.
    """
    result = judge([hardware_record()], env(driver="알 수 없음"), MASKS)
    assert result.verdict is Verdict.KNOWN
    assert result.needs == []


def test_signature_only_record_ignores_missing_version() -> None:
    assert judge([hardware_record()], env(driver=None), MASKS).verdict is Verdict.KNOWN


def test_default_record_needs_both_axes() -> None:
    log = "NVRM: Xid (PCI:0000:65:00.0): 48, ECC error"
    assert judge([driver_record()], env(log=log), MASKS).verdict is Verdict.KNOWN
    assert judge([driver_record()], env("550.90", log), MASKS).verdict is Verdict.POSSIBLE


def test_version_axis_without_a_range_does_not_pass() -> None:
    """버전을 본다면서 범위를 안 적은 레코드를 통과시키지 않습니다.

    이건 레코드가 덜 쓰인 것이라 더 수집해도 안 풀립니다. 정보를 요구하지 않습니다.
    """
    broken = IssueRecord(
        id="GPU-9999",
        title="범위를 안 적음",
        status=Status.VERIFIED,
        signatures=[Signature(source="dmesg", pattern="Xid (PCI:<PCI_ADDR>): 79")],
    )
    result = judge([broken], env(), MASKS)
    assert result.verdict is Verdict.POSSIBLE
    assert result.needs == []
    assert result.problems


# --- 정보가 없으면 판정하지 않습니다 -------------------------------------


def test_missing_version_holds_the_judgement() -> None:
    """버전만 있으면 Known이었습니다. 추측해서 Possible을 내지 않습니다."""
    log = "NVRM: Xid (PCI:0000:65:00.0): 48, ECC error"
    verified = IssueRecord(
        id="GPU-0002",
        title="ECC",
        status=Status.VERIFIED,
        affected=[Affected(package=Package(name="nvidia-driver"), versions=">=535.0,<550.54")],
        signatures=[Signature(source="dmesg", pattern="Xid (PCI:<PCI_ADDR>): 48")],
    )
    result = judge([verified], env(driver=None, log=log), MASKS)
    assert result.verdict is Verdict.INCOMPLETE
    assert result.needs == ["nvidia-driver 버전이 수집되지 않았습니다"]


def test_version_read_and_out_of_range_is_a_real_answer() -> None:
    """읽었는데 범위 밖인 건 진짜 답입니다. 정보를 더 요구하지 않습니다."""
    log = "NVRM: Xid (PCI:0000:65:00.0): 48, ECC error"
    result = judge([driver_record()], env("550.90", log), MASKS)
    assert result.verdict is Verdict.POSSIBLE
    assert result.needs == []


def test_missing_log_source_holds_the_judgement() -> None:
    """로그를 안 받았으면 "안 맞았다"가 아니라 "못 봤다"입니다."""
    record = IssueRecord(
        id="GPU-0003",
        title="로그를 봐야 아는 건",
        status=Status.VERIFIED,
        affected=[Affected(package=Package(name="nvidia-driver"), versions=">=535.0,<550.54")],
        signatures=[Signature(source="pod_log", pattern="CUDA error")],
    )
    env_without_pod_log = Environment(
        components={"nvidia-driver": "535.129.03"},
        observations=[Observation(source="dmesg", text="조용합니다")],
    )
    result = judge([record], env_without_pod_log, MASKS)
    assert result.verdict is Verdict.INCOMPLETE
    assert result.needs == ["pod_log 로그가 수집되지 않았습니다"]


def test_known_wins_over_a_blocked_record() -> None:
    """답이 하나라도 확실하면 그걸 냅니다."""
    log = (
        "NVRM: Xid (PCI:0000:65:00.0): 79, GPU has fallen off the bus\n"
        "NVRM: Xid (PCI:0000:65:00.0): 48, ECC error"
    )
    blocked = IssueRecord(
        id="GPU-0002",
        title="ECC",
        status=Status.VERIFIED,
        affected=[Affected(package=Package(name="nvidia-driver"), versions=">=535.0,<550.54")],
        signatures=[Signature(source="dmesg", pattern="Xid (PCI:<PCI_ADDR>): 48")],
    )
    result = judge([hardware_record(), blocked], env(driver=None, log=log), MASKS)
    assert result.verdict is Verdict.KNOWN


def test_draft_record_blocked_by_missing_info_does_not_demand_input() -> None:
    """어차피 Known까지 못 가는 레코드 때문에 수집을 다시 시키지 않습니다."""
    log = "NVRM: Xid (PCI:0000:65:00.0): 48, ECC error"
    result = judge([driver_record(Status.DRAFT)], env(driver=None, log=log), MASKS)
    assert result.verdict is Verdict.POSSIBLE
    assert result.needs == []


def test_unrelated_records_do_not_demand_input() -> None:
    """걸리지도 않는 레코드 때문에 로그를 더 내놓으라고 하지 않습니다."""
    unrelated = IssueRecord(
        id="VLLM-0001",
        title="다른 분야",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="pod_log", pattern="CUDA error")],
    )
    result = judge([hardware_record(), unrelated], env(), MASKS)
    assert result.verdict is Verdict.KNOWN
    assert result.needs == []


# --- 검증 상태 ----------------------------------------------------------


def test_draft_record_never_reaches_known() -> None:
    assert judge([hardware_record(Status.DRAFT)], env(), MASKS).verdict is Verdict.POSSIBLE


def test_nothing_matches_is_unknown() -> None:
    assert judge([hardware_record()], env(log="아무 일도 없었습니다"), MASKS).verdict is Verdict.UNKNOWN


# --- 버전 식 ------------------------------------------------------------


@pytest.mark.parametrize(
    "installed,spec,expected",
    [
        ("535.129.03", ">=535.0,<550.54", VersionMatch.AFFECTED),
        ("550.90", ">=535.0,<550.54", VersionMatch.NOT_AFFECTED),
        ("520.0", ">=535.0,<550.54", VersionMatch.NOT_AFFECTED),
        ("550.90", ">=550.54", VersionMatch.AFFECTED),  # "550.54 이후"를 적을 수 있습니다
        ("550.0", ">=550.54", VersionMatch.NOT_AFFECTED),
        ("v1.28.3", "<1.29.0", VersionMatch.AFFECTED),
        ("0.6.3.post1", ">=0.6.0", VersionMatch.AFFECTED),
    ],
)
def test_version_expressions(installed: str, spec: str, expected: VersionMatch) -> None:
    assert version_state(installed, spec, "pep440") is expected


def test_unreadable_values_are_unknown_not_not_affected() -> None:
    assert version_state("알 수 없음", ">=535.0", "pep440") is VersionMatch.UNKNOWN
    assert version_state(None, ">=535.0", "pep440") is VersionMatch.UNKNOWN
    assert version_state("535.1", "550.54 이후", "pep440") is VersionMatch.UNKNOWN


def test_unsupported_scheme_is_unknown() -> None:
    """커널 버전은 아직 비교하지 못합니다. 조용히 통과시키지 않습니다."""
    assert version_state("5.15.0-91-generic", ">=5.15.0", "debian") is VersionMatch.UNKNOWN


def test_exact_scheme_for_values_that_are_not_numbers() -> None:
    assert version_state("R535 U8", "R535 U8, R535 U9", "exact") is VersionMatch.AFFECTED
    assert version_state("R535 U7", "R535 U8", "exact") is VersionMatch.NOT_AFFECTED


# ---- 시그니처 묶음: OR / AND / NOT ----
#
# 핵심은 "경우마다 다르다"입니다. 엔진이 AND냐 OR이냐를 정하지 않고,
# 레코드가 어느 묶음에 적느냐로 말합니다.

XID48 = "NVRM: Xid (PCI:0000:65:00.0): 48, Double Bit ECC Error"
ECC = "ecc_uncorrectable_errors 3"


def compound(**kw) -> IssueRecord:
    """복합 조건 레코드. dmesg의 Xid 48 **그리고** dcgm의 ECC 둘 다 있어야 합니다."""
    return IssueRecord(
        id="GPU-9001",
        title="ECC 복구 불가",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        all_of=[
            Signature(source="dmesg", pattern="Xid (PCI:<PCI_ADDR>): 48"),
            Signature(source="dcgm", pattern="ecc_uncorrectable_errors"),
        ],
        **kw,
    )


def seen(**logs: str) -> Environment:
    return Environment(observations=[Observation(source=s, text=t) for s, t in logs.items()])


def test_all_needs_every_signature() -> None:
    both = judge([compound()], seen(dmesg=XID48, dcgm=ECC), MASKS)
    assert both.verdict is Verdict.KNOWN


def test_all_is_not_satisfied_by_one() -> None:
    """하나만 보이면 만족이 아닙니다. OR이었다면 Known이 나왔을 입력입니다.

    다만 Xid 48은 실제로 봤으므로 "관련 없음"이 아니라 Possible입니다.
    무엇이 없어서 확정이 아닌지를 근거에 적어 보여줍니다.
    """
    one = judge([compound()], seen(dmesg=XID48, dcgm="조용합니다"), MASKS)
    assert one.verdict is Verdict.POSSIBLE
    (e,) = one.evidence
    assert any("시그니처 없음(필수)" in note for note in e.notes)


def test_all_holds_when_a_log_is_missing() -> None:
    """못 받은 로그를 "안 맞았다"로 바꾸지 않습니다. 달라고 합니다."""
    partial = judge([compound()], seen(dmesg=XID48), MASKS)
    assert partial.verdict is Verdict.INCOMPLETE
    assert any("dcgm" in need for need in partial.needs)


def test_none_rules_the_record_out() -> None:
    """제외 시그니처가 보이면 맞는 게 있어도 이 레코드가 아닙니다."""
    record = compound(none_of=[Signature(source="dmesg", pattern="GPU has fallen off the bus")])
    ruled_out = judge([record], seen(dmesg=XID48 + "\n" + XID79, dcgm=ECC), MASKS)
    assert ruled_out.verdict is Verdict.UNKNOWN


def test_none_does_not_fire_when_absent() -> None:
    record = compound(none_of=[Signature(source="dmesg", pattern="GPU has fallen off the bus")])
    assert judge([record], seen(dmesg=XID48, dcgm=ECC), MASKS).verdict is Verdict.KNOWN


def test_none_on_an_uncollected_log_holds() -> None:
    """제외 조건을 확인 못 했으면 Known이라고 단정하지 않습니다."""
    record = compound(none_of=[Signature(source="nvidia-smi", pattern="GPU is lost")])
    held = judge([record], seen(dmesg=XID48, dcgm=ECC), MASKS)
    assert held.verdict is Verdict.INCOMPLETE
    assert any("nvidia-smi" in need for need in held.needs)


def test_none_alone_is_a_record_bug() -> None:
    """무엇이 아닌지만 적으면 아무것도 집어내지 못합니다. 요구가 아니라 레코드 문제입니다."""
    record = IssueRecord(
        id="GPU-9002",
        title="제외만 적은 레코드",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        none_of=[Signature(source="dmesg", pattern="GPU has fallen off the bus")],
    )
    result = judge([record], seen(dmesg=XID48), MASKS)
    assert result.verdict is Verdict.UNKNOWN
    assert any("GPU-9002" in why for why in result.problems)
    assert not result.needs


def test_plain_signatures_still_mean_or() -> None:
    """기존 레코드의 뜻이 바뀌지 않습니다. 둘 중 하나만 보여도 만족입니다."""
    record = IssueRecord(
        id="GPU-9003",
        title="여러 모습",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        signatures=[
            Signature(source="dmesg", pattern="Xid (PCI:<PCI_ADDR>): 79"),
            Signature(source="nvidia-smi", pattern="GPU is lost"),
        ],
    )
    assert judge([record], seen(dmesg=XID79), MASKS).verdict is Verdict.KNOWN


# ---- 버전만 보는 레코드는 장애의 답이 아닙니다 ----


def version_only(status: Status = Status.VERIFIED) -> IssueRecord:
    return IssueRecord(
        id="LNX-9001",
        title="이 커널 범위에 알려진 결함",
        status=status,
        decided_by=(Axis.VERSION,),
        affected=[Affected(package=Package(name="kernel"), versions="<9", scheme="pep440")],
    )


def test_a_quiet_server_is_not_a_known_failure() -> None:
    """오탐이었습니다.

    로그에 아무 일도 없는데 "Known — 알려진 문제입니다"가 나왔습니다. 버전이
    범위 안이라는 이유만으로요. 버전은 장애가 나든 말든 그대로입니다.
    """
    quiet = Environment(
        components={"kernel": "5"},
        observations=[Observation(source="dmesg", text="조용합니다")],
    )
    result = judge([version_only()], quiet, MASKS)

    assert result.verdict is Verdict.UNKNOWN
    assert [e.record_id for e in result.context] == ["LNX-9001"]  # 숨기지는 않습니다


def test_symptom_records_still_answer() -> None:
    """증상 축이 하나라도 있으면 답이 됩니다. 섞여 있어도요."""
    env = Environment(
        components={"kernel": "5"},
        observations=[Observation(source="dmesg", text=XID79)],
    )
    result = judge([version_only(), hardware_record()], env, MASKS)

    assert result.verdict is Verdict.KNOWN
    assert [e.record_id for e in result.evidence] == ["GPU-0001"]
    assert [e.record_id for e in result.context] == ["LNX-9001"]


def test_metric_counts_as_a_symptom() -> None:
    """수치가 넘었다는 건 무슨 일이 있었다는 뜻이라 답이 됩니다."""
    from t2.models import MetricCheck, MetricSample

    record = IssueRecord(
        id="GPU-9100",
        title="ECC 누적",
        status=Status.VERIFIED,
        decided_by=(Axis.METRIC,),
        metrics=[MetricCheck(name="ecc_dbe", condition="> 0")],
    )
    env = Environment(
        collected_at="2026-11-09T15:00:00+09:00",
        metrics=[
            MetricSample(source="dcgm", name="ecc_dbe", value=3, at="2026-11-09T14:59:50+09:00")
        ],
    )

    assert judge([record], env, MASKS).verdict is Verdict.KNOWN


# ---- 반복 조건 (times) ----
#
# 한 번이면 일시적인데 반복되면 진짜인 것들이 있습니다. 디스크 I/O 오류가 그렇습니다.
# times 없이 쓰면 한 번에도 "죽어가는 중"이 떠서 오탐이 됩니다.

IO_ERR = "blk_update_request: I/O error, dev sda, sector 123456"


def dying_disk(times: int = 3) -> IssueRecord:
    return IssueRecord(
        id="LNX-9009",
        title="I/O 오류 반복",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="dmesg", pattern="I/O error, dev sda, sector", times=times)],
    )


def logged(n: int) -> Environment:
    return Environment(observations=[Observation(source="dmesg", text="\n".join([IO_ERR] * n))])


def test_one_occurrence_is_not_enough() -> None:
    """일시적인 것을 "죽어가는 중"이라고 하지 않습니다."""
    assert judge([dying_disk()], logged(1), []).verdict is Verdict.UNKNOWN


def test_two_is_still_not_enough() -> None:
    assert judge([dying_disk()], logged(2), []).verdict is Verdict.UNKNOWN


def test_three_matches() -> None:
    result = judge([dying_disk()], logged(3), [])
    assert result.verdict is Verdict.KNOWN
    assert any("3번" in note for e in result.evidence for note in e.notes)


def test_default_is_one_so_old_records_do_not_change() -> None:
    """times를 안 적은 레코드는 지금까지와 똑같습니다."""
    assert judge([dying_disk(times=1)], logged(1), []).verdict is Verdict.KNOWN


def test_missing_log_is_still_unknown_not_unsatisfied() -> None:
    """못 본 것을 "횟수가 모자라다"로 바꾸지 않습니다."""
    nothing = Environment(observations=[Observation(source="nvidia-smi", text="조용합니다")])
    assert judge([dying_disk()], nothing, []).verdict is Verdict.UNKNOWN
    assert judge([dying_disk()], nothing, []).evidence == []


# ---- 심각도 ----
#
# 심각도는 **레코드가 선언**합니다. 엔진은 순서만 매깁니다.
# 판정을 바꾸지 않는 게 중요합니다 — 걸린 건 다 나오고 순서만 정합니다.


def at(sev: str, rid: str) -> IssueRecord:
    from t2.models import Severity

    return IssueRecord(
        id=rid,
        title=rid,
        status=Status.VERIFIED,
        severity=Severity(sev),
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="dmesg", pattern="Xid (PCI:<PCI_ADDR>): 79")],
    )


def test_urgent_comes_first() -> None:
    records = [at("low", "A"), at("critical", "B"), at("info", "C"), at("high", "D")]
    result = judge(records, env(), MASKS)

    assert [e.record_id for e in result.evidence] == ["B", "D", "A", "C"]


def test_severity_does_not_change_the_verdict() -> None:
    """참고짜리 하나만 걸려도 Known은 Known입니다. 걸러내지 않습니다."""
    result = judge([at("info", "C")], env(), MASKS)

    assert result.verdict is Verdict.KNOWN
    assert len(result.evidence) == 1


def test_default_is_medium() -> None:
    """안 적으면 보통입니다. 급한 것을 위로 올리려면 레코드가 말해야 합니다."""
    from t2.models import Severity

    assert hardware_record().severity is Severity.MEDIUM


# ---- 마스크는 소스별로 걸립니다 ----
#
# 소스마다 가려야 할 것이 다릅니다. dmesg에서는 Xid **번호가 의미**라 가리면 안 되고,
# DCGM 메시지는 "for GPU %u : %d" 처럼 숫자가 장비마다 달라서 가려야 합니다.
# 팩 전체에 거는 마스크 하나로는 둘을 같이 못 다룹니다.

NUM_FOR_DCGM = [Mask(name="NUM", pattern=r"\d+", source="dcgm")]


def test_mask_applies_only_to_its_source() -> None:
    from t2.normalize import normalize

    dcgm = "Detected more than 8 PCIe replays per minute for GPU 0 : 12"
    assert "<NUM>" in normalize(dcgm, NUM_FOR_DCGM, "dcgm")
    assert "8" not in normalize(dcgm, NUM_FOR_DCGM, "dcgm")

    # 같은 마스크를 dmesg에 걸면 Xid 번호가 사라집니다. 그래서 안 겁니다.
    assert normalize(XID79, NUM_FOR_DCGM, "dmesg") == XID79


def test_xid_number_survives_with_a_dcgm_number_mask() -> None:
    """숫자 마스크를 팩에 넣어도 Xid 레코드는 그대로 걸려야 합니다."""
    env_with = Environment(observations=[Observation(source="dmesg", text=XID79)])
    result = judge([hardware_record()], env_with, MASKS + NUM_FOR_DCGM)

    assert result.verdict is Verdict.KNOWN


def test_a_maskless_mask_still_applies_everywhere() -> None:
    """소스를 안 적은 마스크는 지금까지와 같습니다."""
    from t2.normalize import normalize

    assert "<PCI_ADDR>" in normalize(XID79, MASKS, "아무데나")


# ---- 어느 카드인지 ----
#
# 대조는 가린 형태로 하지만 **보고는 원래 값으로** 합니다. 마스크는 비교를 되게 하려고
# 가리는 것이지 정보를 버리려는 게 아닙니다. GPU가 여덟 장 꽂힌 서버에서
# "Xid 94가 났다"만으로는 아무것도 못 합니다.

XID94_A = "[12345.111] NVRM: Xid (PCI:0000:4f:00.0): 94, pid=7001, Contained ECC"
XID94_B = "[12346.222] NVRM: Xid (PCI:0000:9e:00.0): 94, pid=7002, Contained ECC"


def ecc_record() -> IssueRecord:
    return IssueRecord(
        id="GPU-9400",
        title="Xid 94",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="dmesg", pattern="Xid (PCI:<PCI_ADDR>): 94")],
    )


def test_the_original_line_is_kept() -> None:
    """가린 형태로 맞춰놓고, 근거에는 원래 줄을 싣습니다."""
    env_one = Environment(observations=[Observation(source="dmesg", text=XID94_A)])
    (e,) = judge([ecc_record()], env_one, MASKS).evidence

    assert e.observed == [XID94_A]
    assert "0000:4f:00.0" in e.observed[0]  # 어느 카드인지


def test_every_card_that_matched_is_listed() -> None:
    """두 장에서 났으면 두 줄 다 나와야 합니다. 한 장만 보여주면 나머지를 놓칩니다."""
    both = Environment(observations=[Observation(source="dmesg", text=f"{XID94_A}\n{XID94_B}")])
    (e,) = judge([ecc_record()], both, MASKS).evidence

    assert len(e.observed) == 2
    assert any("4f:00.0" in line for line in e.observed)
    assert any("9e:00.0" in line for line in e.observed)


def metric_record() -> IssueRecord:
    from t2.models import MetricCheck

    return IssueRecord(
        id="GPU-9300",
        title="ECC 누적",
        status=Status.VERIFIED,
        decided_by=(Axis.METRIC,),
        metrics=[MetricCheck(name="ecc_dbe", condition="> 0")],
    )


def fleet(*values: int) -> Environment:
    """GPU 여러 장이 같은 이름으로 지표를 보냅니다."""
    from t2.models import MetricSample

    return Environment(
        collected_at="2026-11-09T23:30:00+09:00",
        metrics=[
            MetricSample(
                source="dcgm",
                name="ecc_dbe",
                value=v,
                at="2026-11-09T23:29:55+09:00",
                entity={"gpu": str(i)},
            )
            for i, v in enumerate(values)
        ],
    )


def test_one_bad_card_among_many_is_found() -> None:
    """같은 지표가 GPU마다 옵니다. 하나만 남기면 나머지 카드를 못 봅니다."""
    result = judge([metric_record()], fleet(0, 0, 0, 5), [])

    assert result.verdict is Verdict.KNOWN
    (e,) = result.evidence
    assert any("gpu=3" in note for note in e.notes)


def test_healthy_cards_are_not_listed_one_by_one() -> None:
    """걸린 것만 보여줍니다. 멀쩡한 카드까지 줄줄이 적으면 안 읽힙니다."""
    (e,) = judge([metric_record()], fleet(0, 0, 0, 5), []).evidence

    assert sum("조건 안 맞음" in note for note in e.notes) == 0
    assert any("4개 중 1개" in note for note in e.notes)


def test_all_clean_is_still_not_a_match() -> None:
    assert judge([metric_record()], fleet(0, 0, 0, 0), []).verdict is Verdict.UNKNOWN


def test_the_same_source_may_arrive_in_several_pieces() -> None:
    """dmesg를 나눠 떠오거나 이어붙일 수 있습니다.

    사전으로 뭉개면 **마지막 덩어리만** 보고 앞엣것을 놓칩니다. 오탐이 아니라
    놓침이라 더 안 좋습니다 — 조용히 못 잡습니다.
    """
    split = Environment(
        observations=[
            Observation(source="dmesg", text=XID79),
            Observation(source="dmesg", text="그 뒤로는 조용합니다"),
        ]
    )
    assert judge([hardware_record()], split, MASKS).verdict is Verdict.KNOWN


def test_many_matching_lines_are_not_silently_cut() -> None:
    """여덟 장에서 나면 다섯 줄 보여주고 **나머지가 몇 줄인지 적습니다.**"""
    many = Environment(
        observations=[
            Observation(
                source="dmesg",
                text="\n".join(f"NVRM: Xid (PCI:0000:{i:02x}:00.0): 94" for i in range(8)),
            )
        ]
    )
    (e,) = judge([ecc_record()], many, MASKS).evidence

    assert len(e.observed) == 6  # 다섯 줄 + "3줄 더"
    assert "3줄 더" in e.observed[-1]


# --- 같은 시그니처인데 다른 시그니처 때문에 갈리는 경우 -----------------------

def test_the_same_xid_branches_on_another_xid() -> None:
    """Xid 48은 혼자면 리셋, 63·64와 같이 나면 드레인 후 리셋입니다.

    카탈로그가 분류 문장 안에 조건을 적어 둔 것이라 레코드를 둘로 나눕니다.
    같은 로그 줄이 **다른 레코드로** 걸려야 합니다.
    """
    solo = IssueRecord(
        id="X-48",
        title="Xid 48 혼자",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        all_of=[Signature(source="dmesg", pattern="Xid 48,")],
        none_of=[Signature(source="dmesg", pattern="Xid 63,")],
        workaround="GPU를 리셋합니다.",
    )
    together = IssueRecord(
        id="X-48-WITH-63",
        title="Xid 48 + 63",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        all_of=[Signature(source="dmesg", pattern="Xid 48,")],
        signatures=[Signature(source="dmesg", pattern="Xid 63,")],
        workaround="작업을 내리고 리셋합니다.",
    )

    alone = Environment(observations=[Observation(source="dmesg", text="Xid 48, bad")])
    got = judge([solo, together], alone, masks=[])
    assert [e.record_id for e in got.evidence] == ["X-48"]
    assert got.evidence[0].action == "GPU를 리셋합니다."

    both = Environment(
        observations=[Observation(source="dmesg", text="Xid 48, bad\nXid 63, remap")]
    )
    got = judge([solo, together], both, masks=[])
    assert [e.record_id for e in got.evidence] == ["X-48-WITH-63"]
    assert got.evidence[0].action == "작업을 내리고 리셋합니다."


def test_a_solo_only_action_is_picked_when_nothing_else_matched() -> None:
    """`Solo / Not Solo` 는 다른 **레코드**가 걸렸는지로 갈립니다.

    시그니처로는 못 적습니다 — "다른 Xid 아무거나"를 글자로 쓸 수 없습니다.
    그래서 엔진이 "혼자 걸렸는가"만 보고 고릅니다.
    """
    sympathetic = IssueRecord(
        id="X-94",
        title="Xid 94",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="dmesg", pattern="Xid 94,")],
        workaround="다른 문제에 딸려 나온 것입니다. 원래 문제를 찾으세요.",
        alone="혼자 났으면 NVIDIA에 신고합니다.",
    )
    other = IssueRecord(
        id="X-79",
        title="Xid 79",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="dmesg", pattern="Xid 79,")],
        workaround="재부팅합니다.",
    )

    only = Environment(observations=[Observation(source="dmesg", text="Xid 94, contained")])
    got = judge([sympathetic, other], only, masks=[])
    assert got.evidence[0].action == "혼자 났으면 NVIDIA에 신고합니다."

    crowded = Environment(
        observations=[Observation(source="dmesg", text="Xid 94, contained\nXid 79, off bus")]
    )
    got = judge([sympathetic, other], crowded, masks=[])
    by_id = {e.record_id: e for e in got.evidence}
    assert by_id["X-94"].action == "다른 문제에 딸려 나온 것입니다. 원래 문제를 찾으세요."


def test_a_version_only_record_does_not_make_it_not_solo() -> None:
    """버전만 보는 레코드는 "방금 난 일"이 아닙니다. 혼자인지 셀 때 빼야 합니다."""
    sympathetic = IssueRecord(
        id="X-94",
        title="Xid 94",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="dmesg", pattern="Xid 94,")],
        workaround="원래 문제를 찾으세요.",
        alone="혼자 났으면 신고합니다.",
    )
    standing = IssueRecord(
        id="CVE-1",
        title="드라이버 결함",
        status=Status.VERIFIED,
        decided_by=(Axis.VERSION,),
        affected=[Affected(package=Package(name="nvidia-driver"), versions="<600")],
    )
    env = Environment(
        components={"nvidia-driver": "550.1"},
        observations=[Observation(source="dmesg", text="Xid 94, contained")],
    )
    got = judge([sympathetic, standing], env, masks=[])
    assert got.evidence[0].action == "혼자 났으면 신고합니다."
    assert [e.record_id for e in got.context] == ["CVE-1"]


def test_a_withdrawn_record_is_not_used_for_a_new_judgement() -> None:
    """벤더가 공지를 철회하면 **없는 문제를 보고**하게 됩니다.

    점검(`t2 scan`)은 이미 건너뛰고 있었는데 판정만 안 하고 있었습니다.
    지우지는 않습니다 — 과거 판정을 설명해야 합니다.
    """
    from dataclasses import replace

    live = IssueRecord(
        id="LIVE",
        title="살아 있는 것",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="dmesg", pattern="boom")],
    )
    env = Environment(observations=[Observation(source="dmesg", text="boom here")])

    assert judge([live], env, masks=[]).verdict is Verdict.KNOWN

    gone = replace(live, withdrawn="2026-11-10")
    got = judge([gone], env, masks=[])
    assert got.verdict is Verdict.UNKNOWN
    assert got.evidence == []


def test_scan_and_judge_agree_about_withdrawn() -> None:
    """같은 레코드가 어디서 보느냐에 따라 달라지면 안 됩니다."""
    from dataclasses import replace

    from t2.scan import scan

    record = IssueRecord(
        id="W",
        title="철회됨",
        status=Status.VERIFIED,
        decided_by=(Axis.VERSION,),
        affected=[Affected(package=Package(name="kernel"), versions="<99")],
        withdrawn="2026-11-10",
    )
    env = Environment(components={"kernel": "5.15.0"})

    assert scan([record], env, masks=[]).findings == []
    assert judge([record], env, masks=[]).context == []


# --- 묵은 로그 ------------------------------------------------------------

def _xid48() -> IssueRecord:
    return IssueRecord(
        id="X48",
        title="Xid 48",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="dmesg", pattern="Xid 48,")],
    )


def test_a_stale_log_still_counts_but_says_so() -> None:
    """로그는 지표와 다릅니다.

    지표가 묵으면 "지금 그렇다"를 말 못 하니 안 씁니다. 로그 한 줄은 **일어난
    일의 기록**이라 묵어도 사실입니다 — 버리면 진짜 장애를 놓칩니다.

    그렇다고 그냥 두면 30시간 전 Xid 가 "방금 난 장애"의 답으로 나옵니다.
    """
    old = Environment(
        collected_at="2026-11-10T07:00:00Z",
        observations=[
            Observation(source="dmesg", at="2026-11-09T01:00:00Z", text="Xid 48, bad")
        ],
    )
    got = judge([_xid48()], old, masks=[], freshness={"dmesg": "10m"})

    assert got.verdict is Verdict.KNOWN, "묵었다고 버리면 진짜 장애를 놓칩니다"
    note = " ".join(got.evidence[0].notes)
    assert "묵었습니다" in note
    assert "못 봤습니다" in note, "그 뒤에 난 일은 못 본 것이기도 합니다"


def test_a_fresh_log_is_not_nagged() -> None:
    """매번 경고를 달면 진짜 경고가 안 읽힙니다."""
    now = Environment(
        collected_at="2026-11-10T07:00:00Z",
        observations=[
            Observation(source="dmesg", at="2026-11-10T06:59:00Z", text="Xid 48, bad")
        ],
    )
    got = judge([_xid48()], now, masks=[], freshness={"dmesg": "10m"})
    assert "묵었습니다" not in " ".join(got.evidence[0].notes)


def test_without_a_declared_freshness_nothing_is_called_stale() -> None:
    """얼마나 묵으면 묵은 건지는 **팩이 정합니다.** 엔진이 숫자를 고르지 않습니다."""
    old = Environment(
        collected_at="2026-11-10T07:00:00Z",
        observations=[
            Observation(source="dmesg", at="2026-11-01T01:00:00Z", text="Xid 48, bad")
        ],
    )
    got = judge([_xid48()], old, masks=[], freshness={})
    assert "묵었습니다" not in " ".join(got.evidence[0].notes)
