"""NVIDIA Xid 카탈로그 → 레코드. 네트워크를 안 타는 부분만 봅니다.

GPU 팩의 자동화 소스입니다. osv.dev에 하드웨어·드라이버 생태계가 없어서
NVIDIA가 직접 내는 이 표가 사실상 유일한 기계 판독 소스입니다.

**표는 11/24 개편 판의 머리글 그대로 씁니다.** 어댑터는 칸을 번호가 아니라 머리글로
찾습니다 — 그 판에서 시트 순서와 칸 순서가 둘 다 바뀌었고, 번호로 읽던 어댑터는
Xid 를 0건 냈습니다.
"""

import io
import zipfile
from pathlib import Path

import pytest

from t2.models import Axis, Severity, Status  # noqa: F401
from t2.xid import to_records

HEADER = [
    "Type (XID/SXID)", "Code", "Mnemonic",
    "Applies to A100", "Applies to H-x00", "Applies to B-x00", "Applies to GB-x00", "Applies to Rubin",
    "Tenant In-Operation Action", "Tenant Investigatory Action", "Trigger Conditions",
    'Description ("Unused" could mean ID is deprecated or A100 or earlier)', "Xid 154 linkage",
]
ALL = ["YES"] * 5
NONE = ["NO"] * 5


def row(code, mnemonic, description, applies, action, investigatory="", kind="XID"):
    return [kind, code, mnemonic, *applies, action, investigatory, "", description, ""]


ROWS = [
    HEADER,
    row("1", "FIFO_METHOD", "Unused", NONE, "UNEXPECTED_ERR_REPORT_ISSUE"),
    row("79", "GPU_HAS_FALLEN_OFF_THE_BUS", "GPU has fallen off the bus", ALL, "CONTACT_SUPPORT"),
    row("13", "GR_EXCEPTION /\nGR_ERROR", "Graphics Engine Exception",
        ["YES", "YES", "NO", "NO", "NO"], "RESTART_APP", "WORKFLOW_XID_13"),
    row("60", "SOMETHING", "Informational", ["YES"] + ["NO"] * 4, "IGNORE"),
    # 설명이 Unused 인데 제품에는 붙어 있는 것 — 11/24 판의 Xid 74 가 이 모양입니다
    row("74", "NVLINK_ERROR", "Unused", ["YES", "YES", "NO", "NO", "NO"], "WORKFLOW_NVLINK_ERR"),
    # 같은 코드인데 다른 Xid가 같이 보이면 조치가 갈리는 것
    row("171", "UNCORRECTABLE_DRAM_ERROR", "Additional to Xid 48", ALL, "WORKFLOW_XID_171", "WORKFLOW_XID_DBE"),
    row("172", "UNCORRECTABLE_SRAM_ERROR", "Additional to Xid 48", ALL, "WORKFLOW_XID_172", "WORKFLOW_XID_DBE"),
    # 혼자 났을 때와 아닐 때가 갈리는 것
    row("45", "ROBUST_CHANNEL_PREEMPTIVE_REMOVAL", "Preemptive cleanup", ALL, "WORKFLOW_XID_45", "WORKFLOW_XID_45"),
    # SXid 가 같은 시트에 섞여 올 수 있습니다
    row("11001", "NPORT_INGRESS_CMDDECODEERR", "Ingress command decode error", ALL, "RESET_GPU", kind="SXID"),
]


def test_unused_codes_that_apply_to_nothing_are_skipped() -> None:
    """어느 제품에도 안 붙은 코드까지 레코드로 만들면 목록만 늘어납니다."""
    got = [r.id for r in to_records(ROWS)]
    assert "GPU-XID-001" not in got
    assert got[:3] == ["GPU-XID-079", "GPU-XID-013", "GPU-XID-060"]


def test_unused_is_not_dropped_while_a_product_still_has_it() -> None:
    """설명서가 그렇게 적습니다 — *"Unused" could mean ... A100 or earlier*.

    11/24 판의 Xid 74(NVLink 오류)는 A100·H100 에 YES 인데 설명이 Unused 였습니다.
    버렸으면 NVLink 장애가 영영 안 걸렸습니다. 제목은 니모닉으로 씁니다.
    """
    by_id = {r.id: r for r in to_records(ROWS)}
    assert by_id["GPU-XID-074"].title == "Xid 74 — NVLINK_ERROR"
    assert by_id["GPU-XID-074"].models == ["A100", "H?00"]


