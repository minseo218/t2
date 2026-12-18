"""Kubernetes 공식 원본의 구조화된 CVE 및 경보 필드."""

import re


SEVERITIES = ("warning", "critical")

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


def collect_alerts(docs: dict[str, dict], manifests: dict[str, tuple[str, str]]) -> dict[str, dict]:
    """경보 이름 → 정보. 같은 이름이 심각도·조건별로 여러 규칙이면 하나로 묶습니다."""
    alerts: dict[str, dict] = {}
    for path, doc in docs.items():
        for group in doc["spec"]["groups"]:
            for rule in group.get("rules", []):
                name = rule.get("alert")
                severity = (rule.get("labels") or {}).get("severity")
                if not name or severity not in SEVERITIES:
                    continue
                pack, block = manifests[path]
                ann = rule.get("annotations") or {}
                a = alerts.setdefault(name, {
                    "name": name, "pack": pack, "block": block, "id": None, "manifest": path,
                    "group": group["name"], "summary": ann.get("summary", ""),
                    "runbook": ann.get("runbook_url", ""), "rules": [],
                })
                a["rules"].append({"severity": severity, "for": rule.get("for", "0s")})
    return alerts


def render_workaround(entry: dict) -> list[str]:
    """첫 확인, 핵심 조치, 복구 확인을 최대 네 줄로 압축합니다."""
    checks = [line.strip() for line in entry["check"] if line.strip()]
    steps = [line.strip() for line in entry["steps"] if line.strip()]

    recovery = None
    if len(steps) > 1 and any(
        token in steps[-1]
        for token in ("고친 뒤", "적용 뒤", "적용 후", "재부팅 뒤", "끝나면", "복구 뒤", "복구 후")
    ):
        recovery = steps.pop()

    lines = [entry["now"].strip(), checks[0], " ".join(steps)]
    if recovery:
        lines.append(recovery)
    return lines
