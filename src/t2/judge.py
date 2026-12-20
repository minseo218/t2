"""판정. 규칙만 씁니다.

이 모듈은 LLM을 부르지 않습니다. 같은 입력이면 언제나 같은 결과가 나와야 하고,
왜 그렇게 판정했는지를 사람이 그대로 따라갈 수 있어야 합니다.
CI에 이 규칙을 강제하는 검사가 있습니다 (tests/test_judge_has_no_llm.py).

엔진은 분야를 모릅니다. 무엇을 가릴지는 팩이, 어떤 축으로 판정할지는 레코드가 정합니다.

그리고 **못 본 것을 안 맞았다고 말하지 않습니다.** 판정에 필요한 정보가 없으면
추측하지 말고 판정을 보류하고 무엇이 필요한지 알립니다.
"""

from __future__ import annotations

import re
from dataclasses import replace

from . import freshness as fresh
from .metrics import condition_is_readable, metric_state
from .models import (
    Axis,
    AxisState,
    Environment,
    Evidence,
    IssueRecord,
    Judgement,
    Mask,
    Signature,
    Status,
    Verdict,
    VersionMatch,
)
from .normalize import captured, field_rules, fields_of, for_source, normalize
from .versions import SCHEMES, build_note, spec_is_readable, version_state


def _unreadable_spec(spec: str | None, scheme: str) -> bool:
    return spec is not None and not spec_is_readable(spec, scheme)


def _matches(sig: Signature, cleaned: dict) -> list[str] | None:
    """걸린 **원본 줄**들. 로그를 아예 안 받았으면 None — "안 맞았다"가 아니라 "못 봤다"입니다.

    대조는 가린 형태로 하고 **보고는 원래 값으로** 합니다. 마스크는 비교를 되게
    하려고 가리는 것이지 정보를 버리려는 게 아닙니다. GPU가 여덟 장 꽂힌 서버에서
    "Xid 94가 났다"만으로는 아무것도 못 합니다 — **어느 카드인지**가 있어야 합니다.
    """
    if sig.source not in cleaned:
        return None
    lines, _, _, cache = cleaned[sig.source]
    key = (sig.pattern, sig.where)
    if key not in cache:
        # 같은 판정 안에서는 같은 시그니처를 **한 번만** 셉니다. 규칙표 레코드 61건이
        # 같은 제외 목록(Xid 백여 개)을 돌려쓰므로, 안 그러면 줄마다 수천 번 헛돕니다.
        cache[key] = [
            raw for masked, raw, _, fields in lines
            if sig.pattern in masked and _where(sig, raw, fields)
        ]
    return cache[key]


_MASK32 = re.compile(r"[01-]{32}")
_RANGE = re.compile(r"\[\s*(-?\d+)\s*:\s*(-?\d+)\s*\]")


def _fits(value: str, want: str) -> bool:
    """칸 값 하나가 허용 값 하나에 맞나. **값 모양으로 비교법을 고릅니다** — 칸의 뜻은 모릅니다."""
    want = want.strip()
    if not want:
        return False
    try:
        if _MASK32.fullmatch(want):
            number = int(value, 16)
            return all(
                bit == "-" or int(bit) == (number >> (31 - i)) & 1 for i, bit in enumerate(want)
            )
        if span := _RANGE.fullmatch(want):
            return int(span.group(1)) <= int(value) <= int(span.group(2))
        if want.lower().startswith("0x"):
            return int(value, 16) == int(want, 16)
        if re.fullmatch(r"-?\d+", want) and re.fullmatch(r"-?\d+", value):
            return int(value) == int(want)
    except ValueError:
        return False  # 숫자로 못 읽는 값은 안 맞습니다 — 맞다고 추측하지 않습니다
    return value.strip().lower() == want.lower()


def _where(sig: Signature, raw: str, fields: dict[str, str]) -> bool:
    """`where` 가 있으면 같은 줄의 칸까지 맞아야 합니다. 칸을 못 뽑았으면 안 맞습니다."""
    for name, allowed in sig.where:
        if name == "line":
            if not any(a.lower() in raw.lower() for a in allowed):
                return False
            continue
        value = fields.get(name)
        if value is None or not any(_fits(value, a) for a in allowed):
            return False
    return True


def _densest(sig: Signature, cleaned: dict) -> tuple[int, int]:
    """`within` 안에 가장 많이 몰린 횟수와, 시각을 못 읽어 못 센 줄 수.

    걸린 줄을 시각 순으로 늘어놓고 폭 `within` 짜리 창을 밀어 가며 셉니다.
    """
    window = fresh.parse_duration(sig.within) or 0
    moments, unread = [], 0
    for masked_line, raw, when, fields in cleaned[sig.source][0]:
        if sig.pattern not in masked_line or not _where(sig, raw, fields):
            continue
        moment = fresh._moment(when)
        if moment is None or moment.tzinfo is None:
            unread += 1
        else:
            moments.append(moment.timestamp())
    moments.sort()
    best, left = 0, 0
    for right, now in enumerate(moments):
        while now - moments[left] > window:
            left += 1
        best = max(best, right - left + 1)
    return best, unread


def _hit(sig: Signature, cleaned: dict) -> bool | None:
    """맞았나. `times`가 2 이상이면 그만큼 나와야 맞은 것입니다.

    `within` 이 있으면 **그 시간 안에** 그만큼 몰려야 합니다. 줄에 시각이 없어서
    못 센 줄이 모자란 만큼을 채울 수 있으면 "모른다"(None)입니다 — 못 센 것을
    안 맞았다고 하지 않습니다.
    """
    found = _matches(sig, cleaned)
    if found is None:
        return None
    if not sig.within:
        return len(found) >= sig.times
    best, unread = _densest(sig, cleaned)
    if best >= sig.times:
        return True
    return None if best + unread >= sig.times else False


def _counted(sig: Signature, cleaned: dict) -> str:
    """근거에 적을 횟수. `within` 이면 그 시간 안에 가장 많이 몰린 횟수입니다."""
    if sig.within:
        best, unread = _densest(sig, cleaned)
        told = f"{sig.within} 안에 최대 {best}번, {sig.times}번 이상 필요"
        return told + (f", 시각 없는 줄 {unread}개는 못 셈" if unread else "")
    return f"{len(_matches(sig, cleaned) or [])}번, {sig.times}번 이상 필요"


def _unseen(sig: Signature, cleaned: dict) -> str:
    """"못 봤다" 의 이유. 로그가 없는 것과, 줄은 있는데 시각이 없어 못 센 것은 다릅니다."""
    if sig.source not in cleaned:
        return f"{sig.source} 로그가 수집되지 않았습니다"
    return (
        f"{sig.source} 줄에 시각이 없어 '{sig.within} 안에 {sig.times}번' 을 셀 수 없습니다"
        f" — 시각이 찍히게 뜨세요(dmesg --time-format iso)"
    )


