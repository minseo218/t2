"""NVIDIA 보안 공지 → **버전형** 레코드. 네트워크 없이 도는 부분만 봅니다.

지금까지 모은 표는 "이 로그가 찍히면 이거다"였습니다. 이건 "이 버전에 결함이 있다"고
말하는 유일한 소스라 점검(`t2 scan`)이 쓸 레코드입니다.
"""

from t2.bulletin import PRODUCTS, bound, linux_products, to_records, unreadable
from t2.models import Axis, Severity, Status


def version(product: str, product_id: str, text: str) -> dict:
    """이 공지는 분기 이름이 제품이고 `product.name` 이 버전 문구입니다."""
    return {
        "category": "product_version",
        "name": product,
        "product": {"product_id": product_id, "name": text},
    }


CSAF = {
    "product_tree": {
        "branches": [
            {
                "category": "architecture",
                "name": "Linux(R580)",
                "branches": [
                    version("Tesla", "l580_tesla", "All driver versions prior to 580.126.09"),
                    version("GeForce", "l580_geforce", "All driver versions prior to 580.126.09"),
                ],
            },
            {
                "category": "architecture",
                "name": "Linux(R535)",
                "branches": [
                    version("Tesla", "l535_tesla", "All driver versions prior to 535.288.01")
                ],
            },
            {
                "category": "architecture",
                "name": "Windows(R580)",
                "branches": [
                    version("Tesla", "w580_tesla", "All driver versions prior to 582.16")
                ],
            },
            {
                "category": "architecture",
                "name": "Linux(R580 vGPU 19)",
                "branches": [
                    version("Tesla", "l580v_tesla", "All driver versions prior to 580.126.09")
                ],
            },
        ]
    },
    "vulnerabilities": [
        {
            "cve": "CVE-2025-00001",
            "product_status": {"known_affected": ["l580_tesla", "l535_tesla", "w580_tesla"]},
            "scores": [{"cvss_v3": {"baseSeverity": "HIGH"}}],
            "notes": [{"category": "summary", "text": "드라이버에 결함이 있습니다."}],
        },
        {
            "cve": "CVE-2025-00002",
            "product_status": {"known_affected": ["w580_tesla"]},
            "scores": [{"cvss_v3": {"baseSeverity": "CRITICAL"}}],
        },
    ],
}


def test_windows_rows_are_not_used() -> None:
    """`591.59` 같은 윈도우 번호를 리눅스 `550.54.15` 와 견주면 틀린 답이 나옵니다.

    색인 표를 안 쓰고 공지 본문을 읽는 이유가 이겁니다 — 거기에만 플랫폼이 붙어 있습니다.
    """
    assert "w580_tesla" not in linux_products(CSAF)


def test_vgpu_and_other_products_are_not_used() -> None:
    """`Linux(R580 vGPU 19)` 는 게스트 드라이버라 다른 제품입니다. GeForce도 서버가 아닙니다."""
    got = linux_products(CSAF)
    assert set(got) == {"l580_tesla", "l535_tesla"}


def test_the_range_is_scoped_to_the_branch() -> None:
    """아래 경계가 **브랜치**입니다. 없으면 550 드라이버가 R535 범위에 걸립니다."""
    (record,) = [r for r in to_records(CSAF, 2026, "5747") if r.id.endswith("00001")]

    assert [a.versions for a in record.affected] == [">=535,<535.288.01", ">=580,<580.126.09"]


def test_a_windows_only_cve_makes_no_record() -> None:
    """리눅스에 영향이 없으면 레코드도 없습니다."""
    assert [r.id for r in to_records(CSAF, 2026, "5747")] == ["GPU-CVE-2025-00001"]


def test_it_is_a_version_record() -> None:
    """로그가 아니라 버전으로 판정합니다. 점검 모드가 쓰는 쪽입니다."""
    (record,) = to_records(CSAF, 2026, "5747")
    assert record.decided_by == (Axis.VERSION,)
    assert record.aliases == ["CVE-2025-00001"]


