"""레코드의 시그니처에 가려지지 않은 값이 남아 있으면 실패합니다.

시그니처에 실제 PCI 주소나 타임스탬프가 박히면 그 레코드는 **그 장비에서만** 걸립니다.
50건을 다 쓴 뒤에 알면 전부 고쳐야 하므로, 쓰는 족족 CI가 잡습니다.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from t2.loader import load_pack
from t2.normalize import unnormalized

PACKS = Path(__file__).resolve().parents[1] / "packs"


def pack_dirs() -> list[Path]:
    return sorted(p for p in PACKS.iterdir() if (p / "issues").is_dir())


@pytest.mark.parametrize("pack", pack_dirs(), ids=lambda p: p.name)
def test_signatures_are_stored_normalized(pack: Path) -> None:
    records, masks, _ = load_pack(pack)
    offenders = [
        f"{r.id} [{sig.source}] {sig.pattern!r} → {', '.join(names)}로 가려야 합니다"
        for r in records
        for sig in r.every_signature
        if (names := unnormalized(sig.pattern, masks, sig.source))
    ]
    assert not offenders, "가려지지 않은 시그니처가 있습니다:\n  " + "\n  ".join(offenders)


@pytest.mark.parametrize("pack", pack_dirs(), ids=lambda p: p.name)
def test_version_axis_records_declare_a_range(pack: Path) -> None:
    """버전으로 판정한다면서 범위를 안 적은 레코드를 잡습니다."""
    from t2.models import Axis

    records, _, _ = load_pack(pack)
    # affected(OR) 든 affected_all(AND) 든 **둘 중 하나는** 있어야 합니다.
    # AND 쪽을 빼먹으면 CUDA 호환 레코드처럼 멀쩡한 레코드가 잡힙니다.
    offenders = [
        r.id
        for r in records
        if Axis.VERSION in r.decided_by and not r.affected and not r.affected_all
    ]
    assert not offenders, (
        "버전을 판정 축으로 쓰면서 affected가 비어 있습니다. "
        "버전을 안 본다면 decided_by: [signature]라고 적으세요: " + ", ".join(offenders)
    )


@pytest.mark.parametrize("pack", pack_dirs(), ids=lambda p: p.name)
def test_signature_axis_records_have_something_to_match(pack: Path) -> None:
    """`none`만 적으면 "무엇이 아닌지"만 말하므로 아무것도 집어내지 못합니다."""
    from t2.models import Axis

    records, _, _ = load_pack(pack)
    offenders = [
        r.id
        for r in records
        if Axis.SIGNATURE in r.decided_by and not (r.signatures or r.all_of)
    ]
    assert not offenders, (
        "시그니처를 판정 축으로 쓰면서 signatures도 all도 비어 있습니다. "
        "none은 거르기만 할 뿐 집어내지 못합니다: " + ", ".join(offenders)
    )


def declared(pack: Path) -> tuple[set[str], set[str]]:
    """팩이 `components.yaml`에 **수집한다고 적어둔** 소스와 지표 이름."""
    import yaml

    raw = yaml.safe_load((pack / "components.yaml").read_text(encoding="utf-8")) or {}
    sources = {o["source"] for o in raw.get("observations", [])}
    metrics = {n for m in raw.get("metrics", []) for n in m.get("names", [])}
    return sources, metrics


@pytest.mark.parametrize("pack", pack_dirs(), ids=lambda p: p.name)
def test_signature_sources_are_collected(pack: Path) -> None:
    """레코드가 보는 소스를 팩이 수집하지 않으면 **영영 안 걸립니다.**

    판정은 "그 소스를 못 봤다"로 나오고, 사람은 수집이 고장난 줄 압니다.
    """
    sources, _ = declared(pack)
    records, _, _ = load_pack(pack)
    offenders = sorted(
        {
            f"{r.id} [{sig.source}]"
            for r in records
            for sig in r.every_signature
            if sig.source not in sources
        }
    )
    assert not offenders, (
        "components.yaml이 수집하지 않는 소스를 보는 레코드가 있습니다. "
        "수집 목록에 넣거나 레코드를 고치세요: " + ", ".join(offenders)
    )


@pytest.mark.parametrize("pack", pack_dirs(), ids=lambda p: p.name)
def test_metric_names_are_collected(pack: Path) -> None:
    """지표 이름이 한 글자만 달라도 영영 안 걸립니다. 그리고 **조용히** 안 걸립니다.

    실제로 그랬습니다 — `DCGM_FI_DEV_GPU_TEMP`는 DCGM의 폐기 예정 **별칭**이고
    dcgm-exporter는 `..._CELSIUS`로 보냅니다. 레코드 3건이 영영 안 걸릴 상태였습니다.
    """
    _, metrics = declared(pack)
    records, _, _ = load_pack(pack)
    offenders = sorted(
        {f"{r.id} [{m.name}]" for r in records for m in r.metrics if m.name not in metrics}
    )
    assert not offenders, (
        "components.yaml이 수집하지 않는 지표를 보는 레코드가 있습니다: " + ", ".join(offenders)
    )


@pytest.mark.parametrize("pack", pack_dirs(), ids=lambda p: p.name)
def test_an_and_group_needs_more_than_one_component(pack: Path) -> None:
    """`affected_all` 은 **둘이 맞물려야** 문제일 때 쓰는 것입니다.

    하나만 적으면 OR 와 같은 뜻인데 읽는 사람은 AND 라고 읽습니다. 한 줄짜리
    AND 는 쓴 사람이 뭔가 빠뜨린 것입니다.
    """
    records, _, _ = load_pack(pack)
    thin = [
        r.id
        for r in records
        if len(r.affected_all) == 1
        # `differs_from` 은 한 줄이어도 **둘을 견주는 것**입니다. 저쪽
        # 구성 요소 이름이 그 줄에 적혀 있어서 OR 로 읽힐 여지가 없습니다.
        and not r.affected_all[0].differs_from
    ]
    assert not thin, "affected_all 에 한 건만 있습니다. affected 로 옮기세요: " + ", ".join(thin)


@pytest.mark.parametrize("pack", pack_dirs(), ids=lambda p: p.name)
def test_an_and_group_does_not_repeat_a_component(pack: Path) -> None:
    """같은 구성 요소를 AND 로 두 번 걸면 **아무 버전도 통과 못 합니다.**

    `cuda >=12` 와 `cuda <12` 를 같이 걸면 영원히 안 걸립니다. 조용히 죽습니다.
    """
    records, _, _ = load_pack(pack)
    doubled = [
        r.id
        for r in records
        if r.affected_all and len({a.component for a in r.affected_all}) != len(r.affected_all)
    ]
    assert not doubled, "affected_all 에 같은 구성 요소가 두 번 있습니다: " + ", ".join(doubled)


def test_judge_and_scan_filter_records_the_same_way() -> None:
    """두 경로가 레코드를 다르게 거르면 **같은 레코드가 어디서 보느냐에 따라
    달라 보입니다.**

    11/10에 `withdrawn` 이 그랬습니다 — 점검은 건너뛰는데 판정은 안 건너뛰어서,
    벤더가 철회한 공지로 "알려진 문제입니다" 가 나올 수 있었습니다.

    이 검사는 **거르는 칸을 양쪽이 다 보는지**만 봅니다. 새 칸을 넣고 한쪽만
    고치면 여기서 걸립니다.
    """
    import re

    src = Path(__file__).resolve().parents[1] / "src" / "t2"
    judge_text = (src / "judge.py").read_text(encoding="utf-8")
    scan_text = (src / "scan.py").read_text(encoding="utf-8")

    # 레코드를 통째로 빼는 근거가 되는 칸들
    for field in ("withdrawn",):
        assert re.search(rf"record\.{field}|r\.{field}", judge_text), (
            f"판정이 {field} 을(를) 안 봅니다"
        )
        assert re.search(rf"record\.{field}|r\.{field}", scan_text), (
            f"점검이 {field} 을(를) 안 봅니다"
        )


@pytest.mark.parametrize("pack", pack_dirs(), ids=lambda p: p.name)
def test_assembled_pieces_really_make_up_the_signature(pack: Path) -> None:
    """조각을 지어내면 소용없습니다.

    `assembled_from` 은 "통째로는 소스에 없지만 조각은 있다" 를 말하는 칸입니다.
    조각이 시그니처와 상관없는 글자면, 대조를 통과하면서 **아무것도 증명하지
    않습니다.**

    그래서 **조각을 이어 붙인 것 안에 시그니처가 들어 있는지** 봅니다. 조각이
    시그니처 안에 있는지가 아닙니다 — 커널이 붙이는 글자가 우리 시그니처보다
    길 수 있습니다(`"[Hardware Error]: "` 의 끝 콜론처럼).
    """
    import re

    records, _, _ = load_pack(pack)
    for record in records:
        if not record.assembled_from:
            continue
        # 매크로 표기를 걷어냅니다: 따옴표와 뒤따르는 `fmt`.
        joined = "".join(
            re.sub(r'\s*fmt\s*$', "", piece.strip()).strip('"')
            for piece in record.assembled_from
        )
        for sig in record.every_signature:
            assert sig.pattern in joined, (
                f"{record.id}: 조각을 이어 붙여도 {sig.pattern!r} 가 안 나옵니다 — {joined!r}"
            )


@pytest.mark.parametrize("pack", pack_dirs(), ids=lambda p: p.name)
def test_an_alarming_record_says_what_to_do(pack: Path) -> None:
    """**"심각" 이라고만 하고 조치를 안 적으면 제일 나쁩니다.**

    최대 경보에 지시는 0입니다. 받는 사람은 급한 줄은 아는데 뭘 할지 모릅니다.
    11/10에 SXid 20건이 그 상태였습니다 — 가이드에서 분류만 읽고 조치는 안
    읽고 있었습니다.
    """
    from t2.models import Severity

    records, _, _ = load_pack(pack)
    mute = [
        r.id
        for r in records
        if r.severity in (Severity.CRITICAL, Severity.HIGH) and not (r.workaround or "").strip()
    ]
    assert not mute, f"{pack.name}: 급하다면서 조치가 없습니다 — {mute[:8]}"


@pytest.mark.parametrize("pack", pack_dirs(), ids=lambda p: p.name)
def test_the_vendor_block_holds_no_words_of_ours(pack: Path) -> None:
    """`vendor` 는 **벤더가 쓴 글자만** 담는 칸입니다.

    우리 문장을 거기 넣으면 원문인 척하게 됩니다. 그러면 "우리 말이 틀렸는지
    원문을 보고 판단한다" 가 성립하지 않습니다 — 둘 다 우리 말이니까요.

    한글이 있으면 우리가 쓴 것입니다. 받아오는 원문은 전부 영문입니다
    (NVIDIA 카탈로그, 커널 소스).
    """
    import re

    hangul = re.compile(r"[가-힣]")
    records, _, _ = load_pack(pack)
    ours = [
        f"{r.id} [{key}]"
        for r in records
        for key, text in r.vendor.items()
        if hangul.search(text) or hangul.search(key)
    ]
    assert not ours, "vendor 칸에 우리 말이 들어 있습니다: " + ", ".join(ours[:8])


@pytest.mark.parametrize("pack", pack_dirs(), ids=lambda p: p.name)
def test_a_record_that_came_from_somewhere_says_when(pack: Path) -> None:
    """받아온 레코드에 **받은 날짜**가 없으면 얼마나 묵었는지 아무도 모릅니다.

    손으로 쓴 것(`source` 가 빈 것)은 해당 없습니다 — 받은 적이 없으니까요.
    """
    records, _, _ = load_pack(pack)
    undated = [r.id for r in records if r.source and not r.retrieved and not r.withdrawn]
    assert not undated, (
        f"{pack.name}: 받아왔다면서 받은 날짜가 없습니다 ({len(undated)}건) — {undated[:8]}"
    )


@pytest.mark.parametrize("pack", pack_dirs(), ids=lambda p: p.name)
def test_a_short_signature_excludes_the_longer_one_it_sits_inside(pack: Path) -> None:
    """**대조는 부분문자열입니다.** 짧은 글자가 긴 글자 안에 들어가면 둘 다 걸립니다.

    11/11에 실제로 그랬습니다 —

        GPU      "Only <NUM> NvLinks are up out of the expected <NUM>"
        NVSwitch "NvSwitch <NUM> - Only <NUM> NvLinks are up out of the expected <NUM>"

    NVSwitch 링크가 내려가면 GPU 레코드도 같이 걸렸습니다. 오류는 안 나고,
    받는 사람은 **엉뚱한 쪽을 보러 갑니다.**

    짧은 쪽이 `none` 으로 긴 쪽을 빼면 됩니다. 어느 쪽이 더 구체적인지는 글자
    길이가 말해 줍니다 — 우리가 고르는 게 아닙니다.
    """
    records, _, _ = load_pack(pack)
    live = [r for r in records if not r.withdrawn]
    said = [(r, s) for r in live for s in r.every_signature]

    offenders = []
    for record, sig in said:
        excluded = {s.pattern for s in record.none_of}
        for other, longer in said:
            if other.id == record.id or longer.source != sig.source:
                continue
            if sig.pattern != longer.pattern and sig.pattern in longer.pattern:
                if longer.pattern not in excluded:
                    offenders.append(f"{record.id} ⊂ {other.id}")
    assert not offenders, (
        "짧은 시그니처가 긴 것 안에 들어가는데 빼지 않았습니다. "
        "긴 쪽이 뜰 때 짧은 쪽도 같이 걸립니다: " + ", ".join(sorted(set(offenders))[:8])
    )


@pytest.mark.parametrize("pack", pack_dirs(), ids=lambda p: p.name)
def test_a_record_does_not_send_people_to_a_document_that_omits_it(pack: Path) -> None:
    """**없는 것을 있다고 하면 안 됩니다.**

    SXid 399건 전부에 "자세한 분류는 가이드를 보세요" 라고 적어 두고 있었는데
    가이드에 나오는 건 92건입니다. 나머지 307건은 가서 찾으면 그 번호가 아예
    없습니다. 찾는 사람 시간만 씁니다.

    여기서는 **그 문장을 쓴 레코드가 그 문서에서 가져온 게 있는지**만 봅니다 —
    조치든 원문이든. 가리킨 문서가 그 코드를 말했다면 뭐라도 나왔을 테니까요.
    """
    records, _, _ = load_pack(pack)
    empty = [
        r.id
        for r in records
        if not r.withdrawn
        and "가이드를 보세요" in (r.details or "")
        and not (r.workaround or "").strip()
        and not r.vendor
    ]
    assert not empty, (
        f"{pack.name}: 가이드를 보라면서 정작 가이드가 말한 게 없습니다 "
        f"({len(empty)}건) — {empty[:8]}"
    )


@pytest.mark.parametrize("pack", pack_dirs(), ids=lambda p: p.name)
def test_a_pack_says_where_its_records_come_from(pack: Path) -> None:
    """**어디서 받는지는 팩이 말해야 합니다.**

    어댑터에도 같은 기본값이 있습니다. 그런데 주소가 코드 안에만 있으면 두 가지가
    막힙니다 — 팩만 봐서는 어디서 오는지 모르고, 폐쇄망 거울로 바꾸려면 코드를
    고쳐야 합니다.

    `web` 은 레코드를 안 만드는 메모라 뺍니다. 어댑터가 아직 없는 것도 뺍니다.
    """
    import yaml

    path = pack / "sources.yaml"
    if not path.is_file():
        pytest.skip("소스를 선언하지 않은 팩입니다")

    # 주소를 어떤 칸으로 받는지는 종류마다 다릅니다.
    takes = {
        "nvme_statuses": ("statuses", "values"),
        "scsi_sense_keys": ("table", "printer"),
        "dcgm_errors": ("table", "messages"),
        "sxid_header": ("url", "guide"),
        "xid_catalog": ("page",),
        "cuda_driver_table": ("url",),
        "nvidia_bulletins": ("index", "repo"),
    }
    declared = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("sources", [])
    silent = [
        f"{one.get('type')}[{key}]"
        for one in declared
        for key in takes.get(one.get("type"), ())
        if not one.get(key)
    ]
    assert not silent, (
        f"{pack.name}: 주소를 안 적은 소스가 있습니다 — 코드 안에만 있습니다: "
        + ", ".join(silent)
    )


def test_one_xid_record_matches_the_three_shapes_the_driver_prints() -> None:
    """같은 Xid가 세 모양으로 찍힙니다. **셋 다 같은 레코드에 걸려야 합니다.**

        문서 예시:  NVRM: Xid (0000:03:00): 14, Channel 00000001
        실제 로그:  NVRM: Xid (PCI:0000:65:00.0): 79, GPU has fallen off the bus
        MIG 장비:   NVRM: Xid (PCI:0000:65:00.0 GPU-I:3 GPU-CI:1): 94, Contained

    `PCI:` 접두어는 전부터 가리고 있었는데 **MIG 꼬리는 안 가리고 있었습니다.**
    MIG 장비에서는 괄호 안이 `<PCI_ADDR> GPU-I:3 GPU-CI:1` 로 남아서 레코드
    시그니처(`Xid (<PCI_ADDR>): 94,`)와 글자가 어긋나 **영영 안 걸렸습니다.**
    조용히 안 걸립니다 — 오류도 안 나고 "알려진 문제 없음" 으로 나옵니다.

    MIG는 데모 장애 목록에 들어 있습니다.
    """
    from t2.normalize import captured, normalize

    _, masks, _ = load_pack(PACKS / "nvidia-gpu")
    shapes = {
        "문서 예시": ("NVRM: Xid (0000:03:00): 14, Channel 00000001", "14"),
        "실제 로그": ("NVRM: Xid (PCI:0000:65:00.0): 79, GPU has fallen off the bus", "79"),
        "MIG 장비": ("NVRM: Xid (PCI:0000:65:00.0 GPU-I:3 GPU-CI:1): 94, Contained", "94"),
    }
    for name, (line, code) in shapes.items():
        got = normalize(line, masks, "dmesg")
        assert f"Xid (<PCI_ADDR>): {code}," in got, f"{name}: 레코드와 글자가 어긋납니다 — {got!r}"


def test_the_masked_value_still_says_which_mig_instance() -> None:
    """가린 값은 **어느 장비인지**를 말해 줍니다. MIG면 어느 인스턴스까지.

    3번 인스턴스의 Xid 94와 5번 인스턴스의 Xid 94는 조치할 자리가 달라
    **다른 사건**입니다. 꼬리를 버리면 둘이 한 덩이로 뭉칩니다.
    """
    from t2.normalize import captured

    _, masks, _ = load_pack(PACKS / "nvidia-gpu")
    got = captured("NVRM: Xid (PCI:0000:65:00.0 GPU-I:3 GPU-CI:1): 94, Contained", masks, "dmesg")
    assert got["PCI_ADDR"] == "PCI:0000:65:00.0 GPU-I:3 GPU-CI:1"