def _when(sig: Signature, cleaned: dict, env: Environment, freshness: dict | None = None) -> str:
    """언제 뜬 로그인지. **묵었으면 묵었다고 말합니다.**

    로그는 지표와 다릅니다. 지표가 묵으면 "지금 그렇다"를 말 못 하니 안 씁니다.
    로그 한 줄은 **일어난 일의 기록**이라 묵어도 사실입니다 — 지우면 안 됩니다.

    그렇다고 그냥 두면, 30시간 전에 난 Xid 가 "방금 난 장애"의 답으로 나옵니다.
    버리지는 않되 **눈에 띄게** 합니다. 그리고 그만큼 **그 뒤에 난 일은 못 본
    것**이라는 뜻이기도 합니다.
    """
    limit = (freshness or {}).get(sig.source)
    taken = cleaned[sig.source][1] or env.collected_at
    # 줄에 시각이 찍혀 있으면 **그 줄의 시각**을 씁니다. dmesg 는 부팅 이후 전부를
    # 주므로, 수집은 방금이어도 걸린 줄은 사흘 전일 수 있습니다.
    printed = _newest(_matches(sig, cleaned) or [], cleaned[sig.source][2], env.collected_at)
    when = printed or taken
    seen = f" ({sig.source} {fresh.label(when)} 기준)" if when else f" ({sig.source})"
    if taken and fresh.stale(taken, env.collected_at, limit):
        seconds = fresh.age_seconds(taken, env.collected_at)
        ago = fresh.describe(seconds) if seconds is not None else "오래"
        seen += f" ⚠ 묵었습니다 ({ago}). 그 뒤에 난 일은 못 봤습니다"
    elif printed and fresh.stale(printed, env.collected_at, limit):
        seconds = fresh.age_seconds(printed, env.collected_at)
        ago = fresh.describe(seconds) if seconds is not None else "오래 전"
        seen += f" ⚠ 이 줄은 {ago}에 찍혔습니다 — 방금 난 일이 아닙니다"
    if sig.times > 1:
        seen = f" ({_counted(sig, cleaned)})" + seen
    return seen


def _latest(raws: list[str], stamps: dict[str, str], reference: str | None) -> str | None:
    """시각이 찍힌 줄 중 **가장 최근 줄**. 찍힌 게 없으면 None."""
    best: tuple[int, str] | None = None
    for raw in raws:
        when = stamps.get(raw)
        age = fresh.age_seconds(when, reference) if when else None
        if age is not None and (best is None or age < best[0]):
            best = (age, raw)
    return best[1] if best else None


def _newest(raws: list[str], stamps: dict[str, str], reference: str | None) -> str | None:
    """줄들에 찍힌 시각 중 가장 최근 것. 찍힌 게 없으면 None."""
    raw = _latest(raws, stamps, reference)
    return stamps[raw] if raw is not None else None


def _later(one: str | None, other: str | None) -> str | None:
    """둘 중 나중 시각. 한쪽만 있으면 그쪽, 견줄 수 없으면 `one`(새로 들어온 쪽)."""
    if not one or not other:
        return one or other
    gap = fresh.age_seconds(one, other)  # `other` 에서 볼 때 `one` 이 몇 초 전인가
    return other if gap is not None and gap > 0 else one


def line_time(raw: str, masks: list[Mask], source: str) -> str | None:
    """줄 **안에 찍힌** 시각. 팩이 `time: true` 로 표시한 마스크가 가린 값입니다.

    엔진은 시각이 줄 어디에 어떤 모양으로 있는지 모릅니다. dmesg `--time-format iso`
    와 `journalctl -o short-iso` 는 줄 앞에 ISO 시각을 찍는데, 그걸 가리는 마스크가
    이미 팩에 있습니다. 그 마스크에 "이건 그 줄의 시각입니다" 라고 적게 했습니다.
    읽을 수 없는 값이면 None — 모르는 시각을 지어내지 않습니다.
    """
    timed = [m for m in for_source(masks, source) if m.time]
    if not timed:
        return None
    got = captured(raw, timed, source)
    for mask in timed:
        value = got.get(mask.name)
        if value and fresh.age_seconds(value, value) is not None:
            return value
    return None


Masked = dict[str, tuple[list[tuple[str, str, "str | None", dict]], "str | None", dict[str, str], dict]]
"""{소스: (줄들, 떠온 시각, {원본: 찍힌 시각}, 캐시)}. 줄마다 (가린 것, 원본, 찍힌 시각, 뽑은 칸).

캐시는 그 판정 동안만 삽니다(시그니처 → 걸린 줄). 판정마다 새로 만듭니다.

찍힌 시각을 **줄마다** 들고 있는 이유: 같은 글자의 줄이 여러 번 옵니다(EDAC 정정
오류는 글자까지 같습니다). 원본을 열쇠로 한 사전으로는 "10분 안에 몇 번" 을 못 셉니다.
"""


def masked(env: Environment, masks: list[Mask]) -> Masked:
    """관측한 글을 **가린 모양으로** 한 번 만들어 둡니다. {소스: (줄들, 시각, 줄에 찍힌 시각)}

    줄마다 (가린 것, 원본) 짝입니다. 대조는 가린 것으로 하고 보고는 원본으로
    합니다.

    같은 소스를 여러 번 수집할 수 있습니다(dmesg 를 나눠 떠오거나 이어붙이거나).
    사전으로 뭉개면 **마지막 덩어리만** 보고 앞엣것을 놓칩니다.

    **레코드와 무관합니다.** 가리는 건 마스크와 소스만 보고 하는 일이라, 레코드
    907건을 대조하면서 같은 줄을 907번 다시 가릴 이유가 없습니다. 한 번 만들어
    `judge()` 가 돌려씁니다 — 줄 하나에 `re.sub` 가 11000번에서 16번이 됩니다.
    """
    out: Masked = {}
    for obs in env.observations:
        texts = obs.text.splitlines()
        rules = field_rules(masks, obs.source)
        lines = []
        for line in texts:
            raw = line.strip()
            # 줄 안에 시각이 찍혀 있으면 그것. 아니면, **한 줄짜리 관측**의 `at` 은
            # 그 줄의 시각입니다 — 판정 서버가 줄마다 받은 시각을 그렇게 넘깁니다.
            when = line_time(raw, masks, obs.source) or (obs.at if len(texts) == 1 else None)
            fields = fields_of(raw, masks, obs.source) if rules else {}
            lines.append((normalize(line, masks, obs.source), raw, when, fields))
        before, at, stamps, _ = out.get(obs.source, ([], None, {}, {}))
        stamps = dict(stamps)
        for _, raw, when, _ in lines:
            if when:
                # 글자까지 같은 줄이 여러 번 오면 **가장 최근 시각**을 둡니다.
                stamps[raw] = _later(when, stamps.get(raw))
        # 떠온 때도 **가장 최근 것**입니다. 나중에 뜬 덩어리가 앞에 올 수 있습니다 —
        # 마지막 덩어리를 쓰면 방금 뜬 줄에 "묵었습니다" 가 붙고, 같은 판정의
        # `stale` 은 멎지 않았다고 말합니다(12/20).
        out[obs.source] = (before + lines, _later(obs.at, at), stamps, {})
    return out


