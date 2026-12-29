"""시그니처의 **문구 전체**가 원본에서 나올 수 있는지 봅니다. `verify` 가 씁니다.

글자 그대로 있기를 바랄 수 없습니다. 소스는 형식 문자열로 찍기 때문입니다.

    소스:  pr_err("%s: Killed process %d (%s) total-vm:%lukB", message, ...)
           oom_kill_process(oc, "Out of memory");
    출력:  Out of memory: Killed process 1234 (python3) total-vm:...
    우리:  Out of memory: Killed process

그래서 12/29 까지는 **일부 조각**만 맞아도 통과시켰습니다. 그러면 지어낸 문구도
통과합니다. `switching pool to banana mode` 는 `switching pool to` 가 진짜라서 통과했습니다.

이제 시그니처의 글자를 **하나도 빠짐없이** 설명해야 합니다. 세 가지 길이 있습니다.

    ① 그대로      출처 한 줄에 문구 전체가 있음. 마스크 자리에는 무엇이 와도 됩니다
    ② 형식 문자열  소스의 문자열과 겹쳐 봄. 이어 적은 문자열(`"a " "b"`)은 붙여서 봅니다
    ③ 빈자리      `%s` · `{x}` 에 들어간 말은 **그 말도 출처에 문자열로** 있어야 합니다

③ 때문에 `banana` 는 떨어지고 `out-of-data-space` 는 통과합니다. 숫자도 같습니다 —
`%d` 자리에 우리가 적은 번호는 출처에 없으면 통과하지 못합니다.

못 잡는 것이 있습니다. 빈자리에 **같은 출처의 다른 말**을 넣은 문구는 통과합니다.
그 말이 정말 그 자리에 오는지는 코드를 돌려 봐야 압니다.

판정 경로가 아닙니다. LLM 이 없습니다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from html import unescape

_MASK = re.compile(r"<[A-Z_]+>")
_ANY = "\0"
"""시그니처의 마스크 자리. 빈자리(`%s`) 하나와 맞습니다."""

HOLE = None
"""형식 문자열의 빈자리. 조각 목록에서 글자 대신 놓입니다."""

SLOT = "\1"
"""다른 형식 문자열이 통째로 들어오는 자리. 커널의 `%pV` 와 매크로의 `fmt`."""

VALUE = 12
"""문자열이 아니라 **본문**에서 찾은 이름을 빈자리 값으로 쳐 주는 최소 길이.