def test_sxid_rows_are_left_to_the_sxid_adapter() -> None:
    """같은 시트에 SXid 가 섞여도 `GPU-XID-11001` 같은 엉뚱한 레코드를 안 만듭니다."""
    assert not any(r.id == "GPU-XID-11001" for r in to_records(ROWS))


def test_signature_follows_the_documented_message_format() -> None:
    """형식은 NVIDIA 문서의 예시를 따릅니다. 기억으로 쓰지 않습니다.

        NVRM: Xid (0000:03:00): 14, Channel 00000001
        https://docs.nvidia.com/deploy/xid-errors/working-with-xid-errors.html

    `PCI:` 접두어는 드라이버 판에 따라 있기도 없기도 해서 **마스크가 흡수**합니다.
    """
    (sig,) = to_records(ROWS)[0].signatures
    assert sig.source == "dmesg"
    assert sig.pattern == "Xid (<PCI_ADDR>): 79,"


def test_the_trailing_comma_stops_prefix_false_positives() -> None:
    """쉼표가 없으면 `): 8`이 `): 80`에 걸립니다. Xid 8 레코드가 Xid 80 로그에 뜹니다."""
    rows = [HEADER, row("8", "M", "뭔가", ALL, "RESTART_APP")]
    assert to_records(rows)[0].signatures[0].pattern.endswith(": 8,")


def test_records_judge_by_signature_only() -> None:
    """Xid는 드라이버 버전과 무관한 사건입니다. 버전을 보면 안 됩니다."""
    assert to_records(ROWS)[0].decided_by == (Axis.SIGNATURE,)


def test_table_records_are_promoted_without_a_human() -> None:
    """표에서 기계적으로 만든 것은 자동 승격입니다 — 추론이 하나도 없으니까요.

    추론이 끼는 어댑터는 이러면 안 됩니다 — osv.dev 수입분은 draft로 남습니다.
    """
    assert all(r.status is Status.VERIFIED for r in to_records(ROWS))


def test_inferring_adapters_still_stay_draft() -> None:
    """자동 승격이 어댑터 전체로 번지면 안 됩니다. 여기가 선입니다."""
    from t2.osv import from_osv

    raw = {"id": "GHSA-x", "summary": "s", "affected": [], "modified": "2026-01-01T00:00:00Z"}
    assert from_osv(raw).status is Status.DRAFT


def test_resolution_bucket_becomes_korean_action() -> None:
    """표의 분류를 우리 말 조치로 옮깁니다. 문장을 베끼지 않습니다."""
    by_id = {r.id: r for r in to_records(ROWS)}
    assert "지원" in by_id["GPU-XID-079"].workaround          # CONTACT_SUPPORT (11/24 판)
    assert "다시 시작" in by_id["GPU-XID-013"].workaround
    assert "필요 없습니다" in by_id["GPU-XID-060"].workaround  # 무시해도 되는 것


def test_mnemonic_newlines_are_flattened() -> None:
    assert "\n" not in to_records(ROWS)[1].title


def test_applicable_gpus_become_structure_not_prose() -> None:
    """`Applies to` 칸은 설명이 아니라 레코드의 칸으로 갑니다. 엔진이 대조할 수 있게.

    `H-x00` 은 장비 이름 어디에도 없는 표기라 `H?00` 으로 옮깁니다(`?` 는 숫자 하나).
    """
    r = to_records(ROWS)[1]
    assert r.models == ["A100", "H?00"]
    assert "A100" not in (r.details or "")


def test_a_family_name_matches_the_cards_it_stands_for() -> None:
    from t2.judge import _names

    assert _names("H?00", "NVIDIA H100 80GB HBM3")
    assert _names("H?00", "NVIDIA H200")
    assert not _names("H?00", "NVIDIA GH200 480GB")      # 다른 칩입니다
    assert not _names("B?00", "NVIDIA GB200")


def test_source_is_recorded() -> None:
    """어디서 왔는지 남깁니다. 사실만 가져왔으므로 license는 비어 있습니다."""
    r = to_records(ROWS)[0]
    assert r.source == "NVIDIA Xid Catalog"
    assert r.license is None


