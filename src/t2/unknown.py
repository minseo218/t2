"""Unknown 거르기. 어느 레코드에도 안 걸린 줄 가운데 **장애로 볼 줄**을 가립니다.

지금까지 서버의 Unknown 은 "안 걸린 줄 전부" 였습니다. 평소 줄과 팩에 없는 새 장애가
한 통에 섞여 같이 버려졌습니다. 12/20 t2-server 에서 dmesg 271줄 중 242줄이
흔적 없이 사라졌고, 그 안에 장애가 있었는지는 아무도 모릅니다.

세 겹으로 가릅니다. 셋 다 결정적이고 LLM 이 없습니다.

    ① 등급     보낸 쪽이 스스로 붙인 등급. journald PRIORITY, OTLP severity,
               printk 머리 `<3>`, 줄 안에 찍힌 `ERROR`. T2 가 짐작하지 않습니다
               등급이 낮거나 없어도 **실패라고 적힌 줄**은 남깁니다(`wording`).
               커널이 장애를 INFO 로 찍기도 합니다. 낱말은 팩이 정합니다
    ② 가족     이름은 팩이 아는데 그 번호의 레코드가 없는 줄. `Xid (...): 999`.
               장애인 건 확실하고 팩에 없을 뿐입니다
    ③ 기준선   이 호스트에서 늘 나던 모양이면 "평소에도 나는 오류" 로 뺍니다.
               기록이 있어야 하므로 서버(`server/store.py`)가 셉니다

①·② 어느 신호도 없는 줄은 지금처럼 지나갑니다 — 원문도 모양도 안 남습니다.
신호가 있는 줄도 **원문은 안 남깁니다.** 가린 모양(`shape_of`)만 남깁니다.

무엇이 장애의 모양인지는 **팩이 말합니다**(components.yaml 의 `unknown`). 엔진은
분야를 모릅니다. 근거는 그 팩의 grounds.yaml 에 적고 `t2 verify --online` 이 봅니다.

    unknown:
      dmesg:
        level: err                     # ① 이 등급보다 나쁘면 (기본 err)
        families:                      # ②
          - name: Xid
            pattern: '\\bXid \\(<PCI_ADDR>\\): (?P<code>\\d+)\\b'
            example: 'NVRM: Xid (PCI:0000:3b:00.0): 999, pid=0, name=<unknown>, ...'
        wording:                       # ① 등급이 못 잡은 줄
          pattern: '(?i)\\b(?:failed|out of memory)\\b'
          unless: '(?i)\\bno errors?\\b'       # 이 글자를 지우고 나서 봅니다
          examples: ['NVRM: GPU 0000:01:00.0: RmInitAdapter failed! (0x62:0x25:2015)']
          normal: ['EXT4-fs (sda1): mounted filesystem, no errors']
      pod_log:
        level_from: '(?P<level>ERROR|WARNING|INFO|DEBUG|CRITICAL) \\d{2}-\\d{2} '
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .redact import redact

# ── ① 등급 ────────────────────────────────────────────────────────────

LEVELS = ("emerg", "alert", "crit", "err", "warning", "notice", "info", "debug")
"""syslog 등급(RFC 5424). 숫자가 작을수록 나쁩니다. 받는 길마다 말이 달라서 이 하나로 모읍니다."""

_WORDS = {
    "emerg": 0, "emergency": 0, "panic": 0,
    "alert": 1,
    "crit": 2, "critical": 2, "fatal": 2,
    "err": 3, "error": 3,
    "warn": 4, "warning": 4,
    "notice": 5,
    "info": 6, "informational": 6,
    "debug": 7, "trace": 7,
}

DEFAULT_THRESHOLD = 3
"""팩이 안 정한 소스의 문턱. **err 보다 나쁘면** 오류로 봅니다.

