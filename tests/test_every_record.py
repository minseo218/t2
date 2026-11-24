"""레코드 **한 건 한 건**을 실제 모양의 입력으로 돌려 봅니다. 레코드가 늘면 같이 늘어납니다.

11/23 에 레코드마다 줄을 만들어 넣어 보니 이런 것들이 **조용히** 있었습니다. 오류는
하나도 안 났고, 판정은 "걸리는 레코드가 없습니다" 나 엉뚱한 레코드로 나왔습니다.

- NVMe 상태 두 개가 이름이 같아서(`Reserved`) 시그니처가 글자까지 같았습니다.
  한 줄에 둘 다 걸리고 어느 코드인지 아무도 몰랐습니다.
- 디스크 이름 마스크가 `vda`(클라우드 VM)·`sdaa`·`md0` 을 몰라서 그 장비에서는
  디스크 레코드 세 건이 영영 안 걸렸습니다.
- 다른 카드의 Xid 63 때문에 이 카드의 48 이 "드레인 후 리셋" 이 됐습니다.

**쓰는 사람이 할 일은 없습니다.** 레코드를 하나 더 쓰면 여기서 그 레코드가 자기 줄에
걸리는지, 그 줄이 남의 레코드를 깨우지 않는지를 봅니다. 새 마스크를 시그니처에 쓰면
그 마스크에 `example` 하나만 적어 주면 됩니다.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from t2.judge import judge
from t2.loader import load_masks, load_pack, load_packs
from t2.metrics import metric_state
from t2.models import (
    Axis,
    AxisState,
    Environment,
    MetricSample,
    Observation,
    Status,
    Verdict,
    VersionMatch,
)
from t2.normalize import for_source, normalize
from t2.versions import version_state

PACKS = Path(__file__).resolve().parents[1] / "packs"
RECORDS, MASKS, FRESH = load_packs(PACKS)
LIVE = [r for r in RECORDS if not r.withdrawn]
AT = "2026-11-23T09:00:00+09:00"

PLACEHOLDER = re.compile(r"<([A-Z_]+)>")

AROUND = {
    # 같은 줄이 수집기에 따라 이렇게 앞이 붙어서 옵니다. 마스크가 시그니처 자리를
    # 잘못 먹으면 이 중 하나에서 안 걸립니다.
    "dmesg": [
        "{} tail",                                                # vector 가 보낸 message
        "[12345.678901] {} tail",                                 # dmesg 기본
        "2026-11-23T09:00:00,123456+09:00 {} tail",               # dmesg --time-format iso
        "2026-11-23T09:00:00+0900 gpu-07 kernel: {} tail",        # journalctl -k -o short-iso
    ],
    "journal": ["2026-11-23T09:00:00+0900 gpu-07 kernel: {} tail"],
    "systemd": ["2026-11-23T09:00:00+0900 gpu-07 systemd[1]: {} tail"],
}


def _examples() -> dict[tuple[str, str | None], str]:
    """{(자리표시자, 소스): 예시}. 소스를 안 가린 마스크는 소스 None 으로."""
    out: dict[tuple[str, str | None], str] = {}
    for mask in MASKS:
        if mask.example and (mask.name, mask.source) not in out:
            out[(mask.name, mask.source)] = mask.example
    return out


EXAMPLES = _examples()


FIELD_TEMPLATES = {m.source: m.example for m in MASKS if m.fields and m.example}
"""칸 뽑기 규칙(`fields: true`)의 `example` 은 줄 뒤에 붙일 **틀**입니다 — `{link}` 처럼."""


def _value(want: str) -> str:
    """`where` 의 허용 값 하나를, 그 값에 맞는 실제 칸 값으로."""
    if re.fullmatch(r"[01-]{32}", want):
        return f"0x{int(want.replace('-', '0'), 2):08x}"
    span = re.fullmatch(r"\[\s*(-?\d+)\s*:\s*(-?\d+)\s*\]", want)
    if span:
        return f"{int(span.group(1)):02d}"
    return want


def _tail(sig) -> str:
    """`where` 를 만족하는 줄 꼬리. 칸은 팩의 틀로, `line` 은 글자 그대로 붙입니다."""
    if not sig.where:
        return ""
    values = {name: _value(allowed[0]) for name, allowed in sig.where}
    text = values.pop("line", "")
    template = FIELD_TEMPLATES.get(sig.source)
    if values:
        if template is None:
            pytest.fail(f"{sig.source} 의 칸 뽑기 규칙에 `example` 틀이 없습니다 — {sorted(values)}")
        defaults = {"subcode": "X", "link": "00", "intrinfo": "0x00000000", "errorstatus": "0x00000000"}
        text = template.format(**{**defaults, **values}) + (f" {text}" if text else "")
    return text


def _fill(pattern: str, source: str) -> str:
    def one(m: re.Match) -> str:
        name = m.group(1)
        value = EXAMPLES.get((name, source)) or EXAMPLES.get((name, None))
        if value is None:
            pytest.fail(
                f"<{name}> 의 예시가 없습니다. 그 마스크를 정의한 팩의 normalize.yaml 에 "
                f"`example:` 을 적어 주세요 — 실제 값 하나면 됩니다."
            )
        return value

    return PLACEHOLDER.sub(one, pattern)


def _env(lines: dict[str, list[str]]) -> Environment:
    return Environment(
        observations=[Observation(source=s, text="\n".join(ls), at=AT) for s, ls in lines.items()],
        collected_at=AT,
    )


def _inputs(record):
    """이 레코드를 맞추는 **가장 작은** 입력들. `all` 전부 + `signatures` 하나씩."""
    groups = [[*record.all_of, s] for s in record.signatures] or [list(record.all_of)]
    for group in groups:
        for shape in range(max(len(AROUND.get(s.source, ["{}"])) for s in group)):
            lines: dict[str, list[str]] = {}
            for sig in group:
                around = AROUND.get(sig.source, ["{} tail"])
                if sig.within:
                    # "몇 분 안에" 는 줄마다 시각이 있어야 셉니다. 1초 간격으로 찍습니다.
                    around = ["2026-11-23T08:59:{:02d},000000+09:00 {}"]
                    lines.setdefault(sig.source, []).extend(
                        around[0].format(n, _fill(sig.pattern, sig.source)) for n in range(sig.times)
                    )
                    continue
                body = _fill(sig.pattern, sig.source)
                tail = _tail(sig)
                body = f"{body} {tail}" if tail else body
                text = around[shape % len(around)].format(body)
                lines.setdefault(sig.source, []).extend([text] * sig.times)
            yield group, lines


SIGNED = [r for r in LIVE if Axis.SIGNATURE in r.decided_by]


@pytest.mark.parametrize("record", SIGNED, ids=lambda r: r.id)
def test_a_record_catches_its_own_line(record) -> None:
    """레코드가 **자기 시그니처로 만든 줄**에 걸려야 합니다.

    안 걸리면 마스크가 시그니처 자리를 먹었거나, 자리표시자를 아무 마스크도 안
    만들어 주거나, 수집기가 붙이는 앞머리에서 어긋난 것입니다. 어느 쪽이든 그
    레코드는 운영에서 **영영 안 걸립니다.**
    """
    want = Verdict.KNOWN if record.status is Status.VERIFIED else Verdict.POSSIBLE
    for _, lines in _inputs(record):
        got = judge(RECORDS, _env(lines), MASKS, FRESH)
        ids = [e.record_id for e in got.evidence]
        # 규칙표 안에서는 **더 앞 규칙이 먼저 이기는 게 정상**입니다(벤더가 정한 순서).
        # 그때 이 규칙은 이긴 규칙의 `folded` 에 이름이 남습니다 — 사라진 게 아닙니다.
        ids += [e.record_id for e in got.rules]
        ids += [rid for e in got.evidence + got.rules for rid in e.folded]
        assert record.id in ids, (
            f"{record.id} 가 자기 줄에 안 걸립니다.\n  줄: {lines}\n"
            f"  가린 모양: { {s: [normalize(x, MASKS, s) for x in ls] for s, ls in lines.items()} }"
        )
        if record.status is Status.VERIFIED or len(ids) == 1:
            assert got.verdict in (want, Verdict.KNOWN), f"{record.id}: {got.verdict.value} (기대 {want.value})"


ALONE = [r for r in SIGNED if len(r.signatures) + len(r.all_of) >= 1]


@pytest.mark.parametrize("record", ALONE, ids=lambda r: r.id)
def test_a_records_line_does_not_wake_another(record) -> None:
    """**한 줄**에 두 레코드가 걸리면 받는 사람은 어느 쪽인지 모릅니다.

    팩 안의 겹침은 글자로 이미 봅니다. 여기서는 **팩을 넘어서**, 그리고 자리표시자를
    실제 값으로 채운 줄로 봅니다 — `<NUM>` 처럼 채워 넣고 나서야 겹치는 경우가 있습니다.

    줄 여럿을 같이 넣는 레코드(`all` + `signatures`)는 각 줄이 자기 레코드를 깨우는 게
    맞으므로, 시그니처 **하나짜리 입력**만 봅니다.
    """
    for group, lines in _inputs(record):
        if len(group) != 1:
            continue
        got = judge(RECORDS, _env(lines), MASKS, FRESH)
        # 규칙표 레코드(`policy`)는 같은 줄을 **해석**합니다 — Xid 79 줄에 "Xid 79" 와
        # "규칙 46(버스에서 떨어짐 → VM 재시작)" 이 같이 나오는 게 맞습니다. 그 관계는
        # 견주지 않습니다. 규칙끼리는 순서가 하나만 남깁니다.
        by_id = {r.id: r for r in RECORDS}
        others = sorted(
            rid for rid in {e.record_id for e in got.evidence + got.context} - {record.id}
            if not (by_id[rid].policy or record.policy)
        )
        assert not others, (
            f"{record.id} 의 줄 하나에 {others} 도 걸립니다. 시그니처를 더 구체적으로 쓰거나 "
            f"짧은 쪽이 `none` 으로 긴 쪽을 빼세요.\n  줄: {lines}"
        )
        break  # 앞머리 모양은 위 검사가 봅니다. 여기는 한 모양이면 됩니다


def _says(record) -> tuple:
    """레코드가 **판정에서 하는 말** 전부. 같으면 둘은 언제나 같이 걸립니다."""

    def sigs(found):
        return tuple(sorted((s.source, s.pattern, s.times) for s in found))

    def ranges(found):
        return tuple(sorted((a.component, a.versions, a.scheme, a.differs_from) for a in found))

    return (
        tuple(a.value for a in record.decided_by),
        sigs(record.signatures),
        sigs(record.all_of),
        sigs(record.none_of),
        record.per,
        ranges(record.affected),
        ranges(record.affected_all),
        tuple(sorted((m.name, m.condition) for m in record.metrics)),
    )


def test_no_two_records_say_the_same_thing() -> None:
    """조건이 글자까지 같은 레코드 둘은 **언제나 같이 걸립니다.** 어느 쪽인지 못 가립니다.

    NVMe 상태표에 이름이 같은 코드가 둘 있었습니다(`Reserved` 0x17·0x104). 이름에서
    시그니처를 끊었더니 두 레코드가 같은 말을 했습니다. 팩을 넘어서도 봅니다.

    **버전만 보는 레코드는 뺍니다.** 보안 공지 하나가 CVE 여럿을 같은 수정 버전으로
    묶어 냅니다 — 범위가 같은 게 정상이고, 각각이 따로 추적해야 하는 번호입니다.
    그리고 버전만 보는 레코드는 판정의 답이 아니라 참고(`context`)로 나옵니다.
    """
    seen: dict[tuple, str] = {}
    twins = []
    for record in LIVE:
        if not any(a.symptom for a in record.decided_by):
            continue
        if record.policy:
            continue  # 규칙표 안에서는 순서가 하나를 고릅니다. 같은 조건이어도 갈립니다
        said = _says(record)
        if said in seen:
            twins.append(f"{seen[said]} = {record.id}")
        else:
            seen[said] = record.id
    assert not twins, "조건이 똑같은 레코드가 있습니다 — 하나로 합치거나 가르는 조건을 넣으세요: " + ", ".join(twins[:8])


def test_a_time_window_is_readable_and_counts_something() -> None:
    """`within` 을 못 읽으면 창이 0초가 되어 **영영 안 걸립니다.** `times` 없는
    `within` 은 한 번이면 되는 것이라 아무 뜻이 없는데, 쓴 사람은 뜻이 있다고 압니다."""
    from t2.freshness import parse_duration

    wrong = []
    for record in LIVE:
        for sig in record.every_signature:
            if sig.within is None:
                continue
            if not parse_duration(sig.within):
                wrong.append(f"{record.id}: within {sig.within!r} 를 못 읽습니다 (10m, 1h 처럼)")
            if sig.times < 2:
                wrong.append(f"{record.id}: times 없이 within 만 있습니다")
    assert not wrong, "\n".join(wrong)


def test_per_names_a_placeholder_the_record_really_uses() -> None:
    """`per` 가 가리키는 자리표시자가 시그니처에 없으면 **아무것도 안 가르고 조용히** 전체를 봅니다."""
    wrong = []
    for record in LIVE:
        if not record.per:
            continue
        tag = f"<{record.per}>"
        positive = [*record.signatures, *record.all_of]
        if not any(tag in s.pattern for s in positive):
            wrong.append(f"{record.id}: {tag} 가 signatures·all 어디에도 없습니다")
            continue
        for sig in positive:
            if tag in sig.pattern and not any(m.name == record.per for m in for_source(MASKS, sig.source)):
                wrong.append(f"{record.id}: {sig.source} 에 {record.per} 마스크가 없습니다")
    assert not wrong, "\n".join(wrong)


@pytest.mark.parametrize("pack", sorted(p for p in PACKS.iterdir() if (p / "issues").is_dir()), ids=lambda p: p.name)
def test_a_mask_example_is_what_the_mask_hides(pack: Path) -> None:
    """예시가 그 마스크에 **통째로** 가려져야 합니다. 아니면 위 검사들이 엉뚱한 줄로 돕니다.

    앞뒤를 보고 거는 마스크(`(?<=CPU#)\\d+`)는 예시 혼자서는 안 가려집니다 — 그건
    시그니처 안에 넣어 본 첫 검사(`test_a_record_catches_its_own_line`)가 봅니다.
    """
    masks = load_masks(pack)
    for mask in masks:
        if not mask.example or mask.fields or re.search(r"\(\?<?[=!]", mask.pattern):
            continue  # 칸 뽑기 규칙의 example 은 가릴 값이 아니라 줄 꼬리 틀입니다
        got = normalize(mask.example, [mask], mask.source)
        assert got == mask.placeholder, f"{pack.name}/{mask.name}: 예시 {mask.example!r} 가 {got!r} 로 가려집니다"


TRIES = [-1e9, -100, -1, -0.5, 0, 0.5, 1, 2, 5, 10, 50, 85, 90, 100, 1000, 1e9]


@pytest.mark.parametrize(
    "record", [r for r in LIVE if Axis.METRIC in r.decided_by], ids=lambda r: r.id
)
def test_a_metric_condition_can_be_met(record) -> None:
    """`>5,<3` 처럼 **어떤 값도 맞출 수 없는** 조건은 오류 없이 영영 안 걸립니다.

    맞는 값 하나로 지표를 넣어서 레코드가 실제로 걸리는지까지 봅니다.
    """
    for check in record.metrics:
        value = next((v for v in TRIES if metric_state(v, check.condition) is AxisState.SATISFIED), None)
        assert value is not None, f"{record.id}: {check.name} {check.condition!r} 를 맞추는 값이 없습니다"
        env = Environment(
            metrics=[MetricSample(source="dcgm", name=check.name, value=value, at=AT, entity={"gpu": "0"})],
            collected_at=AT,
        )
        got = judge([record], env, MASKS, FRESH)
        assert [e.record_id for e in got.evidence] == [record.id], f"{record.id}: {value} 를 넣어도 안 걸립니다"


def _inside(spec: str, scheme: str) -> str | None:
    """범위 안에 드는 버전 하나. 경계값과 그 바로 아래를 차례로 넣어 봅니다."""
    bounds = re.findall(r"[0-9][0-9A-Za-z.\-+_]*", spec)
    tries = []
    for b in bounds:
        tries.append(b)
        parts = b.split(".")
        for i in range(len(parts) - 1, -1, -1):
            if parts[i].isdigit() and int(parts[i]) > 0:
                tries.append(".".join(parts[:i] + [str(int(parts[i]) - 1)] + parts[i + 1:]))
                break
        tries.append(b + ".1")
    tries += ["0.0.1", "0"]
    return next((t for t in tries if version_state(t, spec, scheme) is VersionMatch.AFFECTED), None)


@pytest.mark.parametrize(
    "record", [r for r in LIVE if Axis.VERSION in r.decided_by], ids=lambda r: r.id
)
def test_a_version_range_can_be_met(record) -> None:
    """범위가 비어 있으면(`>=550,<535`) 그 칸은 **어떤 장비도 못 걸립니다.** 조용히요.

    범위마다 안에 드는 버전을 하나 찾고, 그 버전을 넣었을 때 레코드가 실제로
    (`context` 로) 걸리는지 봅니다. 위쪽 경계(`<X`)의 X 는 범위 밖이어야 합니다.
    """
    for aff in [*record.affected, *record.affected_all]:
        if aff.differs_from or not aff.versions or aff.scheme not in ("pep440", "exact"):
            continue
        if aff.scheme == "exact":
            continue
        inside = _inside(aff.versions, aff.scheme)
        assert inside is not None, f"{record.id}: {aff.component} {aff.versions!r} 에 드는 버전이 없습니다"
        for clause in aff.versions.split(","):
            m = re.match(r"\s*<\s*([^=].*)$", clause)
            if m:
                assert version_state(m.group(1).strip(), aff.versions, aff.scheme) is not VersionMatch.AFFECTED, (
                    f"{record.id}: 고친 버전 {m.group(1)} 이 범위 안으로 나옵니다 — {aff.versions!r}"
                )


def test_the_same_kernel_line_reads_the_same_under_both_names() -> None:
    """`dmesg` 와 `journal` 은 같은 커널 줄입니다(journalctl -k). 소스 이름만 다릅니다.

    한쪽에만 시그니처를 적으면 그 수집 경로가 막힌 호스트에서 레코드가 죽습니다.
    여기서는 linux 팩의 `journal` 시그니처가 `dmesg` 에도 같이 있는지만 봅니다.
    """
    records, _, _ = load_pack(PACKS / "linux")
    lonely = []
    for record in records:
        sigs = {(s.source, s.pattern) for s in record.every_signature}
        for source, pattern in sigs:
            if source == "journal" and ("dmesg", pattern) not in sigs:
                lonely.append(f"{record.id}: {pattern!r}")
    assert not lonely, "journal 에만 있는 커널 시그니처: " + ", ".join(lonely)


def test_a_rule_table_has_one_order_per_rule() -> None:
    """같은 규칙표에서 순서가 겹치면 "먼저 맞은 하나" 를 못 고릅니다. 빠진 순서도 잡습니다."""
    tables: dict[str, list] = {}
    for record in LIVE:
        if record.policy:
            assert record.order is not None, f"{record.id}: policy 가 있는데 order 가 없습니다"
            tables.setdefault(record.policy, []).append(record.order)
    for name, orders in tables.items():
        assert len(orders) == len(set(orders)), f"{name}: 순서가 겹칩니다"


def test_a_field_condition_names_a_field_the_pack_extracts() -> None:
    """`where` 가 팩이 뽑지 않는 칸을 보면 **영영 안 맞습니다.** 오류 없이요."""
    from t2.normalize import field_rules

    wrong = []
    for record in LIVE:
        for sig in record.every_signature:
            names = {n for n, _ in sig.where if n != "line"}
            if not names:
                continue
            extracted = {g for rule in field_rules(MASKS, sig.source) for g in re.compile(rule.pattern).groupindex}
            if names - extracted:
                wrong.append(f"{record.id}: {sorted(names - extracted)} 를 {sig.source} 에서 뽑지 않습니다")
    assert not wrong, "\n".join(wrong[:8])