def test_severity_comes_from_the_cvss_rating() -> None:
    """NVIDIA가 매긴 등급을 옮깁니다. 우리가 고르지 않습니다."""
    (record,) = to_records(CSAF, 2026, "5747")
    assert record.severity is Severity.HIGH
    assert record.status is Status.VERIFIED


# --- 제품을 넓힌 뒤 ---------------------------------------------------------
#
# 공지 저장소에는 제품이 153종 있습니다 — Jetson, BlueField, Triton, NeMo까지
# 한곳에 들어옵니다. 받을 것을 PRODUCTS 에 적고, 그 밖은 안 받습니다.

_to = to_records


def cuda(product_id: str, text: str, arch: str = "Windows, Linux") -> dict:
    return {
        "category": "architecture",
        "name": arch,
        "branches": [version("NVIDIA CUDA Toolkit", product_id, text)],
    }


def test_the_driver_sentence_has_typos_in_the_real_bulletins() -> None:
    """복수형만 받던 때 세 줄이 아무 말 없이 빠졌습니다.

    2025/5670 은 `driver version`(단수), 2022/5312 는 `drivers versions` 입니다.
    """
    assert bound("All driver versions prior to 580.126.09") == ("580.126.09", False)
    assert bound("All driver version prior to 570.172.08") == ("570.172.08", False)
    assert bound("All drivers versions prior to 470.103.01") == ("470.103.01", False)


def test_up_to_excludes_and_including_includes() -> None:
    """`up to`와 `up to and including`은 경계가 다릅니다.

    근거는 기억이 아니라 공지입니다 — `All versions up to CUDA Toolkit 12.8`의
    고침이 `CUDA Toolkit 12.8`입니다. 12.8 자신은 영향 밖입니다.
    """
    assert bound("All versions up to CUDA Toolkit 12.8") == ("12.8", False)
    assert bound("All versions up to and including CUDA Toolkit 12.6") == ("12.6", True)
    assert bound("All versions prior to CUDA Toolkit v12.4") == ("12.4", False)


def test_update_suffixes_are_refused() -> None:
    """`12.6U1`을 `12.6.1`로 읽는 순간 그게 추론입니다. 안 읽습니다."""
    assert bound("All versions up to and including CUDA Toolkit 12.5U1") is None
    assert bound("All versions prior to CUDA Toolkit 12.9 Update 1") is None


def test_the_a_to_b_form_is_refused() -> None:
    """`A to B`는 공지 하나 안에서 뜻이 갈립니다.

    2026/5857 에서 DCGM은 `0.0 to 4.5.2`인데 고침이 `4.5.3`(경계 포함)이고,
    같은 공지의 DCGM Exporter는 `0.0 to 4.8.2`인데 고침도 `4.8.2`(경계 미포함)입니다.
    한쪽으로 읽으면 다른 쪽이 틀립니다.
    """
    assert bound("0 to 13.4.1") is None
    assert bound("0.0 to 4.5.2") is None


CUDA_CSAF = {
    "product_tree": {
        "branches": [
            cuda("c126", "All versions up to and including CUDA Toolkit 12.6"),
            cuda("c126u1", "CUDA Toolkit 12.6U1"),
            cuda("c125u1", "All versions up to and including CUDA Toolkit 12.5U1"),
        ]
    },
    "vulnerabilities": [
        {
            "cve": "CVE-2024-00110",
            "product_status": {"known_affected": ["c126"], "fixed": ["c126u1"]},
            "scores": [{"cvss_v3": {"baseSeverity": "MEDIUM"}}],
        },
        {
            "cve": "CVE-2024-00102",
            "product_status": {"known_affected": ["c125u1"], "fixed": ["c126u1"]},
            "scores": [{"cvss_v3": {"baseSeverity": "HIGH"}}],
        },
    ],
}


