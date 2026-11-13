"""node-problem-detector 커널 규칙 → packs/linux/issues/LNX-1xxx.yaml

Kubernetes SIG Node가 관리하는 node-problem-detector(NPD)의 커널 로그 규칙을 옮깁니다.
커밋을 고정해서 받으므로 같은 커밋이면 언제 돌려도 결과가 같습니다.

    pip install pyyaml
    python tools/import/npd.py                 # 고정 커밋에서 받아서 생성
    python tools/import/npd.py --src DIR       # 내려받은 config/*.json이 있는 폴더
    python tools/import/npd.py --check         # 생성물이 원본과 같은지만 검사

NPD 패턴은 정규식이고 T2는 부분 문자열로 대조합니다. 그래서 정규식에서 **기호가 없는
가장 긴 고정 구간**만 뽑아 시그니처로 씁니다. 뽑은 문자열은 원본 정규식에 맞는 로그라면
반드시 들어 있는 부분이므로, 원본이 잡는 로그를 놓치지 않습니다.

옮기지 않는 규칙:
  - DockerHung     TaskHung과 같은 로그를 잡습니다(docker 프로세스 한정). 중복입니다
  - 고정 구간이 MIN_LITERAL보다 짧거나, 최상위에 | 가 있는 규칙 — 정확도를 보장할 수 없습니다

조치는 NPD에 없어서 workarounds/npd.yaml에 커널·도구 문서를 근거로 따로 적고,
레코드에는 핵심 확인·조치·복구 확인만 2~4줄로 출력합니다(판정에는 쓰이지 않습니다).
ID는 ids.yaml 대장에서 받습니다(NPD reason → LNX-1xxx).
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

NPD_COMMIT = "3593d9fa577ea2ea4f2296237bc85013fecfaffc"
RAW_URL = "https://raw.githubusercontent.com/kubernetes/node-problem-detector/{commit}/config/{name}"
BLOB_URL = "https://github.com/kubernetes/node-problem-detector/blob/{commit}/config/{name}"
FILES = ["kernel-monitor.json", "readonly-monitor.json"]
OUT_DIR = Path(__file__).resolve().parents[2] / "packs" / "linux" / "issues"
BLOCK = "LNX-1"
MARK = "# 자동 생성 — tools/import/npd.py"
MIN_LITERAL = 10
SKIP = {"DockerHung": "TaskHung과 같은 로그를 잡는 중복 규칙"}

TITLES = {
    "OOMKilling": "OOM killer가 프로세스를 종료함",
    "TaskHung": "태스크가 120초 이상 응답 없음 (hung task)",
    "UnregisterNetDevice": "네트워크 장치 해제가 끝나지 않음 (unregister_netdevice)",
    "KernelOops": "커널 oops (NULL 포인터 역참조, 0으로 나누기)",
    "Ext4Error": "ext4 파일시스템 오류",
    "Ext4Warning": "ext4 파일시스템 경고",
    "IOError": "블록 장치 I/O 오류",
    "XfsHasShutdown": "XFS 파일시스템 강제 종료",
    "MemoryReadError": "메모리 읽기 정정 오류 (CE)",
    "CperHardwareErrorCorrected": "UEFI CPER 하드웨어 오류 — 정정됨",
    "CperHardwareErrorRecoverable": "UEFI CPER 하드웨어 오류 — 복구 가능",
    "CperHardwareErrorFatal": "UEFI CPER 하드웨어 오류 — 치명적",
    "FilesystemIsReadOnly": "파일시스템이 읽기 전용으로 다시 마운트됨",
}

_META = set(".^$*+?{}[]()|")
_QUANT = set("*+?{")
_CLASS_ESC = set("dDwWsSbBAZz")


def literal_runs(pattern: str) -> list[str]:
    """정규식에서 기호 없이 글자 그대로 맞아야 하는 구간들을 돌려줍니다.

    수량자(*+?{)가 붙은 글자는 없어도 되는 글자라 구간에서 뺍니다.
    최상위에 | 가 있으면 어느 쪽이 맞을지 모르므로 ValueError를 냅니다.
    """
    runs: list[str] = []
    cur: list[str] = []
    depth = 0
    i = 0

    def cut() -> None:
        if cur:
            runs.append("".join(cur))
            cur.clear()

    while i < len(pattern):
        c = pattern[i]
        nxt = pattern[i + 1] if i + 1 < len(pattern) else ""
        if c == "\\":
            esc = pattern[i + 1]
            follow = pattern[i + 2] if i + 2 < len(pattern) else ""
            if esc in _CLASS_ESC or esc.isdigit():
                cut()
            elif follow in _QUANT:
                cut()
            else:
                cur.append(esc)
            i += 2
            continue
        if c == "[":
            cut()
            i = pattern.index("]", i + 1) + 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif c == "|" and depth == 0:
            raise ValueError("최상위 | 가 있는 패턴은 고정 구간을 정할 수 없습니다")
        if c in _META:
            cut()
        elif nxt in _QUANT:
            cut()  # 이 글자는 수량자 때문에 없어도 됩니다
        else:
            cur.append(c)
        i += 1
    cut()
    return runs


def stem(pattern: str) -> str:
    best = max((r.strip() for r in literal_runs(pattern)), key=len, default="")
    if len(best) < MIN_LITERAL:
        raise ValueError(f"고정 구간이 너무 짧습니다: {best!r}")
    return best


def load_rules(src: Path | None) -> list[dict]:
    rules = []
    for name in FILES:
        if src:
            text = (src / name).read_text(encoding="utf-8")
        else:
            text = urllib.request.urlopen(RAW_URL.format(commit=NPD_COMMIT, name=name)).read().decode()
        doc = json.loads(text)
        for r in doc["rules"]:
            rules.append({**r, "file": name})
    return rules


def group(rules: list[dict]) -> dict[str, list[dict]]:
    """같은 reason(예: KernelOops 두 규칙)은 레코드 하나로 묶고 시그니처를 OR로 겁니다."""
    out: dict[str, list[dict]] = {}
    for r in rules:
        if r["reason"] in SKIP:
            continue
        out.setdefault(r["reason"], []).append(r)
    return out


def _q(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def render(rid: str, reason: str, rules: list[dict], how: dict, retrieved: str) -> str:
    if reason not in TITLES:
        raise SystemExit(f"새 규칙입니다: {reason} — TITLES와 workarounds/npd.yaml에 추가하세요")
    first = rules[0]
    lines = [
        f"{MARK}. 직접 고치지 말고 변환기를 다시 돌리세요.",
        f"id: {rid}",
        f"title: {_q(TITLES[reason])}",
        "status: verified",
        "decided_by: [signature]",
        "known_when: signature",
        f"aliases: [{reason}]",
        "",
        "# NPD 정규식에서 뽑은 고정 구간입니다. 원본 정규식이 잡는 로그에는 반드시 들어 있습니다.",
        "signatures:",
    ]
    for r in rules:
        lines += ["  - source: dmesg", f"    pattern: {_q(stem(r['pattern']))}"]
    lines += ["", "details: |", f"  NPD reason: {reason}"]
    lines.append(f"  NPD 규칙: config/{first['file']} · reason {reason} · type {first['type']}")
    if first.get("condition"):
        lines.append(f"  노드 컨디션: {first['condition']}")
    for r in rules:
        lines.append(f"  원본 정규식: {r['pattern']}")
    lines += [
        "",
        *workaround_block(how),
        "",
        "references:",
        f"  - {BLOB_URL.format(commit=NPD_COMMIT, name=first['file'])}",
        "",
        "provenance:",
        "  source: kubernetes/node-problem-detector",
        f"  url: {BLOB_URL.format(commit=NPD_COMMIT, name=first['file'])}",
        f"  commit: {NPD_COMMIT}",
        "  license: Apache-2.0",
        f"  retrieved: \"{retrieved}\"",
        "",
    ]
    return "\n".join(lines)


def verify(path: Path, rules: list[dict]) -> list[str]:
    import yaml

    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    wrong = []
    want = [{"source": "dmesg", "pattern": stem(r["pattern"])} for r in rules]
    if doc["signatures"] != want:
        wrong.append("signatures")
    for sig, r in zip(doc["signatures"], rules):
        if sig["pattern"] not in r["pattern"].replace("\\", ""):
            wrong.append(f"고정 구간이 원본에 없음: {sig['pattern']!r}")
    return wrong


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--src", help="config/*.json이 있는 폴더. 없으면 고정 커밋에서 받습니다")
    p.add_argument("--out", default=str(OUT_DIR))
    p.add_argument("--date", default=dt.date.today().isoformat())
    p.add_argument("--check", action="store_true")
    args = p.parse_args(argv)

    groups = group(load_rules(Path(args.src) if args.src else None))
    hows = load_workarounds("npd")
    problems = [w for reason in groups for w in check_workaround(reason, hows.get(reason))]
    problems += [f"{k}: 규칙에 없는 조치입니다" for k in sorted(set(hows) - set(groups))]
    ids, missing = ids_for(BLOCK, list(groups), args.check)
    problems += missing
    if problems:
        print("문제가 있습니다:", *problems, sep="\n  ")
        return 1

    out = Path(args.out)
    wanted = {out / f"{ids[r]}.yaml" for r in groups}
    if args.check:
        for reason, rules in groups.items():
            path = out / f"{ids[reason]}.yaml"
            if not path.is_file():
                problems.append(f"{path.name}: 없음")
                continue
            problems += [f"{path.name}: {w}" for w in verify(path, rules)]
            if path.read_text(encoding="utf-8") != render(ids[reason], reason, rules, hows[reason], _retrieved(path)):
                problems.append(f"{path.name}: 생성 결과와 다릅니다")
    else:
        out.mkdir(parents=True, exist_ok=True)
        for reason, rules in groups.items():
            path = out / f"{ids[reason]}.yaml"
            path.write_text(render(ids[reason], reason, rules, hows[reason], args.date), encoding="utf-8")
            problems += [f"{path.name}: {w}" for w in verify(path, rules)]
    problems += remove_stale(out, MARK, wanted, args.check)

    if problems:
        print("원본과 다릅니다:", *problems, sep="\n  ")
        return 1
    print(f"{len(groups)}건 {'일치' if args.check else '생성·검증 완료'} → {out}  (제외: {', '.join(SKIP)})")
    return 0


def _retrieved(path: Path) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("retrieved:"):
            return line.split('"')[1]
    return ""


if __name__ == "__main__":
    sys.exit(main())
