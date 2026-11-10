"""장애 난 서버에서 **자료를 떠옵니다.** `env.yaml` 을 만드는 쪽입니다.

판정도 점검도 `env.yaml` 이 있어야 돕니다. 그런데 그걸 손으로 써야 했습니다 —
드라이버 버전을 치고, dmesg 를 붙여 넣고, 시각을 적고. **장애 한가운데서 아무도
그걸 안 합니다.** 팩은 무엇을 뜰지 이미 `components.yaml` 에 적어 두었는데,
그걸 읽어서 돌리는 코드가 없었습니다.

**무엇을 뜰지는 팩이 정합니다.** 수집기는 "팩이 적어 둔 명령을 돌리고 받은 것을
적는다"까지만 압니다. 분야를 모릅니다.

세 가지를 지킵니다.

- **없는 명령은 실패가 아닙니다.** `dcgmi` 가 안 깔린 서버는 흔합니다. 못 뜬 것은
  이유와 같이 적고 나머지를 계속 뜹니다. 하나 없다고 전부 포기하면 쓸 수 없습니다.
- **버전 칸에 산문을 넣지 않습니다.** `nvcc --version` 은 네 줄을 뱉습니다. 그걸
  그대로 버전이라고 적으면 버전 대조가 조용히 어긋납니다. 어디를 읽을지 팩이
  `version_re` 로 말해야 하고, 안 맞으면 **못 읽었다고 적습니다.**
- **소스마다 언제 떴는지 따로 적습니다.** 묵은 데이터를 "모른다"로 다루는 판단이
  거기 걸려 있습니다(`docs/judging.md` §4-1).

네트워크는 안 씁니다. 판정 경로도 아닙니다.
"""

from __future__ import annotations

import re
import subprocess  # noqa: S404 — 팩이 적어 둔 명령을 그대로 돌립니다. 셸은 안 씁니다
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import yaml

TIMEOUT = 30
"""한 명령이 이보다 오래 걸리면 끊습니다. 멈춘 `dcgmi` 하나가 수집 전체를
잡아먹으면, 장애 때 아무것도 못 뜹니다."""

_PLAIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+:~-]*$")
"""버전으로 받아 줄 모양. 공백이 들어간 산문은 버전이 아닙니다."""


@dataclass(frozen=True)
class Missed:
    """못 뜬 것 하나. **무엇을, 왜.**"""

    what: str
    why: str


@dataclass
class Taken:
    """떠온 것. 그대로 `env.yaml` 이 됩니다."""

    components: dict[str, str] = field(default_factory=dict)
    hardware: dict[str, str] = field(default_factory=dict)
    observations: list[dict] = field(default_factory=list)
    metrics: list[dict] = field(default_factory=list)
    missed: list[Missed] = field(default_factory=list)


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _short(text: str, room: int = 90) -> str:
    """첫 줄만, 짧게. 이유 한 줄이 화면을 덮으면 **다른 이유가 안 읽힙니다.**

    kubectl 은 한 줄에 URL 과 스택을 다 싣습니다. 그걸 그대로 흘리면 못 뜬 것
    14개 중 하나만 보입니다.
    """
    first = " ".join(text.strip().split("\n")[0].split())
    return first[: room - 1] + "…" if len(first) > room else first


def run(argv: list[str], timeout: int = TIMEOUT) -> tuple[str | None, str]:
    """명령 하나. (출력, 못 한 이유). 둘 중 하나는 비어 있습니다.

    셸을 안 씁니다 — 팩이 적어 둔 것이 그대로 argv 입니다.
    """
    try:
        done = subprocess.run(  # noqa: S603 — 셸 없음, 인자는 팩이 적은 그대로
            argv, capture_output=True, text=True, timeout=timeout, check=False
        )
    except FileNotFoundError:
        # 이름 뒤에 조사를 붙이지 않습니다. `nvidia-smi 가`, `python 가` 처럼
        # 틀린 말이 나옵니다 — 명령 이름은 받침을 알 수 없습니다.
        return None, f"명령이 없습니다 — {argv[0]}"
    except PermissionError:
        return None, f"실행 권한이 없습니다 — {argv[0]}"
    except subprocess.TimeoutExpired:
        return None, f"{timeout}초 안에 안 끝났습니다 — {argv[0]}"
    except OSError as why:
        return None, _short(str(why))

    if done.returncode != 0:
        said = _short(done.stderr or done.stdout or "")
        return None, f"코드 {done.returncode}{f' — {said}' if said else ''}"
    return done.stdout, ""


def version_from(text: str, pattern: str | None) -> tuple[str | None, str]:
    """출력에서 버전만. (버전, 못 읽은 이유)

    팩이 `version_re` 를 주면 그걸로 뽑습니다. 안 주면 **한 줄짜리 짧은 값일
    때만** 받습니다. `nvcc --version` 처럼 네 줄을 뱉는 것을 통째로 버전이라
    적으면, 버전 대조가 영영 어긋난 채 조용히 돕니다.
    """
    clean = text.strip()
    if pattern:
        hit = re.search(pattern, clean)
        if not hit:
            return None, f"출력에서 못 찾았습니다 — {pattern!r}"
        return (hit.group(1) if hit.groups() else hit.group(0)), ""

    first = clean.split("\n")[0].strip()
    if not first:
        return None, "아무것도 안 나왔습니다"
    if not _PLAIN.match(first):
        return None, f"버전 같지 않습니다: {first[:60]!r} (version_re 가 필요합니다)"
    return first, ""


