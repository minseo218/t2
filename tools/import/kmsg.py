"""커널·드라이버 로그 규칙(kmsg_rules.yaml) → 레코드

운영 도구(NVIDIA NVSentinel, NVIDIA Lepton gpud)가 이미 쓰는 규칙 중, 그 로그를 찍는 코드
(Linux 커널, NVIDIA 드라이버)에서 문자열이 확인된 것만 옮깁니다. 목록과 근거는
kmsg_rules.yaml에 있습니다.

    pip install pyyaml
    python tools/import/kmsg.py --verify   # 두 원본을 다시 받아 대조합니다 (네트워크 필요)
    python tools/import/kmsg.py            # 레코드를 만듭니다
    python tools/import/kmsg.py --check    # 생성물이 목록과 같은지만 검사합니다

레코드는 팩별 폴더(packs/<pack>/issues/)에 씁니다. ID는 ids.yaml 대장에서 받습니다
(규칙의 block·key → LNX-2xxx, LNX-3xxx, GPU-1xxx). 조치는 workarounds/kmsg.yaml에 있고,
"NVIDIA 분류"는 NVSentinel의 isFatal·RecommendedAction 값입니다(판정에는 쓰이지 않습니다).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RULES = Path(__file__).with_name("kmsg_rules.yaml")
RAW = "https://raw.githubusercontent.com/{repo}/{commit}/{path}"
BLOB = "https://github.com/{repo}/blob/{commit}/{path}"
MARK = "# 자동 생성 — tools/import/kmsg.py"

sys.path.insert(0, str(Path(__file__).parent))
from common import check_workaround, ids_for, load_workarounds, remove_stale, workaround_block  # noqa: E402
from npd import literal_runs  # noqa: E402  같은 규칙으로 고정 구간을 뽑습니다


def load() -> dict:
    import yaml

    return yaml.safe_load(RULES.read_text(encoding="utf-8"))


def _q(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def check_derivation(rule: dict) -> list[str]:
    """시그니처가 원본 정규식에서 나왔는지. literal이면 정규식의 고정 구간이어야 합니다."""
    wrong = []
    original = rule["original"]
    if rule["derivation"] == "literal":
        runs = literal_runs(original.removeprefix("(?s)"))
        for sig in rule["signatures"]:
            if not any(sig in run or sig.strip() == run.strip() for run in runs):
                wrong.append(f"{rule['key']}: {sig!r}가 정규식의 고정 구간이 아닙니다")
    elif rule["derivation"] == "branch":
        for sig in rule["signatures"]:
            if sig not in original.replace("\\", ""):
                wrong.append(f"{rule['key']}: {sig!r}가 정규식의 어느 갈래에도 없습니다")
    elif rule["derivation"] == "format":
        if len(rule["source"]["needles"]) < 2:
            wrong.append(f"{rule['key']}: format은 출력 형식과 값을 모두 needles로 확인해야 합니다")
    else:
        wrong.append(f"{rule['key']}: 모르는 derivation {rule['derivation']!r}")
    return wrong


def verify_online(doc: dict) -> list[str]:
    refs, wrong, cache = doc["refs"], [], {}

    def text(ref: str, path: str) -> str:
        r = refs[ref]
        url = RAW.format(repo=r["repo"], commit=r["commit"], path=path)
        if url not in cache:
            cache[url] = urllib.request.urlopen(url).read().decode("utf-8", "replace")
        return cache[url]

    for rule in doc["rules"]:
        if rule["original"] not in text(rule["rule"]["ref"], rule["rule"]["path"]):
            wrong.append(f"{rule['key']}: 규칙 원본에 정규식이 없습니다")
        src = text(rule["source"]["ref"], rule["source"]["path"])
        for needle in rule["source"]["needles"]:
            if needle not in src:
                wrong.append(f"{rule['key']}: 소스에 {needle!r}가 없습니다")
    return wrong


def render(rule: dict, refs: dict, how: dict, retrieved: str) -> str:
    r, s = refs[rule["rule"]["ref"]], refs[rule["source"]["ref"]]
    rule_url = BLOB.format(repo=r["repo"], commit=r["commit"], path=rule["rule"]["path"])
    src_url = BLOB.format(repo=s["repo"], commit=s["commit"], path=rule["source"]["path"])
    lines = [
        f"{MARK}. 직접 고치지 말고 kmsg_rules.yaml을 고친 뒤 다시 돌리세요.",
        f"id: {rule['id']}",
        f"title: {_q(rule['title'])}",
        "status: verified",
        "decided_by: [signature]",
        "known_when: signature",
        f"aliases: [{rule['rule']['name']}]",
        "",
        "signatures:",
    ]
    for sig in rule["signatures"]:
        lines += ["  - source: dmesg", f"    pattern: {_q(sig)}"]
    lines += ["", "details: |", f"  규칙: {r['repo']} · {rule['rule']['name']} (키 {rule['key']})"]
    if "fatal" in rule["rule"]:
        lines.append(f"  NVIDIA 분류: {'치명적' if rule['rule']['fatal'] else '비치명적'}, 조치 {rule['rule']['action']}")
    lines.append(f"  원본 정규식: {rule['original']}")
    lines.append(f"  로그를 찍는 코드: {s['repo']}@{s['commit']} {rule['source']['path']}")
    lines.append(f"  시그니처 도출: {rule['derivation']}")
    lines += [
        "",
        *workaround_block(how),
        "",
        "references:",
        f"  - {rule_url}",
        f"  - {src_url}",
        "",
        "provenance:",
        f"  source: {r['repo']}",
        f"  url: {rule_url}",
        f"  commit: {r['commit']}",
        f"  license: {r['license']}",
        f"  retrieved: \"{retrieved}\"",
        "",
    ]
    return "\n".join(lines)


def out_path(rule: dict) -> Path:
    return ROOT / "packs" / rule["pack"] / "issues" / f"{rule['id']}.yaml"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--date", default=dt.date.today().isoformat())
    p.add_argument("--verify", action="store_true", help="두 원본을 다시 받아 대조합니다")
    p.add_argument("--check", action="store_true")
    args = p.parse_args(argv)

    doc = load()
    rules = doc["rules"]
    hows = load_workarounds("kmsg")
    problems = [w for rule in rules for w in check_derivation(rule)]
    problems += [w for rule in rules for w in check_workaround(rule["key"], hows.get(rule["key"]))]
    keys = [rule["key"] for rule in rules]
    if len(set(keys)) != len(keys):
        problems.append("key가 겹칩니다")
    problems += [f"{k}: 목록에 없는 규칙의 조치입니다" for k in sorted(set(hows) - set(keys))]
    if args.verify:
        problems += verify_online(doc)
        if problems:
            print("문제가 있습니다:", *problems, sep="\n  ")
            return 1
        print(f"{len(rules)}건 원본 대조 통과")
        return 0

    for block in dict.fromkeys(rule["block"] for rule in rules):
        got, missing = ids_for(block, [r["key"] for r in rules if r["block"] == block], args.check)
        problems += missing
        for rule in rules:
            if rule["block"] == block and rule["key"] in got:
                rule["id"] = got[rule["key"]]
    if problems:
        print("문제가 있습니다:", *problems, sep="\n  ")
        return 1

    wanted = {out_path(rule) for rule in rules}
    for rule in rules:
        path = out_path(rule)
        if args.check:
            if not path.is_file():
                problems.append(f"{path.name}: 없음")
            elif path.read_text(encoding="utf-8") != render(rule, doc["refs"], hows[rule["key"]], _retrieved(path)):
                problems.append(f"{path.name}: 목록과 다릅니다")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(render(rule, doc["refs"], hows[rule["key"]], args.date), encoding="utf-8")
    for pack in sorted({rule["pack"] for rule in rules}):
        problems += remove_stale(ROOT / "packs" / pack / "issues", MARK, wanted, args.check)

    if problems:
        print("문제가 있습니다:", *problems, sep="\n  ")
        return 1
    print(f"{len(rules)}건 {'일치' if args.check else '생성 완료'}")
    return 0


def _retrieved(path: Path) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("retrieved:"):
            return line.split('"')[1]
    return ""


if __name__ == "__main__":
    sys.exit(main())
