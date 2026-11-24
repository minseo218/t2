"""레코드가 원본과 맞는지 대조하는 검사. 네트워크 없이 도는 부분만 봅니다.

**양보다 정확도입니다.** 대조가 안 되면 레코드를 늘리지 않습니다.
"""

from t2.models import IssueRecord, Reference, Signature, Status
from t2.verify import overlapping, probe_of, unconfirmed, unsourced


def rec(rid: str, pattern: str, refs=(), source=None) -> IssueRecord:
    return IssueRecord(
        id=rid,
        title=rid,
        status=Status.DRAFT,
        source=source,
        signatures=[Signature(source="dmesg", pattern=pattern)],
        references=[Reference(url=u) for u in refs],
    )


def test_a_shorter_signature_that_prefixes_another_is_caught() -> None:
    """실제로 그랬습니다 — `): 8`이 `): 80` 로그에 같이 걸렸습니다.

    부분 문자열로 대조하므로 짧은 쪽이 긴 쪽에 묻어 걸립니다.
    레코드가 189건이면 손으로는 못 찾습니다.
    """
    found = overlapping([rec("A", "Xid (<PCI_ADDR>): 8"), rec("B", "Xid (<PCI_ADDR>): 80")])

    assert [p.record_id for p in found] == ["A"]
    assert "B" in found[0].detail


def test_the_trailing_comma_removes_the_overlap() -> None:
    assert overlapping([rec("A", "Xid (<PCI_ADDR>): 8,"), rec("B", "Xid (<PCI_ADDR>): 80,")]) == []


def test_records_must_say_where_they_came_from() -> None:
    """어디서 왔는지 말 못 하면 레코드가 아닙니다."""
    assert [p.kind for p in unsourced([rec("A", "뭔가")])] == ["출처 없음"]
    assert unsourced([rec("A", "뭔가", refs=["https://example.test/a"])]) == []


def test_the_source_must_actually_contain_the_string() -> None:
    """출처를 열어서 그 글자가 거기 있는지 봅니다. 없으면 출처라고 할 수 없습니다."""
    pages = {"https://example.test/a": "여기에는 다른 말만 있습니다"}
    found = unconfirmed([rec("A", "nf_conntrack: table full", refs=list(pages))], pages.get)

    assert [p.kind for p in found] == ["원본에 없음"]


def test_a_confirmed_source_passes() -> None:
    body = "... nf_conntrack: table full, dropping packet ..."
    pages = {"https://example.test/a": body}

    assert unconfirmed([rec("A", "nf_conntrack: table full", refs=list(pages))], pages.get) == []


def test_a_dead_url_is_a_problem() -> None:
    """서버가 **없다고 말하면** 우리가 적어 둔 주소가 틀린 것입니다."""
    found = unconfirmed(
        [rec("A", "nf_conntrack: table full", refs=["https://x.test/"])],
        lambda _: None,
        asking=lambda _: True,  # 404·410
    )

    assert "URL 죽음" in [p.kind for p in found]


def test_table_records_are_checked_against_the_table_not_the_doc() -> None:
    """표에서 만든 시그니처는 코드 칸과 문서 형식을 **조합**한 것이라
    어느 한 쪽에 글자 그대로 있지 않습니다. 대조 대상이 다릅니다."""
    made = rec("GPU-XID-079", "Xid (<PCI_ADDR>): 79,", refs=["https://x.test/"],
               source="NVIDIA Xid Catalog")

    assert unconfirmed([made], lambda _: "표 페이지 본문") == []


def test_probe_takes_the_longest_literal_run() -> None:
    assert probe_of(Signature(source="dmesg", pattern="XFS (<DEVICE>): Log I/O Error Detected")) == (
        "): Log I/O Error Detected"
    )


# ---- 형식 문자열 ----
#
# 소스는 `pr_err("%s: Killed process %d ...")` 로 찍습니다. 우리 시그니처
# `Out of memory: Killed process` 는 인자와 형식 문자열에 걸쳐 있어 어디에도
# 통째로 없습니다. 그래서 가장 긴 연속 조각으로 봅니다.

KERNEL = 'pr_err("%s: Killed process %d (%s) total-vm:%lukB, anon-rss:%lukB", message, pid);'


def test_a_fragment_confirms_when_the_whole_string_cannot() -> None:
    from t2.verify import confirmed_by

    assert confirmed_by("Out of memory: Killed process", KERNEL) == "Killed process"


