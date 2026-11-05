"""t2 명령어."""

from __future__ import annotations

import argparse
from pathlib import Path

from . import __version__
from .judge import judge
from .loader import load_environment, load_packs
from .models import Applies, Environment, Status, Verdict
from .scan import scan

_LABEL = {
    Verdict.KNOWN: "Known — 알려진 문제입니다",
    Verdict.POSSIBLE: "Possible — 비슷한 레코드가 있습니다",
    Verdict.UNKNOWN: "Unknown — 걸리는 레코드가 없습니다",
    Verdict.INCOMPLETE: "판정 보류 — 판정에 필요한 정보가 없습니다",
}

EXIT_INCOMPLETE = 2
"""판정을 못 냈다는 뜻. 스크립트가 이걸 보고 다시 수집하게 합니다."""

EXIT_FINDING = 1
"""점검에서 걸리는 레코드가 있다는 뜻. 배포 전 게이트가 이걸 보고 막습니다."""

_APPLIES = {
    Applies.YES: "해당   ",
    Applies.CONDITIONAL: "조건부 ",
    Applies.UNCHECKED: "확인못함",
}


def cmd_judge(args: argparse.Namespace) -> int:
    records, masks = load_packs(Path(args.packs))
    env = load_environment(Path(args.env))
    result = judge(records, env, masks)

    print(_LABEL[result.verdict])
    print(f"레코드 {len(records)}건과 대조했습니다.")

    for e in result.evidence:
        axes = ", ".join(a.value for a in e.axes)
        print(f"\n  {e.record_id}   (판정 축: {axes})")
        for note in e.notes:
            print(f"    {note}")

    if result.problems:
        print("\n레코드나 도구를 고쳐야 합니다. 더 수집해도 풀리지 않습니다.")
        for why in result.problems:
            print(f"  - {why}")

    if result.verdict is Verdict.INCOMPLETE:
        print("\n아래를 받아야 판정할 수 있습니다.")
        for need in result.needs:
            print(f"  - {need}")
        print(f"\n{args.env}에 채워 넣고 다시 실행하세요.")
        return EXIT_INCOMPLETE

    return 0


def _scan_environment(args: argparse.Namespace) -> Environment:
    """점검은 버전만 보므로 env.yaml 없이 값만 줘도 됩니다.

    `--target nvidia-driver=535.129.03` — CI에서 올릴 버전을 미리 보는 쓰임입니다.
    """
    if args.env:
        return load_environment(Path(args.env))

    components: dict[str, str] = {}
    for item in args.target or []:
        name, sep, version = item.partition("=")
        if not sep or not name.strip() or not version.strip():
            raise SystemExit(f"--target은 이름=버전 형태여야 합니다: {item!r}")
        components[name.strip()] = version.strip()
    return Environment(components=components)


def cmd_scan(args: argparse.Namespace) -> int:
    if not args.env and not args.target:
        raise SystemExit("--env나 --target 중 하나는 있어야 합니다")

    records, _ = load_packs(Path(args.packs))
    env = _scan_environment(args)
    result = scan(records, env)

    where = env.resource.get("host.name") or env.resource.get("k8s.node.name")
    print(f"점검 — 레코드 {len(records)}건 중 {result.checked}건을 봤고 "
          f"{len(result.findings)}건이 걸립니다.")
    if where:
        print(f"대상: {where}")
    if (skipped := len(records) - result.checked) > 0:
        print(f"({skipped}건은 증상이 나야 알 수 있어 점검으로는 볼 수 없습니다. t2 judge로 봅니다.)")

    for f in result.findings:
        draft = " [초안]" if f.status is Status.DRAFT else ""
        print(f"\n  {_APPLIES[f.applies]}  {f.record_id}{draft}  {f.title}")
        for note in f.notes:
            if note not in f.needs:  # 못 본 것은 아래 "받아야 확인됩니다"로 한 번만 말합니다
                print(f"      {note}")
        if f.applies is Applies.CONDITIONAL:
            for line in f.watch:
                print(f"      증상이 나면 이 레코드입니다 — {line}")
        for need in f.needs:
            print(f"      받아야 확인됩니다 — {need}")
        if f.workaround and f.applies is not Applies.UNCHECKED:
            print(f"      조치: {f.workaround.strip().splitlines()[0]}")

    if result.problems:
        print("\n레코드나 도구를 고쳐야 합니다. 더 수집해도 풀리지 않습니다.")
        for why in result.problems:
            print(f"  - {why}")

    states = {f.applies for f in result.findings}
    if Applies.YES in states or Applies.CONDITIONAL in states:
        return EXIT_FINDING
    if Applies.UNCHECKED in states:
        return EXIT_INCOMPLETE
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="t2", description="Known Issue 대조")
    parser.add_argument("--version", action="version", version=f"t2 {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("judge", help="환경을 레코드와 대조해 판정합니다")
    p.add_argument("--env", required=True, help="t2 collect가 만든 env.yaml")
    p.add_argument("--packs", default="packs", help="팩 디렉터리 (기본: packs)")
    p.set_defaults(func=cmd_judge)

    p = sub.add_parser("scan", help="장애가 나기 전에 지금 걸리는 레코드를 봅니다")
    p.add_argument("--env", help="t2 collect가 만든 env.yaml")
    p.add_argument(
        "--target",
        action="append",
        metavar="이름=버전",
        help="env.yaml 없이 버전만 봅니다. 여러 번 줄 수 있습니다",
    )
    p.add_argument("--packs", default="packs", help="팩 디렉터리 (기본: packs)")
    p.set_defaults(func=cmd_scan)

    args = parser.parse_args(argv)
    return args.func(args)
