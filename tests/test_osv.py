"""OSV 스키마와 오가기.

직접 만들지 않고 이미 있는 형식을 따릅니다. 이 테스트가 그걸 보증합니다.
"""

from __future__ import annotations

from t2.judge import judge
from t2.models import (
    Affected,
    Axis,
    Environment,
    IssueRecord,
    Observation,
    Package,
    Signature,
    Status,
    Verdict,
)
from t2.osv import events_from_spec, from_osv, spec_from_events, to_osv

# osv.dev가 내려주는 모양. Kubernetes는 OSV가 정한 생태계라 그대로 들어옵니다.
K8S_OSV = {
    "schema_version": "1.6.0",
    "id": "GHSA-xxxx-yyyy-zzzz",
    "aliases": ["CVE-2024-0000"],
    "summary": "kubelet이 노드 자격 증명을 노출",
    "details": "자세한 설명",
    "affected": [
        {
            "package": {"ecosystem": "Kubernetes", "name": "kubernetes"},
            "ranges": [
                {
                    "type": "SEMVER",
                    "events": [{"introduced": "1.28.0"}, {"fixed": "1.28.5"}],
                }
            ],
        }
    ],
    "references": [{"type": "ADVISORY", "url": "https://example.com/advisory"}],
}


def test_osv_record_loads() -> None:
    r = from_osv(K8S_OSV)
    assert r.id == "GHSA-xxxx-yyyy-zzzz"
    assert r.aliases == ["CVE-2024-0000"]
    assert r.affected[0].package == Package(name="kubernetes", ecosystem="Kubernetes")
    assert r.affected[0].versions == ">=1.28.0,<1.28.5"
    assert r.references[0].type == "ADVISORY"


def test_imported_record_is_draft_and_version_only() -> None:
    """가져온 것을 바로 Known으로 올리지 않습니다.

    시그니처가 없으므로 버전으로만 판정하고, 검증 전이므로 draft입니다.
    """
    r = from_osv(K8S_OSV)
    assert r.status is Status.DRAFT
    assert r.decided_by == (Axis.VERSION,)


def test_imported_record_is_scan_material_not_a_judgement() -> None:
    """엔진 코드를 고치지 않고 OSV 레코드가 돕니다. 다만 **쓰이는 쪽이 점검입니다.**

    버전은 장애가 나든 말든 그대로라 "방금 난 일"을 말해주지 못합니다. 그래서
    judge의 답이 되지 않고 context로 빠집니다. 섞으면 조용한 서버에서도
    "알려진 문제입니다"가 나옵니다.
    """
    from t2.scan import scan

    env = Environment(components={"kubernetes": "v1.28.3"})
    result = judge([from_osv(K8S_OSV)], env)
    assert result.verdict is Verdict.UNKNOWN  # 장애의 답은 아닙니다
    assert [e.record_id for e in result.context] == ["GHSA-xxxx-yyyy-zzzz"]  # 숨기지도 않습니다

    assert [f.record_id for f in scan([from_osv(K8S_OSV)], env).findings] == [
        "GHSA-xxxx-yyyy-zzzz"
    ]

    out_of_range = Environment(components={"kubernetes": "v1.28.9"})
    assert judge([from_osv(K8S_OSV)], out_of_range).context == []


def test_our_fields_survive_a_round_trip() -> None:
    """시그니처·판정 축·검증 상태는 OSV가 열어둔 database_specific에 담깁니다."""
    original = IssueRecord(
        id="GPU-0001",
        title="Xid 79",
        status=Status.VERIFIED,
        decided_by=(Axis.SIGNATURE,),
        signatures=[Signature(source="dmesg", pattern="Xid (PCI:<PCI_ADDR>): 79")],
        workaround="노드를 드레인하고 재부팅합니다.",
    )
    back = from_osv(to_osv(original))
    assert back.id == original.id
    assert back.status is Status.VERIFIED
    assert back.decided_by == (Axis.SIGNATURE,)
    assert back.signatures == original.signatures
    assert back.workaround == original.workaround