보낸 쪽이 스스로 error 라고 적은 줄이라 분야를 몰라도 됩니다. warning 까지 넣으면
커널이 평소에 찍는 경고가 전부 들어옵니다. 소스마다 다르면 팩이 `level` 로 바꿉니다.
"""


def level_of(value) -> int | None:
    """받은 등급 하나를 syslog 숫자로. 못 읽으면 None — **지어내지 않습니다.**

    `3`, `"3"`, `"err"`, `"ERROR"`, `"Warning"` 을 읽습니다. journald 의 PRIORITY 는
    숫자 글자로, OTel 의 severityText 와 파이썬 로그는 낱말로 옵니다.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 <= value <= 7 else None
    text = str(value).strip().lower()
    if text.isdigit():
        number = int(text)
        return number if 0 <= number <= 7 else None
    return _WORDS.get(text)


def otel_level(number) -> int | None:
    """OTLP 의 severityNumber(1~24) 를 syslog 숫자로.

    OTel 로그 데이터 모델의 구간 그대로입니다 — 1~4 TRACE, 5~8 DEBUG, 9~12 INFO,
    13~16 WARN, 17~20 ERROR, 21~24 FATAL. 0 은 "안 적음" 이라 None 입니다.
    """
    try:
        n = int(number)
    except (TypeError, ValueError):
        return None
    if n >= 21:
        return 2 if n <= 24 else None
    if n >= 17:
        return 3
    if n >= 13:
        return 4
    if n >= 9:
        return 6
    if n >= 1:
        return 7
    return None


_PRINTK = re.compile(r"^<([0-7])>")


def printk_level(line: str) -> int | None:
    """printk 원문의 머리 `<3>`. `dmesg -r` 이나 /dev/kmsg 를 그대로 흘린 줄에 붙어 옵니다."""
    hit = _PRINTK.match(line)
    return int(hit.group(1)) if hit else None


def level_name(level: int | None) -> str:
    return LEVELS[level] if level is not None and 0 <= level < len(LEVELS) else ""


# ── 팩 선언 ───────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Family:
    """② 이름은 아는데 번호 레코드가 없는 줄의 모양.

    `pattern` 은 **가린 줄**(normalize 뒤)에 거는 정규식입니다. 레코드 시그니처처럼
    `<PCI_ADDR>` 같은 자리표시자를 씁니다. 이름 붙은 묶음 `code` 가 있으면 그 값으로
    모양을 가릅니다 — Xid 999 와 Xid 1000 은 다른 미분류입니다.
    """

    name: str
    source: str
    pattern: str
    example: str = ""
    pack: str = ""

    def hit(self, here: str) -> re.Match[str] | None:
        return _compiled(self.pattern).search(here)


@dataclass(frozen=True)
class Wording:
    """등급이 못 잡은 줄에서 **실패라고 적힌 것**을 고르는 낱말.

    보낸 쪽 등급만 믿으면 놓치는 장애가 있습니다. thin pool 이 가득 찬 것을 커널은
    INFO 로 찍고, NVIDIA 드라이버는 등급 없이 찍어서 커널 기본값(warning)이 붙습니다
    (12/29, 실험 5건 중 2건을 이렇게 놓쳤습니다).

    낱말은 등급보다 약한 신호입니다. 그래서 갈래를 따로 두고 화면에서 뒤에 세웁니다.
    `unless` 는 평소 줄에 나오는 글자(`errors=remount-ro`)입니다. 그 글자만 지우고 나서
    `pattern` 을 봅니다. 줄을 통째로 버리면 진짜 오류까지 같이 버려집니다.
    """

    pattern: str
    unless: str | None = None
    examples: tuple[str, ...] = ()
    normal: tuple[str, ...] = ()
    pack: str = ""

    def hit(self, here: str) -> bool:
        if self.unless:
            here = _compiled(self.unless).sub("", here)
        return _compiled(self.pattern).search(here) is not None


@dataclass(frozen=True)
class Gate:
    """소스 하나의 거르기 기준. 팩 여럿이 같은 소스를 말하면 합칩니다."""

    source: str
    threshold: int = DEFAULT_THRESHOLD
    families: tuple[Family, ...] = ()
    level_from: str | None = None
    """줄 안에 찍힌 등급을 읽는 정규식. 이름 붙은 묶음 `level` 이 등급 낱말입니다."""
    wordings: tuple[Wording, ...] = ()

    def read_level(self, line: str) -> int | None:
        if not self.level_from:
            return None
        hit = _compiled(self.level_from).search(line)
        return level_of(hit.group("level")) if hit else None


