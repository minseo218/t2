"""버전 비교. 어떤 체계로 비교할지는 팩이 고릅니다.

엔진은 "식에 맞는지 본다"까지만 압니다. 드라이버 버전인지 커널 버전인지 모릅니다.
모르는 체계나 읽히지 않는 값은 UNKNOWN입니다. "영향 없음"으로 바꾸지 않습니다.
"""

from __future__ import annotations

import re

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from .models import VersionMatch

SCHEMES = ("pep440", "exact", "kernel")


_BUILD = re.compile(r"^\s*v?(\d+(?:\.\d+)+)[-_~](.*[A-Za-z].*)$")
"""배포판 빌드 표기. 앞이 upstream 번호이고, 뒤에 글자가 섞인 꼬리가 붙습니다.

    v1.28.3-eks-4f4795d   EKS
    1.27.3-gke.100        GKE
    1.28.5-aliyun.1       ACK
    570.86.15-1ubuntu1    배포판 드라이버 패키지

pep440 은 이걸 못 읽어서 전부 `UNKNOWN` 이 됐습니다 — 관리형 쿠버네티스에서는
kube-apiserver 레코드가 하나도 안 돌았습니다. 꼬리에 **글자가 있어야** 빌드로
봅니다. `1.2.3-4` 같은 숫자 꼬리는 pep440 이 이미 읽고(post-release), 여기서 다시
자르면 뜻이 바뀝니다.
"""


def upstream(installed: str) -> tuple[str, str] | None:
    """(앞의 upstream 번호, 꼬리). pep440 으로 그냥 읽히거나 빌드 모양이 아니면 None."""
    try:
        Version(installed)
        return None
    except InvalidVersion:
        pass
    m = _BUILD.match(installed)
    if not m:
        return None
    try:
        Version(m.group(1))
    except InvalidVersion:
        return None
    return m.group(1), m.group(2)


def build_note(installed: str | None, scheme: str) -> str:
    """범위 안으로 나온 값이 배포판 빌드면 근거에 붙일 말. 아니면 빈 글.

    **꼬리를 버리고 앞 번호로 견줍니다.** 커널은 그러지 않았습니다(아래 `_kernel`) —
    우분투는 `5.15.0` 을 수년간 유지하며 수정을 백포트해서, 앞 번호가 아무 말도 안
    합니다. 관리형 쿠버네티스는 다릅니다. EKS·GKE 는 upstream 패치 판을 따라 올라가고
    (`1.28.3` → `1.28.5`), 꼬리는 그 위의 자기 빌드 번호입니다. 그래서 앞 번호가
    대부분 맞습니다 — **대부분**이라 숨기지 않고 적습니다.

    범위 **밖**으로 나오면 아무 말도 안 붙입니다. 백포트는 수정을 더할 뿐 결함을
    더하지 않으니, 앞 번호가 이미 고쳐진 판이면 빌드도 고쳐진 것입니다.
    """
    if scheme != "pep440" or not installed:
        return ""
    got = upstream(installed)
    if got is None:
        return ""
    return (
        f" · 배포판 빌드라 앞의 {got[0]} 로 견줬습니다(꼬리 {got[1]!r}). "
        "벤더가 수정을 백포트했을 수 있으니 벤더 공지를 확인하세요"
    )


def _pep440(installed: str, spec: str) -> VersionMatch:
    try:
        cur = Version(installed)
    except InvalidVersion:
        got = upstream(installed)
        if got is None:
            return VersionMatch.UNKNOWN
        cur = Version(got[0])
    try:
        rule = SpecifierSet(spec)
    except InvalidSpecifier:
        return VersionMatch.UNKNOWN  # 레코드 쪽 식이 깨진 것
    return (
        VersionMatch.AFFECTED
        if rule.contains(cur, prereleases=True)
        else VersionMatch.NOT_AFFECTED
    )


_ARCH = {"x86_64", "amd64", "aarch64", "arm64", "i686", "ppc64le", "s390x", "noarch"}
_FAMILY = re.compile(r"^(el\d+|fc\d+)")
_CLAUSE = re.compile(r"^(>=|<=|==|!=|>|<)\s*(\S+)$")
_CMP = {
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
}


def _kernel_parts(value: str) -> tuple[tuple[int, ...], str | None] | None:
    """커널 버전을 (숫자 묶음, 배포판 계열)로 가릅니다. 못 읽으면 None.

        5.15.0-91-generic            → ((5, 15, 0, 91), "generic")
        4.18.0-513.9.1.el8_9.x86_64  → ((4, 18, 0, 513, 9, 1), "el8")
        6.1.0-17-amd64               → ((6, 1, 0, 17), None)   아키텍처는 계열이 아닙니다

    `uname -r` 값은 pep440이 아닙니다. 숫자 묶음은 자리별로 비교하고,
    **배포판 계열이 다르면 비교하지 않습니다**(el8과 el9는 같은 줄이 아닙니다).
    """
    tokens = re.split(r"[.\-]", value.strip())
    numbers: list[int] = []
    rest: list[str] = []
    for i, tok in enumerate(tokens):
        if tok.isdigit() and not rest:
            numbers.append(int(tok))
        else:
            rest = tokens[i:]
            break
    if not numbers:
        return None

    family = None
    for tok in rest:
        if tok.lower() in _ARCH or not tok:
            continue
        m = _FAMILY.match(tok)
        family = m.group(1) if m else tok
        break
    return tuple(numbers), family


