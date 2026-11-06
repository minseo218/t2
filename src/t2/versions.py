"""버전 비교. 어떤 체계로 비교할지는 팩이 고릅니다.

엔진은 "식에 맞는지 본다"까지만 압니다. 드라이버 버전인지 커널 버전인지 모릅니다.
모르는 체계나 읽히지 않는 값은 UNKNOWN입니다. "영향 없음"으로 바꾸지 않습니다.
"""

from __future__ import annotations

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from .models import VersionMatch

SCHEMES = ("pep440", "exact")


def _pep440(installed: str, spec: str) -> VersionMatch:
    try:
        cur = Version(installed)
    except InvalidVersion:
        return VersionMatch.UNKNOWN
    try:
        rule = SpecifierSet(spec)
    except InvalidSpecifier:
        return VersionMatch.UNKNOWN  # 레코드 쪽 식이 깨진 것
    return (
        VersionMatch.AFFECTED
        if rule.contains(cur, prereleases=True)
        else VersionMatch.NOT_AFFECTED
    )


def _exact(installed: str, spec: str) -> VersionMatch:
    """숫자로 비교할 수 없는 표기용. 쉼표로 나눈 값 중 하나와 같으면 영향 범위 안."""
    wanted = [v.strip() for v in spec.split(",") if v.strip()]
    return VersionMatch.AFFECTED if installed.strip() in wanted else VersionMatch.NOT_AFFECTED


def spec_is_readable(spec: str) -> bool:
    """레코드가 적은 범위 식을 읽을 수 있는가. 못 읽으면 레코드를 고쳐야 합니다."""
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
    if spec is None or scheme != "pep440":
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
    return VersionMatch.UNKNOWN  # 아직 지원하지 않는 체계 (debian 커널 버전 등)