def test_severity_comes_from_the_vendor_bucket() -> None:
    """우리가 판단하지 않습니다. NVIDIA가 정한 조치 분류를 옮길 뿐입니다."""
    by_id = {r.id: r for r in to_records(ROWS)}
    assert by_id["GPU-XID-079"].severity is Severity.HIGH  # CONTACT_SUPPORT
    assert by_id["GPU-XID-013"].severity is Severity.MEDIUM  # RESTART_APP
    assert by_id["GPU-XID-060"].severity is Severity.INFO  # IGNORE


def test_unknown_bucket_falls_back_to_medium() -> None:
    """모르는 분류를 급하다고 올리지 않습니다."""
    rows = [HEADER, row("99", "M", "뭔가", ALL, "WORKFLOW_SOMETHING")]
    assert to_records(rows)[0].severity is Severity.MEDIUM


# --- 표 모양 --------------------------------------------------------------------


def test_columns_are_found_by_header_not_by_place() -> None:
    """칸 순서가 바뀌어도 같은 레코드가 나와야 합니다. 11/24 에 실제로 바뀌었습니다."""
    order = list(reversed(range(len(HEADER))))
    shuffled = [[r[i] if i < len(r) else "" for i in order] for r in ROWS]
    assert [(r.id, r.title, r.workaround) for r in to_records(shuffled)] == [
        (r.id, r.title, r.workaround) for r in to_records(ROWS)
    ]


def test_a_table_missing_a_column_stops() -> None:
    """칸을 못 찾고 빈 칸으로 넘어가면 110건이 제목 없이, 조치 없이 조용히 생깁니다."""
    with pytest.raises(ValueError, match="칸을 못 찾았습니다"):
        to_records([["Type", "Code", "Mnemonic"], ["XID", "79", "M"]])


def _book(sheets: dict[str, str]) -> zipfile.ZipFile:
    """시트 이름 → 본문 XML 로 작은 엑셀을 만듭니다. 시트 파일 번호는 일부러 섞습니다."""
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rns = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        names = list(sheets)
        z.writestr("xl/workbook.xml", f"<workbook {ns} {rns}><sheets>" + "".join(
            f'<sheet name="{n}" sheetId="{i + 1}" r:id="rId{i + 1}"/>' for i, n in enumerate(names)
        ) + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", "<Relationships>" + "".join(
            f'<Relationship Id="rId{i + 1}" Target="worksheets/sheet{len(names) - i}.xml"/>'
            for i in range(len(names))
        ) + "</Relationships>")
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}></sst>")
        for i, n in enumerate(names):
            z.writestr(f"xl/worksheets/sheet{len(names) - i}.xml", sheets[n])
    return zipfile.ZipFile(io.BytesIO(buf.getvalue()))


def test_a_sheet_is_found_by_its_name() -> None:
    """11/24 판에서 1번 시트가 칸 설명서가 되고 Xid 표가 2번으로 밀렸습니다."""
    from t2.xid import XIDS_SHEET, _sheet_number

    book = _book({"User Guide": "<worksheet/>", "XIDs": "<worksheet/>"})
    assert _sheet_number(book, *XIDS_SHEET) == 1   # 이름으로 찾은 파일 번호
    with pytest.raises(ValueError, match="시트가 없습니다"):
        _sheet_number(book, "Resolution Buckets")


def test_an_empty_cell_left_out_does_not_shift_the_rest() -> None:
    """엑셀은 빈 칸을 아예 안 적고 건너뛰기도 합니다. 주소(`r="C1"`)로 자리를 잡습니다."""
    from t2.xid import _rows

    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    sheet = (
        f"<worksheet {ns}><sheetData><row r=\"1\">"
        '<c r="A1" t="inlineStr"><v>79</v></c><c r="C1"><v>3</v></c>'
        "</row></sheetData></worksheet>"
    )
    book = _book({"XIDs": sheet})
    assert _rows(book, "XIDs") == [["79", "", "3"]]


# --- 우리 말 ----------------------------------------------------------------------


def test_every_bucket_our_records_use_has_korean_words() -> None:
    """레코드가 쓰는 조치 분류가 ACTIONS 에 빠지면 **영문 분류 이름이 그대로** 나갑니다.

    팩의 진짜 레코드로 봅니다 — `vendor` 칸에 그 레코드가 쓴 분류 이름이 다 있습니다.
    """
    from t2.loader import load_pack
    from t2.xid import ACTIONS

    records, _, _ = load_pack(Path(__file__).resolve().parents[1] / "packs" / "nvidia-gpu")
    used = {k for r in records if r.source == "NVIDIA Xid Catalog" and not r.withdrawn for k in r.vendor}
    missing = sorted(used - set(ACTIONS))
    assert not missing, f"우리 말로 안 옮긴 조치 분류: {missing}"