def test_version_range_survives_a_round_trip() -> None:
    original = IssueRecord(
        id="GPU-0002",
        title="ECC",
        status=Status.DRAFT,
        affected=[
            Affected(package=Package(name="nvidia-driver"), versions=">=535.0,<550.54")
        ],
    )
    assert from_osv(to_osv(original)).affected[0].versions == ">=535.0,<550.54"


def test_hardware_keeps_an_empty_ecosystem() -> None:
    """OSV에 하드웨어·드라이버 생태계가 없습니다. 맞지 않는 칸에 쑤셔 넣지 않습니다."""
    doc = to_osv(
        IssueRecord(
            id="GPU-0002",
            title="ECC",
            status=Status.DRAFT,
            affected=[Affected(package=Package(name="nvidia-driver"), versions=">=535.0")],
        )
    )
    assert doc["affected"][0]["package"] == {"name": "nvidia-driver"}


def test_introduced_zero_means_no_lower_bound() -> None:
    assert spec_from_events([{"introduced": "0"}, {"fixed": "1.2.3"}]) == "<1.2.3"
    assert events_from_spec("<1.2.3") == [{"introduced": "0"}, {"fixed": "1.2.3"}]


def test_last_affected_becomes_an_inclusive_bound() -> None:
    assert spec_from_events([{"introduced": "1.0"}, {"last_affected": "1.9"}]) == ">=1.0,<=1.9"


def test_git_ranges_are_not_silently_passed() -> None:
    """커밋 해시는 버전 비교가 성립하지 않습니다. 조용히 통과시키지 않습니다."""
    doc = dict(K8S_OSV)
    doc["affected"] = [
        {
            "package": {"ecosystem": "Kubernetes", "name": "kubernetes"},
            "ranges": [{"type": "GIT", "events": [{"introduced": "abc123"}]}],
        }
    ]
    r = from_osv(doc)
    assert r.affected[0].scheme == "git"
    env = Environment(components={"kubernetes": "v1.28.3"})
    assert judge([r], env).verdict is Verdict.UNKNOWN


def test_osv_without_signatures_needs_no_log(
) -> None:
    """버전으로만 판정하는 레코드는 로그를 요구하지 않습니다."""
    env = Environment(
        components={"kubernetes": "v1.28.3"},
        observations=[Observation(source="dmesg", text="조용합니다")],
    )
    assert judge([from_osv(K8S_OSV)], env).needs == []


def test_modified_and_withdrawn_survive_a_round_trip() -> None:
    """철회된 레코드는 지우지 않습니다. 과거 판정을 설명해야 합니다."""
    doc = dict(K8S_OSV, modified="2026-11-03T00:00:00Z", withdrawn="2026-11-03T00:00:00Z")
    r = from_osv(doc)
    assert r.modified == "2026-11-03T00:00:00Z"
    assert r.withdrawn == "2026-11-03T00:00:00Z"
    assert to_osv(r)["withdrawn"] == "2026-11-03T00:00:00Z"


def test_ingest_does_not_need_a_pack() -> None:
    """팩 밖에서도 돌아야 합니다. 마스크는 팩이 거는 것이지 여기가 아닙니다.

    11/10 이전에는 이 함수가 `load_masks(pack_dir)` 를 불렀는데 그런 이름이
    함수에 없었습니다. osv 소스를 선언한 팩에서 돌리면 NameError 로 터집니다.
    nvidia-gpu·linux 팩에 osv 소스가 없어서 안 드러났을 뿐입니다.
    """
    from unittest.mock import patch

    from t2.ingest import ingest

    with patch("t2.ingest.fetch", return_value=[]):
        taken, skipped = ingest("Go", "k8s.io/kubernetes")
    assert taken == [] and skipped == []