def test_cuda_toolkit_becomes_a_record_without_a_branch() -> None:
    """CUDA는 한 줄기라 아래 경계가 없습니다. 드라이버만 브랜치가 있습니다."""
    (record,) = [r for r in _to(CUDA_CSAF, 2024, "5564") if r.id.endswith("00110")]
    (affected,) = record.affected
    assert affected.component == "cuda"
    assert affected.versions == "<=12.6"
    assert record.decided_by == (Axis.VERSION,)
    assert record.status is Status.VERIFIED


def test_an_unreadable_version_is_reported_not_dropped() -> None:
    """못 읽은 것은 말합니다. 조용히 빠지면 공지 한 건이 사라진 걸 아무도 모릅니다."""
    assert [r.id for r in _to(CUDA_CSAF, 2024, "5564")] == ["GPU-CVE-2024-00110"]
    assert unreadable(CUDA_CSAF) == [
        "NVIDIA CUDA Toolkit [Windows, Linux] All versions up to and including CUDA Toolkit 12.5U1"
    ]


def test_a_fix_inside_the_affected_range_kills_the_record() -> None:
    """고쳐 둔 버전이 아직 영향받는다는 말은 공지가 할 리 없습니다.

    둘 중 하나가 틀렸고 어느 쪽인지 모를 때 레코드를 내보내면 안 됩니다.
    """
    broken = {
        "product_tree": {"branches": [cuda("c", "All versions up to and including CUDA Toolkit 12.6"), cuda("f", "CUDA Toolkit 12.5")]},
        "vulnerabilities": [
            {
                "cve": "CVE-2024-99999",
                "product_status": {"known_affected": ["c"], "fixed": ["f"]},
                "scores": [{"cvss_v3": {"baseSeverity": "HIGH"}}],
            }
        ],
    }
    assert _to(broken, 2024, "9999") == []


def test_only_declared_products_are_taken() -> None:
    """Jetson도 BlueField도 Triton도 같은 저장소에 있습니다. 적은 것만 받습니다."""
    names = {p.name for p in PRODUCTS}
    assert "Tesla" in names and "NVIDIA CUDA Toolkit" in names
    assert "GeForce" not in names and "Jetson Linux" not in names

    jetson = {
        "product_tree": {
            "branches": [
                {
                    "category": "architecture",
                    "name": "Linux",
                    "branches": [version("Jetson Linux", "j", "All versions prior to 36.4")],
                }
            ]
        },
        "vulnerabilities": [
            {"cve": "CVE-2025-00003", "product_status": {"known_affected": ["j"]}}
        ],
    }
    assert _to(jetson, 2025, "1") == []


def test_a_fix_in_another_branch_must_not_kill_this_one() -> None:
    """공지 하나에 브랜치가 여럿이면 **고침도 여럿**입니다.

    2026/5861(CVE-2026-47603)이 이걸로 깨졌습니다. 브랜치 경계 없이 고침을 보면
    R580의 고침 `580.178.04`가 R595 범위 `<595.91.07` 안에 들어갑니다. 그래서
    멀쩡한 R595·R610·R615 범위 셋이 "모순"으로 지워졌습니다. 조용히 사라졌습니다.
    """
    many = {
        "product_tree": {
            "branches": [
                {
                    "category": "architecture",
                    "name": "Linux(R580)",
                    "branches": [
                        version("Tesla", "a580", "All driver versions prior to 580.178.04"),
                        version("Tesla", "f580", "580.178.04"),
                    ],
                },
                {
                    "category": "architecture",
                    "name": "Linux(R595)",
                    "branches": [
                        version("Tesla", "a595", "All driver versions prior to 595.91.07"),
                        version("Tesla", "f595", "595.91.07"),
                    ],
                },
            ]
        },
        "vulnerabilities": [
            {
                "cve": "CVE-2026-47603",
                "product_status": {
                    "known_affected": ["a580", "a595"],
                    "fixed": ["f580", "f595"],
                },
                "scores": [{"cvss_v3": {"baseSeverity": "MEDIUM"}}],
            }
        ],
    }
    (record,) = _to(many, 2026, "5861")
    assert [a.versions for a in record.affected] == [">=580,<580.178.04", ">=595,<595.91.07"]


