"""판정 경로에 LLM이 끼어들면 실패합니다.

발표에서 공개적으로 약속한 것입니다. "판정에는 LLM이 개입하지 않습니다."
사람이 지키는 약속은 언젠가 깨지므로 CI가 지킵니다.

판정 경로(judge, scan, loader, models)에서 시작해 t2 패키지 안을 따라 들어가며
금지된 모듈을 import하는 곳이 하나라도 있으면 실패합니다.
점검(scan)도 같은 약속을 받습니다. 매일 도는 쪽이라 더 그렇습니다.
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "t2"

# 판정 경로의 진입점
ENTRY = ["judge", "scan", "loader", "models"]

FORBIDDEN = {
    "openai",
    "anthropic",
    "requests",
    "httpx",
    "urllib",
    "urllib3",
    "http",
    "socket",
    "aiohttp",
    "langchain",
    "transformers",
    "sentence_transformers",
    "torch",
    # 11/10: t2 collect 가 생기면서 패키지 안에 명령을 돌리는 모듈이 들어왔습니다.
    # **판정은 아무것도 실행하면 안 됩니다.** 같은 env.yaml 이면 같은 답이어야
    # 하는데, 명령을 돌리는 순간 그게 깨집니다 — 장비 상태에 따라 답이 달라집니다.
    "subprocess",
    "os",
    "shutil",
}


def _imports(module: str) -> tuple[set[str], set[str]]:
    """(바깥 모듈, 같은 패키지 안의 모듈) 이름을 돌려줍니다."""
    tree = ast.parse((SRC / f"{module}.py").read_text(encoding="utf-8"))
    outside: set[str] = set()
    inside: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            outside.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # from .judge import ... — 같은 패키지
                if node.module:
                    inside.add(node.module.split(".")[0])
                inside.update(a.name for a in node.names if (SRC / f"{a.name}.py").exists())
            elif node.module:
                outside.add(node.module.split(".")[0])

    return outside, inside


def test_judging_path_does_not_import_llm_or_network() -> None:
    seen: set[str] = set()
    queue = list(ENTRY)
    offenders: list[str] = []

    while queue:
        module = queue.pop()
        if module in seen or not (SRC / f"{module}.py").exists():
            continue
        seen.add(module)

        outside, inside = _imports(module)
        offenders += [f"t2/{module}.py → {name}" for name in sorted(outside & FORBIDDEN)]
        queue += sorted(inside - seen)

    assert not offenders, "판정 경로가 금지된 모듈을 import합니다:\n  " + "\n  ".join(offenders)