def _signature_axis(
    record: IssueRecord,
    env: Environment,
    masks: list[Mask],
    freshness: dict | None = None,
    cleaned: Masked | None = None,
) -> tuple[AxisState, list[str], list[str], list[str], list[str], list[str], list[str]]:
    """(상태, 걸린 시그니처, 근거 줄, 필요한데 없는 것, 레코드 문제, **걸린 원본 줄**, 맞은 장치)

    맞은 장치는 `per` 를 쓴 레코드에서만 채워집니다 — 규칙표를 **장치마다** 따로
    고를 때 씁니다(`_first_rule_only`).

    세 묶음을 봅니다. **어느 쪽인지는 레코드가 고릅니다** — 엔진이 정하지 않습니다.

        signatures  하나라도 보이면        (OR)  같은 장애의 여러 모습
        all         전부 보여야            (AND) 복합 조건
        none        하나라도 보이면 아님   (NOT) 오탐 거르기

    셋을 같이 적으면 전부 만족해야 축이 만족입니다.
    그리고 못 본 것을 안 맞았다고 하지 않습니다. 로그를 안 받았으면 "모름"입니다.
    """
    if cleaned is None:
        cleaned = masked(env, masks)

    # 지름길. 아래 규칙대로 끝까지 가도 **걸린 것 없이 "안 맞음"** 으로 끝나는 경우만
    # 먼저 끊습니다 — 첫 번째 필수(`all`)를 봤는데 아예 없을 때, `all` 없이 `signatures`
    # 를 다 봤는데 하나도 없을 때. 규칙표 레코드는 제외 목록이 백 개가 넘어서, 안 끊으면
    # 줄마다 수천 번 헛돕니다. 일부만 걸린 레코드("관련은 있다")는 지름길을 안 탑니다.
    first = record.all_of[0] if record.all_of else None
    if first is not None and first.source in cleaned and not _matches(first, cleaned):
        return AxisState.UNSATISFIED, [], [f"시그니처 없음(필수): {first.pattern}"], [], [], [], []
    if (
        first is None
        and record.signatures
        and all(s.source in cleaned for s in record.signatures)
        and not any(_matches(s, cleaned) for s in record.signatures)
    ):
        return AxisState.UNSATISFIED, [], ["시그니처 일치: 없음"], [], [], [], []

    if record.per:
        return _per_entity(record, env, masks, freshness, cleaned)
    return (*_signature_core(record, env, freshness, cleaned), [])


def _identity(raw: str, source: str, name: str, masks: list[Mask]) -> str | None:
    """이 줄이 **어느 장치** 것인지. 그 자리표시자를 못 뽑으면 None.

    가린 값 전체가 아니라 팩이 `entity` 로 말한 부분만 씁니다 — 같은 카드가
    `PCI:0000:3b:00` 으로도 `0000:3b:00.0 GPU-I:3 GPU-CI:1` 로도 찍힙니다.
    """
    value = captured(raw, masks, source).get(name)
    if value is None:
        return None
    for mask in for_source(masks, source):
        if mask.name == name and mask.entity:
            hit = re.search(mask.entity, value)
            if hit:
                return hit.group(0)
    return value


def _per_entity(
    record: IssueRecord,
    env: Environment,
    masks: list[Mask],
    freshness: dict | None,
    cleaned: Masked,
) -> tuple[AxisState, list[str], list[str], list[str], list[str], list[str]]:
    """`per` 를 적은 레코드는 **장치마다 따로** 봅니다. 한 장치라도 맞으면 맞음입니다.

    판정 규칙은 그대로이고 보는 줄만 좁힙니다 — 장치 하나의 줄과, 어느 장치 것인지
    모르는 줄. 모르는 줄을 빼면 그 줄에 걸린 제외 조건이 사라져서 확정이 헐거워집니다.
    """
    name = record.per
    sigs = record.every_signature
    ident: dict[str, str | None] = {}
    seen: list[str] = []
    for sig in sigs:
        for raw in _matches(sig, cleaned) or []:
            if raw in ident:
                continue
            ident[raw] = _identity(raw, sig.source, name, masks)
            if ident[raw] is not None and ident[raw] not in seen:
                seen.append(ident[raw])

    if not seen:
        # 걸린 줄이 없거나 어느 장치인지 뽑을 수 없습니다. 전체를 그대로 봅니다 —
        # "못 봤다" 와 "안 맞았다" 를 가르는 말은 원래 규칙이 합니다.
        return (*_signature_core(record, env, freshness, cleaned), [])

    results = []
    for one in seen:
        view: Masked = {
            # **이 레코드의 시그니처에 걸린 줄만** 넘깁니다. 나머지 줄은 판정을 안 바꾸는데,
            # 넘기면 장치마다 로그 전체를 다시 훑습니다. 소스 자체는 남깁니다 — "그 로그를
            # 받았는가" 는 줄이 하나도 없어도 답이 있어야 합니다.
            source: ([x for x in lines if x[1] in ident and ident[x[1]] in (one, None)], at, stamps, {})
            for source, (lines, at, stamps, _) in cleaned.items()
        }
        results.append((one, _signature_core(record, env, freshness, view)))

    met = [(one, got) for one, got in results if got[0] is AxisState.SATISFIED]
    if met:
        hits: list[str] = []
        notes: list[str] = []
        observed: list[str] = []
        for one, (_, h, n, _, _, o) in met:
            hits += [x for x in h if x not in hits]
            notes += [f"[{name} {one}] {line}" for line in n]
            observed += [x for x in o if x not in observed]
        return AxisState.SATISFIED, hits, notes, [], [], observed, [one for one, _ in met]

    # 맞은 장치가 없습니다. 못 본 게 있는 장치를, 없으면 **가장 많이 걸린** 장치를 냅니다.
    # 줄 순서로 고르지 않습니다 — 예전에는 먼저 나온 장치를 내서, 같은 줄을 순서만 바꿔
    # 넣으면 반쯤 걸린 레코드가 나왔다 사라졌습니다(12/20). 동점이면 장치 이름순입니다.
    one, got = min(results, key=lambda pair: (pair[1][0] is not AxisState.UNKNOWN, -len(pair[1][1]), pair[0]))
    return (got[0], got[1], [f"[{name} {one}] {line}" for line in got[2]], *got[3:], [])


