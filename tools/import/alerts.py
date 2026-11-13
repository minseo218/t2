"""kube-prometheus 경보 규칙 → packs/kubernetes/issues/K8S-2xxx, packs/linux/issues/LNX-4xxx

Kubernetes·노드 운영에서 표준으로 쓰는 경보(kube-prometheus가 kubernetes-mixin·node-mixin으로
만든 PrometheusRule)를 레코드로 옮깁니다. 경보가 발생해 있으면 그 경보 이름으로 대조합니다.
조치는 workarounds/alerts.yaml에서 핵심 확인·조치·복구 확인만 가져옵니다. 상세 설명과
근거는 생성 원본에 보관하고 레코드의 workaround는 2~4줄로 유지합니다.
ID는 ids.yaml 대장에서 받습니다(경보 이름 → 번호).

    pip install pyyaml
    python tools/import/alerts.py                    # 고정 커밋에서 받아서 생성
    python tools/import/alerts.py --src DIR          # 내려받은 manifests/ 폴더
    python tools/import/alerts.py --check

고르는 기준:
  - severity가 warning 또는 critical (info, none은 뺍니다 — Watchdog 같은 상시 경보 포함)
  - Kubernetes 경보 → kubernetes 팩, node-exporter 경보 → linux 팩
  - Alertmanager·Prometheus·Grafana·kube-state-metrics 자체 경보는 뺍니다 (모니터링 시스템 자신의 상태)

대조 형식: 관측 source `alertmanager`에 발생 중인 경보의 라벨이 `alertname="이름"` 형태로
들어 있으면 됩니다(amtool alert query -o extended, Prometheus ALERTS 시계열 표기와 같음).
닫는 따옴표까지 넣으므로 KubeAPIDown이 KubeAPIDownX 같은 다른 이름에 걸리지 않습니다.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import check_workaround, ids_for, load_workarounds, remove_stale, workaround_block  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
REPO = "prometheus-operator/kube-prometheus"
COMMIT = "a690e3efe17f1dd5a5a9580c5b5c5d2ec1cdcc6f"
RAW = f"https://raw.githubusercontent.com/{REPO}/{COMMIT}/{{path}}"
BLOB = f"https://github.com/{REPO}/blob/{COMMIT}/{{path}}"
MARK = "# 자동 생성 — tools/import/alerts.py"

# 매니페스트 → (팩, ID 묶음). 경보 단위로 팩을 다르게 줄 때는 OVERRIDE를 씁니다.
MANIFESTS = {
    "manifests/kubernetesControlPlane-prometheusRule.yaml": ("kubernetes", "K8S-2"),
    "manifests/nodeExporter-prometheusRule.yaml": ("linux", "LNX-4"),
    "manifests/kubePrometheus-prometheusRule.yaml": ("kubernetes", "K8S-2"),
}
OVERRIDE = {"NodeNetworkInterfaceFlapping": ("linux", "LNX-4")}
SEVERITIES = ("warning", "critical")

# runbook 페이지가 실제로 있는 경보 (prometheus-operator/runbooks @ a685d14). 규칙에 링크만 있고
# 페이지가 아직 없는 경보도 있어서, 없는 페이지를 조치로 안내하지 않으려고 확인합니다.
RUNBOOK_PAGES = frozenset("""
general/nodenetworkinterfaceflapping
general/targetdown
kubernetes/cputhrottlinghigh
kubernetes/kubeapidown
kubernetes/kubeapierrorbudgetburn
kubernetes/kubeapiterminatedrequests
kubernetes/kubeaggregatedapidown
kubernetes/kubeaggregatedapierrors
kubernetes/kubecpuovercommit
kubernetes/kubecpuquotaovercommit
kubernetes/kubeclientcertificateexpiration
kubernetes/kubeclienterrors
kubernetes/kubecontainerwaiting
kubernetes/kubecontrollermanagerdown
kubernetes/kubedaemonsetmisscheduled
kubernetes/kubedaemonsetnotscheduled
kubernetes/kubedaemonsetrolloutstuck
kubernetes/kubedeploymentgenerationmismatch
kubernetes/kubedeploymentreplicasmismatch
kubernetes/kubehpamaxedout
kubernetes/kubehpareplicasmismatch
kubernetes/kubejobcompletion
kubernetes/kubejobfailed
kubernetes/kubememoryovercommit
kubernetes/kubememoryquotaovercommit
kubernetes/kubenodenotready
kubernetes/kubenodereadinessflapping
kubernetes/kubenodeunreachable
kubernetes/kubepersistentvolumeerrors
kubernetes/kubepersistentvolumefillingup
kubernetes/kubepodcrashlooping
kubernetes/kubepodnotready
kubernetes/kubeproxydown
kubernetes/kubequotaalmostfull
kubernetes/kubequotaexceeded
kubernetes/kubequotafullyused
kubernetes/kubeschedulerdown
kubernetes/kubestatefulsetgenerationmismatch
kubernetes/kubestatefulsetreplicasmismatch
kubernetes/kubestatefulsetupdatenotrolledout
kubernetes/kubeversionmismatch
kubernetes/kubeletclientcertificateexpiration
kubernetes/kubeletclientcertificaterenewalerrors
kubernetes/kubeletdown
kubernetes/kubeletplegdurationhigh
kubernetes/kubeletpodstartuplatencyhigh
kubernetes/kubeletservercertificateexpiration
kubernetes/kubeletservercertificaterenewalerrors
kubernetes/kubelettoomanypods
node/nodeclocknotsynchronising
node/nodeclockskewdetected
node/nodefiledescriptorlimit
node/nodefilesystemalmostoutoffiles
node/nodefilesystemalmostoutofspace
node/nodefilesystemfilesfillingup
node/nodefilesystemspacefillingup
node/nodehighnumberconntrackentriesused
node/nodenetworkreceiveerrs
node/nodenetworktransmiterrs
node/noderaiddegraded
node/noderaiddiskfailure
node/nodetextfilecollectorscrapeerror
""".split())


def load(src: str | None) -> dict[str, dict]:
    import yaml

    docs = {}
    for path in MANIFESTS:
        text = (Path(src) / Path(path).name).read_text(encoding="utf-8") if src else (
            urllib.request.urlopen(RAW.format(path=path)).read().decode()
        )
        docs[path] = yaml.safe_load(text)
    return docs


def collect(docs: dict[str, dict]) -> dict[str, dict]:
    """경보 이름 → 정보. 같은 이름이 심각도·조건별로 여러 규칙이면 하나로 묶습니다."""
    alerts: dict[str, dict] = {}
    for path, doc in docs.items():
        for group in doc["spec"]["groups"]:
            for rule in group.get("rules", []):
                name = rule.get("alert")
                severity = (rule.get("labels") or {}).get("severity")
                if not name or severity not in SEVERITIES:
                    continue
                pack, block = OVERRIDE.get(name, MANIFESTS[path])
                ann = rule.get("annotations") or {}
                a = alerts.setdefault(name, {
                    "name": name, "pack": pack, "block": block, "id": None, "manifest": path,
                    "group": group["name"], "summary": ann.get("summary", ""),
                    "runbook": ann.get("runbook_url", ""), "rules": [],
                })
                a["rules"].append({"severity": severity, "for": rule.get("for", "0s")})
    return alerts


def _q(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def _has_page(a: dict) -> bool:
    return a["runbook"].split("/runbooks/", 1)[-1] in RUNBOOK_PAGES


def render(a: dict, how: dict, retrieved: str) -> str:
    title = f"{a['name']} — {a['summary']}" if a["summary"] else a["name"]
    conditions = ", ".join(f"{r['severity']}(for {r['for']})" for r in a["rules"])
    pattern = 'alertname="' + a["name"] + '"'
    lines = [
        f"{MARK}. 직접 고치지 말고 변환기를 다시 돌리세요.",
        f"id: {a['id']}",
        f"title: {_q(title)}",
        "status: verified",
        "decided_by: [signature]",
        "known_when: required",
        f"aliases: [{a['name']}]",
        "",
        "# 발생 중인 경보의 라벨에 이 이름이 있으면 맞습니다. 닫는 따옴표까지 비교합니다.",
        "signatures:",
        "  - source: alertmanager",
        f"    pattern: {_q(pattern)}",
        "",
        "details: |",
        f"  경보 이름: {a['name']}",
        f"  kube-prometheus 경보 규칙 · 그룹 {a['group']}",
        f"  심각도와 지속 조건: {conditions}",
        "",
        *workaround_block(how),
        "",
        "references:",
        f"  - {BLOB.format(path=a['manifest'])}",
    ]
    if _has_page(a):
        lines.append(f"  - {a['runbook']}")
    lines += [
        "",
        "provenance:",
        f"  source: {REPO}",
        f"  url: {BLOB.format(path=a['manifest'])}",
        f"  commit: {COMMIT}",
        "  license: Apache-2.0",
        f"  retrieved: \"{retrieved}\"",
        "",
    ]
    return "\n".join(lines)


def path_of(a: dict) -> Path:
    return ROOT / "packs" / a["pack"] / "issues" / f"{a['id']}.yaml"


def check_how(alerts: dict[str, dict], hows: dict[str, dict]) -> list[str]:
    """조치가 빠짐없이 있고, runbook을 근거로 적은 것은 실제로 runbook 페이지가 있는지."""
    problems = [w for name in alerts for w in check_workaround(name, hows.get(name))]
    problems += [f"{name}: 규칙에 없는 경보의 조치입니다" for name in sorted(set(hows) - set(alerts))]
    for name, a in alerts.items():
        basis = (hows.get(name) or {}).get("basis")
        if basis in ("runbook", "runbook+docs") and not _has_page(a):
            problems.append(f"{name}: runbook 페이지가 없는데 근거를 {basis}로 적었습니다")
    return problems


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--src", help="manifests/*-prometheusRule.yaml이 있는 폴더")
    p.add_argument("--date", default=dt.date.today().isoformat())
    p.add_argument("--check", action="store_true")
    args = p.parse_args(argv)

    alerts = collect(load(args.src))
    hows = load_workarounds("alerts")
    problems = check_how(alerts, hows)
    for block in sorted({a["block"] for a in alerts.values()}):
        names = [n for n, a in alerts.items() if a["block"] == block]
        got, missing = ids_for(block, names, args.check)
        problems += missing
        for n, rid in got.items():
            alerts[n]["id"] = rid
    if problems:
        print("문제가 있습니다:", *problems, sep="\n  ")
        return 1

    wanted = {path_of(a) for a in alerts.values()}
    for a in alerts.values():
        path = path_of(a)
        if args.check:
            if not path.is_file():
                problems.append(f"{path.name}: 없음")
            elif path.read_text(encoding="utf-8") != render(a, hows[a["name"]], _retrieved(path)):
                problems.append(f"{path.name}: 원본과 다릅니다")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(render(a, hows[a["name"]], args.date), encoding="utf-8")

    for pack in sorted({a["pack"] for a in alerts.values()}):
        problems += remove_stale(ROOT / "packs" / pack / "issues", MARK, wanted, args.check)

    if problems:
        print("원본과 다릅니다:", *problems, sep="\n  ")
        return 1
    by_pack: dict[str, int] = {}
    for a in alerts.values():
        by_pack[a["pack"]] = by_pack.get(a["pack"], 0) + 1
    print(f"{len(alerts)}건 {'일치' if args.check else '생성 완료'} — " + ", ".join(f"{k} {v}" for k, v in sorted(by_pack.items())))
    return 0


def _retrieved(path: Path) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("retrieved:"):
            return line.split('"')[1]
    return ""


if __name__ == "__main__":
    sys.exit(main())