def test_the_whole_string_is_preferred() -> None:
    from t2.verify import confirmed_by

    body = "... Out of memory: Killed process ..."
    assert confirmed_by("Out of memory: Killed process", body) == "Out of memory: Killed process"


def test_an_unrelated_body_confirms_nothing() -> None:
    from t2.verify import confirmed_by

    assert confirmed_by("nf_conntrack: table full", "여기엔 전혀 다른 말만 있습니다") is None


def test_a_too_short_fragment_does_not_count() -> None:
    """짧은 조각은 아무 데나 걸립니다. 증거로 안 칩니다."""
    from t2.verify import confirmed_by

    assert confirmed_by("Log I/O Error Detected", "the Log I/O subsystem") is None


# ---- 대조 통과분 자동 승격 ----
#
# 11/3에 정한 교차검증 자동 승격이 이겁니다. 다른 점은 "원문"이 이제 **소스 파일**이라는 것뿐.


def test_only_fully_confirmed_records_are_promoted() -> None:
    """시그니처 하나라도 확인이 안 되면 올리지 않습니다. 정확도가 먼저입니다."""
    from t2.verify import confirmed

    both = IssueRecord(
        id="A", title="A", status=Status.DRAFT,
        signatures=[
            Signature(source="dmesg", pattern="nf_conntrack: table full"),
            Signature(source="dmesg", pattern="전혀 다른 긴 문구입니다"),
        ],
        references=[Reference(url="https://x.test/")],
    )
    body = "... nf_conntrack: table full, dropping packet ..."

    assert confirmed([both], lambda _: body) == {}


def test_a_confirmed_record_is_promoted_with_its_proof() -> None:
    from t2.verify import confirmed

    one = rec("B", "nf_conntrack: table full", refs=["https://x.test/"])
    got = confirmed([one], lambda _: "... nf_conntrack: table full, dropping packet ...")

    assert got == {"B": ["nf_conntrack: table full"]}


def test_table_records_are_left_alone() -> None:
    """표에서 온 것은 drifted()가 봅니다. 여기서 또 올리지 않습니다."""
    from t2.verify import confirmed

    made = rec("C", "Xid (<PCI_ADDR>): 79,", refs=["https://x.test/"], source="NVIDIA Xid Catalog")
    assert confirmed([made], lambda _: "아무 본문") == {}


def test_promote_only_touches_drafts(tmp_path) -> None:
    from t2.verify import promote

    issues = tmp_path / "issues"
    issues.mkdir()
    (issues / "A.yaml").write_text("id: A\nstatus: draft\n", encoding="utf-8")
    (issues / "B.yaml").write_text("id: B\nstatus: verified\n", encoding="utf-8")

    assert promote(tmp_path, {"A", "B"}) == ["A"]
    assert "status: verified" in (issues / "A.yaml").read_text(encoding="utf-8")


# ---- 조각이 토막 날 때 ----
#
# 메시지가 형식 문자열과 인자로 번갈아 짜여 있으면 한 조각이 길게 안 나옵니다.
#
#   커널:  "%s error, dev %s, sector %llu op 0x%x:(%s) ..."
#   출력:  I/O error, dev sda, sector 123456 op 0x0:(READ)
#   우리:  I/O error, dev <DEVICE>, sector
#
# `I/O`도 `sda`도 인자라서 글자 그대로인 조각이 토막 납니다.

BLK = 'printk("%s error, dev %s, sector %llu op 0x%x:(%s) flags 0x%x ");'


def test_several_short_fragments_in_order_confirm_together() -> None:
    from t2.verify import confirm

    assert confirm("I/O error, dev <DEVICE>, sector", BLK) == ["error, dev", ", sector"]


def test_one_short_fragment_alone_is_not_enough() -> None:
    """합쳐서 충분히 길어야 증거로 칩니다. 짧은 거 하나로는 안 됩니다."""
    from t2.verify import confirm

    assert confirm("I/O error, dev <DEVICE>", BLK) is None


def test_fragments_must_appear_in_order() -> None:
    """순서가 뒤바뀌면 같은 메시지라고 볼 수 없습니다."""
    from t2.verify import confirm

    assert confirm("sector <NUM>, dev <DEVICE> error here", BLK) is None


def test_one_long_fragment_still_wins() -> None:
    from t2.verify import confirm

    body = "xfs_alert: Filesystem has been shut down."
    assert confirm("XFS (<DEVICE>): Filesystem has been shut down", body) == [
        "Filesystem has been shut down"
    ]