def _signature_core(
    record: IssueRecord,
    env: Environment,
    freshness: dict | None,
    cleaned: Masked,
) -> tuple[AxisState, list[str], list[str], list[str], list[str], list[str]]:
    """세 묶음을 주어진 줄들에 대해 봅니다. 줄을 고르는 건 부르는 쪽입니다."""
    if not (record.signatures or record.all_of):
        why = f"{record.id}: 시그니처를 판정 축으로 쓰는데 맞춰볼 시그니처가 없습니다"
        return AxisState.UNKNOWN, [], [why], [], [why], []

    hits: list[str] = []
    notes: list[str] = []
    needs: list[str] = []
    observed: list[str] = []
    unseen = False

    def missed(sig: Signature, why: str) -> None:
        nonlocal unseen
        if why not in notes:
            notes.append(why)
        need = _unseen(sig, cleaned)
        if need not in needs:
            needs.append(need)
        unseen = True

    SHOW = 5
    """근거에 싣는 원본 줄 수. 넘으면 몇 개 더 있는지 적습니다 — 조용히 자르지 않습니다."""

    def keep(sig: Signature) -> None:
        found = [raw for raw in (_matches(sig, cleaned) or []) if raw and raw not in observed]
        shown = found[:SHOW]
        # **가장 최근 줄은 늘 싣습니다.** 앞에서 다섯 줄만 자르면 사흘 전 줄만 남고 방금
        # 난 줄이 빠집니다. 그러면 근거는 "방금" 이라 하는데 "오래전 줄" 표시가
        # 붙습니다(`_all_old` 가 실린 줄로 셉니다). 12/20 에 Xid 79 로 나왔습니다.
        latest = _latest(found, cleaned[sig.source][2], env.collected_at) if sig.source in cleaned else None
        if latest is not None and latest not in shown:
            shown = [*found[: SHOW - 1], latest]
        observed.extend(shown)
        if len(found) > len(shown):
            observed.append(f"… 같은 시그니처 {len(found) - len(shown)}줄 더")

    # none 먼저. 하나라도 보이면 이 레코드가 아니라서 더 볼 필요가 없습니다.
    for sig in record.none_of:
        seen = _hit(sig, cleaned)
        if seen:
            notes.append(f"제외 시그니처가 보입니다: {sig.pattern}{_when(sig, cleaned, env, freshness)}")
            keep(sig)
            return AxisState.UNSATISFIED, [], notes, [], [], observed
        if seen is None:
            missed(
                sig,
                f"{sig.source} 로그가 없어 제외 조건을 확인하지 못했습니다"
                if sig.source not in cleaned
                else _unseen(sig, cleaned),
            )

    # all. 하나라도 "봤는데 없으면" 그걸로 끝입니다.
    for sig in record.all_of:
        seen = _hit(sig, cleaned)
        if seen:
            hits.append(sig.pattern)
            notes.append(f"시그니처 일치(필수): {sig.pattern}{_when(sig, cleaned, env, freshness)}")
            keep(sig)
        elif seen is None:
            if sig.source in cleaned:
                hits.append(sig.pattern)
                keep(sig)
            missed(sig, _unseen(sig, cleaned))
        else:
            notes.append(f"시그니처 없음(필수): {sig.pattern}")
            return AxisState.UNSATISFIED, hits, notes, [], [], observed

    # signatures. 하나라도 보이면 됩니다.
    if record.signatures:
        said = {id(sig): _hit(sig, cleaned) for sig in record.signatures}
        found = [sig for sig in record.signatures if said[id(sig)]]
        uncounted = [
            sig for sig in record.signatures if said[id(sig)] is None and sig.source in cleaned
        ]
        if found:
            for sig in found:
                hits.append(sig.pattern)
                notes.append(f"시그니처 일치: {sig.pattern}{_when(sig, cleaned, env, freshness)}")
                keep(sig)
        else:
            short = [
                f"{sig.pattern} — {_counted(sig, cleaned)}"
                for sig in record.signatures
                if sig.times > 1 and sig.source in cleaned
            ]
            absent = [sig for sig in record.signatures if sig.source not in cleaned]
            if not (absent or uncounted):
                notes += short or ["시그니처 일치: 없음"]
                return AxisState.UNSATISFIED, hits, notes, [], [], observed
            # **하나라도 보이면 되는 묶음입니다.** 본 쪽에 없어도 못 본 쪽에 있을 수
            # 있으면 "안 맞음" 이 아니라 "모름" 입니다. 예전에는 소스가 **전부** 없을
            # 때만 모름이었고, 하나라도 받았으면 안 맞음이었습니다 — `all` 과 `none` 은
            # 못 본 것을 모름으로 두는데 여기만 달랐습니다(12/20).
            notes += short
            for sig in uncounted:
                # 줄은 있는데 시각이 없어 "몇 분 안에" 를 못 셌습니다. 안 맞은 게 아닙니다.
                # 줄 자체는 걸렸으니 **관련 있는 레코드**입니다. 후보에서 빼면 "걸리는
                # 레코드가 없습니다" 가 나오는데, 실제로는 시각만 있으면 답이 나옵니다.
                hits.append(sig.pattern)
                keep(sig)
                missed(sig, f"{sig.pattern} — {_unseen(sig, cleaned)}")
            for sig in absent:
                missed(sig, f"{sig.source} 로그가 수집되지 않았습니다")

    if unseen:
        return AxisState.UNKNOWN, hits, notes, needs, [], observed
    return AxisState.SATISFIED, hits, notes, [], [], observed