def test_a_low_score_is_not_rounded_up_to_medium() -> None:
    """심각도는 벤더가 정합니다. 우리가 올리지 않습니다.

    기본값 `medium`에서 시작해 "더 높은 것만" 받으면 LOW가 영영 안 들어옵니다.
    공지에 LOW가 42건 있는데 전부 보통으로 올라가 있었습니다 (예: CVE-2024-53870).
    """
    low = {
        "product_tree": {"branches": [cuda("c", "All versions up to CUDA Toolkit 12.8")]},
        "vulnerabilities": [
            {
                "cve": "CVE-2024-53870",
                "product_status": {"known_affected": ["c"]},
                "scores": [{"cvss_v3": {"baseSeverity": "LOW"}}],
            }
        ],
    }
    (record,) = _to(low, 2025, "5594")
    assert record.severity is Severity.LOW


def test_the_worst_score_wins_when_there_are_several() -> None:
    many = {
        "product_tree": {"branches": [cuda("c", "All versions up to CUDA Toolkit 12.8")]},
        "vulnerabilities": [
            {
                "cve": "CVE-2025-00009",
                "product_status": {"known_affected": ["c"]},
                "scores": [
                    {"cvss_v3": {"baseSeverity": "LOW"}},
                    {"cvss_v3": {"baseSeverity": "CRITICAL"}},
                ],
            }
        ],
    }
    (record,) = _to(many, 2025, "1")
    assert record.severity is Severity.CRITICAL


def test_no_score_stays_at_the_default() -> None:
    """등급을 안 말하면 우리가 지어내지 않습니다. 기본값입니다."""
    none = {
        "product_tree": {"branches": [cuda("c", "All versions up to CUDA Toolkit 12.8")]},
        "vulnerabilities": [{"cve": "CVE-2025-00010", "product_status": {"known_affected": ["c"]}}],
    }
    (record,) = _to(none, 2025, "1")
    assert record.severity is Severity.MEDIUM


def test_rtx_is_a_separate_component_from_tesla() -> None:
    """번호가 다릅니다. 합치면 Tesla 장비에 RTX 범위가 걸려 오탐이 납니다.

    2025/5614 Linux(R570): Tesla 570.86.15, RTX 570.86.16.
    합쳐 두면 570.86.15 장비가 RTX 범위 `<570.86.16` 안에 들어갑니다.
    """
    both = {
        "product_tree": {
            "branches": [
                {
                    "category": "architecture",
                    "name": "Linux(R570)",
                    "branches": [
                        version("Tesla", "t", "All driver versions prior to 570.86.15"),
                        version(
                            "NVIDIA RTX, Quadro, NVS", "r", "All driver versions prior to 570.86.16"
                        ),
                    ],
                }
            ]
        },
        "vulnerabilities": [
            {
                "cve": "CVE-2025-23244",
                "product_status": {"known_affected": ["t", "r"]},
                "scores": [{"cvss_v3": {"baseSeverity": "HIGH"}}],
            }
        ],
    }
    (record,) = _to(both, 2025, "5614")
    got = {(a.component, a.versions) for a in record.affected}
    assert got == {
        ("nvidia-driver", ">=570,<570.86.15"),
        ("nvidia-driver-rtx", ">=570,<570.86.16"),
    }


def test_geforce_alone_is_still_not_taken() -> None:
    """RTX 를 받는다고 GeForce 단독까지 받지는 않습니다. 서버가 아닙니다."""
    assert "GeForce" not in {p.name for p in PRODUCTS}