def _padded(a: tuple[int, ...], b: tuple[int, ...]) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """자리 수를 맞춥니다. 5.15.0은 5.15.0.0과 같습니다."""
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)), b + (0,) * (n - len(b))


def _kernel_clauses(spec: str) -> list[tuple[str, tuple[tuple[int, ...], str | None]]] | None:
    out = []
    for part in spec.split(","):
        m = _CLAUSE.match(part.strip())
        if not m:
            return None
        want = _kernel_parts(m.group(2))
        if want is None:
            return None
        out.append((m.group(1), want))
    return out or None


def _kernel(installed: str, spec: str) -> VersionMatch:
    """쉼표로 이으면 **전부** 맞아야 영향 범위 안입니다."""
    cur = _kernel_parts(installed)
    clauses = _kernel_clauses(spec)
    if cur is None or clauses is None:
        return VersionMatch.UNKNOWN

    for op, (wanted, family) in clauses:
        if family != cur[1]:
            # 계열이 다르면 번호가 같은 뜻이 아닙니다. 모르는 건 모른다고 합니다.
            #
            #   el8 커널 vs el9 범위     — 아예 다른 줄입니다
            #   5.15.0-91-generic vs >=5.15.0,<5.15.32  — 배포판 커널 vs upstream 범위.
            #     우분투는 5.15.0 번호를 유지한 채 수정을 백포트합니다. -91에 그 수정이
            #     들어갔는지는 번호만 봐서는 알 수 없습니다. 숫자로는 "범위 안"이 나오는데
            #     그게 조용히 틀린 답입니다.
            #
            # 배포판 커널을 보려면 레코드가 계열을 같이 적어야 합니다:
            #   ">=5.15.0-70-generic,<5.15.0-92-generic"
            return VersionMatch.UNKNOWN
        left, right = _padded(cur[0], wanted)
        if not _CMP[op](left, right):
            return VersionMatch.NOT_AFFECTED
    return VersionMatch.AFFECTED


def _exact(installed: str, spec: str) -> VersionMatch:
    """숫자로 비교할 수 없는 표기용. 쉼표로 나눈 값 중 하나와 같으면 영향 범위 안."""
    wanted = [v.strip() for v in spec.split(",") if v.strip()]
    return VersionMatch.AFFECTED if installed.strip() in wanted else VersionMatch.NOT_AFFECTED


def spec_is_readable(spec: str, scheme: str = "pep440") -> bool:
    """레코드가 적은 범위 식을 읽을 수 있는가. 못 읽으면 레코드를 고쳐야 합니다."""
    if scheme == "kernel":
        return _kernel_clauses(spec) is not None
    if scheme == "exact":
        return bool([v for v in spec.split(",") if v.strip()])
    try:
        SpecifierSet(spec)
    except InvalidSpecifier:
        return False
    return True


def upper_bounds(spec: str | None, scheme: str) -> list[str]:
    """범위 식의 위쪽 경계. ">=535.0,<550.54" → ["550.54"]

    "이걸 올리면 해소되나"를 따져볼 **후보**를 뽑는 데만 씁니다.
    후보가 실제로 범위를 벗어나는지는 version_state로 다시 확인합니다.
    경계를 추측해서 바로 "해소된다"고 말하지 않습니다.
    """
    if spec is None:
        return []
    if scheme == "kernel":
        clauses = _kernel_clauses(spec) or []
        return [
            part.strip()[1:].strip()
            for part, (op, _) in zip(spec.split(","), clauses, strict=False)
            if op == "<"
        ]
    if scheme != "pep440":
        return []
    try:
        rule = SpecifierSet(spec)
    except InvalidSpecifier:
        return []
    return [s.version for s in rule if s.operator == "<"]


def version_state(installed: str | None, spec: str | None, scheme: str) -> VersionMatch:
    """설치된 버전이 식에 맞는가.

    spec이 없으면 이 레코드는 버전으로 좁히지 않는다는 뜻이라 AFFECTED입니다.
    버전을 축으로 쓸지 말지는 레코드의 decided_by가 정합니다.
    """
    if spec is None:
        return VersionMatch.AFFECTED
    if installed is None:
        return VersionMatch.UNKNOWN
    if scheme == "pep440":
        return _pep440(installed, spec)
    if scheme == "exact":
        return _exact(installed, spec)
    if scheme == "kernel":
        return _kernel(installed, spec)
    return VersionMatch.UNKNOWN  # 아직 지원하지 않는 체계 (debian 커널 버전 등)
