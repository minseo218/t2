"""osv.dev에서 레코드 초안을 받아옵니다.

**여기서만 네트워크를 씁니다.** 판정 경로(judge, scan, loader, models)는 네트워크도
LLM도 모릅니다. CI가 그걸 강제합니다 — 이 모듈은 그 경로에 들어가지 않습니다.

받아온 것은 전부 `draft`입니다. 가져왔다고 Known으로 올리지 않습니다.

그리고 **아무 소스나 받지 않습니다.** 소스마다 라이선스가 다르고, 상용 금지나
파생 금지가 섞여 있습니다(docs/sources.md). 허용 목록에 없으면 **거부가 기본**입니다.

**이 규칙은 "통째로 받아 그대로 저장"에만 적용됩니다.** 사람이 읽고 사실만 뽑아
우리 말로 쓰는 건 해당이 없습니다 — 사실에는 저작권이 없습니다. 둘을 안 가르면
없는 문제를 만듭니다.
"""

from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from pathlib import Path

import yaml

from .models import Affected, IssueRecord, Package
from .dcgm import fetch as fetch_dcgm
from .dcgm import to_records as dcgm_records
from .loader import load_masks
from .checks import load as load_checks
from .checks import with_checks
from .normalize import normalize
from .bulletin import fetch_year as fetch_bulletins
from .bulletin import merge as merge_bulletins
from .nvme import fetch as fetch_nvme
from .nvme import to_records as nvme_records
from .osv import from_osv
from .sxid import fetch as fetch_sxid
from .sxid import fetch_guide as fetch_sxid_guide
from .sxid import to_records as sxid_records
from .xid import fetch as fetch_xid
from .xid import fetch_book as fetch_xid_book
from .sxid import HEADER as SXID_HEADER
from .xid import PAGE as PAGE_XID
from .xid import to_records as xid_records

API = "https://api.osv.dev/v1/query"

ALLOWED = {
    "GHSA": "CC-BY-4.0",  # GitHub Advisory Database
    "PYSEC": "CC-BY-4.0",
    "GO": "CC-BY-4.0",
    "PSF": "CC-BY-4.0",
    "OSV": "CC-BY-4.0",  # OSS-Fuzz
    "RUSTSEC": "CC0-1.0",
    "GSD": "CC0-1.0",
    "HSEC": "CC0-1.0",
    "RSEC": "Apache-2.0",
    "MAL": "Apache-2.0",  # OpenSSF Malicious Packages
    "BIT": "Apache-2.0",  # Bitnami
    "CURL": "MIT",
    "ALSA": "MIT",  # AlmaLinux
    "ALBA": "MIT",
    "RLSA": "BSD-3-Clause",  # Rocky
}

# CVE는 11/9에 확인했습니다. 복사·재배포·파생이 허용되고, 조건은
# **MITRE 저작권 표시와 라이선스를 같이 둘 것**입니다. CC-BY와 사실상 같은 조건이라
# `license` 필드에 담아 NOTICE로 모읍니다.
ALLOWED["CVE"] = "CVE Terms of Use (MITRE 저작권 표시 필요)"

BLOCKED = {
    "CGA": "CC-BY-NC-ND 4.0 — 상용 금지, 파생 금지 (Chainguard/Wolfi)",
    "USN": "CC-BY-SA 4.0 — 파생물까지 같은 라이선스로 묶입니다 (Ubuntu)",
    "ASA": "CC-BY-SA 4.0 — 같은 이유 (Alpine)",
    "DSA": "라이선스 미확인 (Debian)",
    "DLA": "라이선스 미확인 (Debian)",
}


@dataclass(frozen=True)
class Skipped:
    """안 받은 것과 그 이유. 조용히 버리지 않습니다."""

    id: str
    why: str
    produces: str | None = None
    """이 실패로 **못 믿게 된** 레코드의 `source` 이름.

    매일 도는 배치가 "표에서 빠졌다"와 "이번에 못 받았다"를 가르는 칸입니다.
    네트워크가 끊긴 날 이게 없으면 팩이 통째로 철회됩니다.

    받기 자체가 실패한 것에만 적습니다. 라이선스 거부처럼 **우리가 일부러**
    안 받은 것은 다음에도 안 받을 것이므로 철회가 맞습니다.
    """


