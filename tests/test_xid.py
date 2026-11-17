"""NVIDIA Xid 카탈로그 → 레코드. 네트워크를 안 타는 부분만 봅니다.

GPU 팩의 자동화 소스입니다. osv.dev에 하드웨어·드라이버 생태계가 없어서
NVIDIA가 직접 내는 이 표가 사실상 유일한 기계 판독 소스입니다.
"""

from t2.models import Axis, Status  # noqa: F401
from t2.xid import to_records

HEADER = ["Type", "Code", "Mnemonic", "Description", "A100", "H100", "B100", "GB200", "Bucket"]
ROWS = [
    HEADER,
    ["XID", "1", "FIFO_METHOD", "Unused", "NO", "NO", "NO", "NO", "CONTACT_SUPPORT"],
    ["XID", "79", "GPU_HAS_FALLEN_OFF_THE_BUS", "GPU has fallen off the bus",
     "YES", "YES", "YES", "YES", "RESTART_BM"],
    ["XID", "13", "GR_EXCEPTION /\nGR_ERROR", "Graphics Engine Exception",
     "YES", "YES", "NO", "NO", "RESTART_APP"],
    ["XID", "60", "SOMETHING", "Informational", "YES", "NO", "NO", "NO", "IGNORE"],
    # 같은 코드인데 다른 Xid가 같이 보이면 조치가 갈리는 것
    ["XID", "48", "ROBUST_CHANNEL_GPU_ECC_DBE", "Double Bit ECC error",
     "YES", "YES", "YES", "YES", "WORKFLOW_XID_48", "WORKFLOW_XID_48"],
    # 혼자 났을 때와 아닐 때가 갈리는 것
    ["XID", "45", "ROBUST_CHANNEL_PREEMPTIVE_REMOVAL", "Preemptive channel removal",
     "YES", "YES", "YES", "YES", "WORKFLOW_XID_45", "CONTACT_SUPPORT"],
]


def test_unused_codes_are_skipped() -> None:
    """쓰이지 않는 코드까지 레코드로 만들면 목록만 늘어납니다."""
    got = [r.id for r in to_records(ROWS)]
    assert "GPU-XID-001" not in got  # Description 이 "Unused"
    assert got[:3] == ["GPU-XID-079", "GPU-XID-013", "GPU-XID-060"]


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
    rows = [HEADER, ["XID", "8", "M", "뭔가", "YES", "NO", "NO", "NO", "RESTART_APP"]]
    assert to_records(rows)[0].signatures[0].pattern.endswith(": 8,")


def test_records_judge_by_signature_only() -> None:
    """Xid는 드라이버 버전과 무관한 사건입니다. 버전을 보면 안 됩니다."""
    assert to_records(ROWS)[0].decided_by == (Axis.SIGNATURE,)