def test_our_words_name_only_classes_the_catalog_has() -> None:
    """원문에서 사라진 분류를 우리 표에 남겨 두면 그게 "기억으로 쓴 것" 입니다."""
    from t2.xid import ACTIONS, BUCKETS_FILE, load_buckets

    stored = load_buckets(Path(__file__).resolve().parents[1] / "packs" / "nvidia-gpu" / BUCKETS_FILE)
    assert stored, "팩에 분류 정의가 없습니다 — t2 ingest --pack 을 도세요"
    assert not sorted(set(ACTIONS) - set(stored))


def test_no_record_leaks_the_bucket_name() -> None:
    for record in to_records(ROWS):
        assert "NVIDIA 분류:" not in (record.workaround or "")
        assert "NVIDIA 분류:" not in (record.details or "")


# --- 같은 코드인데 조치가 갈리는 것 ------------------------------------------


def test_xid_171_splits_on_whether_63_or_64_is_there_on_the_same_card() -> None:
    """원문: `Solo: RESET_GPU. With XID 63 or 64: drain affected workloads, then RESET_GPU.`

    11/24 전에는 같은 문장이 Xid 48 에 있었습니다. 개편 때 171 로 옮겨 갔습니다.
    """
    by_id = {r.id: r for r in to_records(ROWS)}
    solo, together = by_id["GPU-XID-171"], by_id["GPU-XID-171-WITH-63-64"]

    assert [s.pattern for s in solo.all_of] == ["Xid (<PCI_ADDR>): 171,"]
    assert [s.pattern for s in solo.none_of] == ["Xid (<PCI_ADDR>): 63,", "Xid (<PCI_ADDR>): 64,"]
    assert [s.pattern for s in together.signatures] == ["Xid (<PCI_ADDR>): 63,", "Xid (<PCI_ADDR>): 64,"]
    assert solo.per == together.per == "PCI_ADDR"   # 다른 카드의 63 은 이 카드와 무관합니다
    assert solo.workaround != together.workaround


def test_xid_172_reset_is_optional_alone_and_needed_with_156_or_160() -> None:
    by_id = {r.id: r for r in to_records(ROWS)}
    assert "선택" in by_id["GPU-XID-172"].workaround
    assert by_id["GPU-XID-172"].severity is Severity.MEDIUM
    assert by_id["GPU-XID-172-WITH-156-160"].severity is Severity.HIGH


def test_the_branch_is_checked_against_the_catalog_sentence() -> None:
    """분기를 외워서 쓰면 문서와 어긋나도 아무도 모릅니다.

    팩에 받아 둔 **분류 정의 원문**에 그 조각이 그대로 있어야 합니다. NVIDIA 가
    문장을 바꾸면 여기서 멈춥니다 — 11/24 에 48 의 문장이 사라졌을 때처럼.
    """
    from t2.xid import BRANCHES, BUCKETS_FILE, load_buckets

    stored = load_buckets(Path(__file__).resolve().parents[1] / "packs" / "nvidia-gpu" / BUCKETS_FILE)
    sentences = " ".join(stored.values())
    for code, (probe, _) in BRANCHES.items():
        assert probe in sentences, f"코드 {code} 의 분기 근거가 원문에 없습니다: {probe!r}"


def test_solo_only_actions_are_declared() -> None:
    """`Solo / Not Solo` 로 갈리는 것은 `alone` 칸으로 넘깁니다. 판정이 고릅니다.

    11/24 판: 45 는 혼자면 **작업 재시작**입니다. 예전엔 Fabric Manager 재시작이었습니다.
    """
    by_id = {r.id: r for r in to_records(ROWS)}
    assert by_id["GPU-XID-045"].alone.startswith("작업을 다시 시작합니다")
    assert "Fabric Manager" not in by_id["GPU-XID-045"].alone
    assert "다른 Xid와 같이" in by_id["GPU-XID-045"].workaround


def test_two_mnemonics_in_one_cell_become_two_aliases() -> None:
    """니모닉 칸에 **둘을 한 칸에** 적어 둔 줄이 있습니다(Xid 13).

    통째로 담으면 별칭 하나가 `GR_EXCEPTION / GR_ERROR` 가 되어 둘 중 아무 이름으로도
    안 나옵니다.
    """
    (thirteen,) = [r for r in to_records(ROWS) if r.id == "GPU-XID-013"]
    assert thirteen.aliases == ["GR_EXCEPTION", "GR_ERROR"]


