"""어댑터 상수의 근거 대조.

`t2 verify --online` 이 상수마다 출처 파일을 받아 글자가 아직 있는지 봅니다.
레코드를 늘릴 때마다 손으로 다듬는 대신, 상수마다 한 번 적어 두고 기계가 봅니다.
"""

from __future__ import annotations

from t2 import bulletin, dcgm, nvlink5, nvme, sxid, xid
from t2.claims import Claim, unproven

MODULES = (nvme, xid, sxid, dcgm, nvlink5, bulletin)


def test_every_adapter_declares_where_its_constants_came_from() -> None:
    for module in MODULES:
        assert getattr(module, "CLAIMS", ()), f"{module.__name__} 에 CLAIMS 가 없습니다"


def test_a_missing_probe_is_reported() -> None:
    claim = Claim(what="없는 것", url="x", probe="절대 없는 글자")
    (got, why) = unproven([claim], lambda _: "다른 내용")[0]
    assert got is claim and "없습니다" in why


def test_tabs_in_c_source_do_not_hide_the_probe() -> None:
    """C 소스는 탭으로 줄을 맞춥니다. 글자 그대로 찾으면 멀쩡한 근거를 놓칩니다."""
    claim = Claim(what="t", url="x", probe="NVME_SCT_MEDIA_ERROR = 0x200")
    assert not unproven([claim], lambda _: "\tNVME_SCT_MEDIA_ERROR\t\t= 0x200,\n")


def test_html_tags_between_letters_do_not_hide_the_probe() -> None:
    """문서 페이지는 한 문장을 태그로 잘라 둡니다. 지워야 붙습니다."""
    page = '<span>Xid </span><span>(</span><span>0000</span>:<span>03:00</span>): 14,'
    claim = Claim(what="t", url="x", probe="Xid (0000:03:00): 14,")
    assert not unproven([claim], lambda _: page)


def test_a_c_header_include_is_not_mistaken_for_a_tag() -> None:
    """`#include <linux/nvme.h>` 를 태그로 보면 뒷부분이 통째로 사라집니다."""
    source = "#include <linux/nvme.h>\nNVME_SCT_MEDIA_ERROR = 0x200,"
    claim = Claim(what="t", url="x", probe="NVME_SCT_MEDIA_ERROR = 0x200")
    assert not unproven([claim], lambda _: source)


def test_a_file_we_could_not_fetch_is_not_blamed_on_the_record() -> None:
    """비행기에서 돌렸다고 레코드가 틀린 게 되면 안 됩니다."""
    claim = Claim(what="t", url="x", probe="아무거나")
    assert unproven([claim], lambda _: None) == []


def test_each_url_is_fetched_once() -> None:
    """같은 파일에 주장이 여럿이면 한 번만 받습니다."""
    hits: list[str] = []

    def get(url: str) -> str:
        hits.append(url)
        return "가 나 다"

    unproven([Claim("a", "u", "가"), Claim("b", "u", "나"), Claim("c", "u", "다")], get)
    assert hits == ["u"]


def test_an_unknown_metric_name_is_caught() -> None:
    """지표 이름을 틀리면 조건이 영영 안 맞습니다. UNKNOWN 은 "괜찮다"처럼 보입니다."""
    from t2.models import Axis, IssueRecord, MetricCheck, Status
    from t2.verify import unknown_metrics

    rs = [
        IssueRecord(
            id="M-1", title="t", status=Status.VERIFIED, decided_by=(Axis.METRIC,),
            metrics=[MetricCheck(name="DCGM_FI_DEV_GPU_TEMP", condition="> 85")],
        ),
        IssueRecord(
            id="M-2", title="t", status=Status.VERIFIED, decided_by=(Axis.METRIC,),
            metrics=[MetricCheck(name="DCGM_FI_DEV_NOPE", condition="> 0")],
        ),
    ]
    found = unknown_metrics(rs, lambda _: "DCGM_FI_DEV_GPU_TEMP = 150,")
    assert [p.record_id for p in found] == ["M-2"]


def test_a_metric_check_without_the_field_list_blames_nobody() -> None:
    from t2.models import Axis, IssueRecord, MetricCheck, Status
    from t2.verify import unknown_metrics

    rs = [IssueRecord(id="M", title="t", status=Status.VERIFIED, decided_by=(Axis.METRIC,),
                      metrics=[MetricCheck(name="X", condition="> 0")])]
    assert unknown_metrics(rs, lambda _: None) == []


def test_every_adapter_is_actually_checked() -> None:
    """어댑터를 새로 만들고 **목록에 넣는 걸 잊으면** 근거가 안 봐집니다.

    11/10에 cuda 와 scsi 가 그랬습니다 — CLAIMS 는 적어 뒀는데 ungrounded 가
    안 보고 있었습니다. 적어 두고 안 보면 적어 둔 적 없는 것과 같습니다.
    """
    import inspect
    from pathlib import Path

    from t2 import verify

    source = inspect.getsource(verify.ungrounded)
    src = Path(__file__).resolve().parents[1] / "src" / "t2"
    adapters = [
        f.stem
        for f in src.glob("*.py")
        if "CLAIMS = (" in f.read_text(encoding="utf-8")
    ]
    missing = [name for name in adapters if name not in source]
    assert not missing, f"근거를 안 보는 어댑터: {missing}"