# --- 같은 CVE 가 공지 둘에 나올 때 ------------------------------------------


def _cve(bulletin: str, year: int, component: str, versions: str, label_sev=None):
    from t2.models import Affected, Axis, IssueRecord, Package, Reference, Severity, Status

    return IssueRecord(
        id="GPU-CVE-2022-42265",
        title=f"CVE-2022-42265 — {component} 결함 (공지 {bulletin})",
        status=Status.VERIFIED,
        severity=label_sev or Severity.MEDIUM,
        decided_by=(Axis.VERSION,),
        aliases=["CVE-2022-42265"],
        affected=[
            Affected(package=Package(name=component), versions=versions, scheme="pep440")
        ],
        references=[
            Reference(
                url=f"https://github.com/NVIDIA/product-security/tree/main/{year}/{bulletin}",
                type="ADVISORY",
            )
        ],
        source="NVIDIA security bulletin",
    )


def test_the_same_cve_in_two_bulletins_keeps_both_branches() -> None:
    """**11/11에 실제로 있었던 일입니다.**

    CVE-2022-42265 는 2022/5415 가 R515 를, 2024/5520 이 R470 을 말합니다.
    id 가 CVE 하나라 나중 것이 먼저 것을 덮어썼고, 팩에는 R470 범위만
    남았습니다 — 515.65.01 장비는 아무 말도 못 들었습니다.
    """
    from t2.bulletin import merge

    got = merge(
        [
            _cve("5415", 2022, "nvidia-driver", ">=515,<515.86.01"),
            _cve("5520", 2024, "nvidia-driver", ">=470,<470.239.06"),
        ]
    )

    assert len(got) == 1
    assert [a.versions for a in got[0].affected] == [">=470,<470.239.06", ">=515,<515.86.01"]
    assert "5415" in got[0].title and "5520" in got[0].title


def test_merging_keeps_the_worse_severity() -> None:
    """한쪽이 높다고 했으면 **높은 쪽입니다.** 합치면서 낮추면 안 됩니다."""
    from t2.bulletin import merge
    from t2.models import Severity

    got = merge(
        [
            _cve("5415", 2022, "nvidia-driver", ">=515,<515.86.01", Severity.MEDIUM),
            _cve("5520", 2024, "nvidia-driver", ">=470,<470.239.06", Severity.HIGH),
        ]
    )
    assert got[0].severity is Severity.HIGH


def test_merging_does_not_repeat_the_same_range() -> None:
    """두 공지가 같은 범위를 말할 수 있습니다. 두 줄로 쓰면 읽는 사람이 헷갈립니다."""
    from t2.bulletin import merge

    got = merge(
        [
            _cve("5415", 2022, "nvidia-driver", ">=515,<515.86.01"),
            _cve("5520", 2024, "nvidia-driver", ">=515,<515.86.01"),
        ]
    )
    assert len(got[0].affected) == 1


def test_a_cve_in_one_bulletin_is_left_exactly_as_it_was() -> None:
    """합치는 쪽이 멀쩡한 레코드의 제목을 바꾸면 매일 "바뀜" 이 뜹니다."""
    from t2.bulletin import merge

    one = _cve("5415", 2022, "nvidia-driver", ">=515,<515.86.01")
    assert merge([one]) == [one]


def test_merging_names_every_product_in_the_title() -> None:
    """공지마다 제품이 다릅니다. 한쪽 제목만 쓰면 다른 쪽 제품이 사라집니다."""
    from t2.bulletin import merge

    got = merge(
        [
            _cve("5415", 2022, "nvidia-driver", ">=515,<515.86.01"),
            _cve("5520", 2024, "nvidia-driver-rtx", ">=470,<470.239.06"),
        ]
    )
    assert "Tesla 드라이버" in got[0].title
    assert "RTX·Quadro 드라이버" in got[0].title