def _declared(pack_dir: Path) -> dict:
    path = pack_dir / "components.yaml"
    if not path.is_file():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def metrics_from(packs: list[Path], text: str, source: str, at: str | None = None) -> list[dict]:
    """모니터링이 내놓은 지표 글을 샘플로. **팩이 적어 둔 이름만** 담습니다.

    dcgm-exporter 는 지표를 수백 개 내놓고 카드마다 한 줄씩이라, 다 담으면
    env.yaml 이 수천 줄이 됩니다. 판정에 쓰는 것만 담습니다.
    """
    from .prom import declared, samples

    keep: set[str] = set()
    for pack in packs:
        keep |= declared(_declared(pack)).get(source, set())

    got = samples(text, source, at or now(), keep or None)
    return [
        {"source": s.source, "name": s.name, "value": s.value, "at": s.at, "entity": s.entity}
        for s in got
    ]


def collect(packs: list[Path], runner=run) -> Taken:
    """팩들이 적어 둔 것을 전부 떠옵니다.

    팩이 여럿이면 같은 소스를 두 번 뜨지 않습니다 — nvidia-gpu 와 linux 가 둘 다
    dmesg 를 적어 두는데, 두 번 뜨면 같은 줄이 두 벌 들어가 **반복 조건(`times`)이
    두 배로 세집니다.**
    """
    taken = Taken()
    seen_cmd: set[tuple[str, tuple[str, ...]]] = set()
    _ran: dict[tuple[str, ...], tuple[str | None, str | None]] = {}

    for pack in packs:
        raw = _declared(pack)

        for one in raw.get("components", []):
            name, argv = one.get("name"), one.get("version_cmd")
            if not name or not argv or name in taken.components:
                continue
            out, why = runner(list(argv))
            if out is None:
                taken.missed.append(Missed(f"{name} 버전", why))
                continue
            got, unread = version_from(out, one.get("version_re"))
            if got is None:
                taken.missed.append(Missed(f"{name} 버전", unread))
                continue
            taken.components[name] = got

        for one in raw.get("hardware", []):
            name, argv = one.get("name"), one.get("cmd")
            if not name or not argv or name in taken.hardware:
                continue
            out, why = runner(list(argv))
            if out is None:
                taken.missed.append(Missed(f"{name} 모델", why))
                continue
            # 카드가 여러 장이면 줄이 여럿입니다. 모델이 같으면 한 번만 적습니다.
            lines = sorted({ln.strip() for ln in out.splitlines() if ln.strip()})
            if lines:
                taken.hardware[name] = ", ".join(lines)

        for one in raw.get("observations", []):
            source, argv = one.get("source"), one.get("cmd")
            if not source or not argv:
                continue
            if (source, tuple(argv)) in seen_cmd:
                continue
            seen_cmd.add((source, tuple(argv)))
            if any(o["source"] == source for o in taken.observations):
                continue  # 다른 팩이 같은 소스를 이미 떴습니다

            at = now()
            out, why = _ran.get(tuple(argv), (None, None))[0], None
            if tuple(argv) in _ran:
                out, why = _ran[tuple(argv)]
            else:
                out, why = runner(list(argv))
                _ran[tuple(argv)] = (out, why)

            # 첫 명령이 막히면 팩이 적어 둔 대안을 씁니다. `dmesg` 는
            # `dmesg_restrict=1` 인 호스트에서 CAP_SYSLOG 없이는 막히는데,
            # **같은 커널 줄이 다른 명령으로도 나옵니다.** 그걸 못 쓰면 그
            # 호스트에서는 Xid 레코드가 통째로 죽습니다.
            used = list(argv)
            if out is None:
                for other in one.get("instead", []):
                    again, why2 = runner(list(other))
                    if again is not None:
                        out, used, why = again, list(other), None
                        taken.missed.append(
                            Missed(f"{source} 로그", f"{argv[0]} 대신 {other[0]} 로 떴습니다")
                        )
                        break
                    why = why2 or why

            if out is None:
                taken.missed.append(Missed(f"{source} 로그", why or "못 떴습니다"))
                continue
            taken.observations.append({"source": source, "at": at, "text": out})

    return taken


def as_yaml(taken: Taken, resource: dict[str, str] | None = None) -> str:
    """`env.yaml` 한 장. judge 와 scan 이 그대로 먹습니다."""
    body: dict = {"collected_at": now()}
    if resource:
        body["resource"] = resource
    if taken.components:
        body["components"] = taken.components
    if taken.hardware:
        body["hardware"] = taken.hardware
    if taken.observations:
        body["observations"] = taken.observations
    if taken.metrics:
        body["metrics"] = taken.metrics

    head = (
        "# t2 collect 가 떴습니다. 팩의 components.yaml 이 무엇을 뜰지 정합니다.\n"
        "# 지표는 우리가 긁은 게 아니라 모니터링이 내놓은 것을 받아 읽은 것입니다\n"
        "# (--metrics). 값 뒤에 시각이 없어서 `at` 은 **읽은 때**입니다.\n"
    )
    if taken.missed:
        head += "#\n# 못 뜬 것:\n"
        head += "".join(f"#   {m.what}: {m.why}\n" for m in taken.missed)
    return head + yaml.safe_dump(body, allow_unicode=True, sort_keys=False, width=100)