def test_unrelated_body_confirms_nothing_even_with_fragments() -> None:
    from t2.verify import confirm

    assert confirm("I/O error, dev <DEVICE>, sector", "완전히 다른 내용입니다") is None


def test_a_failed_fetch_is_not_blamed_on_the_record() -> None:
    """못 받은 것과 원본에 없는 것은 다릅니다.

    섞으면 멀쩡한 레코드를 의심하게 됩니다. 실제로 그랬습니다 —
    받기가 한 번 막혔는데 "원본에 없음"으로 나왔습니다.
    """
    from t2.verify import unconfirmed

    from t2.verify import UNREACHED

    one = rec("A", "nf_conntrack: table full", refs=["https://x.test/"])
    # 서버가 없다고 말한 게 아닙니다 — 그냥 못 받았습니다.
    kinds = [p.kind for p in unconfirmed([one], lambda _: None, asking=lambda _: False)]

    assert kinds == [UNREACHED]
    assert "원본에 없음" not in kinds
    assert "URL 죽음" not in kinds


def test_version_records_are_drift_checked_too() -> None:
    """버전형 레코드는 시그니처가 없습니다. 시그니처만 보면 **아무것도 대조 안 하는 것**이 됩니다."""
    from t2.models import Affected, Axis, Package
    from t2.verify import drifted

    def made(upper: str) -> IssueRecord:
        return IssueRecord(
            id="GPU-CVE-1", title="x", status=Status.VERIFIED,
            decided_by=(Axis.VERSION,),
            affected=[Affected(package=Package(name="nvidia-driver"), versions=f">=535,<{upper}")],
            source="NVIDIA security bulletin",
        )

    same = drifted([made("535.288.01")], [], fetch_bulletin=lambda: [made("535.288.01")])
    moved = drifted([made("535.288.01")], [], fetch_bulletin=lambda: [made("535.300.00")])

    assert same == []
    assert [p.kind for p in moved] == ["표에서 사라짐"]


def test_a_source_we_could_not_fetch_is_reported_not_crashed() -> None:
    """바깥 사이트가 429 를 주면 그 표만 건너뜁니다.

    11/10에 CI 가 이것 때문에 깨졌습니다 — 하나가 429 를 맞자 대조 전체가
    역추적을 토하고 죽었습니다. 멀쩡한 네 표도 안 봤습니다.
    """
    import urllib.error

    from t2.models import Affected, IssueRecord, Package, Status
    from t2.verify import UNREACHED, drifted

    def boom():
        raise urllib.error.HTTPError("https://x", 429, "Too Many Requests", {}, None)

    record = IssueRecord(
        id="X",
        title="X",
        status=Status.VERIFIED,
        source="NVIDIA Xid Catalog",
        affected=[Affected(package=Package(name="c"), versions="<1")],
    )
    found = drifted([record], [], fetch_xid=boom)
    assert [p.kind for p in found] == [UNREACHED]
    assert "429" in found[0].detail


def test_an_unreachable_source_does_not_accuse_the_record() -> None:
    """못 받은 것을 "표에서 사라짐" 으로 적으면 멀쩡한 레코드를 의심하게 됩니다."""
    import urllib.error

    from t2.models import IssueRecord, Signature, Status
    from t2.verify import UNREACHED, drifted

    def boom():
        raise urllib.error.URLError("보낼 수 없음")

    record = IssueRecord(
        id="Y",
        title="Y",
        status=Status.VERIFIED,
        source="NVIDIA DCGM",
        signatures=[Signature(source="dcgm", pattern="무언가")],
    )
    found = drifted([record], [], fetch_dcgm=boom)
    assert all(p.kind == UNREACHED for p in found)
    assert all(p.record_id != "Y" for p in found)


# --- 못 받은 것과 없어진 것 -------------------------------------------------


def test_a_redirect_loop_is_not_a_dead_url() -> None:
    """저쪽 사정을 "URL 죽음" 으로 세면 **고칠 게 없는데 CI 가 빨개집니다.**

    11/11에 NVIDIA 문서가 `/latest/index.html` 을 `/latest/latest/index.html`
    로 돌려보내는 고리에 빠졌습니다. 레코드는 멀쩡했습니다.
    """
    from t2.models import Axis, IssueRecord, Reference, Signature, Status
    from t2.verify import UNREACHED, unconfirmed

    record = IssueRecord(
        id="X-1",
        title="x",
        status=Status.DRAFT,
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="dmesg", pattern="Unable to determine the device handle")],
        references=[Reference(url="https://example.invalid/looping", type="ADVISORY")],
    )

    got = unconfirmed([record], get=lambda _: None, asking=lambda _: False)
    assert [p.kind for p in got] == [UNREACHED]