#: 어댑터 종류 → 그 어댑터가 레코드에 적는 `source` 이름.
#:
#: 이름이 어긋나면 배치가 **엉뚱한 레코드를 철회**합니다. 그래서 글자를
#: 비슷하게 맞춰 보지 않고 여기 적어 둡니다. 어댑터를 늘리면 여기도 늘립니다
#: (CI가 `_one` 과 대조합니다).
PRODUCES = {
    "nvme_statuses": "Linux NVMe status table",
    "scsi_sense_keys": "Linux SCSI sense keys",
    "nvidia_bulletins": "NVIDIA security bulletin",
    "dcgm_errors": "NVIDIA DCGM",
    "sxid_header": "NVIDIA NVSwitch header",
    "xid_catalog": "NVIDIA Xid Catalog",
    "cuda_driver_table": "NVIDIA CUDA release notes",
    "osv": "osv.dev",
    "release_notes": "NVIDIA driver release notes",
    "github_issues": "GitHub issues",
    "kubernetes_cves": "Kubernetes Official CVE Feed + CVE List (cvelistV5)",
    "prometheus_alerts": "prometheus-operator/kube-prometheus",
    "gpu_operator_advisories": "NVIDIA GPU Operator security advisories",
}


def license_of(osv_id: str) -> tuple[str | None, str]:
    """(라이선스, 이유). 라이선스가 None이면 받지 않습니다.

    모르는 접두어는 거부입니다. "아마 괜찮겠지"로 받으면 나중에 50건을 다시 훑습니다.
    """
    prefix = osv_id.split("-")[0].upper()
    if prefix in ALLOWED:
        return ALLOWED[prefix], f"{prefix} — {ALLOWED[prefix]}"
    if prefix in BLOCKED:
        return None, f"{prefix} — {BLOCKED[prefix]}"
    return None, f"{prefix} — 허용 목록에 없습니다. 라이선스를 확인하고 추가하세요"


def usable(record: IssueRecord) -> str | None:
    """판정에 쓸 수 있나. 못 쓰면 이유를 돌려줍니다.

    커널 CVE가 대표적입니다 — 영향 범위가 **커밋 해시**로 돼 있어서
    `uname -r` 값과 대조할 수가 없습니다. 받아놔도 영영 UNKNOWN입니다.
    """
    if not record.affected:
        return "영향 범위가 비어 있습니다"
    if all(a.scheme == "git" for a in record.affected):
        return "영향 범위가 커밋 해시라 설치된 버전과 대조할 수 없습니다"
    return None