def _version_axis(
    record: IssueRecord, env: Environment
) -> tuple[AxisState, VersionMatch, list[str], list[str], list[str]]:
    """(상태, 버전 대조 결과, 근거 줄, 수집되지 않은 것, 레코드·도구 문제)

    하나라도 영향 범위 안이면 만족입니다.
    아니면 확인 못 한 게 하나라도 있는 한 못 봤다고 하고, 전부 읽었을 때만 안 맞았다고 합니다.
    """
    if not record.affected and not record.affected_all:
        # 버전을 축으로 쓰겠다면서 범위를 안 적었습니다. 레코드가 덜 쓰인 것이지
        # "아무 버전에나 해당한다"는 뜻이 아니므로 통과시키지 않습니다.
        why = f"{record.id}: 버전을 판정 축으로 쓰는데 affected가 비어 있습니다"
        return AxisState.UNKNOWN, VersionMatch.UNKNOWN, [why], [], [why]

    notes: list[str] = []
    needs: list[str] = []
    problems: list[str] = []

    def instead_of(aff) -> bool:
        """이 칸 **대신** 깔리는 것이 이미 수집됐나.

        레코드가 `alternative_to` 로 말해 줄 때만 봅니다. 넓게 잡으면
        드라이버와 CUDA 처럼 둘 다 있어야 하는 레코드에서 한쪽을 조용히 건너뜁니다.
        """
        other = aff.alternative_to
        return bool(other) and env.components.get(other) is not None

    def unread(aff, installed) -> None:
        """못 견준 이유를 적습니다. 더 수집하면 풀리는 것과, 레코드나 도구를 고쳐야
        하는 것을 가립니다. 고쳐야 하는 것을 "더 주세요"라고 하면 사람이 할 수 있는 게
        없습니다. `affected` 와 `affected_all` 이 **같은 말**을 하도록 한 군데서 정합니다."""
        if aff.scheme not in SCHEMES:
            why = f"{record.id}: {aff.scheme} 버전 체계는 아직 비교하지 못합니다"
            problems.append(why)
        elif installed is None:
            why = f"{aff.component} 버전이 수집되지 않았습니다"
            needs.append(why)
        elif _unreadable_spec(aff.versions, aff.scheme):
            why = f"{record.id}: 버전 범위를 읽지 못했습니다 — {aff.versions!r}"
            problems.append(why)
        else:
            why = f"{aff.component} 버전을 읽지 못했습니다: {installed!r}"
            needs.append(why)
        notes.append(why)

    # affected_all 은 **전부** 맞아야 합니다. 구성 요소 둘이 맞물려야 문제가 되는
    # 것들이 있습니다 — CUDA 12.x 이면서 드라이버가 525 미만일 때처럼. 하나만
    # 보면 아무 말도 못 하고, OR 로 적으면 멀쩡한 장비가 전부 걸립니다.
    #
    # **봤는데 아닌 칸이 하나라도 있으면 아닙니다** — 나머지를 못 봤어도요. 못 본 칸에서
    # 멈추면, 드라이버가 이미 범위 밖인 장비에 "cuda 버전을 수집하세요" 를 요구합니다.
    # 컨테이너에만 CUDA 가 있는 노드는 그 요구를 영영 못 채웁니다(12/20).
    unknown = False
    for aff in record.affected_all:
        installed = env.components.get(aff.component)

        # "저쪽과 같아야 한다" 는 범위가 아니라 **둘을 견주는 것**입니다.
        if aff.differs_from:
            other = env.components.get(aff.differs_from)
            if installed is None or other is None:
                # **하나라도 못 보면 모르는 것입니다.** "다 맞았다" 로 넘기면
                # Fabric Manager 가 아예 없는 장비에 "FM 버전이 다릅니다" 가
                # 뜹니다. NVSwitch 없는 장비에는 FM 이 없습니다.
                missing = aff.component if installed is None else aff.differs_from
                why = f"{missing} 버전이 수집되지 않았습니다"
                needs.append(why)
                notes.append(why)
                unknown = True
                continue
            if installed == other:
                notes.append(
                    f"{aff.component} {installed} == {aff.differs_from} {other} — 같으므로 이 레코드가 아닙니다"
                )
                return AxisState.UNSATISFIED, VersionMatch.NOT_AFFECTED, notes, [], []
            notes.append(f"{aff.component} {installed} ≠ {aff.differs_from} {other} — 달라야 할 것이 아닙니다")
            continue

        if installed is None and instead_of(aff):
            # 이 칸 대신 깔리는 것이 수집됐습니다. 같이 맞아야 하는 조건인데 그 한쪽이
            # 이 장비에 없으니 이 레코드가 아닙니다.
            notes.append(
                f"{aff.component} 은(는) 이 장비에 없습니다 ({aff.alternative_to} 쪽) — 이 레코드가 아닙니다"
            )
            return AxisState.UNSATISFIED, VersionMatch.NOT_AFFECTED, notes, [], []

        state = version_state(installed, aff.versions, aff.scheme)
        shown = f"{aff.component} {installed} ({aff.versions})"

        if state is VersionMatch.NOT_AFFECTED:
            notes.append(f"{shown} — 범위 밖이라 이 레코드가 아닙니다")
            return AxisState.UNSATISFIED, VersionMatch.NOT_AFFECTED, notes, [], []
        if state is VersionMatch.UNKNOWN:
            unread(aff, installed)
            unknown = True  # 나머지가 맞아도 모르는 것입니다. 다만 아닌 칸이 있는지는 끝까지 봅니다
            continue
        notes.append(f"{shown} — 영향 범위 안 (필수){build_note(installed, aff.scheme)}")

    if unknown:
        return AxisState.UNKNOWN, VersionMatch.UNKNOWN, notes, needs, problems
    if record.affected_all and not record.affected:
        return AxisState.SATISFIED, VersionMatch.AFFECTED, notes, [], []

    for aff in record.affected:
        installed = env.components.get(aff.component)
        state = version_state(installed, aff.versions, aff.scheme)
        shown = f"{aff.component} {installed} ({aff.versions})"

        if state is VersionMatch.AFFECTED:
            notes.append(f"{shown} — 영향 범위 안{build_note(installed, aff.scheme)}")
            return AxisState.SATISFIED, VersionMatch.AFFECTED, notes, [], []

        if state is VersionMatch.UNKNOWN:
            if installed is None and aff.scheme in SCHEMES and instead_of(aff):
                # 대신 깔리는 것이 수집됐습니다. 이 장비는 그쪽입니다.
                notes.append(f"{aff.component} 은(는) 이 장비에 없습니다 ({aff.alternative_to} 쪽)")
                continue
            unread(aff, installed)
            unknown = True
        else:
            notes.append(f"{shown} — 영향 범위 밖")

    if unknown:
        return AxisState.UNKNOWN, VersionMatch.UNKNOWN, notes, needs, problems
    # 범위 안인 칸이 하나도 없습니다. `affected_all` 이 다 맞았어도 대조 결과는 "범위 밖" 입니다.
    return AxisState.UNSATISFIED, VersionMatch.NOT_AFFECTED, notes, [], []


def _metric_axis(
    record: IssueRecord, env: Environment, freshness: dict[str, str]
) -> tuple[AxisState, list[str], list[str], list[str]]:
    """(상태, 근거 줄, 수집되지 않은 것, 레코드·도구 문제)

    **묵은 값은 "아니다"가 아니라 "모른다"입니다.** 모니터링이 3시간 전에 멈췄는데
    그때 0이었다고 지금 0이라고 말하지 않습니다. 대신 **언제가 마지막인지** 알려줍니다.
    그래야 받는 사람이 수집기가 아니라 모니터링 쪽을 봅니다.
    """
    if not record.metrics:
        why = f"{record.id}: 지표를 판정 축으로 쓰는데 metrics가 비어 있습니다"
        return AxisState.UNKNOWN, [why], [], [why]

    # 같은 지표가 GPU마다 옵니다. 하나만 남기면 **나머지 카드를 못 봅니다.**
    samples: dict[str, list] = {}
    for m in env.metrics:
        samples.setdefault(m.name, []).append(m)
    notes: list[str] = []
    needs: list[str] = []
    problems: list[str] = []
    unknown = False

    for check in record.metrics:
        if not condition_is_readable(check.condition):
            why = f"{record.id}: 수치 조건을 읽지 못했습니다 — {check.condition!r}"
            problems.append(why)
            notes.append(why)
            unknown = True
            continue

        found = samples.get(check.name)
        if not found:
            why = f"{check.name} 지표가 수집되지 않았습니다"
            needs.append(why)
            notes.append(why)
            unknown = True
            continue

        met: list[str] = []
        clean = 0
        blank = 0
        for sample in found:
            where = f"{sample.label} · " if sample.label else ""
            when = sample.at or env.collected_at
            if fresh.stale(when, env.collected_at, freshness.get(sample.source)):
                seconds = fresh.age_seconds(when, env.collected_at)
                ago = f" ({fresh.describe(seconds)})" if seconds is not None else ""
                why = (
                    f"{check.name} — 마지막 수집 {fresh.label(when)}{ago}. "
                    f"그 뒤는 모릅니다. {sample.source} 수집을 확인하세요"
                )
                if why not in needs:
                    needs.append(why)
                    notes.append(why)
                unknown = True
                continue

            shown = f"{check.name} {sample.value} ({check.condition})"
            state = metric_state(sample.value, check.condition)
            if state is AxisState.SATISFIED:
                # 다른 카드도 걸릴 수 있으니 멈추지 않고 전부 모읍니다.
                met.append(f"{shown} — 조건 맞음 [{where}{fresh.label(when)}]")
            elif state is AxisState.UNSATISFIED:
                clean += 1
            else:
                # 값이 없습니다(NaN). **"봤고 안 맞음" 으로 세지 않습니다** — 예전에는
                # 멀쩡한 카드로 셌고, "!= 0" 같은 조건에는 NaN 이 맞아 버렸습니다.
                blank += 1

        if blank and not met:
            why = f"{check.name} 값이 비어 있습니다 — {len(found)}개 중 {blank}개. {found[0].source} 수집을 확인하세요"
            needs.append(why)
            notes.append(why)
            unknown = True

        if met:
            # **걸린 것만** 보여줍니다. 멀쩡한 카드까지 줄줄이 적으면 안 읽힙니다.
            notes += met
            if clean:
                notes.append(f"  (같은 지표 {len(found)}개 중 {len(met)}개가 걸렸습니다)")
            return AxisState.SATISFIED, notes, [], []
        if clean:
            notes.append(f"{check.name} ({check.condition}) — 조건에 맞는 것 없음 ({clean}개 확인)")

    if unknown:
        return AxisState.UNKNOWN, notes, needs, problems
    return AxisState.UNSATISFIED, notes, [], []


