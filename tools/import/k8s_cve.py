"""Kubernetes 공식 CVE 피드 → packs/kubernetes/issues/K8S-1xxx.yaml

두 공식 원본을 같이 씁니다.
  - 목록:     Kubernetes Official CVE Feed (kubernetes.io)  — 어떤 CVE가 Kubernetes 공식 공지인지
  - 버전 범위: CVE List (CVEProject/cvelistV5)의 CNA 레코드 — Kubernetes가 CNA로서 직접 쓴 구조화된 값

    pip install pyyaml packaging
    python tools/import/k8s_cve.py                               # 원본을 받아서 생성
    python tools/import/k8s_cve.py --feed feed.json --cves DIR   # 내려받은 파일로 생성
    python tools/import/k8s_cve.py --check                       # 생성물이 원본과 같은지만 검사

정확도를 위해 **아래를 모두 통과한 CVE만** 레코드로 만듭니다. 하나라도 걸리면 뺍니다.
  1. CNA가 kubernetes 자신이다
  2. 핵심 구성 요소다 (Kubernetes / kubelet / kube-apiserver) — 수집 가능하고 모든 클러스터에 있음
  3. Windows 노드 전용이 아니다 — 레코드에 OS 조건을 적을 수 없어 리눅스 노드에서 오탐이 납니다
  4. 영향 버전이 구조화된 값이다 (version + lessThan/lessThanOrEqual)
     "prior to 1.15", "1.6", "v1.25.0 - v1.25.10" 같은 문장형 값이 하나라도 있으면 뺍니다
  5. 범위 없이 단일 버전만 적힌 CVE는 뺍니다 — "그 버전만"인지 "그 버전부터"인지 불명확합니다

구성 요소 "kubernetes"는 클러스터(API 서버) 버전입니다. CNA가 product를 "Kubernetes"로만
적은 CVE에 씁니다.

조치는 workarounds/k8s_cve.yaml에서 핵심 확인·조치·복구 확인만 가져오고, 수정 버전은 CVE
레코드에서 붙입니다. 상세 근거는 생성 원본에 보관합니다. ID는 ids.yaml 대장에서 받습니다.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import check_workaround, ids_for, load_workarounds, remove_stale, workaround_block  # noqa: E402

FEED_URL = "https://kubernetes.io/docs/reference/issues-security/official-cve-feed/index.json"
CVE_URL = "https://raw.githubusercontent.com/CVEProject/cvelistV5/main/cves/{year}/{bucket}xxx/{id}.json"
OUT_DIR = Path(__file__).resolve().parents[2] / "packs" / "kubernetes" / "issues"
BLOCK = "K8S-1"
MARK = "# 자동 생성 — tools/import/k8s_cve.py"

COMPONENTS = {"kubernetes": "kubernetes", "kubelet": "kubelet", "kube-apiserver": "kube-apiserver"}
_VERSION = re.compile(r"^v?\d+\.\d+\.\d+$")


def cve_path(cve_id: str) -> tuple[str, str]:
    _, year, num = cve_id.split("-")
    return year, str(int(num) // 1000)


def _v(text: str) -> str:
    return text[1:] if text.startswith("v") else text


def classify(item: dict, cve: dict | None) -> tuple[list[dict] | None, list[str], str]:
    """(affected 목록, 수정 버전 목록, 뺀 이유). 통과하면 이유는 빈 문자열입니다."""
    if cve is None:
        return None, [], "CVE 레코드를 찾지 못함"
    if cve.get("cveMetadata", {}).get("assignerShortName") != "kubernetes":
        return None, [], "CNA가 kubernetes가 아님"
    if "windows" in item["summary"].lower():
        return None, [], "Windows 노드 전용"

    affected: list[dict] = []
    fixed: list[str] = []
    for entry in cve["containers"]["cna"].get("affected", []):
        component = COMPONENTS.get(entry.get("product", "").lower())
        if component is None:
            return None, [], f"핵심 구성 요소가 아님 ({entry.get('product')})"
        ranges, points = [], []
        for v in entry.get("versions", []):
            lo, lt, le = v.get("version", ""), v.get("lessThan"), v.get("lessThanOrEqual")
            if v.get("status") == "unaffected":
                if lt is None and le is None and _VERSION.match(lo):
                    fixed.append(_v(lo))
                continue
            if v.get("status") != "affected":
                continue
            if lt is not None and le is not None:
                return None, [], "lessThan과 lessThanOrEqual이 같이 있음"
            upper = lt if lt is not None else le
            if upper is None:
                if not _VERSION.match(lo):
                    return None, [], f"버전 값이 구조화돼 있지 않음 ({lo!r})"
                points.append(f"=={_v(lo)}")
                continue
            if not (lo == "0" or _VERSION.match(lo)) or not _VERSION.match(upper):
                return None, [], f"버전 범위가 구조화돼 있지 않음 ({lo!r} ~ {upper!r})"
            op = "<" if lt is not None else "<="
            spec = f"{op}{_v(upper)}" if lo == "0" else f">={_v(lo)},{op}{_v(upper)}"
            ranges.append(spec)
        if not ranges:
            return None, [], "범위 없이 단일 버전만 있음 — 의도가 불명확"
        affected += [{"component": component, "versions": s} for s in ranges + points]
    if not affected:
        return None, [], "영향 버전이 없음"
    return affected, sorted(set(fixed), key=lambda s: [int(p) for p in s.split(".")]), ""


def _q(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def render(rid: str, item: dict, affected: list[dict], fixed: list[str], how: dict, retrieved: str) -> str:
    cid = item["id"]
    lines = [
        f"{MARK}. 직접 고치지 말고 변환기를 다시 돌리세요.",
        f"id: {rid}",
        f"title: {_q(f'{cid} — ' + item['summary'])}",
        "status: verified",
        "decided_by: [version]",
        "known_when: version",
        f"aliases: [{cid}]",
        "",
        "# CNA(kubernetes)가 CVE 레코드에 적은 영향 버전을 그대로 옮겼습니다. 하나라도 맞으면 해당입니다.",
        "affected:",
    ]
    for a in affected:
        lines += [f"  - component: {a['component']}", f"    versions: {_q(a['versions'])}"]
    lines += ["", "details: |", f"  공식 CVE 피드 게시: {item['date_published'][:10]}"]
    if any(a["component"] == "kubernetes" for a in affected):
        lines.append("  구성 요소 kubernetes = 클러스터(API 서버) 버전. CNA가 product를 Kubernetes로 적었습니다.")
    how = dict(how)
    if fixed:
        first, *rest = how["steps"]
        how["steps"] = [f"{first} 수정 버전(CVE 레코드): {', '.join(fixed)}", *rest]
    lines += ["", *workaround_block(how)]
    lines += [
        "",
        "references:",
        f"  - {item['url']}",
        f"  - {item['external_url']}",
        "",
        "provenance:",
        "  source: Kubernetes Official CVE Feed + CVE List (cvelistV5)",
        f"  url: {FEED_URL}",
        f"  retrieved: \"{retrieved}\"",
        "",
    ]
    return "\n".join(lines)


def verify(path: Path, item: dict, affected: list[dict]) -> list[str]:
    import yaml
    from packaging.specifiers import SpecifierSet

    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    wrong = []
    if doc["affected"] != affected:
        wrong.append("affected")
    for a in doc["affected"]:
        SpecifierSet(a["versions"])  # 엔진이 못 읽는 식이면 여기서 터집니다
    if not doc["title"].startswith(item["id"]):
        wrong.append("title")
    return wrong


def load(feed_path: str | None, cve_dir: str | None) -> list[tuple[dict, dict | None]]:
    feed = json.loads(Path(feed_path).read_text() if feed_path else urllib.request.urlopen(FEED_URL).read())
    local = json.loads(Path(cve_dir).read_text()) if cve_dir and cve_dir.endswith(".json") else None
    out = []
    for item in feed["items"]:
        cid = item["id"]
        if local is not None:
            cve = local.get(cid)
        elif cve_dir:
            p = Path(cve_dir) / f"{cid}.json"
            cve = json.loads(p.read_text()) if p.is_file() else None
        else:
            year, bucket = cve_path(cid)
            try:
                cve = json.loads(urllib.request.urlopen(CVE_URL.format(year=year, bucket=bucket, id=cid)).read())
            except Exception:
                cve = None
        out.append((item, cve))
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--feed", help="내려받은 피드 index.json")
    p.add_argument("--cves", help="CVE JSON 폴더(CVE-ID.json) 또는 {ID: 레코드} JSON 파일")
    p.add_argument("--out", default=str(OUT_DIR))
    p.add_argument("--date", default=dt.date.today().isoformat())
    p.add_argument("--check", action="store_true")
    p.add_argument("--why", action="store_true", help="뺀 CVE와 이유를 출력합니다")
    args = p.parse_args(argv)

    kept, skipped = [], []
    for item, cve in load(args.feed, args.cves):
        affected, fixed, why = classify(item, cve)
        (skipped.append((item["id"], why)) if why else kept.append((item, affected, fixed)))

    hows = load_workarounds("k8s_cve")
    problems: list[str] = [w for item, _, _ in kept for w in check_workaround(item["id"], hows.get(item["id"]))]
    oldest_first = sorted(kept, key=lambda k: (k[0]["date_published"], k[0]["id"]))  # 새 번호는 게시 순서대로
    ids, missing = ids_for(BLOCK, [item["id"] for item, _, _ in oldest_first], args.check)
    problems += missing
    if problems:
        print("문제가 있습니다:", *problems, sep="\n  ")
        return 1

    out = Path(args.out)
    wanted = {out / f"{ids[item['id']]}.yaml" for item, _, _ in kept}
    for item, affected, fixed in kept:
        path = out / f"{ids[item['id']]}.yaml"
        if args.check:
            if not path.is_file():
                problems.append(f"{path.name}: 없음")
                continue
            problems += [f"{path.name}: {w}" for w in verify(path, item, affected)]
            if path.read_text(encoding="utf-8") != render(ids[item["id"]], item, affected, fixed, hows[item["id"]], _retrieved(path)):
                problems.append(f"{path.name}: 생성 결과와 다릅니다")
        else:
            out.mkdir(parents=True, exist_ok=True)
            path.write_text(render(ids[item["id"]], item, affected, fixed, hows[item["id"]], args.date), encoding="utf-8")
            problems += [f"{path.name}: {w}" for w in verify(path, item, affected)]
    problems += remove_stale(out, MARK, wanted, args.check)

    if args.why:
        for cid, why in skipped:
            print(f"  제외 {cid}: {why}")
    if problems:
        print("원본과 다릅니다:", *problems, sep="\n  ")
        return 1
    print(f"{len(kept)}건 {'일치' if args.check else '생성·검증 완료'}, {len(skipped)}건 제외 → {out}")
    return 0


def _retrieved(path: Path) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("retrieved:"):
            return line.split('"')[1]
    return ""


if __name__ == "__main__":
    sys.exit(main())