def test_table_records_are_promoted_without_a_human() -> None:
    """표에서 기계적으로 만든 것은 자동 승격입니다.

    11/3에 정한 규칙 그대로입니다 — **추론이 하나도 없으면** 사람 손 없이 올라갑니다.
    시그니처는 코드 칸에서, 제목은 니모닉에서, 심각도는 NVIDIA 분류에서 그대로 왔습니다.
    사람은 오타를 내지만 파서는 안 냅니다.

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
    assert "재부팅" in by_id["GPU-XID-079"].workaround
    assert "다시 시작" in by_id["GPU-XID-013"].workaround
    assert "필요 없습니다" in by_id["GPU-XID-060"].workaround  # 무시해도 되는 것


def test_mnemonic_newlines_are_flattened() -> None:
    assert "\n" not in to_records(ROWS)[1].title


def test_applicable_gpus_become_structure_not_prose() -> None:
    """표의 `Applies to` 칸은 설명이 아니라 레코드의 칸으로 갑니다.

    산문에 넣으면 사람만 읽습니다. 칸에 넣어야 엔진이 대조할 수 있습니다.
    """
    r = to_records(ROWS)[1]
    assert r.models == ["A100", "H100"]
    assert "A100" not in (r.details or "")


def test_source_is_recorded() -> None:
    """어디서 왔는지 남깁니다. 사실만 가져왔으므로 license는 비어 있습니다."""
    r = to_records(ROWS)[0]
    assert r.source == "NVIDIA Xid Catalog"
    assert r.license is None


def test_severity_comes_from_the_vendor_bucket() -> None:
    """우리가 판단하지 않습니다. NVIDIA가 정한 조치 분류를 옮길 뿐입니다."""
    from t2.models import Severity

    by_id = {r.id: r for r in to_records(ROWS)}
    assert by_id["GPU-XID-079"].severity is Severity.HIGH  # RESTART_BM
    assert by_id["GPU-XID-013"].severity is Severity.MEDIUM  # RESTART_APP
    assert by_id["GPU-XID-060"].severity is Severity.INFO  # IGNORE


def test_unknown_bucket_falls_back_to_medium() -> None:
    """모르는 분류를 급하다고 올리지 않습니다."""
    from t2.models import Severity

    rows = [HEADER, ["XID", "99", "M", "뭔가", "YES", "NO", "NO", "NO", "WORKFLOW_SOMETHING"]]
    assert to_records(rows)[0].severity is Severity.MEDIUM


def test_every_bucket_in_the_table_has_korean_words() -> None:
    """표에 쓰인 조치 분류가 ACTIONS 에 빠지면 레코드에 **영문 분류 이름이 그대로** 나갑니다.

    조치를 보려고 보는 칸에 `WORKFLOW_NVLINK5_ERR` 이 찍히는 건 안 됩니다.
    11/10 기준으로 12개 코드가 그 상태였습니다. 표가 늘면 여기서 잡힙니다.
    """
    from t2.xid import ACTIONS, SKIP

    used = set()
    for row in ROWS[1:]:
        cell = (row + [""] * 12)[:12]
        if not cell[1].strip().isdigit() or cell[3].strip() in SKIP:
            continue
        used |= {" ".join(cell[8].split()), " ".join(cell[9].split())}
    missing = {b for b in used if b and b not in SKIP and b not in ACTIONS}
    assert not missing, f"우리 말로 안 옮긴 조치 분류: {sorted(missing)}"


def test_no_record_leaks_the_bucket_name() -> None:
    for record in to_records(ROWS):
        assert "NVIDIA 분류:" not in (record.workaround or "")
        assert "NVIDIA 분류:" not in (record.details or "")


# --- 같은 코드인데 조치가 갈리는 것 ------------------------------------------

def test_xid_48_splits_on_whether_63_or_64_is_there() -> None:
    """카탈로그 문장이 `Solo: RESET_GPU w/ 63 or 64: DRAIN_AND_RESET` 입니다.

    레코드 하나로는 한쪽만 말하게 됩니다. 둘로 나눠야 로그에 63이 같이 있을 때
    "드레인 후 리셋"이 나옵니다.
    """
    by_id = {r.id: r for r in to_records(ROWS)}
    solo, together = by_id["GPU-XID-048"], by_id["GPU-XID-048-WITH-63-64"]

    assert [s.pattern for s in solo.all_of] == ["Xid (<PCI_ADDR>): 48,"]
    assert [s.pattern for s in solo.none_of] == [
        "Xid (<PCI_ADDR>): 63,",
        "Xid (<PCI_ADDR>): 64,",
    ]
    assert [s.pattern for s in together.all_of] == ["Xid (<PCI_ADDR>): 48,"]
    assert [s.pattern for s in together.signatures] == [
        "Xid (<PCI_ADDR>): 63,",
        "Xid (<PCI_ADDR>): 64,",
    ]
    assert solo.workaround != together.workaround


def test_the_branch_is_checked_against_the_catalog_sentence() -> None:
    """분기를 외워서 쓰면 문서와 어긋나도 아무도 모릅니다.

    분류 문장에 그 조각이 그대로 있어야 합니다. NVIDIA가 문장을 바꾸면 여기서 멈춥니다.
    """
    from t2.xid import BRANCHES

    sentences = {
        "48": (
            "Data Center Recovery Action Solo: RESET_GPU w/ 63 or 64: DRAIN_AND_RESET "
            "Investagatory Action Solo: RUN_FIELDDIAG"
        )
    }
    for code, (probe, _) in BRANCHES.items():
        assert probe in sentences[code], f"코드 {code} 의 분기 근거가 문장에 없습니다"


def test_solo_only_actions_are_declared() -> None:
    """`Solo / Not Solo` 로 갈리는 것은 `alone` 칸으로 넘깁니다. 판정이 고릅니다."""
    by_id = {r.id: r for r in to_records(ROWS)}
    assert by_id["GPU-XID-045"].alone == "Fabric Manager를 재시작합니다."
    assert "다른 Xid와 같이" in by_id["GPU-XID-045"].workaround


def test_two_mnemonics_in_one_cell_become_two_aliases() -> None:
    """니모닉 칸에 **둘을 한 칸에** 적어 둔 줄이 있습니다.

        Xid 13: "GR_EXCEPTION /\\nGR_ERROR"

    통째로 담으면 별칭 하나가 `GR_EXCEPTION / GR_ERROR` 가 됩니다. 별칭은
    **그 이름으로 찾으라고** 두는 칸인데, 그러면 둘 중 아무 이름으로도 안 나옵니다.
    """
    (thirteen,) = [r for r in to_records(ROWS) if r.id == "GPU-XID-013"]
    assert thirteen.aliases == ["GR_EXCEPTION", "GR_ERROR"]
