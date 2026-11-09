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
    offenders = [
        r.id
        for r in records
        if Axis.VERSION in r.decided_by and not r.affected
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
