"""변환기 공통 — 레코드 ID 대장과 조치(workaround) 형식.

ID
  레코드 ID는 `팩접두사-숫자 4자리`입니다(LNX-1001, K8S-2017, GPU-1003).
  천의 자리가 출처 묶음(block)이고, 묶음마다 번호를 1부터 붙입니다. 어떤 원본 항목이 몇 번인지는
  ids.yaml(대장)에 적어 두고, **한 번 준 번호는 바꾸거나 다시 쓰지 않습니다** — scan --state 파일과
  보고서가 ID로 기억하기 때문입니다. 원본에서 사라진 항목도 대장에는 남겨 둡니다.
  예외: Xid 레코드(GPU-XID-079)는 Xid 번호가 곧 ID입니다.

조치(workaround)
  workarounds/*.yaml에는 작성·검증 근거를 구조로 보관하지만, 레코드에는 사용자가 바로
  실행할 핵심 확인·조치·복구 확인만 2~4줄로 싣습니다. 의미·영향·근거와 원문은
  workaround에 반복하지 않습니다.
"""

from __future__ import annotations

from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
IDS_FILE = HERE / "ids.yaml"
ACTIONS_FILE = HERE / "actions.yaml"
WORKAROUND_DIR = HERE / "workarounds"
FIRST_LINE_MAX = 60  # src/t2/cli.py _ACTION_WIDTH — 넘으면 잘려서 다른 조치와 섞입니다

BASIS = {
    "runbook": "prometheus-operator 공식 runbook을 번역·정리했습니다.",
    "runbook+docs": "prometheus-operator 공식 runbook에 Kubernetes·Linux 공식 문서의 절차를 더했습니다.",
    "related": "이 경보의 공식 runbook이 없어, 같은 원인을 다루는 경보의 runbook과 공식 문서로 작성했습니다.",
    "advisory": "Kubernetes 보안 공지(공식 CVE 피드의 이슈) 원문을 번역·정리했습니다.",
    "vendor": "NVIDIA 분류(NVSentinel·gpud·Xid 카탈로그)의 조치 코드에 공식 문서의 절차를 더했습니다.",
    "docs": "원본 규칙에 조치가 없어, 커널·도구 공식 문서를 근거로 T2가 작성했습니다.",
}


def _yaml():
    import yaml

    return yaml


def load_yaml(path: Path) -> dict:
    return _yaml().safe_load(path.read_text(encoding="utf-8")) or {}


# ── ID 대장 ────────────────────────────────────────────────────────────


class IdBook:
    """ids.yaml. 묶음(block) 'LNX-1' 안에서 원본 키 → 'LNX-1001'."""

    def __init__(self, path: Path = IDS_FILE) -> None:
        self.path = path
        doc = load_yaml(path)
        self.blocks: dict[str, str] = doc.get("blocks", {})
        self.ids: dict[str, dict[str, str]] = {b: dict(v or {}) for b, v in (doc.get("ids") or {}).items()}
        self.changed = False

    def get(self, block: str, key: str, assign: bool) -> str | None:
        if block not in self.blocks:
            raise SystemExit(f"ids.yaml에 없는 묶음입니다: {block}")
        book = self.ids.setdefault(block, {})
        if key in book:
            return book[key]
        if not assign:
            return None
        prefix, thousand = block.rsplit("-", 1)
        used = [int(v.rsplit("-", 1)[1]) for v in book.values()]
        number = max(used, default=int(thousand) * 1000) + 1
        if number >= (int(thousand) + 1) * 1000:
            raise SystemExit(f"{block} 묶음의 번호가 다 찼습니다")
        book[key] = f"{prefix}-{number}"
        self.changed = True
        return book[key]

    def save(self) -> None:
        if not self.changed:
            return
        yaml = _yaml()
        head = self.path.read_text(encoding="utf-8").split("\nblocks:", 1)[0]
        body = yaml.safe_dump(
            {
                "blocks": self.blocks,
                "ids": {b: dict(sorted(v.items(), key=lambda kv: kv[1])) for b, v in sorted(self.ids.items())},
            },
            allow_unicode=True,
            sort_keys=False,
            width=200,
        )
        self.path.write_text(head + "\n" + body, encoding="utf-8")
        self.changed = False


def ids_for(block: str, keys: list[str], check: bool) -> tuple[dict[str, str], list[str]]:
    """keys 각각의 ID. check면 새 번호를 주지 않고, 대장에 없는 키를 문제로 돌려줍니다."""
    book = IdBook()
    out, problems = {}, []
    for key in keys:  # 처음 번호를 줄 때는 받은 순서대로 줍니다
        rid = book.get(block, key, assign=not check)
        if rid is None:
            problems.append(f"{block}/{key}: ids.yaml에 번호가 없습니다 (변환기를 check 없이 돌리세요)")
        else:
            out[key] = rid
    book.save()
    return out, problems


def remove_stale(folder: Path, mark: str, wanted: set[Path], check: bool) -> list[str]:
    """이 변환기가 만든 파일(첫 줄이 mark) 중 이번에 만들지 않은 것. check면 문제로, 아니면 지웁니다."""
    problems = []
    for f in sorted(folder.glob("*.yaml")):
        if f in wanted:
            continue
        if f.read_text(encoding="utf-8").startswith(mark):
            if check:
                problems.append(f"{f.name}: 원본에 없는 레코드")
            else:
                f.unlink()
    return problems


# ── 조치 ───────────────────────────────────────────────────────────────


def action_codes() -> dict[str, str]:
    return load_yaml(ACTIONS_FILE)["codes"]


def load_workarounds(name: str) -> dict[str, dict]:
    return load_yaml(WORKAROUND_DIR / f"{name}.yaml")


def first_line(entry: dict) -> str:
    return entry["now"].strip()


def check_workaround(key: str, entry: dict | None, codes: dict[str, str] | None = None) -> list[str]:
    if entry is None:
        return [f"{key}: 조치가 없습니다 — workarounds에 추가하세요"]
    codes = codes if codes is not None else action_codes()
    wrong = []
    for field in ("action", "now", "meaning", "check", "steps", "basis"):
        if not entry.get(field):
            wrong.append(f"{key}: {field}가 비어 있습니다")
    if wrong:
        return wrong
    if entry["action"] not in codes:
        wrong.append(f"{key}: 모르는 조치 코드 {entry['action']} — actions.yaml에 있는 것만 씁니다")
    if len(first_line(entry)) > FIRST_LINE_MAX:
        wrong.append(f"{key}: 첫 줄이 {FIRST_LINE_MAX}자를 넘습니다 ({len(first_line(entry))}자)")
    if entry["basis"] not in BASIS:
        wrong.append(f"{key}: 모르는 근거 {entry['basis']!r}")
    for field in ("check", "steps"):
        if not isinstance(entry[field], list) or not all(isinstance(x, str) and x.strip() for x in entry[field]):
            wrong.append(f"{key}: {field}는 비어 있지 않은 문장 목록이어야 합니다")
    text = " ".join([entry["now"], entry["meaning"], *entry["check"], *entry["steps"]])
    if "TODO" in text or "\n\n" in text:
        wrong.append(f"{key}: TODO나 빈 줄이 있습니다")
    return wrong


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

    lines = [first_line(entry), checks[0], " ".join(steps)]
    if recovery:
        lines.append(recovery)
    return lines


def workaround_block(entry: dict) -> list[str]:
    """레코드 YAML에 넣을 `workaround: |` 블록."""
    return ["workaround: |", *[f"  {line}" if line else "" for line in render_workaround(entry)]]