def gpu_models(env: Environment) -> list[str]:
    """환경이 말하는 하드웨어 모델명. `hardware`와 지표 라벨을 합칩니다.

    dcgm-exporter는 샘플마다 `modelName` 라벨을 답니다. 수집기가 hardware를
    안 채웠어도 지표가 있으면 모델을 압니다. 둘 다 없으면 빈 목록입니다.
    """
    found = list(env.hardware.values())
    for sample in env.metrics:
        name = sample.entity.get("modelName")
        if name and name not in found:
            found.append(name)
    return found


def _names(model: str, text: str) -> bool:
    """모델명 안에 이 이름이 **토막으로** 들어 있나.

    `A100`은 `NVIDIA A100-SXM4-40GB` 안에 있습니다. 그냥 부분 문자열로 보면
    `H200`이 `GH200`(Grace Hopper)에 걸립니다 — 다른 칩입니다. 앞뒤가 영숫자면
    다른 이름의 일부이므로 아닙니다.
    """
    # `?` 는 **숫자 하나**입니다. 카탈로그가 세대를 `H-x00` 으로 묶어 적어서
    # (H100·H200), 어댑터가 `H?00` 으로 옮겨 둡니다. 엔진은 H 가 무엇인지 모릅니다.
    shape = re.escape(model).replace(r"\?", "[0-9]")
    return re.search(rf"(?<![0-9A-Za-z]){shape}(?![0-9A-Za-z])", text, re.I) is not None


def model_note(record: IssueRecord, env: Environment) -> str | None:
    """레코드가 정의된 모델과 이 장비가 어긋나면 한 줄. 아니면 None.

    **판정을 바꾸지 않습니다.** 떨어뜨리지도 않습니다 — 시그니처가 찍혔다는 건
    그 일이 일어났다는 뜻이고, 어긋난 것은 환경 정보 쪽입니다.
    """
    if not record.models:
        return None
    here = gpu_models(env)
    if not here:
        return None
    if any(_names(m, text) for m in record.models for text in here):
        return None
    return (
        f"이 코드는 {', '.join(record.models)}에만 정의돼 있는데 "
        f"장비는 {', '.join(here)}입니다 — 로그 출처나 모델 정보를 확인하세요"
    )


def match(
    record: IssueRecord,
    env: Environment,
    masks: list[Mask],
    freshness: dict[str, str] | None = None,
    cleaned: Masked | None = None,
) -> tuple[Evidence | None, list[str]]:
    """레코드 하나를 환경과 대조합니다. (근거, 레코드·도구 문제)

    축이 하나도 안 걸리면 근거는 None입니다. **문제는 그래도 돌려줍니다** —
    잘못 쓰인 레코드가 후보에서 빠졌다는 이유로 조용히 사라지면 안 됩니다.

    축으로 쓰지 않는 것은 계산하지도, 근거에 싣지도 않습니다.
    Xid 79처럼 버전과 무관한 레코드는 드라이버가 죽어 버전을 못 읽어도 영향받지 않습니다.
    """
    states: dict[Axis, AxisState] = {}
    notes: list[str] = []
    needs: list[str] = []
    problems: list[str] = []
    hits: list[str] = []
    observed: list[str] = []
    devices: list[str] = []
    version = VersionMatch.AFFECTED
    stuck = False
    """못 본 축 중에 **더 받아도 안 풀리는** 것(레코드 문제만 있는 축)이 있는가."""

    def took(axis: Axis, state: AxisState, lines: list[str], missing: list[str], broken: list[str]) -> None:
        nonlocal stuck
        states[axis] = state
        notes.extend(lines)
        needs.extend(missing)
        problems.extend(broken)
        if state is AxisState.UNKNOWN and not missing:
            stuck = True

    if Axis.SIGNATURE in record.decided_by:
        if cleaned is None:
            cleaned = masked(env, masks)
        state, hits, lines, missing, broken, seen, devices = _signature_axis(
            record, env, masks, freshness, cleaned
        )
        took(Axis.SIGNATURE, state, lines, missing, broken)
        observed += seen

    if Axis.VERSION in record.decided_by:
        state, version, lines, missing, broken = _version_axis(record, env)
        took(Axis.VERSION, state, lines, missing, broken)

    if Axis.METRIC in record.decided_by:
        state, lines, missing, broken = _metric_axis(record, env, freshness or {})
        took(Axis.METRIC, state, lines, missing, broken)

    # 축이 하나도 안 걸리면 이 레코드는 아무 관련이 없습니다.
    # 정보가 없다는 이유만으로는 레코드를 끌어오지 않습니다. 그랬다가는 수집되지 않은
    # 로그 하나 때문에 모든 레코드가 "정보를 더 달라"고 하게 됩니다.
    #
    # 다만 **실제로 걸린 시그니처가 하나라도 있으면** 관련 있는 레코드입니다.
    # all(AND)을 쓰면 "Xid 48은 봤는데 dcgm을 못 받은" 상태가 생기는데, 그건
    # 관련 없음이 아니라 한 줄만 더 받으면 답이 나오는 상태입니다.
    #
    # 그리고 사건 축을 쓰는 레코드는 **사건 축을 봤는데 없으면** 버전이 맞아도 후보가
    # 아닙니다. 버전은 장애가 나든 말든 그대로라 "방금 난 일" 을 말해 주지 못합니다(§3-2).
    # 예전에는 축 하나라도 맞으면 후보라서, 로그를 봤는데 아무 일도 없는 서버에서 버전
    # 하나로 Possible 이 나왔습니다 — 버전만 보는 레코드에서 막은 오탐이 축을 섞은
    # 레코드로 새고 있었습니다(12/20).
    #
    # 사건 축을 **못 봤을** 뿐이면 그대로 후보입니다. 그 로그만 받으면 답이 나오니
    # 판정을 보류하고 요구합니다(tests/test_judge.py 의 pod_log 사례).
    symptoms = [a for a in record.decided_by if a.symptom]
    if not symptoms:
        relevant = AxisState.SATISFIED in states.values()
    elif hits or any(states.get(a) is AxisState.SATISFIED for a in symptoms):
        relevant = True
    else:
        relevant = (
            AxisState.SATISFIED in states.values() and AxisState.UNSATISFIED not in states.values()
        )
    if not relevant:
        return None, problems

    if stuck:
        # 레코드를 고쳐야만 풀리는 축이 있으면, 나머지를 다 받아도 Known 이 안 됩니다.
        # 그런데 요구하면 사람은 받아 오고, 다시 돌려도 그대로입니다. 요구하지 않습니다.
        # 무엇을 못 봤는지는 근거(notes)에 그대로 남습니다.
        needs = []

    mismatch = model_note(record, env)
    if mismatch:
        notes.append(mismatch)

    return Evidence(
        devices=devices,
        old=_all_old(observed, cleaned, env, freshness or {}),
        record_id=record.id,
        severity=record.severity,
        axes=record.decided_by,
        states=states,
        signature_hits=hits,
        observed=observed,
        version=version,
        notes=notes,
        needs=needs,
        problems=problems,
    ), problems


