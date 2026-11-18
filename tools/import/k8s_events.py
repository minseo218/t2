"""구조화된 Kubernetes Event 목록 → 도메인별 Pack의 K8S-4xxx.yaml.

이 목록은 로그 문자열을 추측해 만드는 것이 아니라 Kubernetes 소스에서 확인한 Event
reason과 운영 절차를 `k8s_events.yaml`에 고정해 둔 것입니다. 레코드의 workaround에는
요약·핵심 확인·핵심 조치·복구 확인만 2~4줄로 출력합니다.

    python tools/import/k8s_events.py
    python tools/import/k8s_events.py --check
"""

from __future__ import annotations

import argparse
import copy
from pathlib import Path

import yaml

from common import render_workaround

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "k8s_events.yaml"
PACKS_DIR = HERE.parents[1] / "packs"
DEFAULT_PACK = "kubernetes"
ALLOWED_PACKS = {"kubernetes", "kube-gpu"}
MARK = "# 자동 생성 — tools/import/k8s_events.py. 직접 고치지 말고 k8s_events.yaml을 고친 뒤 다시 돌리세요."


class _LiteralDumper(yaml.SafeDumper):
    pass


def _string(dumper: yaml.SafeDumper, value: str):
    style = "|" if "\n" in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_LiteralDumper.add_representer(str, _string)


def load_entries() -> list[dict]:
    raw = yaml.safe_load(SOURCE.read_text(encoding="utf-8")) or {}
    entries = raw.get("records")
    if not isinstance(entries, list) or not entries:
        raise SystemExit("k8s_events.yaml의 records가 비어 있습니다")
    return entries


def materialize(entry: dict) -> dict:
    record = copy.deepcopy(entry)
    record.pop("pack", None)
    record.pop("known_when", None)
    spec = record.pop("workaround_spec", None)
    if not isinstance(spec, dict):
        raise ValueError(f"{record.get('id')}: workaround_spec이 없습니다")
    lines = render_workaround(spec)
    text = "\n".join(lines)
    if not 2 <= len(lines) <= 4 or len(text) > 500:
        raise ValueError(f"{record.get('id')}: workaround는 2~4줄·500자 이하여야 합니다")
    record["workaround"] = text + "\n"
    return record


def render(entry: dict) -> str:
    body = yaml.dump(
        materialize(entry),
        Dumper=_LiteralDumper,
        allow_unicode=True,
        sort_keys=False,
        width=200,
    )
    return f"{MARK}\n{body}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="현재 레코드가 구조화 원본과 같은지 검사")
    parser.add_argument(
        "--packs",
        default=str(PACKS_DIR),
        help="Pack 루트 디렉터리(기본: packs)",
    )
    parser.add_argument(
        "--out",
        help="하위 호환용: kubernetes Pack만 검사·생성할 issues 디렉터리",
    )
    args = parser.parse_args(argv)

    entries = load_entries()
    ids = [entry.get("id") for entry in entries]
    if len(ids) != len(set(ids)):
        raise SystemExit("k8s_events.yaml에 중복 ID가 있습니다")

    invalid = sorted({str(entry.get("pack", DEFAULT_PACK)) for entry in entries} - ALLOWED_PACKS)
    if invalid:
        raise SystemExit(f"지원하지 않는 Pack: {', '.join(invalid)}")

    if args.out:
        outputs = {DEFAULT_PACK: Path(args.out)}
    else:
        outputs = {name: Path(args.packs) / name / "issues" for name in ALLOWED_PACKS}

    routed = {
        name: [entry for entry in entries if str(entry.get("pack", DEFAULT_PACK)) == name]
        for name in outputs
    }
    problems: list[str] = []
    checked = 0
    for name, out in outputs.items():
        pack_entries = routed[name]
        checked += len(pack_entries)
        wanted = {out / f"{entry['id']}.yaml" for entry in pack_entries}
        for entry in pack_entries:
            path = out / f"{entry['id']}.yaml"
            expected = materialize(entry)
            if args.check:
                if not path.is_file():
                    problems.append(f"{name}/{path.name}: 없음")
                    continue
                actual = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                if actual != expected:
                    problems.append(f"{name}/{path.name}: 구조화 원본과 다릅니다")
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(render(entry), encoding="utf-8")

        for path in sorted(out.glob("K8S-4*.yaml")):
            if path in wanted or not path.read_text(encoding="utf-8").startswith(MARK):
                continue
            if args.check:
                problems.append(f"{name}/{path.name}: 원본 목록에 없는 레코드")
            else:
                path.unlink()

    if problems:
        print("\n".join(problems))
        return 1
    print(f"Kubernetes Event {checked}건 {'확인' if args.check else '생성'} 완료")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