`nvidia-fabricmanager.service` 는 systemd 소스에 없고 사용자 가이드 본문에 있습니다.
짧은 낱말은 아무 문서에나 있으므로 안 칩니다. 띄어쓰기가 있으면 이름이 아닙니다."""


def runs_of(pattern: str) -> list[str]:
    """마스크 자리를 뺀 글자 조각들."""
    return [run.strip() for run in _MASK.split(pattern) if run.strip()]


def whole(pattern: str, bodies: list[str]) -> list[str] | None:
    """문구 전체가 출처에서 나올 수 있으면 **무엇으로 확인됐는지**, 아니면 None."""
    pages = [_page(body) for body in bodies]
    line = re.compile(r"[^\n]{1,80}?".join(re.escape(run) for run in _MASK.split(pattern)))
    if any(line.search(text) for page in pages for text in page.texts):
        return [pattern]

    want = _MASK.sub(_ANY, pattern)
    if "<" in want and _ANY not in want:
        want = pattern
    literals = frozenset(one for page in pages for one in page.plain)
    vouch = _Vouch(literals, tuple(text for page in pages for text in page.texts))
    outer = [wrap for page in pages for wrap in page.wraps]
    for page in pages:
        for template in page.templates:
            shapes = [template]
            shapes += [_put(wrap, template) for wrap in (*page.own, *outer)]
            for parts in shapes:
                if _fits(parts, want, vouch):
                    return [_show(parts)]
    return None


# ── 출처 읽기 ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Page:
    texts: tuple[str, ...]
    """본문. HTML 이면 꼬리표를 걷어낸 것도 같이."""
    templates: tuple[tuple[str | None, ...], ...]
    """소스 속 문자열. 빈자리로 나눈 조각들."""
    plain: frozenset[str]
    """빈자리 없는 문자열. 다른 문자열의 빈자리에 들어갈 수 있는 값입니다."""
    own: tuple[tuple[str | None, ...], ...]
    """이 파일의 `pr_fmt`. 같은 파일의 문자열에만 붙습니다."""
    wraps: tuple[tuple[str | None, ...], ...]
    """문자열을 감싸는 다른 문자열. `"XFS (%s): %pV"`, `"%s: " fmt`."""


_STRING = re.compile(
    r'"(?:[^"\\\n]|\\.)*"'
    r"|(?<=[\s(,=\[{:+fFrRbB])'(?:[^'\\\n]|\\.)*'"
)
_BETWEEN = re.compile(r"(?:\s|\\\n)*(?:\+\s*)?[fFrRbBuU]{0,2}")
"""이어 적은 두 문자열 사이에 올 수 있는 것. 빈칸, 줄바꿈, `+`, 파이썬 머리글자."""
_MACRO = re.compile(r"\s*[A-Z_][A-Za-z0-9_]*\s*")
"""문자열 사이에 낀 매크로. `"a" PRIu64 "b"`. 무엇이 올지 모르니 빈자리입니다."""

_HOLES = re.compile(
    r"%%"
    r"|%pV"
    r"|%\(\w+\)[-+ #0]*\d*(?:\.\d+)?[a-zA-Z]"
    r"|%[-+ #0]*(?:\d+|\*)?(?:\.(?:\d+|\*))?(?:hh|h|ll|l|z|j|t|L)?(?:p[A-Za-z]{0,3}|[a-zA-Z])"
    r"|\{[^{}\n]*\}"
)
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "", "a": ""}


def _clean(raw: str) -> str:
    return re.sub(r"\\(.)", lambda hit: _ESCAPES.get(hit.group(1), hit.group(1)), raw)


def _parts(raw: str) -> list[str | None]:
    """문자열 하나를 글자와 빈자리로."""
    out: list[str | None] = []
    at = 0
    for hit in _HOLES.finditer(raw):
        out.append(_clean(raw[at : hit.start()]))
        at = hit.end()
        out.append({"%%": "%", "%pV": SLOT}.get(hit.group(0), HOLE))
    out.append(_clean(raw[at:]))
    return out


def _tidy(parts: list[str | None]) -> tuple[str | None, ...]:
    """이웃한 글자를 붙이고 빈 글자를 버립니다. `%%` 와 이어 적은 문자열이 여기서 한 덩어리가 됩니다."""
    out: list[str | None] = []
    for part in parts:
        if part == "":
            continue
        if out and part not in (HOLE, SLOT) and out[-1] not in (HOLE, SLOT):
            out[-1] += part
        else:
            out.append(part)
    return tuple(out)


@lru_cache(maxsize=512)
def _page(body: str) -> _Page:
    texts = [body]
    if "</" in body:
        bare = unescape(re.sub(r"<[^<>]+>", "", body))
        texts += [bare, re.sub(r"[ \t]*\n[ \t]*", " ", bare)]

    templates: list[tuple[str | None, ...]] = []
    plain: set[str] = set()
    wraps: list[tuple[str | None, ...]] = []
    own: list[tuple[str | None, ...]] = []
    joined: list[str | None] = []
    end = -1

    def close() -> None:
        parts = _tidy(joined)
        if not parts:
            return
        if SLOT in parts:
            wraps.append(parts)
        else:
            templates.append(parts)

    for hit in _STRING.finditer(body):
        raw = hit.group(0)[1:-1]
        parts = _parts(raw)
        if HOLE not in parts and SLOT not in parts:
            plain.add(_clean(raw))
        gap = body[end : hit.start()] if end >= 0 else None
        if gap is not None and _BETWEEN.fullmatch(gap):
            joined += parts
        elif gap is not None and _MACRO.fullmatch(gap):
            joined += [HOLE, *parts]
        else:
            close()
            joined = parts
        end = hit.end()
    close()
    plain |= {t[0] for t in templates if len(t) == 1 and t[0]}

    for hit in re.finditer(r'^[ \t]*#[ \t]*define[ \t]+(\w+)(.*(?:\\\n.*)*)', body, re.MULTILINE):
        for lead in re.finditer(r'((?:\w+[ \t]+)?)("(?:[^"\\\n]|\\.)*")[ \t]*(?:fmt|format)\b', hit.group(2)):
            parts = _tidy([*([HOLE] if lead.group(1).strip() else []), *_parts(lead.group(2)[1:-1]), SLOT])
            (own if hit.group(1) == "pr_fmt" else wraps).append(parts)
    return _Page(tuple(texts), tuple(dict.fromkeys(templates)), frozenset(plain), tuple(own), tuple(wraps))


def _put(wrap: tuple[str | None, ...], inner: tuple[str | None, ...]) -> tuple[str | None, ...]:
    out: list[str | None] = []
    for part in wrap:
        out += inner if part == SLOT else [part]
    return _tidy(out)


# ── 겹쳐 보기 ─────────────────────────────────────────────────────────


class _Vouch:
    """빈자리에 들어간 말을 출처가 받쳐 주는지."""

    def __init__(self, literals: frozenset[str], texts: tuple[str, ...]):
        self.literals = literals
        self.texts = texts
        self._seen: dict[tuple[str, bool, bool], bool] = {}

    def __call__(self, value: str, first: bool, last: bool) -> bool:
        """`first`·`last` 는 시그니처가 그 말의 **중간에서** 시작하거나 끝나는 경우입니다."""
        key = (value, first, last)
        if key not in self._seen:
            self._seen[key] = self._look(value, first, last)
        return self._seen[key]

    def _look(self, value: str, first: bool, last: bool) -> bool:
        if value == _ANY or value in self.literals:
            return True
        if _ANY in value or not value:
            return False
        if first and any(one.endswith(value) for one in self.literals):
            return True
        if last and any(one.startswith(value) for one in self.literals):
            return True
        return len(value) >= VALUE and " " not in value and any(value in t for t in self.texts)


def _fits(parts: tuple[str | None, ...], want: str, vouch: _Vouch) -> bool:
    """`want` 가 이 형식 문자열로 찍은 줄의 **한 토막**이 될 수 있나.

    형식 문자열 쪽 글자에 낱말이 하나는 있어야 합니다. `"%s: %s"` 는 아무 말이나
    둘을 이어 주므로 증거가 아닙니다.
    """

    def rest(i: int, at: int, worded: bool) -> bool:
        if at == len(want):
            return worded
        if i == len(parts):
            return False
        part = parts[i]
        left = want[at:]
        if part is not HOLE:
            if left.startswith(part):
                return rest(i + 1, at + len(part), worded or _worded(part))
            return part.startswith(left) and (worded or _worded(left))
        return any(
            vouch(want[at:end], False, end == len(want)) and rest(i + 1, end, worded)
            for end in range(at, len(want) + 1)
        )

    for i, part in enumerate(parts):
        if part is HOLE:
            if any(vouch(want[:end], True, end == len(want)) and rest(i + 1, end, False)
                   for end in range(1, len(want) + 1)):
                return True
            continue
        if want in part:
            return True
        for start in range(len(part)):
            if want.startswith(part[start:]) and rest(i + 1, len(part) - start, _worded(part[start:])):
                return True
    return False


def _worded(text: str) -> bool:
    return re.search(r"[A-Za-z]{2}", text) is not None


def _show(parts: tuple[str | None, ...]) -> str:
    return "".join("%s" if part is HOLE else part for part in parts).strip()
