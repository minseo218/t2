"""드라이버 릴리즈 노트에서 **목록 절 하나만** 가져옵니다.

산문(Fixed/Known Issues)은 안 건드립니다. 한 줄이 증상인지 조치인지 사람이
읽어야 알고, 읽는 건 추론입니다.
"""

from __future__ import annotations

from t2.models import Axis, Status
from t2.release import DRIVER, FABRIC, confirmed, software, to_records, version_of

NOTES = """
<div id="versions"><h3>Software Versions</h3><ul>
  <li><p>CUDA Toolkit 13: 13.x Note that starting with CUDA 11 ...</p></li>
  <li><p>NVIDIA Data Center GPU Driver: 580.82.07 (Linux)</p></li>
  <li><p>Fabric Manager: 580.82.07 (Use <code>nv-fabricmanager -v</code>)</p></li>
  <li><p>NVFlash: 5.791</p></li>
</ul></div>
<div id="fixed-issues"><ul>
  <li><p>Re-added the -u parameter to the nvidia-imex-ctl utility.</p></li>
</ul></div>
"""


def test_only_the_components_we_collect_are_kept() -> None:
    """수집 안 하는 걸 레코드에 적으면 **영영 "못 봤다"** 가 나옵니다.

    NVFlash 와 CUDA Toolkit 은 이 팩이 안 뜹니다.
    """
    assert software(NOTES) == {DRIVER: "580.82.07", FABRIC: "580.82.07"}


def test_the_prose_sections_are_not_touched() -> None:
    """Fixed Issues 를 긁으면 "Re-added the -u parameter" 가 레코드가 됩니다.

    그건 증상도 조치도 아닙니다. 읽어서 가려내는 건 추론입니다.
    """
    got = software(NOTES)
    assert not any("imex" in v.lower() for v in got.values())
    assert len(got) == 2


def test_the_version_in_the_url_is_read_but_not_trusted() -> None:
    """주소에 판이 들어 있지만 숫자는 본문에서 읽습니다. 이건 **고르는 데**만 씁니다."""
    assert version_of("tesla-release-notes-580-82-07") == "580.82.07"
    assert version_of("tesla-release-notes-470-256-02") == "470.256.02"
    assert version_of("something-else") is None


def test_a_record_is_made_only_from_releases_we_actually_read() -> None:
    """**규칙을 믿고 쓰지 않습니다.**

    가이드가 "FM 은 드라이버와 같아야 한다" 고 적어 뒀어도, 노트에서 한 판도
    확인 못 했으면 레코드를 안 만듭니다. 규칙만 보고 쓰면 그게 추론입니다.
    """
    assert to_records([]) == []
    assert to_records([{DRIVER: "580.82.07"}]) == []  # FM 을 못 읽었습니다


def test_a_release_where_the_two_differ_is_not_counted() -> None:
    """숫자가 다른 판이 있으면 그 판은 근거가 못 됩니다. 본 것만 셉니다."""
    assert confirmed([{DRIVER: "1.0", FABRIC: "2.0"}]) == []
    assert confirmed([{DRIVER: "1.0", FABRIC: "1.0"}]) == ["1.0"]


def test_one_record_covers_every_driver_version() -> None:
    """판마다 찍으면 134건인데 장비 한 대는 그중 하나만 맞습니다.

    그리고 **아직 안 나온 판은 영영 못 봅니다.** "같아야 한다" 를 그대로 적습니다.
    """
    got = to_records([software(NOTES)])
    assert len(got) == 1
    record = got[0]
    assert record.decided_by == (Axis.VERSION,)
    assert record.status is Status.VERIFIED
    assert [a.component for a in record.affected_all] == [FABRIC, DRIVER]
    assert record.affected_all[0].differs_from == DRIVER
    assert record.affected_all[0].versions is None
    assert record.affected_all[1].versions == "<620"


def test_the_vendors_sentence_rides_along() -> None:
    """레코드 전체가 이 한 문장입니다. 원문이 옆에 없으면 확인할 길이 없습니다."""
    record = to_records([software(NOTES)])[0]
    assert "must match the driver package version" in "".join(record.vendor.values())


# --- 판정에서 어떻게 보이나 -------------------------------------------------


def checked(driver: str | None, fabric: str | None):
    """드라이버와 FM 버전만 있는 환경을 **점검**합니다.

    `judge` 가 아니라 `scan` 입니다. 버전은 상시 축이라 "장애가 났다" 의
    근거가 못 됩니다 — 장애가 나든 말든 늘 참이니까요. 판정의 답은 사건
    축에서만 나옵니다(docs/judging.md §3-2).
    """
    from t2.models import Environment
    from t2.scan import scan

    components = {k: v for k, v in ((DRIVER, driver), (FABRIC, fabric)) if v}
    return scan(to_records([software(NOTES)]), Environment(components=components))


def found(result) -> dict[str, str]:
    return {f.record_id: f.applies.value for f in result.findings}


def test_the_same_version_is_not_a_finding() -> None:
    """맞춰 둔 장비가 걸리면 **아무도 안 믿습니다.**"""
    assert "GPU-FM-VERSION-MISMATCH" not in found(checked("580.82.07", "580.82.07"))


def test_a_mismatch_is_caught_on_a_version_the_notes_never_listed() -> None:
    """**이게 판마다 찍지 않는 이유입니다.**

    590.11.02 는 노트를 받을 때 없던 판입니다. 범위로 적어 뒀으면 못 봅니다.
    """
    assert found(checked("590.11.02", "580.82.07")) == {"GPU-FM-VERSION-MISMATCH": "yes"}


def test_a_missing_fabric_manager_is_unchecked_not_a_finding() -> None:
    """NVSwitch 없는 장비에는 FM 이 없습니다.

    **못 본 것을 안 맞았다고 하지 않습니다.** 수집하면 풀린다고 말합니다.
    """
    assert found(checked("580.82.07", None)).get("GPU-FM-VERSION-MISMATCH") != "yes"


def test_from_620_on_a_different_version_is_not_a_finding() -> None:
    """가이드가 "620 미만" 이라고 합니다. 그 뒤 판까지 걸면 맞게 깐 장비가 걸립니다."""
    assert "GPU-FM-VERSION-MISMATCH" not in found(checked("620.10.01", "580.82.07"))
    assert found(checked("595.10.01", "580.82.07")) == {"GPU-FM-VERSION-MISMATCH": "yes"}