_CACHE: dict[str, re.Pattern[str]] = {}


def _compiled(pattern: str) -> re.Pattern[str]:
    if pattern not in _CACHE:
        _CACHE[pattern] = re.compile(pattern)
    return _CACHE[pattern]


def gates_from(raw: dict | None, pack: str = "") -> dict[str, Gate]:
    """components.yaml 의 `unknown` 한 덩어리를 읽습니다. 틀린 선언은 **여기서 터집니다.**

    조용히 건너뛰면 가족이 하나도 안 걸리는데 화면은 멀쩡해 보입니다. CI 가
    `t2 kb validate` 로 이걸 부르므로 머지 전에 잡힙니다.
    """
    out: dict[str, Gate] = {}
    for source, body in (raw or {}).items():
        body = body or {}
        if not isinstance(body, dict):
            raise ValueError(f"unknown.{source}: 사전이어야 합니다")
        extra = set(body) - {"level", "families", "level_from", "wording"}
        if extra:
            raise ValueError(f"unknown.{source}: 모르는 칸 {sorted(extra)}")
        threshold = DEFAULT_THRESHOLD
        if "level" in body:
            threshold = level_of(body["level"])
            if threshold is None:
                raise ValueError(f"unknown.{source}.level: 등급 이름이 아닙니다 ({body['level']!r})")
        level_from = body.get("level_from")
        if level_from is not None:
            compiled = re.compile(level_from)
            if "level" not in compiled.groupindex:
                raise ValueError(f"unknown.{source}.level_from: 이름 붙은 묶음 level 이 없습니다")
        families: list[Family] = []
        for one in body.get("families") or []:
            if not isinstance(one, dict) or not one.get("name") or not one.get("pattern"):
                raise ValueError(f"unknown.{source}.families: name 과 pattern 이 있어야 합니다")
            extra = set(one) - {"name", "pattern", "example"}
            if extra:
                raise ValueError(f"unknown.{source}.families.{one['name']}: 모르는 칸 {sorted(extra)}")
            re.compile(one["pattern"])
            if not one.get("example"):
                raise ValueError(
                    f"unknown.{source}.families.{one['name']}: example 이 없습니다 — CI 가 이 줄로 걸리는지 봅니다"
                )
            families.append(Family(name=str(one["name"]), source=source, pattern=one["pattern"],
                                   example=str(one["example"]), pack=pack))
        wordings = (_wording(source, body["wording"], pack),) if "wording" in body else ()
        out[source] = Gate(source=source, threshold=threshold, families=tuple(families),
                           level_from=level_from, wordings=wordings)
    return out


def _wording(source: str, raw, pack: str) -> Wording:
    where = f"unknown.{source}.wording"
    if not isinstance(raw, dict) or not raw.get("pattern"):
        raise ValueError(f"{where}: pattern 이 있어야 합니다")
    extra = set(raw) - {"pattern", "unless", "examples", "normal"}
    if extra:
        raise ValueError(f"{where}: 모르는 칸 {sorted(extra)}")
    if not raw.get("examples") or not raw.get("normal"):
        raise ValueError(f"{where}: examples(남길 줄)와 normal(지나갈 줄)이 다 있어야 합니다")
    out = Wording(pattern=raw["pattern"], unless=raw.get("unless"), pack=pack,
                  examples=tuple(map(str, raw["examples"])), normal=tuple(map(str, raw["normal"])))
    for line in out.examples:
        if not out.hit(line):
            raise ValueError(f"{where}: examples 인데 안 걸립니다 — {line!r}")
    for line in out.normal:
        if out.hit(line):
            raise ValueError(f"{where}: normal 인데 걸립니다 — {line!r}")
    return out