def fetch(ecosystem: str, package: str, timeout: int = 60) -> list[dict]:
    """osv.dev에 묻습니다. 한 페이지만 받습니다 — 수천 건을 한 번에 들이지 않습니다."""
    body = json.dumps({"package": {"name": package, "ecosystem": ecosystem}}).encode()
    req = urllib.request.Request(
        API, data=body, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — 고정된 https 주소
        return json.loads(r.read()).get("vulns", [])


def rename(record: IssueRecord, to: str) -> IssueRecord:
    """구성 요소 이름을 팩이 쓰는 이름으로 바꿉니다.

    osv.dev는 `Kernel`, 우리 `components.yaml`은 `kernel`입니다. 이름이 다르면
    수집한 버전이 있는데도 "수집되지 않았습니다"가 나옵니다. 어느 이름을 쓸지는
    **팩이 정합니다** — 엔진은 모릅니다.
    """
    return replace(
        record,
        affected=[
            replace(a, package=Package(name=to, ecosystem=a.package.ecosystem))
            for a in record.affected
        ],
    )


def ingest(
    ecosystem: str, package: str, component: str | None = None
) -> tuple[list[IssueRecord], list[Skipped]]:
    """받아서 거르고 초안으로 돌려줍니다. (받은 것, 안 받은 것)"""
    taken: list[IssueRecord] = []
    skipped: list[Skipped] = []

    for raw in fetch(ecosystem, package):
        osv_id = raw.get("id", "?")
        licence, why = license_of(osv_id)
        if licence is None:
            skipped.append(Skipped(osv_id, why))
            continue

        record = from_osv(raw)
        if (unusable := usable(record)) is not None:
            skipped.append(Skipped(osv_id, unusable))
            continue
        # 출처와 조건을 레코드에 박아둡니다. 나중에 NOTICE를 만들 수 있어야 합니다.
        record = replace(record, source="osv.dev", license=licence)
        taken.append(rename(record, component) if component else record)

    # 마스크는 **팩이 정합니다.** 여기는 어느 팩인지 모르므로 걸지 않습니다.
    # `from_pack` 이 돌려받은 뒤 한 번에 겁니다.
    #
    # 11/10: 여기서 `load_masks(pack_dir)` 를 부르고 있었는데 `pack_dir` 이라는
    # 이름이 이 함수에 없습니다. osv 소스를 선언한 팩에서 돌면 NameError 로
    # 터집니다. nvidia-gpu·linux 팩에 osv 소스가 없어서 안 드러났을 뿐입니다.
    return taken, skipped


def _masked(record: IssueRecord, masks: list) -> IssueRecord:
    """시그니처를 **팩의 마스크를 적용한 모양으로** 저장합니다.

    레코드는 가려진 형태로 저장한다는 규칙이 수입분에도 똑같이 걸립니다.
    안 그러면 `"L1 cache"` 같은 시그니처가 남는데, 로그 쪽은 `dcgm` 마스크가
    숫자를 가려 `"L<NUM> cache"`가 되므로 **영영 안 걸립니다.** CI가 잡습니다.
    """
    if not masks:
        return record
    return replace(
        record,
        signatures=[replace(s, pattern=normalize(s.pattern, masks, s.source)) for s in record.signatures],
        all_of=[replace(s, pattern=normalize(s.pattern, masks, s.source)) for s in record.all_of],
        none_of=[replace(s, pattern=normalize(s.pattern, masks, s.source)) for s in record.none_of],
    )


def _decode_table(source: dict, pack_dir: Path) -> list[Skipped]:
    """Xid 144-150 디코드 시트를 받아 팩에 둡니다. 실패해도 나머지는 돕니다."""
    from . import nvlink5
    from .xid import _rows, _sheet_number, catalog_url

    try:
        book = fetch_xid_book(source.get("url") or catalog_url())
        table = nvlink5.to_rows(_rows(book, _sheet_number(book, *nvlink5.DECODE_SHEET)))
        if not table:
            return [Skipped("xid_catalog", "144-150 디코드 시트가 비어 있습니다")]
        (pack_dir / nvlink5.FILE).write_text(nvlink5.dump(table), encoding="utf-8")
        # 조치 분류 정의도 받아 둡니다. 우리가 우리 말로 옮긴 ACTIONS 의 원본이라,
        # 원문이 바뀌면 우리 말이 조용히 낡습니다.
        from .xid import buckets, dump_buckets, BUCKETS_FILE

        (pack_dir / BUCKETS_FILE).write_text(dump_buckets(buckets(book)), encoding="utf-8")
    except Exception as why:  # noqa: BLE001 — 표 하나가 수입 전체를 막으면 안 됩니다
        return [Skipped("xid_catalog", f"144-150 디코드 표를 못 받았습니다: {why}")]
    return []


def from_pack(pack_dir: Path) -> tuple[list[IssueRecord], list[Skipped]]:
    """팩이 `sources.yaml`에 적어둔 소스를 전부 돕니다.

    **어디서 받을지는 팩이 정합니다.** 수입기는 어댑터를 고를 뿐 분야를 모릅니다.
    팩마다 소스가 다릅니다 — GPU는 NVIDIA Xid 표, 쿠버네티스는 osv.dev입니다.
    """
    path = pack_dir / "sources.yaml"
    if not path.is_file():
        return [], [Skipped(pack_dir.name, "sources.yaml이 없습니다")]

    declared = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("sources", [])
    taken: list[IssueRecord] = []
    skipped: list[Skipped] = []

    for source in declared:
        kind = source.get("type")
        try:
            if kind == "xid_catalog":
                # Xid 144~150 은 번호가 조치를 말해 주지 않습니다. 디코드 표가 있어야
                # 조치가 정해집니다. 장애 때 네트워크가 있으리라는 보장이 없으므로
                # **팩 안에 받아 둡니다.** 레코드가 아니라 참고 자료라 drafts 에 안 갑니다.
                skipped += _decode_table(source, pack_dir)
            _one(source, kind, taken, skipped, pack_dir)
        except Exception as why:  # noqa: BLE001 — 소스 하나가 나머지를 막으면 안 됩니다
            skipped.append(
                Skipped(str(kind), f"받다가 실패했습니다: {why}", PRODUCES.get(str(kind)))
            )

    masks = load_masks(pack_dir)
    # 확인 명령도 마스크처럼 받는 자리에서 붙입니다. 파일에 손으로 적으면
    # 다음 갱신에 사라집니다(checks.py).
    checks = load_checks(pack_dir)
    # 받은 날짜는 **여기 한 군데서만** 겁니다. 어댑터마다 걸면 한 군데를
    # 빼먹어도 아무도 모릅니다.
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    return [replace(with_checks(_masked(r, masks), checks), retrieved=day) for r in taken], skipped


def _one(source: dict, kind: str | None, taken: list, skipped: list, pack_dir: Path) -> None:
    """소스 한 종류를 받습니다. 실패는 부르는 쪽이 모읍니다."""
    if True:
        if kind == "nvidia_bulletins":
            # **해를 다 받고 나서** 합칩니다. 같은 CVE 가 2022 공지와 2024 공지에
            # 따로 나오면(CVE-2022-42265) 레코드 id 가 겹쳐 나중 것이 먼저 것을
            # 덮어씁니다 — 브랜치 하나가 조용히 사라집니다.
            years: list[IssueRecord] = []
            from .bulletin import API, REPO

            for year in source.get("years", [2026]):
                got, missed = fetch_bulletins(
                    int(year), api=source.get("index", API), repo=source.get("repo", REPO)
                )
                years += got
                # 버전 표기를 못 읽은 것은 **보고합니다.** 조용히 빠지면 못 봅니다.
                # 한 건이라도 못 읽었으면 **그 해 공지를 다 받았다고 할 수 없습니다.**
                # 못 읽은 것이 이미 팩에 있던 레코드일 수 있습니다.
                # 표기를 못 읽은 것은 **늘 그 표기라서** 못 읽습니다
                # ("12.6U1", "12.9 Update 1"). 받다 실패한 것과 달리 내일도
                # 똑같습니다. 이걸 "못 받았다" 로 치면 공지 레코드는 **영영**
                # 철회되지 않습니다 — 그래서 `produces` 를 안 답니다.
                skipped += [
                    Skipped(f"공지 {year}", f"버전 표기를 못 읽었습니다: {why}") for why in missed
                ]
            taken += merge_bulletins(years)
        elif kind == "nvme_statuses":
            from .nvme import STATUSES, VALUES

            taken += nvme_records(
                *fetch_nvme(source.get("statuses", STATUSES), source.get("values", VALUES))
            )
        elif kind == "sxid_header":
            from .sxid import GUIDE as SXID_GUIDE

            taken += sxid_records(
                fetch_sxid(source.get("url", SXID_HEADER)),
                fetch_sxid_guide(source.get("guide", SXID_GUIDE)),
                guide=source.get("guide", SXID_GUIDE),
                source=source.get("url", SXID_HEADER),
            )
        elif kind == "dcgm_errors":
            from .dcgm import MESSAGES, TABLE as DCGM_TABLE

            taken += dcgm_records(
                *fetch_dcgm(source.get("table", DCGM_TABLE), source.get("messages", MESSAGES))
            )
        elif kind == "scsi_sense_keys":
            from .scsi import fetch as fetch_scsi
            from .scsi import to_records as scsi_records

            from .scsi import PRINTER, TABLE as SCSI_TABLE

            taken += scsi_records(
                *fetch_scsi(source.get("table", SCSI_TABLE), source.get("printer", PRINTER))
            )
        elif kind == "cuda_driver_table":
            from .cuda import PAGE as CUDA_PAGE
            from .cuda import fetch as fetch_cuda
            from .cuda import to_records as cuda_records

            taken += cuda_records(fetch_cuda(source.get("url", CUDA_PAGE)))
        elif kind == "xid_catalog":
            # 조치 분류 **정의 원문**을 같이 넘깁니다. 바로 위 `_decode_table` 이
            # 방금 받아 둔 것입니다. 우리 말 옆에 원문이 있어야 옮긴 말이
            # 틀렸을 때 사람이 보고 압니다.
            from .xid import BUCKETS_FILE, load_buckets

            from .xid import catalog_url, records_from_book

            # Xid 표와 XID Parsing Policy 규칙을 **한 권에서 같이** 받습니다. 따로 받으면
            # 한쪽만 받은 날 다른 쪽이 "표에서 빠졌다" 며 철회됩니다.
            taken += records_from_book(
                fetch_xid_book(source.get("url") or catalog_url()),
                source.get("page", PAGE_XID),
                definitions=load_buckets(pack_dir / BUCKETS_FILE),
            )
        elif kind == "release_notes":
            # 색인에서 노트를 고르고, **"Software Versions" 절만** 읽습니다.
            # Fixed/Known Issues 는 산문이라 안 건드립니다(docs/sources.md §0-3).
            from .release import (
                BASE,
                INDEX,
                fetch_index,
                fetch_notes,
                releases,
                software,
                version_of,
            )
            from .release import to_records as release_records

            base = source.get("base", BASE)
            want = [str(b) for b in source.get("branches", [])]
            slugs = [
                slug
                for slug in releases(fetch_index(source.get("index", INDEX)))
                # 134개를 매일 다 받지 않습니다. 팩이 볼 판만 적습니다.
                if (v := version_of(slug)) and (not want or v.split(".")[0] in want)
            ]
            pairs = []
            for slug in slugs[-int(source.get("most", 6)) :]:
                try:
                    pairs.append(software(fetch_notes(slug, base)))
                except Exception as why:  # noqa: BLE001 — 노트 하나가 나머지를 막으면 안 됩니다
                    skipped.append(Skipped(f"릴리즈 노트 {slug}", f"못 받았습니다: {why}"))
            taken += release_records(pairs)
        elif kind == "github_issues":
            # 산문은 안 읽습니다. 코드 블록의 예외 줄 하나만 집어 옵니다.
            # **마스크를 여기서 겁니다** — 가린 뒤에도 숫자가 남아 있으면
            # 그 줄은 그 사람의 환경이라 버려야 하는데, 바깥에서 한 번에
            # 거는 `_masked` 는 이미 레코드가 된 뒤라 버릴 수가 없습니다.
            from .issues import fetch as fetch_issues
            from .issues import to_records as issue_records

            repo = source["repo"]
            got = fetch_issues(
                repo,
                labels=source.get("labels") or (),
                state=source.get("state", "closed"),
                since=source.get("since"),
                most=int(source.get("most", 100)),
            )
            made = issue_records(
                got,
                repo=repo,
                prefix=source.get("prefix") or f"{pack_dir.name.upper()}-GH",
                source=source.get("source", "pod_log"),
                masks=load_masks(pack_dir),
                # 그 프로젝트에서만 쓸모없는 줄은 **팩이 적습니다.** 엔진은
                # 어느 말이 그 프로젝트의 겉포장인지 모릅니다.
                drop=tuple(source.get("drop") or ()),
            )
            taken += made
            if got and not made:
                # 받긴 받았는데 하나도 못 뽑았습니다. 조용히 0건이면 소스가
                # 죽은 것과 구분이 안 됩니다.
                skipped.append(Skipped(
                    repo, f"이슈 {len(got)}건에서 쓸 만한 예외 줄을 못 찾았습니다"
                ))
        elif kind in {"kubernetes_cves", "prometheus_alerts", "gpu_operator_advisories", "upstream_rule_check"}:
            from . import kube_ingest

            adapter = {
                "kubernetes_cves": kube_ingest.kubernetes_cves,
                "prometheus_alerts": kube_ingest.prometheus_alerts,
                "gpu_operator_advisories": kube_ingest.gpu_advisories,
                "upstream_rule_check": kube_ingest.check_rules,
            }[kind]
            records, messages = adapter(pack_dir, source)
            taken += records
            skipped += messages
        elif kind == "osv":
            got, miss = ingest(source["ecosystem"], source["package"], source.get("as"))
            taken += got
            skipped += miss
        else:
            skipped.append(Skipped(str(kind), "아직 어댑터가 없습니다"))