def _all_old(observed: list[str], cleaned: Masked | None, env: Environment, freshness: dict) -> bool:
    """걸린 줄이 **전부** 허용치보다 오래전에 찍혔나. 시각을 못 읽은 줄이 있으면 아니라고 봅니다."""
    if not observed or not cleaned:
        return False
    found = 0
    for raw in observed:
        for source, (_, _, stamps, _) in cleaned.items():
            if raw in stamps:
                if not fresh.stale(stamps[raw], env.collected_at, freshness.get(source)):
                    return False
                found += 1
                break
        else:
            if not raw.startswith("… "):  # "같은 시그니처 n줄 더" 표시는 줄이 아닙니다
                return False
    return found > 0


def stale_sources(env: Environment, freshness: dict[str, str]) -> list[str]:
    """수집이 멎은 소스. **레코드와 상관없이 환경만 보고** 셉니다.

    묵었다는 건 레코드의 성질이 아니라 수집기의 성질입니다. 레코드에 매달면
    두 가지가 어긋납니다. 같은 말이 걸린 레코드 수만큼 나오고, 더 나쁘게는
    **걸린 레코드가 하나도 없을 때 아무 말도 안 나옵니다.** 지표만 보는 레코드는
    값이 묵으면 축이 UNKNOWN 이 되어 후보에서 빠지거든요 — 모니터링이 멎은
    바로 그 순간에 "걸리는 레코드가 없습니다"가 나옵니다.

    허용치를 선언하지 않은 소스는 묵었다고 하지 않습니다. 모르는 것을
    "묵었다"로 바꾸는 것도 추측입니다(`freshness.stale`).
    """
    newest: dict[str, tuple[int, str]] = {}
    for source, at in [(o.source, o.at) for o in env.observations] + [
        (m.source, m.at) for m in env.metrics
    ]:
        when = at or env.collected_at
        age = fresh.age_seconds(when, env.collected_at)
        if age is None or when is None:
            continue
        if source not in newest or age < newest[source][0]:
            newest[source] = (age, when)

    out: list[str] = []
    for source in sorted(newest):
        age, when = newest[source]
        if fresh.stale(when, env.collected_at, freshness.get(source)):
            out.append(
                f"{source} — 마지막 수집 {fresh.label(when)} ({fresh.describe(age)}),"
                f" 허용치 {freshness[source]}. 그 뒤에 난 일은 못 봤습니다"
            )
    return out


def _all_met(e: Evidence) -> bool:
    return all(s is AxisState.SATISFIED for s in e.states.values())


def _happened(e: Evidence) -> bool:
    """**사건 축이 맞았나** — 무슨 일이 실제로 있었다는 증거가 있나.

    시그니처가 반만 걸린 것(48 은 왔는데 같이 와야 할 63 이 없음)이나 버전만 맞은
    것은 아닙니다. "혼자 났나" 를 셀 때와, 판정 서버가 줄을 남길 때 씁니다.
    """
    return any(e.states.get(a) is AxisState.SATISFIED for a in e.axes if a.symptom)


def _blocked_only_by_missing_info(e: Evidence) -> bool:
    """못 본 것만 없으면 Known이었을 레코드인가.

    이게 참이면 추측해서 Possible을 내는 대신 정보를 요구합니다.
    안 맞은 축이 하나라도 있으면(UNSATISFIED) 그건 진짜 답이므로 요구하지 않습니다.
    """
    values = e.states.values()
    if not e.needs:
        return False  # 더 수집해도 안 풀리는 문제라면 요구하지 않습니다
    return AxisState.UNKNOWN in values and AxisState.UNSATISFIED not in values


def _only_on(e: Evidence, won: list[str], record: IssueRecord, masks: list[Mask]) -> Evidence:
    """규칙이 **이긴 장치**의 근거만 남깁니다.

    규칙 57 이 5e 에서는 이기고 3b 에서는 20 에 졌으면, 57 의 근거에 3b 가 남으면
    안 됩니다 — 3b 에 답이 둘 붙고, 20 은 "57 을 접었다" 고 말하는데 57 이 3b 를
    달고 또 나옵니다(12/20). 장치별 근거 줄은 `[PCI_ADDR 0000:3b:00]` 처럼 머리가
    붙어 있고, 원본 줄은 마스크로 어느 장치인지 다시 뽑습니다.
    """
    lost = [d for d in e.devices if d not in won]
    if not lost:
        return e
    tags = tuple(f"[{record.per} {d}] " for d in lost)
    notes = [n for n in e.notes if not n.startswith(tags)]
    sources = list(dict.fromkeys(s.source for s in record.every_signature))
    observed: list[str] = []
    dropped = False
    for raw in e.observed:
        if raw.startswith("… "):  # "같은 시그니처 n줄 더" 는 바로 앞 줄의 장치를 따릅니다
            if not dropped:
                observed.append(raw)
            continue
        who = next(
            (d for s in sources if (d := _identity(raw, s, record.per, masks)) is not None), None
        )
        dropped = who in lost
        if not dropped:
            observed.append(raw)
    return replace(e, devices=list(won), notes=notes, observed=observed)


def _first_rule_only(
    evidence: list[Evidence], by_id: dict[str, IssueRecord], masks: list[Mask] | None = None
) -> list[Evidence]:
    """같은 규칙표(`policy`)에서는 **장치마다 먼저 맞은 규칙 하나만** 답으로 둡니다.

    벤더가 그렇게 정했습니다 — *Once a match is found, additional processing will not
    occur.* 그리고 규칙은 **카드 하나의** Xid 들을 놓고 읽는 것이라 카드마다 따로
    고릅니다. 3b 카드의 48 과 5e 카드의 63 은 각자 자기 규칙이 있습니다.

    뒤에 맞은 규칙은 버리지 않고 이긴 규칙의 `folded` 에 이름을 남깁니다.
    규칙표 레코드는 **다 맞았을 때만** 의미가 있습니다. 반쯤 걸린 규칙을 Possible 로
    올리면 규칙 수십 개가 늘 반쯤 걸려 화면을 덮습니다.
    """
    def rank(e: Evidence) -> tuple:
        order = by_id[e.record_id].order
        return (order is None, order or 0, e.record_id)

    out: list[Evidence] = []
    ruled: dict[str, list[Evidence]] = {}
    for e in evidence:
        record = by_id[e.record_id]
        if not record.policy:
            out.append(e)
        elif _all_met(e):
            ruled.setdefault(record.policy, []).append(e)

    for found in ruled.values():
        found.sort(key=rank)
        # 장치마다 이긴 규칙. 장치를 모르는 규칙(`per` 없음)은 한 장치로 칩니다.
        winner: dict[str, str] = {}
        for e in found:
            for device in e.devices or [""]:
                winner.setdefault(device, e.record_id)
        for e in found:
            # 이 규칙이 **이긴** 장치만. 다른 장치에서 맞았어도 거기서 졌으면 거기 답이 아닙니다.
            mine = [d for d in (e.devices or [""]) if winner[d] == e.record_id]
            if not mine:
                continue
            beaten = sorted(
                {o.record_id for o in found if o is not e and set(o.devices or [""]) & set(mine)
                 and rank(o) > rank(e)},
                key=lambda rid: rank(next(x for x in found if x.record_id == rid)),
            )
            if e.devices:
                e = _only_on(e, mine, by_id[e.record_id], masks or [])
            notes = list(e.notes)
            if beaten:
                notes.append(f"같은 규칙표에서 뒤라서 접은 규칙: {', '.join(beaten)}")
            out.append(replace(e, folded=beaten, notes=notes))
    return out