def merge(into: dict[str, Gate], more: dict[str, Gate]) -> dict[str, Gate]:
    """팩마다 읽은 것을 합칩니다. linux 와 nvidia-gpu 가 둘 다 dmesg 를 말합니다.

    가족은 이어 붙입니다(팩 이름 순서). 문턱은 **더 너그러운 쪽**(숫자가 큰 쪽)을
    씁니다 — 한 팩이 warning 까지 보겠다고 했는데 다른 팩 때문에 안 보이면 안 됩니다.
    """
    out = dict(into)
    for source, gate in more.items():
        had = out.get(source)
        if had is None:
            out[source] = gate
            continue
        out[source] = Gate(
            source=source,
            threshold=max(had.threshold, gate.threshold),
            families=had.families + gate.families,
            level_from=had.level_from or gate.level_from,
            wordings=had.wordings + gate.wordings,
        )
    return out


def load_gates(packs_dir: Path) -> dict[str, Gate]:
    """packs/ 아래 팩의 `unknown` 을 전부 읽어 합칩니다."""
    out: dict[str, Gate] = {}
    for pack in sorted(Path(packs_dir).iterdir()):
        path = pack / "components.yaml"
        if not path.is_file():
            continue
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        out = merge(out, gates_from(raw.get("unknown"), pack.name))
    return out


# ── 거르기 ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Caught:
    """미분류로 남길 줄 하나. **원문은 없습니다.**"""

    kind: str
    """family(②) · level(①) · wording(① 등급은 낮거나 없는데 실패라고 적힌 줄)."""
    shape: str
    family: str = ""
    code: str = ""
    level: int | None = None


KEPT = frozenset({"family", "level", "wording"})
"""미분류로 남긴 갈래. 넘쳐서 세기만 한 것(overflow)은 여기 없습니다."""


def sort_out(
    gate: Gate | None,
    source: str,
    line: str,
    here: str,
    level: int | None = None,
    known: list[str] | tuple[str, ...] = (),
) -> Caught | None:
    """안 걸린 줄 하나를 가릅니다. 오류 신호가 없으면 None — 지금처럼 지나갑니다.

    `line` 은 받은 그대로, `here` 는 팩 마스크를 씌운 것입니다. 가족은 `here` 에
    겁니다(시그니처와 같은 자리). 등급은 받은 것 → printk 머리 → 줄 안의 낱말
    순서로 봅니다. 앞에서 읽혔으면 뒤는 안 봅니다 — 보낸 쪽이 적은 것이 이깁니다.
    """
    gate = gate or Gate(source=source)
    for family in gate.families:
        hit = family.hit(here)
        if hit:
            code = (hit.groupdict().get("code") or "").strip()
            return Caught(kind="family", shape=shape_of(here, known, keep=hit.span()),
                          family=family.name, code=code, level=level)
    if level is None:
        level = printk_level(line)
    if level is None:
        level = gate.read_level(line)
    if level is not None and level <= gate.threshold:
        return Caught(kind="level", shape=shape_of(here, known), level=level)
    if any(wording.hit(here) for wording in gate.wordings):
        return Caught(kind="wording", shape=shape_of(here, known), level=level)
    return None


SHAPE_MAX = 400
"""모양 길이 상한. 그보다 긴 줄은 자릅니다. 스택 덤프가 한 줄로 오는 수집기가 있습니다."""

_SPOTS = re.compile(
    r"<[^<>\s]{1,40}>"            # 이미 가린 자리(<PCI_ADDR>, <IP41>)는 그대로
    r"|0x[0-9a-fA-F]+"            # 주소·레지스터
    r"|\b[0-9a-fA-F]{8,}\b"       # 0x 없는 긴 16진수(커널 포인터)
    r"|(?<![A-Za-z0-9_])\d+"      # 낱말에 붙지 않은 숫자. eth0·sda1·i8042 는 남깁니다
)


_TIME = re.compile(r"(?<![0-9A-Fa-f:])\d{1,2}:\d{2}:\d{2}(?:[.,]\d+)?(?![:0-9A-Fa-f])")
"""시각 `10:00:00`. `redact` 의 IPv6 모양이 이걸 먹으므로 먼저 가립니다. 앞뒤에 `:` 나
16진수가 붙은 것은 MAC·IPv6 의 일부라 건드리지 않습니다."""


