"""공식 Kubernetes GPU 소스의 고정 메시지 → packs/kube-gpu/issues/KGPU-*.yaml.

    python tools/import/kube_gpu.py
    python tools/import/kube_gpu.py --check
"""

from __future__ import annotations

import argparse
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "kube_gpu_rules.yaml"
OUT_DIR = HERE.parents[1] / "packs" / "kube-gpu" / "issues"
MARK = "# 자동 생성 — tools/import/kube_gpu.py. 직접 고치지 말고 kube_gpu_rules.yaml을 고친 뒤 다시 돌리세요."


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
        raise SystemExit("kube_gpu_rules.yaml의 records가 비어 있습니다")
    normalized = []
    for entry in entries:
        item = dict(entry)
        item.pop("known_when", None)
        normalized.append(item)
    return normalized


def render(entry: dict) -> str:
    body = yaml.dump(
        entry,
        Dumper=_LiteralDumper,
        allow_unicode=True,
        sort_keys=False,
        width=200,
    )
    return f"{MARK}\n{body}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--out", default=str(OUT_DIR))
    args = parser.parse_args(argv)

    entries = load_entries()
    ids = [str(entry.get("id")) for entry in entries]
    if len(ids) != len(set(ids)):
        raise SystemExit("kube_gpu_rules.yaml에 중복 ID가 있습니다")

    out = Path(args.out)
    wanted = {out / f"{entry['id']}.yaml" for entry in entries}
    problems: list[str] = []
    for entry in entries:
        path = out / f"{entry['id']}.yaml"
        if args.check:
            if not path.is_file():
                problems.append(f"{path.name}: 없음")
                continue
            actual = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            if actual != entry:
                problems.append(f"{path.name}: 구조화 원본과 다릅니다")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(render(entry), encoding="utf-8")

    for path in sorted(out.glob("KGPU-*.yaml")):
        if path in wanted or not path.read_text(encoding="utf-8").startswith(MARK):
            continue
        if args.check:
            problems.append(f"{path.name}: 원본 목록에 없는 레코드")
        else:
            path.unlink()

    if problems:
        print("\n".join(problems))
        return 1
    print(f"Kubernetes GPU 규칙 {len(entries)}건 {'확인' if args.check else '생성'} 완료")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