def test_a_withdrawn_record_is_not_reported_as_gone() -> None:
    """표에서 빠져서 철회한 레코드입니다. 그걸 또 "표에서 사라짐" 으로 세면 철회할
    때마다 CI 가 빨개집니다 — 11/24 에 Xid 152·153 을 철회하고 그랬습니다."""
    from dataclasses import replace

    from t2.models import Axis, Signature
    from t2.verify import drifted

    gone = IssueRecord(
        id="GPU-XID-152", title="x", status=Status.VERIFIED, decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="dmesg", pattern="Xid (<PCI_ADDR>): 152,")],
        source="NVIDIA Xid Catalog",
    )
    assert [p.kind for p in drifted([gone], [], fetch_xid=lambda: [])] == ["표에서 사라짐"]
    assert drifted([replace(gone, withdrawn="2026-11-24")], [], fetch_xid=lambda: []) == []


# --- `이름="값"` 시그니처 ------------------------------------------------------


def _alert(name: str) -> IssueRecord:
    from t2.models import Axis, Reference, Signature

    return IssueRecord(
        id="K8S-X", title="x", status=Status.DRAFT, decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="alertmanager", pattern=f'alertname="{name}"')],
        references=[Reference(url="https://example.invalid/rules.yaml")],
    )


def test_a_labelled_signature_is_found_by_its_value() -> None:
    """출처(경보 규칙 파일)에는 `alert: 이름` 만 있습니다. `alertname="이름"` 통째로는
    어디에도 없습니다 — 11/24 까지 117건이 그래서 전부 "원본에 없음" 이었습니다."""
    from t2.verify import unconfirmed

    rules = "groups:\n- rules:\n  - alert: KubePodCrashLooping\n    expr: ..."
    assert unconfirmed([_alert("KubePodCrashLooping")], get=lambda url: rules) == []
    gone = unconfirmed([_alert("KubeNoSuchAlert")], get=lambda url: rules)
    assert [p.kind for p in gone] == ["원본에 없음"]


def _pack(tmp_path, cmd: list[str], grounds: str | None = None):
    pack = tmp_path / "p"
    (pack / "issues").mkdir(parents=True)
    (pack / "issues" / "K8S-X.yaml").write_text(
        "id: K8S-X\ntitle: x\nstatus: draft\ndecided_by: [signature]\n"
        "signatures:\n  - {source: alertmanager, pattern: 'alertname=\"KubePodCrashLooping\"'}\n"
        "references: [https://example.invalid]\n",
        encoding="utf-8",
    )
    import yaml

    (pack / "components.yaml").write_text(
        yaml.safe_dump({"observations": [{"source": "alertmanager", "cmd": cmd}]}), encoding="utf-8"
    )
    if grounds:
        (pack / "grounds.yaml").write_text(grounds, encoding="utf-8")
    return pack


def test_the_label_shape_needs_one_ground_per_source(tmp_path) -> None:
    """모양(`이름="값"`)은 레코드가 아니라 **수집기의 성질**이라 소스마다 한 번 받칩니다."""
    from t2.verify import unshaped

    bare = _pack(tmp_path / "a", ["amtool", "alert", "query", "-o", "extended"])
    assert [p.kind for p in unshaped([bare])] == ["모양 근거 없음"]

    templated = _pack(tmp_path / "b", ["kubectl", "get", "x", 'go-template={{.x}} alertname="{{.name}}"'])
    assert unshaped([templated]) == []

    vouched = _pack(
        tmp_path / "c", ["amtool", "alert", "query", "-o", "extended"],
        "grounds:\n  - what: amtool\n    url: https://example.invalid\n    probe: x\n    labels: alertmanager\n",
    )
    assert unshaped([vouched]) == []


def test_every_pack_grounds_its_label_shapes() -> None:
    """팩에 실제로 있는 `이름="값"` 시그니처가 전부 받쳐져 있는지. 오프라인으로 봅니다."""
    from pathlib import Path

    from t2.verify import unshaped

    packs = Path(__file__).resolve().parents[1] / "packs"
    assert unshaped([d for d in packs.iterdir() if d.is_dir()]) == []