def _scrub(text: str, known: list[str] | tuple[str, ...]) -> str:
    return _spots(redact(_TIME.sub("<TIME>", text), list(known)).text)


def _spots(text: str) -> str:
    def swap(hit: re.Match[str]) -> str:
        found = hit.group(0)
        if found.startswith("<"):
            return found
        if found.startswith("0x") or not found.isdigit():
            return "<HEX>"
        return "<N>"

    return _SPOTS.sub(swap, text)


def shape_of(
    here: str,
    known: list[str] | tuple[str, ...] = (),
    keep: tuple[int, int] | None = None,
) -> str:
    """미분류로 남길 **모양.** 같은 오류가 pid·주소·횟수만 달리 오면 한 모양이 됩니다.

    1. 팩 마스크(이미 `here` 에 씌워져 있음)
    2. 시각 `10:00:00`
    3. 신원 — 호스트 이름처럼 아는 값, IP·MAC·이메일·UUID·사람 경로(`redact`)
    4. 줄마다 바뀌는 숫자와 16진수

    `keep` 은 가족 패턴이 걸린 자리입니다. 거기는 2~4를 안 씌웁니다 — `Xid (<PCI_ADDR>): 999`
    의 999 가 `<N>` 이 되면 모르는 Xid 가 전부 한 모양이 됩니다. 그 자리에 올 수 있는
    글자는 팩 패턴이 정한 것뿐이라 신원이 들어가지 않습니다.
    """
    if keep:
        start, end = keep
        out = _scrub(here[:start], known) + here[start:end] + _scrub(here[end:], known)
    else:
        out = _scrub(here, known)
    # printk 머리 `<3>` 는 등급으로 이미 읽었습니다. 남기면 가린 자리표시자처럼 보입니다.
    out = _PRINTK.sub("", out)
    out = " ".join(out.split())
    return out[:SHAPE_MAX]


# ── ③ 기준선 ──────────────────────────────────────────────────────────

ROUTINE_WINDOW_DAYS = 7
ROUTINE_DAYS = 3
"""지난 7일 중 **3일 이상** 나온 모양은 평소에도 나는 오류로 봅니다.

재 본 값이 아니라 고른 값입니다. 하루 한 번 도는 작업이 내는 오류는 사흘이면
잡히고, 일주일에 한두 번 나는 것은 아직 새것으로 남습니다. 가족(②)에는 안
씁니다 — 모르는 Xid 가 매일 나면 매일 나는 장애입니다.
"""

REPEAT = 3
"""하루에 이만큼 넘게 나면 "반복" 으로 표시합니다. 입구 B(LLM) 가 먼저 볼 것을 고르는 데 씁니다."""

KEEP_DAYS = 14
"""날짜별 건수를 들고 있는 기간. 기준선 7일의 두 배입니다."""

SHAPES_PER_SOURCE = 500
"""호스트·소스 하나의 모양 상한. 넘으면 새 모양은 **세기만 하고 안 남깁니다.**

숫자를 다 가려도 모양이 끝없이 갈리는 소스가 있습니다(경로·이름이 박히는 앱 로그).
상한이 없으면 오류 폭주 한 번에 파일이 부풉니다.
"""


@dataclass(frozen=True)
class Seen:
    """미분류 모양 하나와 그 기록. 화면이 그대로 그립니다."""

    host: str
    source: str
    shape: str
    kind: str
    family: str
    code: str
    level: int | None
    first_at: str
    last_at: str
    count: int
    days: int = 0
    """지난 7일 중 나온 날 수."""
    today: int = 0
    """마지막으로 나온 날의 건수."""
    route: str = ""
    together: list[str] = field(default_factory=list)
    """같은 호스트에서 같은 시간대에 난 레코드. 화면이 채웁니다."""

    @property
    def routine(self) -> bool:
        return self.kind != "family" and self.days >= ROUTINE_DAYS

    @property
    def repeated(self) -> bool:
        return self.today >= REPEAT