def _acted(answers: list[Evidence], by_id: dict[str, IssueRecord]) -> list[Evidence]:
    """근거마다 **실제로 해야 하는 것**을 붙입니다.

    벤더 문서에 "Solo / Not Solo"로 갈리는 조치가 있습니다. Xid 45는 혼자 났으면
    Fabric Manager 재시작이고, 다른 Xid와 같이 났으면 그쪽을 따릅니다. 94·95는
    혼자 났을 때만 신고합니다. 레코드 하나로 둘 다 말할 수 없어서 `alone`이 있습니다.

    **혼자인지는 사건 축으로만 셉니다.** 버전만 보는 레코드는 "방금 난 일"이 아니라
    같이 걸렸어도 혼자가 아니게 만들지 않습니다.
    """
    # 규칙표 레코드(`policy`)는 같은 줄을 **해석**하는 것이지 다른 사건이 아닙니다.
    # 그걸 세면 Xid 79 한 줄에 "규칙 46" 이 같이 떠서 혼자가 아니게 됩니다.
    #
    # 반쯤 걸린 레코드도 세지 않습니다. 45 한 줄에 "45 와 63" 레코드가 반쯤 걸렸다고
    # 혼자가 아니게 되면, 혼자 난 45 에 "다른 Xid 를 따르라" 가 나옵니다(12/20).
    events = [e for e in answers if not by_id[e.record_id].policy and _happened(e)]
    out: list[Evidence] = []
    for e in answers:
        record = by_id[e.record_id]
        solo = len(events) == 1 and events[0] is e
        chosen = record.alone if (solo and record.alone) else record.workaround
        out.append(replace(e, action=chosen))
    return out


def judge(
    records: list[IssueRecord],
    env: Environment,
    masks: list[Mask] | None = None,
    freshness: dict[str, str] | None = None,
) -> Judgement:
    """전체 레코드를 대조해 판정합니다.

    - Known: 선언한 축을 **전부** 봤고 전부 맞았고, 검증된 레코드다.
    - **Incomplete**: Known이 없고, 못 본 것만 없었으면 Known이었을 레코드가 있다.
      추측하지 않고 무엇이 필요한지 알립니다.
    - Possible: 걸리기는 하는데 안 맞은 축이 있거나, 아직 검증되지 않은 레코드다.
    - Unknown: 걸리는 레코드가 없다.

    그리고 **수집이 멎었으면 판정이 무엇이든 같이 말합니다.** 묵은 지표 위에서
    "걸리는 레코드가 없습니다"는 거짓말에 가깝습니다.

    **버전만 보는 레코드는 답에 쓰지 않습니다.** 버전은 장애가 나든 말든 그대로라
    "방금 난 일"을 말해주지 못합니다. 그걸 섞으면 로그가 조용한 서버에서도
    "알려진 문제입니다"가 나옵니다. 걸린 건 `context`로 따로 돌려줍니다 — 숨기지는
    않습니다. 원인일 수도 있으니까요.
    """
    masks = masks or []
    freshness = freshness or {}
    # 수집이 멎었는지는 **레코드를 보기 전에** 정합니다. 판정이 무엇이든 같이 나갑니다.
    stale = stale_sources(env, freshness)
    # 철회된 레코드는 새 판정에 쓰지 않습니다. 지우지는 않습니다 — 과거 판정을
    # 설명해야 하니까요. 점검(`t2 scan`)은 이미 이렇게 하고 있었는데 판정만
    # 안 하고 있었습니다. 벤더가 공지를 철회하면 **없는 문제를 보고**하게 됩니다.
    records = [r for r in records if not r.withdrawn]
    # 가린 글은 레코드와 무관합니다. 한 번 만들어 전부에 돌려씁니다.
    cleaned = masked(env, masks)
    looked = [match(r, env, masks, freshness, cleaned) for r in records]
    evidence = [e for e, _ in looked if e is not None]
    by_id = {r.id: r for r in records}

    # 급한 것을 위로. 심각도는 **레코드가 선언**하고 엔진은 순서만 매깁니다.
    # 판정은 안 바뀝니다 — 걸린 건 다 나오고 순서만 정합니다.
    evidence = [
        # 규칙표는 이긴 장치의 줄만 남으므로, "전부 오래전 줄" 인지도 남은 줄로 다시 봅니다.
        replace(e, old=_all_old(e.observed, cleaned, env, freshness)) if by_id[e.record_id].policy else e
        for e in _first_rule_only(evidence, by_id, masks)
    ]
    evidence.sort(key=lambda e: (e.severity.rank, e.record_id))
    answers = _acted([e for e in evidence if any(a.symptom for a in e.axes)], by_id)
    context = [
        replace(e, action=by_id[e.record_id].workaround)
        for e in evidence
        if not any(a.symptom for a in e.axes)
    ]
    verified = [e for e in answers if by_id[e.record_id].status is Status.VERIFIED]

    known = [e for e in verified if _all_met(e)]
    problems: list[str] = []
    for _, broken in looked:  # 후보에서 빠진 레코드의 문제도 알립니다
        for why in broken:
            if why not in problems:
                problems.append(why)

    def split(found: list[Evidence]) -> tuple[list[Evidence], list[Evidence]]:
        """(사건, 조합 규칙). 규칙표 레코드는 `rules` 로 따로 냅니다."""
        return (
            [e for e in found if not by_id[e.record_id].policy],
            [e for e in found if by_id[e.record_id].policy],
        )

    if known:
        happened, ruled = split(known)
        return Judgement(Verdict.KNOWN, happened, context, rules=ruled, problems=problems, stale=stale)

    blocked = [e for e in verified if _blocked_only_by_missing_info(e)]
    if blocked:
        needs: list[str] = []
        for e in blocked:
            for why in e.needs:
                if why not in needs:
                    needs.append(why)
        happened, ruled = split(blocked)
        return Judgement(
            Verdict.INCOMPLETE, happened, context, rules=ruled, needs=needs, problems=problems, stale=stale
        )

    if answers:
        happened, ruled = split(answers)
        return Judgement(Verdict.POSSIBLE, happened, context, rules=ruled, problems=problems, stale=stale)

    return Judgement(Verdict.UNKNOWN, [], context, problems=problems, stale=stale)