# --- XID Parsing Policy -------------------------------------------------------------

POLICY_HEADER = [
    "Priority Order", "Category", "Sub-Category", "Job Disruption due to Platform Issues ?",
    "XIDs Present", "XIDs Partially Present", "XIDs Optionally Present", "XIDs Absent",
    "Comments", "Tenant In-Operation Action", "Tenant Investigatory Action",
]


def rule(order, present, partial="", optional="", absent="*", action="RESTART_APP"):
    return [str(order), "Cat", "Sub", "Yes", present, partial, optional, absent, "note", action, "CONTACT_SUPPORT"]


def test_a_rule_reads_present_partial_and_absent() -> None:
    """Present → all, Partially → signatures(하나라도), Absent `*` → 위에 안 적힌 Xid 전부."""
    from t2.xid import POLICY, policy_records

    (r,) = policy_records([POLICY_HEADER, rule(7, "48, 63", "94, 95", "154")], ["48", "63", "79", "94", "95", "154"])
    assert r.id == "GPU-XPA-07" and r.policy == POLICY and r.order == 7
    assert [s.pattern for s in r.all_of] == ["Xid (<PCI_ADDR>): 48,", "Xid (<PCI_ADDR>): 63,"]
    assert [s.pattern for s in r.signatures] == ["Xid (<PCI_ADDR>): 94,", "Xid (<PCI_ADDR>): 95,"]
    assert [s.pattern for s in r.none_of] == ["Xid (<PCI_ADDR>): 79,"]   # 154 는 있어도 됩니다
    assert r.per == "PCI_ADDR"


def test_a_rule_reads_the_conditions_inside_braces() -> None:
    """표에 실제로 있는 모양 — 값 목록은 `;`, 끝의 쉼표, 따옴표 안 공백."""
    from t2.xid import policy_records

    present = '149{"link":"[0:35]", "subcode":"NETIR_LINK_EVT;NETIR_LINK_DOWN", "intrinfo":"------000100--------------------;"},'
    (r,) = policy_records([POLICY_HEADER, rule(30, present, absent="")], ["149"])
    (sig,) = r.all_of
    assert dict(sig.where) == {
        "intrinfo": ("------000100--------------------",),
        "link": ("[0:35]",),
        "subcode": ("NETIR_LINK_EVT", "NETIR_LINK_DOWN"),
    }
    (ctx,) = policy_records([POLICY_HEADER, rule(1, '64{"context":"internal pointer error"}')], ["64"])
    assert dict(ctx.all_of[0].where) == {"line": ("internal pointer error",)}


def test_an_unknown_condition_stops_the_import() -> None:
    """모르는 조건을 빼고 만들면 **더 넓게 걸리는 규칙**이 조용히 생깁니다."""
    from t2.xid import policy_records

    with pytest.raises(ValueError, match="모르는 조건"):
        policy_records([POLICY_HEADER, rule(1, '64{"thermal":"hot"}')], ["64"])


def test_the_rule_table_answers_once_per_card() -> None:
    """같은 표에서는 **카드마다 먼저 맞은 규칙 하나**만 답입니다. 뒤 규칙은 접어 둡니다."""
    from t2.judge import judge
    from t2.models import Environment, Mask, Observation
    from t2.xid import policy_records

    records = policy_records(
        [POLICY_HEADER, rule(6, "63"), rule(20, "48"), rule(57, "48", absent="")],
        ["48", "63"],
    )
    masks = [Mask(name="PCI_ADDR", pattern=r"(?:PCI:)?[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}")]
    text = "NVRM: Xid (PCI:0000:3b:00): 48, x\nNVRM: Xid (PCI:0000:5e:00): 63, x"
    got = judge(records, Environment(observations=[Observation("dmesg", text)]), masks)
    by_id = {e.record_id: e for e in got.rules}
    assert got.evidence == []                                # 규칙은 따로 나갑니다
    assert sorted(by_id) == ["GPU-XPA-06", "GPU-XPA-20"]      # 5e 는 규칙 6, 3b 는 규칙 20
    assert by_id["GPU-XPA-20"].folded == ["GPU-XPA-57"]
