"""공식 Kubernetes 자료를 팩 레코드로 변환하고 기존 시그니처의 근거를 확인합니다."""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import urlopen

import yaml
from packaging.specifiers import InvalidSpecifier, SpecifierSet

from .ingest import Skipped
from .issues import _get as github_json
from .kube_sources import classify, collect_alerts, cve_path, render_workaround
from .loader import record_from

CVE_SOURCE = "Kubernetes Official CVE Feed + CVE List (cvelistV5)"
ALERT_SOURCE = "prometheus-operator/kube-prometheus"
GPU_SOURCE = "NVIDIA GPU Operator security advisories"


def read(url: str) -> str:
    with urlopen(url, timeout=20) as response:
        return response.read().decode("utf-8")


def yaml_file(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def catalog(pack: Path, source: dict, block: str) -> tuple[dict, dict]:
    base = pack / source["catalog"]
    ids = yaml_file(base / "ids.yaml")["ids"][block]
    return ids, yaml_file(base / "workarounds" / source["workarounds"])


def make_record(key, owner, ids, actions, records, skipped, *, steps=None, aliases=(), **fields):
    """검토를 마친 ID와 조치가 있는 항목만 실제 판정 레코드로 발행합니다."""
    if key not in ids or key not in actions:
        skipped.append(Skipped(
            key, f"{key}: ID 또는 조치 검토 필요 ({fields['references'][0]})", owner if key in ids else None,
        ))
        return
    how = actions[key]
    action_lines = render_workaround({**how, "steps": steps or how["steps"]})
    records.append(record_from({
        "id": ids[key], "aliases": [key, *aliases], "source": owner,
        "workaround": "\n".join(action_lines).strip() + "\n", **fields,
    }))


def kubernetes_cves(pack: Path, source: dict):
    ids, actions = catalog(pack, source, "K8S-1")
    feed = json.loads(read(source["feed"]))
    items = feed["items"]
    if not isinstance(items, list) or not items:
        raise ValueError("공식 CVE 피드에 항목이 없습니다")
    records, skipped = [], []

    def fetch_item(item):
        key = item["id"]
        if not re.fullmatch(r"CVE-\d{4}-\d{4,}", key):
            raise ValueError(f"공식 피드의 CVE ID 형식을 확인하세요: {key!r}")
        year, bucket = cve_path(key)
        url = source["cve"].format(year=year, bucket=bucket, id=key)
        try:
            doc = json.loads(read(url))
            if doc["cveMetadata"]["cveId"] != key:
                raise ValueError("CVE ID가 원본과 다릅니다")
            return classify(item, doc), None
        except (OSError, ValueError, KeyError, TypeError) as error:
            return None, Skipped(key, f"{key}: CVE 원본 대조 실패 ({error})", CVE_SOURCE)

    with ThreadPoolExecutor(max_workers=6) as pool:
        fetched = list(pool.map(fetch_item, items))

    for item, (result, failure) in zip(items, fetched, strict=True):
        key = item["id"]
        if failure:
            skipped.append(failure)
            continue
        affected, fixed, why = result
        if why:
            if key in ids:
                skipped.append(Skipped(key, f"{key}: 기존 레코드의 버전 범위 검토 필요 ({why})", CVE_SOURCE))
            continue

        steps = (actions.get(key) or {}).get("steps")
        if fixed and steps:
            steps = [f"{steps[0]} 수정 버전(CVE 레코드): {', '.join(fixed)}", *steps[1:]]
        details = f"공식 CVE 피드 게시: {item['date_published'][:10]}\n"
        if any(entry["component"] == "kubernetes" for entry in affected):
            details += "구성 요소 kubernetes = 클러스터(API 서버) 버전. CNA가 product를 Kubernetes로 적었습니다.\n"
        make_record(
            key, CVE_SOURCE, ids, actions, records, skipped, steps=steps,
            title=f"{key} — {item['summary']}", status="verified", decided_by=["version"],
            affected=affected, details=details, references=[item["url"], item["external_url"]],
        )
    return records, skipped


def prometheus_alerts(pack: Path, source: dict):
    ids, actions = catalog(pack, source, "K8S-2")
    manifests = {path: ("kubernetes", "K8S-2") for path in source["manifests"]}
    docs = {path: yaml.safe_load(read(source["raw"].format(path=path))) for path in manifests}
    alerts = collect_alerts(docs, manifests)
    if not alerts:
        raise ValueError("Prometheus 매니페스트에 대상 경보가 없습니다")
    records, skipped = [], []
    excluded = set(source.get("exclude", []))
    for key, alert in alerts.items():
        if key in excluded:
            continue
        reference = source["blob"].format(path=alert["manifest"])
        references = [reference]
        runbook = alert["runbook"]
        if runbook.startswith("https://runbooks.prometheus-operator.dev/runbooks/"):
            references.append(runbook)
        conditions = ", ".join(f"{r['severity']}(for {r['for']})" for r in alert["rules"])
        details = (
            f"경보 이름: {key}\nkube-prometheus 경보 규칙 · 그룹 {alert['group']}\n"
            f"심각도와 지속 조건: {conditions}\n"
        )
        make_record(
            key, ALERT_SOURCE, ids, actions, records, skipped,
            status="draft", decided_by=["signature"], details=details, references=references,
            title=f"{key} — {alert['summary']}" if alert["summary"] else key,
            signatures=[{"source": "alertmanager", "pattern": f'alertname="{key}"'}],
        )
    return records, skipped


def gpu_advisories(pack: Path, source: dict):
    ids, actions = catalog(pack, source, "KGPU-2")
    components = source["components"]
    url = source["url"]
    endpoint = urlsplit(url)
    if endpoint.scheme != "https" or endpoint.netloc != "api.github.com" or endpoint.query:
        raise ValueError("GitHub 보안 공지는 인증 토큰을 사용할 수 있는 GitHub HTTPS API로 읽습니다")

    records, skipped, page = [], [], 1
    while True:
        query = urlencode({"state": "published", "per_page": 100, "page": page})
        advisories = github_json(f"{url}?{query}", timeout=20)
        if not isinstance(advisories, list):
            raise ValueError("GitHub 보안 공지 목록 형식이 바뀌었습니다")
        for advisory in advisories:
            key = advisory["ghsa_id"]
            affected, fixed = [], []
            for item in advisory["vulnerabilities"]:
                package = item["package"]
                component = components.get(package.get("name"))
                if not component:
                    continue
                try:
                    versions = SpecifierSet(item.get("vulnerable_version_range") or "")
                except InvalidSpecifier:
                    skipped.append(Skipped(key, f"{key}: {component} 영향 범위 검토 필요", GPU_SOURCE))
                    continue
                if not versions:
                    skipped.append(Skipped(key, f"{key}: {component} 영향 범위가 비어 있습니다", GPU_SOURCE))
                    continue
                affected.append({"component": component, "versions": str(versions)})
                if patched := item.get("patched_versions"):
                    fixed.append(f"{component} {patched}")
            if not affected:
                skipped.append(Skipped(key, f"{key}: 수집 가능한 제품의 확인된 영향 버전 없음", GPU_SOURCE))
                continue
            if any(item.id == key for item in skipped):
                continue
            cve = advisory.get("cve_id")
            severity = {"moderate": "medium"}.get(advisory.get("severity"), advisory.get("severity"))
            if severity not in {"critical", "high", "medium", "low"}:
                severity = "medium"
            title = f"{cve or key} — NVIDIA GPU Operator 보안 공지"
            details = f"공개 보안 공지: {key}\n"
            if fixed:
                details += f"공식 수정 버전: {', '.join(fixed)}\n"
            make_record(
                key, GPU_SOURCE, ids, actions, records, skipped,
                title=title, status="draft", severity=severity, decided_by=["version"], affected=affected,
                details=details, references=[advisory["html_url"]], aliases=[cve] if cve else [],
            )
        if len(advisories) < 100:
            return records, skipped
        page += 1


def github_raw(url: str, ref: str | None = None) -> str | None:
    parts = urlsplit(url)
    repo, split, path = parts.path.partition("/blob/")
    if parts.netloc == "github.com" and split and path:
        if ref:
            path = f"{ref}/{path.split('/', 1)[1]}"
        return f"https://raw.githubusercontent.com{repo}/{path}"
    return None


def check_rules(pack: Path, source: dict):
    """이미 검토한 규칙의 출처를 다시 봅니다. 기존 판정 파일은 쓰지 않습니다."""
    if mixin := source.get("etcd_mixin"):
        ids = yaml_file(pack / source["catalog"] / "ids.yaml")["ids"]["K8S-3"]
        alerts = set(re.findall(r"""(?m)^\s*alert:\s*['"]([A-Za-z0-9_]+)['"]\s*,""", read(mixin)))
        if not alerts:
            raise ValueError("etcd mixin에서 경보 이름을 찾지 못했습니다")
        return [], [
            Skipped(key, f"{key}: etcd mixin 경보 목록 검토 필요 ({mixin})")
            for key in sorted(set(ids) ^ alerts)
        ]

    rules = yaml_file(pack / source["rules"])["records"]
    refs_to_check = (None, source["compare_ref"]) if source.get("compare_ref") else (None,)

    @cache
    def source_body(url):
        try:
            return read(url)
        except OSError:
            return None

    failures = []
    for rule in rules:
        if rule.get("pack", source["default_pack"]) != pack.name:
            continue
        refs = set(rule.get("references", []))
        if url := rule.get("provenance", {}).get("url"):
            refs.add(url)
        refs.update(source.get("extra", {}).get(rule["id"], []))
        probes = []
        for signature in (*rule.get("signatures", []), *rule.get("all", [])):
            pattern = signature["pattern"]
            event = re.fullmatch(r'reason="([^"]+)"(?: message="(.+))?', pattern)
            if event:
                probes.extend(piece for piece in event.groups() if piece)
            else:
                probes.append(pattern)
        for ref in refs_to_check:
            label = f"현재 원본({ref})" if ref else "고정 원본"
            urls = [raw for url in sorted(refs) if (raw := github_raw(url, ref))]
            if not urls:
                failures.append(Skipped(rule["id"], f"{rule['id']}: 대조할 GitHub 소스 파일 없음"))
                break
            bodies = {url: source_body(url) for url in urls}
            unreachable = [url for url, body in bodies.items() if body is None]
            missing = sorted({probe for probe in probes if not any(probe in (body or "") for body in bodies.values())})
            if unreachable:
                failures.append(Skipped(rule["id"], f"{rule['id']}: {label} 가져오기 실패 ({', '.join(unreachable)})"))
            if missing and not unreachable:
                failures.append(Skipped(rule["id"], f"{rule['id']}: {label}에서 찾지 못한 신호 {missing}"))
    return [], failures
