"""t2 명령어."""

from __future__ import annotations

import argparse
from pathlib import Path

from . import __version__
from .judge import judge
from .loader import load_environment, load_packs
from .models import Verdict, VersionMatch

_LABEL = {
    Verdict.KNOWN: "Known — 알려진 문제입니다",
    Verdict.POSSIBLE: "Possible — 비슷한 레코드가 있습니다",
    Verdict.UNKNOWN: "Unknown — 걸리는 레코드가 없습니다",
}

_VERSION_LABEL = {
    VersionMatch.AFFECTED: "영향 범위 안",
    VersionMatch.NOT_AFFECTED: "영향 범위 밖",
    VersionMatch.UNKNOWN: "확인하지 못함",
}


def cmd_judge(args: argparse.Namespace) -> int:
    records = load_packs(Path(args.packs))
    env = load_environment(Path(args.env))
    result = judge(records, env)

    print(_LABEL[result.verdict])
    print(f"레코드 {len(records)}건과 대조했습니다.")
    for e in result.evidence:
        print(f"\n  {e.record_id}")
        for hit in e.signature_hits:
            print(f"    시그니처 일치: {hit}")
        if not e.signature_hits:
            print("    시그니처 일치: 없음")
        print(f"    버전: {_VERSION_LABEL[e.version]}")
        for note in e.version_notes:
            print(f"      {note}")

    if result.warnings:
        print("\n버전을 확인하지 못해 판정이 더 올라가지 못했습니다.")
        print("수집을 고치면 결과가 달라질 수 있습니다.")
        for w in result.warnings:
            print(f"  - {w}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="t2", description="Known Issue 대조")
    parser.add_argument("--version", action="version", version=f"t2 {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("judge", help="환경을 레코드와 대조해 판정합니다")
    p.add_argument("--env", required=True, help="t2 collect가 만든 env.yaml")
    p.add_argument("--packs", default="packs", help="팩 디렉터리 (기본: packs)")
    p.set_defaults(func=cmd_judge)

    args = parser.parse_args(argv)
    return args.func(args)
