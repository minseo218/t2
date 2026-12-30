"""t2 명령어."""

from __future__ import annotations

import argparse
import os
import sys
import json
from pathlib import Path

from . import __version__
from .judge import judge
from .loader import load_environment, load_pack, load_packs
from .models import (
    SEVERITY_LABEL,
    Applies,
    Axis,
    Environment,
    Finding,
    ScanDiff,
    ScanResult,
    Status,
    Verdict,
)
from .ingest import from_pack, ingest
from .scan import diff, scan, snapshot, upgrade_options
from .verify import Problem, check

_PACKS = os.environ.get("T2_PACKS") or "packs"
"""팩 디렉터리 기본값. 서버에 깔면 저장소 밖에서 돌므로 환경변수로도 받습니다."""

_LABEL = {
    Verdict.KNOWN: "Known — 알려진 문제입니다",
    Verdict.POSSIBLE: "Possible — 비슷한 레코드가 있습니다",
    Verdict.UNKNOWN: "Unknown — 걸리는 레코드가 없습니다",
    Verdict.INCOMPLETE: "판정 보류 — 판정에 필요한 정보가 없습니다",
}

EXIT_INCOMPLETE = 2
"""판정을 못 냈다는 뜻. 스크립트가 이걸 보고 다시 수집하게 합니다."""

EXIT_FINDING = 1
"""점검에서 걸리는 레코드가 있다는 뜻. 배포 전 게이트가 이걸 보고 막습니다."""

_APPLIES = {
    Applies.YES: "해당",
    Applies.CONDITIONAL: "조건부",
    Applies.UNCHECKED: "확인 못 함",
}


def _decode_table(packs: Path) -> list:
    """팩이 디코드 표를 들고 있으면 씁니다. 없으면 빈 목록.

    **엔진이 아니라 여기서 합니다.** `judge()`는 분야를 모르는 채로 둡니다 —
    NVLink 레지스터를 아는 순간 엔진이 아니라 NVIDIA 도구가 됩니다.
    판정은 그대로고, 이건 걸린 줄에 **무엇을 해야 하는지**를 덧붙이는 것뿐입니다.
    """
    from . import nvlink5

    table: list = []
    for path in sorted(packs.glob(f"*/{nvlink5.FILE}")):
        table += nvlink5.load(path)
    return table


def _decoded(raw: str, table: list, driver: str | None) -> list[str]:
    """걸린 줄 하나에 붙일 조치. 디코드 대상이 아니면 빈 목록입니다.

    번호가 같아도 **줄마다 답이 다릅니다.** Xid 144 SAW_MVB 는 ErrStatus 가
    0x1이면 조치 불필요, 0x2면 GPU 리셋입니다. 레코드 하나로는 둘 다 "높음"이라
    말할 수밖에 없어서, 걸린 줄 옆에 붙여 줍니다.
    """
    from . import nvlink5
    from .xid import ACTIONS

    if not table:
        return []
    event = nvlink5.parse(raw)
    if event is None:
        return []
    got = nvlink5.decode(event, table, driver)
    if not got.rows:
        return [f"풀지 못했습니다 — {got.note or '표에 맞는 줄이 없습니다'}"]

    out = [f"ErrStatus 0x{event.err_status:08x} → {ACTIONS.get(r.immediate, r.immediate)}" for r in got.rows]
    if not got.settled:
        out.insert(0, f"표에서 {len(got.rows)}줄이 걸립니다. 하나로 고르지 않습니다:")
    if got.note:
        out.append(got.note)
    return out


JUDGE_SCHEMA = 2
"""11/24: 2 로 올렸습니다 — 조합 규칙(`rules`)을 위쪽에 더했습니다. 근거마다 `old`·`folded` 도
붙었습니다. 1 을 읽던 쪽은 `rules` 가 없다고 깨지지 않지만, 규칙의 답을 못 봅니다."""
"""`--json` 이 내놓는 모양의 판. 모양을 바꾸면 올립니다.

에이전트가 떠서 보내고 다른 쪽이 받아 읽습니다. 둘의 판올림이 어긋나는 건
정상이므로, 받는 쪽이 모양을 보고 갈라질 수 있어야 합니다.
"""


def _evidence_json(e, titles: dict[str, str], table, driver) -> dict:
    """근거 한 건. **사람 출력과 같은 것을 담습니다** — 줄여서 내보내지 않습니다.

    제목은 Evidence 에 없고 레코드에 있습니다. 받는 쪽에 팩이 없을 수 있으므로
    여기서 붙여 보냅니다 — id 만 보내면 받는 쪽이 번역을 다시 해야 합니다.
    """
    observed = []
    for raw in e.observed:
        one = {"line": raw}
        decoded = _decoded(raw, table, driver)
        if decoded:
            # Xid 144~150 은 번호가 조치를 말해주지 않습니다. 푼 것을 같이 보냅니다.
            one["decoded"] = decoded
        observed.append(one)
    out = {
        "record_id": e.record_id,
        "title": titles.get(e.record_id),
        "severity": e.severity.value,
        "action": e.action,
        "axes": [a.value for a in e.axes],
        # "안 맞았다"와 "못 봤다"는 다릅니다. 받는 쪽에서도 갈라야 합니다.
        "states": {a.value: s.value for a, s in e.states.items()},
        "version": e.version.value,
        # 걸린 줄이 전부 오래전에 찍혔습니다. 판정은 같고, "방금" 이 아닐 뿐입니다.
        "old": e.old,
        # 같은 규칙표에서 이 규칙보다 뒤라서 접은 것. 버린 게 아닙니다.
        "folded": e.folded,
        "signature_hits": e.signature_hits,
        "observed": observed,
        "notes": e.notes,
        "needs": e.needs,
        "problems": e.problems,
    }
    return out


def _judgement_json(result, records, env, where: str, table, driver) -> dict:
    """판정 하나를 기계가 읽을 모양으로.

    사람 출력은 접고 줄이고 한국어 딱지를 붙입니다. 여기서는 **안 접고 안 줄입니다** —
    `--all` 로 갈리던 context 도 전부 담습니다. 접는 건 보는 쪽이 정할 일입니다.
    """
    titles = {r.id: r.title for r in records}
    return {
        "schema": JUDGE_SCHEMA,
        "tool": "t2",
        "tool_version": __version__,
        "verdict": result.verdict.value,
        "records": len(records),
        "env": where,
        "collected_at": env.collected_at,
        "resource": env.resource,
        # 묵은 자료 위에서 내린 판정은 그 자료만큼만 믿을 수 있습니다.
        # **판정이 무엇이든** 같이 나갑니다.
        "stale": result.stale,
        "evidence": [_evidence_json(e, titles, table, driver) for e in result.evidence],
        # 조합 규칙(NVIDIA XID Parsing Policy 같은 규칙표). 같은 줄을 해석한 것이라 따로 둡니다.
        "rules": [_evidence_json(e, titles, table, driver) for e in result.rules],
        "context": [_evidence_json(e, titles, table, driver) for e in result.context],
        "needs": result.needs,
        "problems": result.problems,
    }


def titles_of(records) -> dict[str, str]:
    return {r.id: r.title for r in records}


def cmd_judge(args: argparse.Namespace) -> int:
    records, masks, freshness = load_packs(Path(args.packs))
    env = load_environment(Path(args.env))
    result = judge(records, env, masks, freshness)

    table = _decode_table(Path(args.packs))
    driver = env.components.get("nvidia-driver")

    if args.json:
        # 기계가 읽는 쪽에는 **JSON 한 덩이만** 나갑니다. 사람용 줄이 섞이면
        # 파이프 건너편에서 파싱이 깨집니다.
        print(json.dumps(_judgement_json(result, records, env, args.env, table, driver),
                         ensure_ascii=False, indent=2))
        return EXIT_INCOMPLETE if result.verdict is Verdict.INCOMPLETE else 0

    print(_LABEL[result.verdict])
    print(f"레코드 {len(records)}건과 대조했습니다.")
    if result.evidence and all(e.old for e in result.evidence):
        # 판정은 그대로입니다 — 일어난 일입니다. 다만 dmesg 는 부팅 이후 전부를
        # 주므로, 걸린 게 전부 오래전 줄이면 **지금 장애의 답이 아닐 수 있습니다.**
        print("⚠ 걸린 줄이 전부 오래전에 찍힌 것입니다. 지금 난 일의 원인은 아닐 수 있습니다.")

    if result.stale:
        # 판정보다 먼저 말합니다. 묵은 자료 위에서 내린 판정은 그 자료만큼만
        # 믿을 수 있고, "걸리는 레코드가 없습니다"가 제일 위험합니다.
        print("\n⚠ 수집이 멎었습니다. 아래 판정은 그 시각까지만 봅니다.")
        for why in result.stale:
            print(f"  - {why}")

    for e in result.evidence:
        axes = ", ".join(a.value for a in e.axes)
        tag = "  · 오래전 줄" if e.old else ""
        print(f"\n  [{SEVERITY_LABEL[e.severity]}] {e.record_id}   (판정 축: {axes}){tag}")
        if e.action:
            # 판정만 내놓고 끝내지 않습니다. **무엇을 해야 하는지**가 본론입니다.
            print(f"    조치: {e.action}")
        for note in e.notes:
            print(f"    {note}")
        for raw in e.observed:
            print(f"      → {raw[:150]}")
            for line in _decoded(raw, table, driver):
                print(f"          {line}")

    if result.rules:
        # "무엇이 났나" 아래에 "같이 난 것까지 보면 무엇을 하라" 를 따로 둡니다.
        print("\n같이 난 것까지 보면 — 조합 규칙")
        for e in result.rules:
            print(f"\n  [{SEVERITY_LABEL[e.severity]}] {e.record_id}   {titles_of(records).get(e.record_id, '')}")
            if e.action:
                print(f"    조치: {e.action}")
            for note in e.notes:
                print(f"    {note}")

    if result.context:
        # 버전만 보는 레코드는 "방금 난 일"의 답이 아닙니다. 그래도 원인일 수는
        # 있으니 숨기지 않고 따로, 접어서 보여줍니다.
        print(f"\n이 환경이 원래 해당하는 것 {len(result.context)}건 — 장애와의 관련은 확인 안 됐습니다")
        if args.all:
            for e in result.context:
                print(f"  {e.record_id}")
                for note in e.notes:
                    print(f"      {note}")
        else:
            print(f"  {', '.join(e.record_id for e in result.context)}")
            print("  (--all로 펼칩니다. t2 scan이 이쪽을 제대로 봅니다)")

    if result.problems:
        print("\n레코드나 도구를 고쳐야 합니다. 더 수집해도 풀리지 않습니다.")
        for why in result.problems:
            print(f"  - {why}")

    if result.verdict is Verdict.INCOMPLETE:
        print("\n아래를 받아야 판정할 수 있습니다.")
        for need in result.needs:
            print(f"  - {need}")
        print(f"\n{args.env}에 채워 넣고 다시 실행하세요.")
        return EXIT_INCOMPLETE

    return 0


def _scan_environment(args: argparse.Namespace) -> Environment:
    """점검은 버전만 보므로 env.yaml 없이 값만 줘도 됩니다.

    `--target nvidia-driver=535.129.03` — CI에서 올릴 버전을 미리 보는 쓰임입니다.
    """
    if args.env:
        return load_environment(Path(args.env))

    components: dict[str, str] = {}
    for item in args.target or []:
        name, sep, version = item.partition("=")
        if not sep or not name.strip() or not version.strip():
            raise SystemExit(f"--target은 이름=버전 형태여야 합니다: {item!r}")
        components[name.strip()] = version.strip()
    return Environment(components=components)


_ACTION_WIDTH = 60


def _action(f: Finding) -> str:
    """사람이 움직이는 단위는 레코드가 아니라 조치입니다. 묶는 열쇠라 한 줄로 줄입니다."""
    if not f.workaround:
        return "(레코드에 조치가 적혀 있지 않습니다)"
    line = f.workaround.strip().splitlines()[0].rstrip()
    return line if len(line) <= _ACTION_WIDTH else line[: _ACTION_WIDTH - 1].rstrip() + "…"


def _show_grouped(findings: list[Finding], show_all: bool) -> None:
    """조치가 같은 것끼리 묶습니다. 20건짜리 목록은 피로지만 "드라이버 올리세요"는 할 일입니다."""
    groups: dict[str, list[Finding]] = {}
    for f in findings:
        groups.setdefault(_action(f), []).append(f)

    for action, found in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        print(f"  {action}" + (f"   {len(found)}건" if len(found) > 1 else ""))
        for f in found:
            draft = " [초안]" if f.status is Status.DRAFT else ""
            print(f"      [{SEVERITY_LABEL[f.severity]}] {f.record_id}{draft}  {f.title}")
            if not show_all:
                continue
            for note in f.notes:
                if note not in f.needs:  # 못 본 것은 아래에서 한 번만 말합니다
                    print(f"          {note}")
            for line in f.watch:
                print(f"          증상이 나면 이 레코드입니다 — {line}")


def _report(result: ScanResult, env: Environment, show_all: bool) -> None:
    """전체 목록. 조건부는 접습니다.

    조건부는 사람이 매일 볼 게 아닙니다 — 버전만 맞고 증상은 안 난 상태라
    할 일이 없습니다. 장애가 났을 때 judge가 후보를 좁히는 데 쓰는 목록입니다.
    그래서 개수만 보여주고 `--all`에서 펼칩니다. **숨기는 게 아니라 접는 겁니다.**
    """
    # **검증 안 된 레코드를 확정된 것과 같이 놓지 않습니다.** 판정(`t2 judge`)은
    # draft 를 Known 으로 안 올리는데 점검만 섞어 보여주면, 같은 레코드가 어디서
    # 보느냐에 따라 달라 보입니다. 숨기지는 않고 따로 놓습니다.
    sure = [f for f in result.findings if f.status is Status.VERIFIED]
    unsure = [f for f in result.findings if f.status is not Status.VERIFIED]
    groups = {a: [f for f in sure if f.applies is a] for a in Applies}

    if hit := groups[Applies.YES]:
        print()
        print(f"해당 {len(hit)}건 — 지금 영향 범위입니다")
        _show_grouped(hit, show_all)

    if maybe := groups[Applies.CONDITIONAL]:
        print()
        print(
            f"조건부 {len(maybe)}건 — 증상이 나야 확정됩니다. "
            f"장애가 나면 t2 judge가 이 {len(maybe)}건을 먼저 봅니다."
        )
        if show_all:
            _show_grouped(maybe, show_all)
        else:
            print("  (--all로 펼칩니다)")

    # **확인된 것만 셉니다.** 위에서 "해당 N건" 을 확인된 것으로 셌는데 여기서
    # draft 까지 세면 두 숫자가 안 맞습니다. 그리고 아직 못 믿는 레코드를 근거로
    # "올리면 N건 해소" 라고 하면, 올려 놓고 숫자가 안 맞는 걸 보게 됩니다.
    if options := upgrade_options(sure, env):
        print()
        print("한 번에 해소되는 것")
        for u in options:
            print(f"  {u.component} {u.installed} → {u.to}   {u.of}건 중 {u.resolves}건")

    if raw := [f for f in unsure if f.applies is Applies.YES]:
        print()
        print(
            f"아직 검증 안 된 레코드 {len(raw)}건 — 걸리기는 하는데 원본 대조를 안 거쳤습니다"
        )
        if show_all:
            _show_grouped(raw, show_all)
        else:
            print(f"  {', '.join(f.record_id for f in raw)}")
            print("  (--all로 펼칩니다. 판정에는 안 씁니다)")

    if blocked := groups[Applies.UNCHECKED]:
        print()
        print(f"확인 못 함 {len(blocked)}건 — 수집부터 고칩니다")
        counts: dict[str, int] = {}
        for f in blocked:
            for need in f.needs:
                counts[need] = counts.get(need, 0) + 1
        for need, n in sorted(counts.items()):
            print(f"  {need}" + (f"   ({n}건)" if n > 1 else ""))


def _report_diff(d: ScanDiff) -> None:
    """어제와 달라진 것만. 안 바뀌었으면 아무것도 안 찍습니다(크론에서 조용하라고)."""
    if d.first_run:
        print("처음 실행입니다. 지금 걸리는 것을 전부 새로 걸린 것으로 봅니다.")

    for title, changes in (
        ("새로 걸림", d.appeared),
        ("상태 바뀜", d.changed),
        ("사라짐", d.gone),
    ):
        if not changes:
            continue
        print()
        print(f"{title} {len(changes)}건")
        for c in changes:
            if c.before and c.after:
                moved = f"{_APPLIES[c.before]} → {_APPLIES[c.after]}"
            else:
                moved = _APPLIES[c.after or c.before]
            print(f"  {c.record_id}  {c.title}  ({moved})")


def _exit_code(states: set[Applies]) -> int:
    if Applies.YES in states or Applies.CONDITIONAL in states:
        return EXIT_FINDING
    if Applies.UNCHECKED in states:
        return EXIT_INCOMPLETE
    return 0


def _gate(findings) -> set[Applies]:
    """배포 게이트가 볼 것. **검증 안 된 레코드로는 막지 않습니다.**

    draft 는 원본 대조를 안 거친 것입니다. 그걸로 배포를 막으면, 우리가 아직
    못 믿는 말 때문에 남의 일이 멈춥니다. 화면에는 보여주되(`_report`) 게이트는
    확인된 것만 봅니다 — 판정이 draft 를 Known 으로 안 올리는 것과 같은 선입니다.
    """
    return {f.applies for f in findings if f.status is Status.VERIFIED}


def cmd_scan(args: argparse.Namespace) -> int:
    if not args.env and not args.target:
        raise SystemExit("--env나 --target 중 하나는 있어야 합니다")

    records, masks, freshness = load_packs(Path(args.packs))
    env = _scan_environment(args)
    # --target은 "버전만 줄 테니 그것만 보라"는 뜻입니다. 안 준 걸 요구하면 잡음입니다.
    only = None if args.env else frozenset({Axis.VERSION})
    result = scan(records, env, masks, freshness, only)
    where = env.resource.get("host.name") or env.resource.get("k8s.node.name")

    if args.state:
        state = Path(args.state)
        previous = json.loads(state.read_text(encoding="utf-8")) if state.is_file() else None
        d = diff(previous, result)
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps(snapshot(result), ensure_ascii=False, indent=2) + chr(10),
                         encoding="utf-8")

        if d.empty:
            return 0  # 아무것도 안 바뀌었으면 아무 말도 안 합니다
        print(f"점검 — 지난번과 달라진 것{f' · {where}' if where else ''}")
        _report_diff(d)
        fresh = {c.after for c in d.appeared + d.changed if c.after}
        return _exit_code(fresh)

    print(
        f"점검 — 레코드 {len(records)}건 중 {result.checked}건을 봤고 "
        f"{len(result.findings)}건이 걸립니다."
    )
    if where:
        print(f"대상: {where}")
    if only is not None:
        print("(버전만 받았습니다. 로그와 지표는 보지 않았습니다 — --env로 주면 같이 봅니다.)")
    elif not env.observations:
        print("(로그를 안 받았습니다. 같이 주면 이미 나 있던 장애도 함께 잡습니다.)")

    _report(result, env, args.all)

    if result.problems:
        print()
        print("레코드나 도구를 고쳐야 합니다. 더 수집해도 풀리지 않습니다.")
        for why in result.problems:
            print(f"  - {why}")

    return _exit_code(_gate(result.findings))


def _draft_yaml(record) -> str:
    """사람이 검토할 수 있게 팩 형식으로 적습니다. 가져온 건 전부 draft입니다."""
    import yaml

    body: dict = {
        "id": record.id,
        "title": record.title,
        "status": record.status.value,
        "severity": record.severity.value,
        "decided_by": [a.value for a in record.decided_by],
    }
    for key, value in (
        ("aliases", record.aliases),
        ("modified", record.modified),
        ("source", record.source),
        ("license", record.license),
    ):
        if value:
            body[key] = value
    def ranges(found):
        return [
            {
                "component": a.component,
                # 범위가 없는 칸이 있습니다 — `differs_from` 은 저쪽과 견주는
                # 것이라 범위를 안 씁니다. `versions: null` 을 적어 두면
                # 읽는 사람이 빠뜨린 줄 압니다.
                **({"versions": a.versions} if a.versions else {}),
                "scheme": a.scheme,
                **({"alternative_to": a.alternative_to} if a.alternative_to else {}),
                **({"differs_from": a.differs_from} if a.differs_from else {}),
            }
            for a in found
        ]

    if record.affected:
        body["affected"] = ranges(record.affected)
    if record.affected_all:
        body["affected_all"] = ranges(record.affected_all)
    for key, sigs in (
        ("signatures", record.signatures),
        ("all", record.all_of),
        ("none", record.none_of),
    ):
        if sigs:
            body[key] = [
                {
                    "source": x.source,
                    "pattern": x.pattern,
                    **({"times": x.times} if x.times > 1 else {}),
                    **({"within": x.within} if x.within else {}),
                    **({"where": {k: list(v) for k, v in x.where}} if x.where else {}),
                }
                for x in sigs
            ]
    if record.per:
        body["per"] = record.per
    if record.policy:
        body["policy"] = record.policy
        body["order"] = record.order
    if record.metrics:
        # `kind` 를 빼고 적으면 `t2 verify` 가 막습니다 — 받아 온 지표 레코드가
        # 생기는 날 쓴 그대로 CI 가 빨개집니다.
        body["metrics"] = [
            {"name": m.name, "condition": m.condition, **({"kind": m.kind.value} if m.kind else {})}
            for m in record.metrics
        ]
    if record.models:
        body["models"] = list(record.models)
    for key, value in (
        ("details", record.details),
        ("workaround", record.workaround),
        ("alone", record.alone),
    ):
        if value:
            body[key] = value
    # 벤더 원문은 **우리 말 바로 다음에** 둡니다. 옮긴 말이 틀렸거나 좁으면
    # 사람이 바로 옆에서 원문을 보고 압니다.
    if record.vendor:
        body["vendor"] = dict(record.vendor)
    if record.references:
        body["references"] = [r.url for r in record.references]
    if record.retrieved:
        body["retrieved"] = record.retrieved

    where = record.source or "자동 수집"
    if record.status is Status.VERIFIED:
        head = f"# {where}에서 기계적으로 만들었습니다. 추론이 없어 자동 승격입니다.\n"
    else:
        head = f"# {where}에서 받은 초안입니다. 사람이 보고 verified로 올립니다.\n"
    return head + yaml.safe_dump(body, allow_unicode=True, sort_keys=False, width=100)


def _branched(record) -> bool:
    """조건이 갈린 레코드인가. 같은 글자를 써도 **중복이 아닙니다.**

    Xid 48은 63·64가 같이 보이는지로 조치가 갈려서 레코드가 둘입니다. 둘 다
    `Xid (<PCI_ADDR>): 48,` 을 씁니다. 그걸 중복이라고 "하나만 두세요" 하면
    분기가 사라지고 조치가 한쪽으로 뭉갭니다.

    조건을 **좁히는 묶음**(all/none)을 쓰면 분기입니다. 단순 중복은 signatures
    하나만 들고 있습니다.
    """
    return bool(record.all_of or record.none_of)


def cmd_ingest(args: argparse.Namespace) -> int:
    if args.pack:
        taken, skipped = from_pack(Path(args.pack))
        print(f"{args.pack} — 팩이 선언한 소스에서 받았습니다")
    else:
        if not (args.ecosystem and args.package):
            raise SystemExit("--pack 이나 --ecosystem/--package 중 하나는 있어야 합니다")
        taken, skipped = ingest(args.ecosystem, args.package, args.as_component)
        print(f"osv.dev — {args.ecosystem} / {args.package}")
    print(f"받은 것 {len(taken)}건, 안 받은 것 {len(skipped)}건")

    if skipped:
        reasons: dict[str, int] = {}
        for s in skipped:
            reasons[s.why] = reasons.get(s.why, 0) + 1
        print("\n안 받은 이유")
        for why, n in sorted(reasons.items(), key=lambda kv: -kv[1]):
            print(f"  {n:5}건  {why}")

    if getattr(args, "into", None):
        from .refresh import apply, report

        changes = apply(Path(args.into), taken, skipped, _draft_yaml)
        print(f"\n{args.into} 에 반영했습니다")
        print(report(changes))
        if changes.held:
            # 받다 실패한 소스는 철회를 보류합니다. 네트워크가 끊긴 날 팩 전체가
            # 철회되면, 다음 날 되돌아와도 그 사이 판정은 틀립니다.
            print("\n보류한 것이 있어 이번 실행은 완전하지 않습니다.")
        # 달라진 게 있으면 1. 배치가 이걸 보고 PR 을 엽니다.
        return EXIT_FINDING if changes.any else 0

    if not args.out:
        if taken:
            print("\n받은 것 (앞 10건)")
            for r in taken[:10]:
                print(f"  {r.id}  {r.title[:60]}")
            print("\n--out 으로 초안 파일을 떨어뜨립니다.")
        return 0

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for r in taken:
        (out / f"{r.id}.yaml").write_text(_draft_yaml(r), encoding="utf-8")
    print(f"\n{out}/ 에 초안 {len(taken)}건을 썼습니다. 검토 후 팩으로 옮기세요.")

    if args.pack:
        # 손으로 쓴 레코드와 겹치면 검토하는 사람이 알아야 합니다. 둘 다 팩에 들어가면
        # 같은 장애에 두 건이 뜹니다. 대개 손으로 쓴 쪽이 더 자세합니다.
        have, _, _ = load_pack(Path(args.pack))
        # `none`은 제외 조건이라 같은 글자가 있어도 중복이 아닙니다.
        # "이게 보이면 아니다"와 "이게 보이면 맞다"는 반대입니다.
        mine = {
            sig.pattern: r.id for r in have for sig in (*r.signatures, *r.all_of)
            if not _branched(r)
        }
        clashes = [
            f"{r.id} ↔ {mine[sig.pattern]}  ({sig.pattern})"
            for r in taken
            if not _branched(r)
            for sig in (*r.signatures, *r.all_of)
            if sig.pattern in mine and mine[sig.pattern] != r.id
        ]
        if clashes:
            print(f"\n이미 팩에 같은 시그니처가 있습니다 {len(clashes)}건 — 둘 중 하나만 두세요")
            for line in clashes:
                print(f"  {line}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    """레코드가 주장하는 것이 원본에 실제로 있는지 대조합니다."""
    records, masks, _ = load_packs(Path(args.packs))
    get = None
    if args.online:
        from .verify import _get, drifted

        get = _get
    packs = [d for d in Path(args.packs).iterdir() if d.is_dir()]
    problems = check(records, get)
    # `이름="값"` 시그니처의 **모양**은 레코드가 아니라 수집기의 성질입니다. 소스마다 한 번 봅니다.
    from .verify import unshaped

    problems += unshaped(packs)

    # 팩이 "대조할 수 없다"고 적어 둔 것은 문제에서 뺍니다. 대신 따로 알립니다.
    from .verify import declared_unconfirmable

    known = declared_unconfirmable(packs)
    aside = [p for p in problems if p.kind == "원본에 없음" and p.record_id in known]
    problems = [p for p in problems if p not in aside]

    # 우리가 우리 말로 옮긴 조치 분류. 오프라인에서는 **지어낸 분류가 있는지**만,
    # --online 이면 원문이 바뀌었는지까지 봅니다.
    from .verify import reworded

    for pack in sorted(Path(args.packs).iterdir()):
        if (pack / "buckets.yaml").is_file():
            problems += reworded(pack)

    if args.online:
        from .dcgm import fetch as fetch_dcgm_src
        from .dcgm import to_records as dcgm_records
        from .nvme import fetch as fetch_nvme_src
        from .nvme import to_records as nvme_records
        from .sxid import fetch as fetch_sxid_src
        from .sxid import fetch_guide as fetch_sxid_guide
        from .sxid import to_records as sxid_records
        from .xid import fetch_book as fetch_xid_book
        from .xid import records_from_book as xid_book_records

        problems += drifted(
            records,
            masks,
            # Xid 표와 XID Parsing Policy 규칙을 같이 만듭니다 — 수입과 같은 길입니다.
            fetch_xid=lambda: xid_book_records(fetch_xid_book()),
            fetch_dcgm=lambda: dcgm_records(*fetch_dcgm_src()),
            fetch_sxid=lambda: sxid_records(fetch_sxid_src(), fetch_sxid_guide()),
            fetch_nvme=lambda: nvme_records(*fetch_nvme_src()),
        )

        from .verify import ungrounded

        # 어댑터 상수의 근거. 레코드 수와 무관하게 한 번씩만 봅니다.
        problems += ungrounded(get, packs)

        from .verify import unknown_metrics

        problems += unknown_metrics(records, get)

        from .verify import UNREACHED
        from .xid import buckets, fetch_book

        # 여기도 못 받을 수 있습니다. 429 하나에 대조 전체가 역추적을 토하고
        # 죽으면 안 됩니다 — 실제로 CI 에서 그렇게 깨졌습니다.
        try:
            live = buckets(fetch_book())
        except Exception as why:  # noqa: BLE001 — 못 받은 모든 경우
            live = None
            problems.append(
                Problem("xid.ACTIONS", UNREACHED, " ".join(str(why).split())[:90])
            )
        for pack in sorted(Path(args.packs).iterdir()):
            if (pack / "buckets.yaml").is_file():
                problems += reworded(pack, live)

    where = "원본 대조까지" if args.online else "오프라인 검사만 (--online으로 원본까지)"
    print(f"검증 — 레코드 {len(records)}건, {where}")
    if args.promote:
        if not args.online:
            raise SystemExit("--promote 는 --online 과 같이 씁니다. 대조 없이 올리지 않습니다")
        _promote(args, records)
    from .verify import UNREACHED as _UNREACHED

    unreached = [p for p in problems if p.kind == _UNREACHED]
    problems = [p for p in problems if p not in unreached]
    if unreached:
        # 보고는 합니다 — 안 적으면 대조한 줄 압니다. 실패로는 안 셉니다 —
        # 바깥 사이트가 막은 것은 우리 레코드 잘못이 아닙니다.
        print(f"\n바깥 문서를 못 받아 대조 못 한 것 {len(unreached)}건")
        for p in unreached:
            print(f"  {p.record_id:16} {p.detail[:80]}")

    if aside:
        print(f"\n대조할 수 없다고 적어 둔 것 {len(aside)}건 — 전부 draft 라 판정에 안 씁니다")
        for p in aside:
            print(f"  {p.record_id:16} {known[p.record_id][:80]}")

    if not problems:
        print("문제 없습니다.")
        return 0

    groups: dict[str, list] = {}
    for p in problems:
        groups.setdefault(p.kind, []).append(p)
    for kind, found in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        print(f"\n{kind} {len(found)}건")
        for p in found[:20]:
            print(f"  {p.record_id:16} {p.detail[:96]}")
        if len(found) > 20:
            print(f"  … {len(found) - 20}건 더")
    return EXIT_FINDING


def _promote(args: argparse.Namespace, records) -> None:
    """대조를 통과한 레코드를 verified로. 통과 못 한 것은 그대로 draft입니다."""
    from .verify import _get, confirmed, promote

    proven = confirmed(records, _get)
    if not proven:
        print("\n올릴 것이 없습니다.")
        return
    moved = []
    for pack in sorted(Path(args.packs).iterdir()):
        if (pack / "issues").is_dir():
            moved += promote(pack, set(proven))
    print(f"\n원본에서 확인돼 verified로 올립니다 — {len(moved)}건")
    for rid in moved:
        print(f"  {rid}  (확인된 조각: {', '.join(repr(x) for x in proven[rid])})")


def cmd_decode(args: argparse.Namespace) -> int:
    """Xid 144~150 을 풀어 조치를 찾습니다.

    이 일곱 코드만 번호가 조치를 말해 주지 않습니다. 판정은 "Xid 145가 났다"까지
    할 수 있고, 무엇을 해야 하는지는 메시지 안의 서브코드와 레지스터에 있습니다.
    """
    from . import nvlink5
    from .xid import ACTIONS

    pack = Path(args.pack)
    table = nvlink5.load(pack / nvlink5.FILE)
    if not table:
        print(f"{pack / nvlink5.FILE} 가 없습니다. t2 ingest --pack {pack} 를 먼저 도세요.")
        return 2

    env = load_environment(Path(args.env)) if args.env else None
    driver = args.driver or (env.components.get("nvidia-driver") if env else None)

    lines: list[str] = []
    if env:
        lines += [ln for o in env.observations for ln in o.text.splitlines()]
    if args.log:
        log = Path(args.log)
        if not log.is_file():
            # 역추적을 토하지 않습니다. 장애 때 쓰는 도구가 파이썬 스택을 뱉으면
            # 쓰는 사람은 도구가 깨진 줄 압니다.
            print(f"{log} 를 열 수 없습니다.")
            return 2
        lines += log.read_text(encoding="utf-8", errors="replace").splitlines()

    events = [e for e in (nvlink5.parse(ln) for ln in lines) if e]
    if not events:
        print("Xid 144~150 줄이 없습니다. 디코드할 것이 없습니다.")
        return 0

    print(f"NVLink5 Xid {len(events)}건 — 표 {len(table)}줄과 대조합니다")
    if not driver:
        print("  (드라이버 버전을 모릅니다. R575 전후로 해석이 달라서 둘 다 봅니다.)")

    unsettled = 0
    for event in events:
        got = nvlink5.decode(event, table, driver)
        print(f"\n  Xid {event.xid} {event.subcode}  Link {event.link}")
        print(f"    IntrInfo 0x{event.intr_info:08x}  ErrStatus 0x{event.err_status:08x}")
        if not got.rows:
            unsettled += 1
            print(f"    → {got.note or '표에 맞는 줄이 없습니다'}")
            continue
        if not got.settled:
            unsettled += 1
            print(f"    → 표에서 {len(got.rows)}줄이 걸립니다. 하나로 고르지 않습니다:")
        for row in got.rows:
            action = ACTIONS.get(row.immediate, row.immediate)
            print(f"    → {action}")
            if row.investigatory and row.investigatory != row.immediate:
                print(f"       조사: {ACTIONS.get(row.investigatory, row.investigatory)}")
            print(f"       표: {row.severity} · {row.hw_sw} · {row.impact[:80]}")
        if got.note:
            print(f"    ! {got.note}")

    return 2 if unsettled else 0


def cmd_collect(args: argparse.Namespace) -> int:
    """장애 난 서버에서 자료를 떠서 env.yaml 을 만듭니다.

    **무엇을 뜰지는 팩이 정합니다.** 수집기는 분야를 모릅니다.
    """
    from .collect import Missed, as_yaml, collect

    packs = sorted(d for d in Path(args.packs).iterdir() if d.is_dir())
    if args.pack:
        want = set(args.pack)
        packs = [d for d in packs if d.name in want]
    if not packs:
        print(f"{args.packs} 에 팩이 없습니다.")
        return 2

    resource = {}
    for item in args.resource or []:
        name, sep, value = item.partition("=")
        if not sep:
            raise SystemExit(f"--resource 는 이름=값 형태여야 합니다: {item!r}")
        resource[name.strip()] = value.strip()

    taken = collect(packs)

    if getattr(args, "standing", False):
        # **로그를 빼고 올립니다.** 상시 사실(버전·하드웨어)은 장애 중에 안
        # 바뀌니 서버가 멀쩡할 때 미리 떠 두면 됩니다. 로그까지 같이 보내면
        # 이미 로그 길로 나가고 있는 것을 한 번 더 복사하는 셈이고, 받는
        # 쪽에는 제일 민감한 글이 한 벌 더 쌓입니다.
        taken.observations = []
        taken.metrics = []

    # 지표는 **긁지 않습니다.** 이미 돌고 있는 수집기가 내놓은 글을 받아 읽습니다.
    # 파일이든 `curl ... > m.txt` 든, 받아 온 글이면 됩니다.
    for item in args.metrics or []:
        source, sep, where = item.partition("=")
        if not sep:
            source, where = "dcgm", item
        path = Path(where)
        if not path.is_file():
            taken.missed.append(Missed(f"{source} 지표", f"파일이 없습니다 — {where}"))
            continue
        from .collect import metrics_from

        got = metrics_from(packs, path.read_text(encoding="utf-8", errors="replace"), source)
        if not got:
            taken.missed.append(
                Missed(f"{source} 지표", "팩이 적어 둔 이름이 글에 없습니다")
            )
        taken.metrics += got

    text = as_yaml(taken, resource)

    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        where = f"{args.out} 에 썼습니다"
    else:
        print(text, end="")
        where = None

    # 떠온 것과 못 뜬 것을 **둘 다** 말합니다. 못 뜬 걸 숨기면 판정이 왜
    # "수집부터 고치세요" 라고 하는지 알 수 없습니다.
    out = sys.stderr if where is None else sys.stdout
    print(
        f"수집 — 구성 요소 {len(taken.components)}개, 로그 {len(taken.observations)}개"
        + (f", 지표 {len(taken.metrics)}개" if taken.metrics else "")
        + (f", 못 뜬 것 {len(taken.missed)}개" if taken.missed else ""),
        file=out,
    )
    for miss in taken.missed:
        print(f"  {miss.what}: {miss.why}", file=out)
    if where:
        print(where, file=out)
        if taken.components or taken.observations:
            print(f"  t2 judge --env {args.out}", file=out)

    # 아무것도 못 떴으면 0 으로 끝내지 않습니다. 빈 파일을 쥐고 판정하면
    # "걸리는 레코드가 없습니다" 가 나오는데, 그건 괜찮다는 뜻이 아닙니다.
    return 0 if (taken.components or taken.observations or taken.metrics) else 2


def cmd_redact(args: argparse.Namespace) -> int:
    """바깥으로 보내기 전에 로그에서 신원을 지웁니다.

    `normalize` 와 다릅니다 — 그건 비교용이라 뜻을 지켜야 하고, 이건 전송용이라
    신원을 지워야 합니다. 목적이 반대입니다.
    """
    from .redact import known_values, redact

    env = load_environment(Path(args.env))
    known = known_values(env)
    if args.also:
        known = sorted({*known, *args.also}, key=len, reverse=True)

    blocks = [(o.source, o.at, o.text) for o in env.observations]
    if not blocks:
        print("보낼 로그가 없습니다.")
        return 2

    counts: dict[str, int] = {}
    out: list[str] = []
    for source, at, text in blocks:
        got = redact(text, known)
        for kind, n in got.counts.items():
            counts[kind] = counts.get(kind, 0) + n
        out.append(f"# {source} ({at})\n{got.text}")

    body = "\n".join(out)
    if args.out:
        Path(args.out).write_text(body, encoding="utf-8")
    else:
        print(body, end="")

    where = sys.stdout if args.out else sys.stderr
    print(
        f"\n지움 — 로그 {len(blocks)}덩어리에서 {sum(counts.values())}곳",
        file=where,
    )
    for kind, n in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"  {kind:9} {n}", file=where)
    if known:
        print(f"  (환경이 말한 신원 {len(known)}개를 먼저 지웠습니다)", file=where)
    # 무엇을 지웠는지 보고하지 않으면 사람이 보내기 전에 확인할 수 없습니다.
    print("  보내기 전에 위 결과를 한 번 보세요.", file=where)
    return 0


def _packs_ready(where: str) -> int:
    """팩 디렉터리를 쓸 수 있나. 못 쓰면 **트레이스백 대신** 무엇을 해야 하는지 말합니다.

    엔진과 팩은 따로 받습니다(`docs/install.md`). 휠에 팩을 넣지 않는 건
    레코드가 매일 바뀌기 때문입니다 — 넣으면 판 올릴 때마다 지식이 굳습니다.
    그래서 설치 직후 팩이 없는 건 **고장이 아니라 다음 단계**이고, 그렇게
    말해야 합니다.
    """
    path = Path(where)
    if not path.is_dir():
        print(f"팩 디렉터리가 없습니다 — {path}", file=sys.stderr)
        print("", file=sys.stderr)
        print("엔진과 팩은 따로 받습니다. 팩을 내려받은 뒤 둘 중 하나로 알려주세요.", file=sys.stderr)
        print("  t2 <명령> --packs /opt/t2/packs", file=sys.stderr)
        print("  export T2_PACKS=/opt/t2/packs", file=sys.stderr)
        return 2
    if not any(d.is_dir() for d in path.iterdir()):
        print(f"{path} 에 팩이 하나도 없습니다 — 폴더는 있는데 비었습니다.", file=sys.stderr)
        return 2
    return 0


def cmd_serve(args) -> int:
    """판정하는 쪽을 띄웁니다.

    **장비에 붙는 수집은 안 합니다.** `--scrape` 를 주면 이미 돌고 있는
    exporter 의 `/metrics` 만 주기적으로 읽습니다 — 노드에 T2 것을 깔지
    않으려는 것이라, 장비를 직접 보는 것과는 다릅니다.
    """
    from datetime import UTC, datetime

    from .server.app import serve
    from .server.core import Hub
    from .server.otlp import Sender, endpoint_from, headers_from
    from .server.review import Reviewer
    from .server.scrape import Scraper, load_targets
    from .server.store import Store

    targets = []
    if args.scrape:
        try:
            targets = load_targets(args.scrape)
        except (OSError, ValueError) as exc:
            print(f"{args.scrape} 를 못 읽었습니다: {exc}", file=sys.stderr)
            return 2
        if not targets:
            print(f"{args.scrape} 에 대상이 하나도 없습니다.", file=sys.stderr)
            return 2

    db = Path(args.db)
    db.parent.mkdir(parents=True, exist_ok=True)
    hub = Hub(args.packs, Store(db), keep_unknown=not args.no_keep_unknown)
    hub.targets = targets
    hub.started_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    # 버전 검토는 **서버가 매일** 돌립니다. 상시 사실이 올라오면 그때도 한 번.
    hub.reviewer = Reviewer(hub, every_hours=args.review_every)
    # 바깥 모니터링으로 내보내기. **안 적으면 안 켭니다** — 폐쇄망에서
    # 기본이 바깥으로 나가면 안 됩니다.
    where = endpoint_from(args.otel)
    sender = None
    if where:
        sender = Sender(
            where,
            headers=headers_from(os.environ.get("OTEL_EXPORTER_OTLP_HEADERS")),
            gauges=lambda: _otel_gauges(hub),
        )
        hub.out = sender

    httpd = serve(hub, args.bind, args.port)
    scraper = Scraper(hub, targets) if targets else None

    print(f"T2 — 레코드 {hub.record_count}건과 대조합니다")
    print(f"  화면   http://{args.bind}:{args.port}/")
    print(f"  줄     POST http://{args.bind}:{args.port}/lines")
    print(f"  상시   PUT  http://{args.bind}:{args.port}/standing/<호스트>")
    print(f"  기록   {db}")
    if scraper:
        print(f"  긁기   {len(targets)}곳")
        for one in targets:
            print(f"    {one.host} {one.source} {one.every}초 {one.url}")
    if args.bind not in {"127.0.0.1", "localhost", "::1"}:
        # 인증이 없습니다. 열어 두면 아무나 발생 기록을 넣을 수 있고,
        # 발생 기록은 장애 보고의 근거가 됩니다.
        print("  주의: 바깥에 열렸습니다. 인증이 없으니 앞에 뭔가 세우세요.", file=sys.stderr)
    print(f"  검토   {args.review_every:g}시간마다 버전 점검")
    if sender:
        print(f"  내보냄 {where}  (OTLP/HTTP JSON, 판정만)")
    if scraper:
        scraper.start()
    if sender:
        sender.start()
    hub.reviewer.start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        if scraper:
            scraper.stop()
        if sender:
            sender.stop()
        hub.reviewer.stop()
        httpd.server_close()
    return 0


def _otel_gauges(hub) -> list:
    """바깥으로 내보낼 숫자.

    **로그만 내보내면 알림을 못 겁니다.** 바깥 도구에서 거는 건
    "critical 이 N 건 이상이면" 같은 숫자지 로그가 아닙니다.

    `t2_records` 는 몇 건과 대조하고 있는지입니다. 이게 0 으로 떨어지면
    팩이 안 읽힌 것이고, 그때 화면은 "걸린 것 없음"과 똑같이 보입니다.
    """
    from .otel import Gauge

    rows = [Gauge(name="t2_records", value=hub.record_count)]
    counted: dict[tuple[str, str, str], int] = {}
    for one in hub.store.findings():
        key = (one.host, one.severity, one.status)
        counted[key] = counted.get(key, 0) + 1
    for (host, severity, status), count in sorted(counted.items()):
        rows.append(Gauge(
            name="t2_findings",
            value=count,
            labels={"host.name": host, "t2.severity": severity, "t2.status": status},
        ))
    episodes: dict[tuple[str, str, str], int] = {}
    for one in hub.store.episodes():
        key = (one.host, one.verdict, one.severity)
        episodes[key] = episodes.get(key, 0) + 1
    for (host, verdict, severity), count in sorted(episodes.items()):
        rows.append(Gauge(
            name="t2_episodes",
            value=count,
            labels={"host.name": host, "t2.verdict": verdict, "t2.severity": severity},
        ))
    return rows


def cmd_send(args) -> int:
    """표준입력의 줄을 서버로 보냅니다.

        journalctl -k -f | t2 send --server http://t2:8420 --host gpu-07

    **줄마다 한 번씩 보내지 않습니다.** 커널 로그는 평소에 조용하다가
    장애 때 폭주하는데, 그때 요청이 줄 수만큼 생기면 보내는 쪽이 먼저
    무너집니다. 모아서 보내되 조용하면 기다리지 않고 비웁니다.
    """
    import select
    import urllib.error
    import urllib.request

    url = args.server.rstrip("/") + "/lines"
    batch: list[dict] = []
    sent = hits = 0

    def flush() -> None:
        nonlocal batch, sent, hits
        if not batch:
            return
        body = json.dumps(
            {"host": args.host, "source": args.source, "lines": batch},
            ensure_ascii=False,
        ).encode("utf-8")
        request = urllib.request.Request(
            url, data=body, headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(request, timeout=args.timeout) as answer:
                got = json.loads(answer.read() or b"{}")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            # 보내기가 실패해도 **읽기를 멈추지 않습니다.** 멈추면 그 사이
            # 줄이 쌓이고, 다시 붙었을 때 이미 지나간 뒤입니다.
            print(f"못 보냈습니다 ({len(batch)}줄): {exc}", file=sys.stderr)
            batch = []
            return
        sent += int(got.get("received", 0))
        hits += int(got.get("stored", 0))
        for hit in got.get("hits", []):
            print(f"  {', '.join(hit['matched'])}  {hit['verdict']}")
        batch = []

    while True:
        ready = select.select([sys.stdin], [], [], args.every)[0]
        if not ready:
            flush()
            continue
        line = sys.stdin.readline()
        if not line:  # EOF
            break
        line = line.rstrip("\n")
        if line:
            batch.append({"line": line})
        if len(batch) >= args.batch:
            flush()
    flush()
    print(f"보낸 줄 {sent}, 걸린 것 {hits}", file=sys.stderr)
    return 0


def cmd_eval(args) -> int:
    """고정 사례로 판정 정확도와 Known 오탐을 측정합니다."""
    from .evaluation import evaluate, load_cases

    records, masks, freshness = load_packs(Path(args.packs))
    report = evaluate(load_cases(Path(args.cases)), records, masks, freshness)
    if args.format == "json":
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        ratio = lambda value: "-" if value is None else f"{value:.1%}"
        print(f"평가 — {report.total}건 중 {report.passed}건 통과 ({report.verdict_accuracy:.1%})")
        print(
            f"Known 정밀도 {ratio(report.known_precision)} · "
            f"재현율 {ratio(report.known_recall)} · 오탐 {report.known_false_positives}건"
        )
        print(
            f"버전 누락 시험 {report.version_ablation_cases}건 · "
            f"버전 없이 Known {report.unsafe_known_without_version}건"
        )
    return 0 if report.ok else 1


def cmd_prepare_export(args) -> int:
    """전송하지 않고 마스킹·승인 검사를 거친 반출 검토본만 만듭니다."""
    from .privacy import EgressDenied, load_privacy_policy, prepare_export

    source = Path(args.env)
    raw = source.read_bytes()
    env = load_environment(source)
    try:
        bundle = prepare_export(
            env,
            input_bytes=raw,
            destination=args.destination,
            policy=load_privacy_policy(Path(args.policy) if args.policy else None),
            approved=args.approve,
            output=Path(args.output),
            audit=Path(args.audit),
        )
    except EgressDenied as exc:
        print(str(exc), file=sys.stderr)
        return 3
    print(
        f"반출 검토본 — {args.output} · "
        f"마스킹 {sum(bundle['redactions'].values())}건 · 실제 전송 안 함"
    )
    return 0


def cmd_kb_validate(args) -> int:
    from .kb import validate_kb

    report = validate_kb(Path(args.packs))
    print(
        f"KB 검증 — Pack {report.packs}개, 레코드 {report.records}건, "
        f"오류 {len(report.errors)}건, 경고 {len(report.warnings)}건"
    )
    shown = report.messages if args.all else [*report.errors, *report.warnings[:20]]
    for item in shown:
        print(f"  {item.level.upper()} {item.location}: {item.message}")
    if not args.all and len(report.warnings) > 20:
        print(f"  ... 경고 {len(report.warnings) - 20}건 생략 (--all로 표시)")
    return 1 if report.errors or (args.strict and report.warnings) else 0


def cmd_kb_manifest(args) -> int:
    from .kb import build_manifest, write_manifest

    manifest = build_manifest(Path(args.packs))
    if args.output == "-":
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
    else:
        write_manifest(manifest, Path(args.output))
        print(
            f"KB manifest를 {args.output}에 저장했습니다. "
            f"{len(manifest['records'])}건 · {manifest['kb_sha256']}"
        )
    return 0


def _load_unknown_clusters(args) -> list:
    """로컬 sqlite DB(`--db`) 또는 실행 중인 T2 서버(`--server`)에서 미분류 묶음을 읽어옵니다."""
    from .unknown import UnknownCluster, collect_unknown_clusters

    if getattr(args, "server", None):
        import urllib.parse
        import urllib.request

        params = {"min_hits": str(max(1, args.min_hits))}
        if getattr(args, "host", None):
            params["host"] = args.host
        url = args.server.rstrip("/") + "/unknowns?" + urllib.parse.urlencode(params)
        with urllib.request.urlopen(url, timeout=15.0) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        return [
            UnknownCluster(
                unknown_id=row["unknown_id"],
                pack=row["pack"],
                source=row["source"],
                title=row["title"],
                hits=int(row["hits"]),
                hosts=list(row.get("hosts") or []),
                first_at=row["first_at"],
                last_at=row["last_at"],
                pattern_candidate=row["pattern_candidate"],
                samples=list(row.get("samples") or []),
            )
            for row in payload.get("unknowns", [])
        ]

    from .server.store import Store

    db = Path(args.db)
    if not db.is_file():
        raise SystemExit(f"발생 기록 파일이 없습니다 — {db}")
    store = Store(db)
    return collect_unknown_clusters(
        store.episodes(getattr(args, "host", None)),
        store.moments(),
        Path(args.packs_dir),
        min_hits=max(1, args.min_hits),
    )


def cmd_unknown_list(args) -> int:
    clusters = _load_unknown_clusters(args)
    if args.json:
        print(json.dumps([c.as_dict() for c in clusters], ensure_ascii=False, indent=2))
        return 0
    if not clusters:
        print("미분류(Unknown) 장애 묶음이 없습니다.")
        return 0
    print(f"미분류 장애 묶음 {len(clusters)}건")
    for c in clusters:
        print(f"\n  {c.unknown_id}  [{c.pack}/{c.source}]  {c.hits}회 · 호스트 {len(c.hosts)}대")
        print(f"    제목: {c.title}")
        print(f"    후보 패턴: {c.pattern_candidate}")
        if c.samples:
            print(f"    샘플: {c.samples[0][:140]}")
    return 0


def cmd_unknown_draft(args) -> int:
    from .unknown import call_ai_for_draft, generate_drafts

    clusters = _load_unknown_clusters(args)
    if args.id:
        want = set(args.id)
        clusters = [c for c in clusters if c.unknown_id in want]
    if not clusters:
        print("초안을 만들 미분류 묶음이 없습니다.")
        return 0

    caller = None
    if args.ai:
        caller = lambda prompt: call_ai_for_draft(
            prompt,
            base_url=args.base_url,
            model=args.model,
        )

    out_dir = Path(args.out)
    try:
        artifacts = generate_drafts(
            clusters,
            Path(args.packs_dir),
            out_dir,
            use_ai=args.ai,
            ai_caller=caller,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"초안 생성 실패: {exc}", file=sys.stderr)
        return 2

    mode = "AI 보강 초안 (status: draft)" if args.ai else "규칙 기반 골격 + AI 프롬프트 번들 (status: draft)"
    print(f"팩 초안 {len(artifacts)}건 생성 — {mode}")
    for art in artifacts:
        print(f"  {art.unknown_id} → {art.record_id} ({art.pack})")
        print(f"    YAML:     {art.yaml_path}")
        print(f"    프롬프트: {art.prompt_path}")
    print("\n검토 후 packs/<팩>/issues/ 로 옮기고 `t2 kb validate` 및 `t2 verify --online` 으로 검증하세요.")
    return 0


def cmd_kube_watch(args) -> int:
    """쿠버네티스 Event 와 팩 선언 파드 로그를 상시 감시해 T2 서버로 보냅니다."""
    import socket

    from .kube_watch import (
        KubeCollector,
        LineShipper,
        auto_kube_client,
        discover_pod_targets,
        parse_pod_log_spec,
    )

    targets = []
    if not args.events_only:
        packs_path = Path(args.packs_dir)
        if packs_path.is_dir():
            targets.extend(discover_pod_targets(packs_path))
        for raw in args.pod_log or []:
            try:
                targets.append(parse_pod_log_spec(raw))
            except ValueError as exc:
                print(str(exc), file=sys.stderr)
                return 2

    host = args.host or socket.gethostname()
    client = auto_kube_client(
        kubeconfig=args.kubeconfig,
        context=args.context,
        timeout=args.timeout,
    )
    collector = KubeCollector(
        client,
        default_host=host,
        pod_targets=targets,
        watch_events=not args.no_events,
    )
    shipper = LineShipper(
        args.server,
        batch_size=args.batch,
        timeout=args.timeout,
        dry_run=args.dry_run,
    )

    if args.once:
        lines = collector.step(include_existing=args.include_existing)
        stats = shipper.ship(lines)
        print(
            f"쿠버네티스 1회 수집 — 보낸 줄 {stats.sent}, 저장 {stats.stored}, 오류 {stats.errors}",
            file=sys.stderr,
        )
        return 0 if stats.errors == 0 else 1

    streams = []
    if not args.no_events:
        streams.append("k8s-events")
    streams.extend(t.source for t in targets)
    print(
        f"T2 kube-watch — 서버 {args.server} · 기본 호스트 {host} · 소스 {', '.join(streams) or '없음'}",
        file=sys.stderr,
    )
    try:
        collector.run_forever(shipper, interval=args.interval)
    except KeyboardInterrupt:
        print(file=sys.stderr)
    return 0


def cmd_kb_diff(args) -> int:
    from .kb import build_manifest, diff_manifests, load_manifest

    result = diff_manifests(load_manifest(Path(args.before)), build_manifest(Path(args.packs)))
    print(
        f"KB 변경 — 추가 {len(result['added'])}, 변경 {len(result['changed'])}, "
        f"삭제 {len(result['removed'])}"
    )
    for key, label in (("added", "추가"), ("changed", "변경"), ("removed", "삭제")):
        for record_id in result[key]:
            print(f"  {label} {record_id}")
    if result["unversioned_packs"]:
        print(f"Pack 버전 미갱신: {', '.join(result['unversioned_packs'])}")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="t2", description="Known Issue 대조")
    parser.add_argument("--version", action="version", version=f"t2 {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("judge", help="환경을 레코드와 대조해 판정합니다")
    p.add_argument("--env", required=True, help="t2 collect가 만든 env.yaml")
    p.add_argument(
        "--packs", default=_PACKS, help=f"팩 디렉터리 (기본: {_PACKS}, T2_PACKS 로도 줍니다)"
    )
    p.add_argument("--all", action="store_true", help="접어둔 것까지 전부 펼칩니다")
    p.add_argument(
        "--json",
        action="store_true",
        help="사람 글 대신 JSON 한 덩이. 에이전트가 떠서 보낼 때 씁니다",
    )
    p.set_defaults(func=cmd_judge)

    p = sub.add_parser("scan", help="장애가 나기 전에 지금 걸리는 레코드를 봅니다")
    p.add_argument("--env", help="t2 collect가 만든 env.yaml")
    p.add_argument(
        "--target",
        action="append",
        metavar="이름=버전",
        help="env.yaml 없이 버전만 봅니다. 여러 번 줄 수 있습니다",
    )
    p.add_argument(
        "--packs", default=_PACKS, help=f"팩 디렉터리 (기본: {_PACKS}, T2_PACKS 로도 줍니다)"
    )
    p.add_argument("--all", action="store_true", help="접어둔 조건부까지 전부 펼칩니다")
    p.add_argument(
        "--state",
        metavar="경로",
        help="지난 결과와 비교해 **달라진 것만** 출력합니다. 안 바뀌었으면 아무것도 안 찍습니다",
    )
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("ingest", help="osv.dev에서 레코드 초안을 받아옵니다")
    p.add_argument("--pack", help="팩 디렉터리. sources.yaml에 적힌 소스를 전부 돕니다")
    p.add_argument("--ecosystem", help="OSV 생태계 이름 (Go, PyPI, Linux ...)")
    p.add_argument("--package", help="패키지 이름")
    p.add_argument(
        "--as",
        dest="as_component",
        metavar="이름",
        help="구성 요소 이름을 팩이 쓰는 이름으로 바꿉니다 (osv의 Kernel → 우리 kernel)",
    )
    p.add_argument("--out", help="초안을 쓸 디렉터리. 없으면 요약만 봅니다")
    p.add_argument(
        "--into",
        help="팩에 **바로 반영**합니다. 새로 생긴 것·바뀐 것·사라진 것을 세고, "
        "달라진 게 있으면 1로 끝냅니다 (배치가 PR 을 열 신호)",
    )
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("collect", help="장애 난 서버에서 자료를 떠 env.yaml 을 만듭니다")
    p.add_argument(
        "--packs", default=_PACKS, help=f"팩 디렉터리 (기본: {_PACKS}, T2_PACKS 로도 줍니다)"
    )
    p.add_argument("--pack", action="append", help="이 팩만 (여러 번 줄 수 있습니다)")
    p.add_argument("--out", help="쓸 파일. 없으면 표준출력")
    p.add_argument(
        "--metrics",
        action="append",
        help="모니터링이 내놓은 지표 글 파일. `dcgm=/tmp/m.txt` 처럼 소스를 붙일 수 있습니다",
    )
    p.add_argument("--resource", action="append", help="host.name=gpu-07 처럼. 리포트에만 씁니다")
    p.add_argument(
        "--standing",
        action="store_true",
        help="로그를 빼고 버전·하드웨어만. 판정 서버로 올릴 때 씁니다",
    )
    p.set_defaults(func=cmd_collect)

    p = sub.add_parser("redact", help="바깥으로 보내기 전에 로그에서 신원을 지웁니다")
    p.add_argument("--env", required=True, help="t2 collect 가 만든 env.yaml")
    p.add_argument("--out", help="쓸 파일. 없으면 표준출력")
    p.add_argument("--also", action="append", help="더 지울 값 (여러 번 줄 수 있습니다)")
    p.set_defaults(func=cmd_redact)

    p = sub.add_parser("decode", help="Xid 144~150 을 풀어 조치를 찾습니다")
    p.add_argument("--env", help="t2 collect가 만든 env.yaml")
    p.add_argument("--log", help="로그 파일 (env 없이 줄만 볼 때)")
    p.add_argument("--pack", default=f"{_PACKS}/nvidia-gpu", help="디코드 표가 있는 팩")
    p.add_argument("--driver", help="드라이버 버전. 안 주면 env에서 읽습니다")
    p.set_defaults(func=cmd_decode)

    p = sub.add_parser("verify", help="레코드가 원본과 맞는지 대조합니다")
    p.add_argument(
        "--packs", default=_PACKS, help=f"팩 디렉터리 (기본: {_PACKS}, T2_PACKS 로도 줍니다)"
    )
    p.add_argument("--online", action="store_true", help="출처 URL을 열어 글자까지 대조합니다")
    p.add_argument(
        "--promote",
        action="store_true",
        help="대조를 통과한 레코드를 verified로 올립니다 (--online 필요)",
    )
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("eval", help="고정 사례로 판정 정확도와 Known 오탐을 측정합니다")
    p.add_argument("--cases", default="evaluations/cases", help="평가 YAML 파일 또는 디렉터리")
    p.add_argument(
        "--packs", default=_PACKS, help=f"팩 디렉터리 (기본: {_PACKS}, T2_PACKS 로도 줍니다)"
    )
    p.add_argument("--format", choices=("text", "json"), default="text")
    p.set_defaults(func=cmd_eval)

    p = sub.add_parser(
        "prepare-export", help="외부 반출 정책을 검사하고 마스킹된 검토본을 만듭니다"
    )
    p.add_argument("--env", required=True)
    p.add_argument("--destination", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--policy")
    p.add_argument("--audit", default=".t2/egress-audit.jsonl")
    p.add_argument("--approve", action="store_true")
    p.set_defaults(func=cmd_prepare_export)

    p = sub.add_parser("kb", help="KB Pack 검증, manifest, 변경 비교")
    kb = p.add_subparsers(dest="kb_command", required=True)

    q = kb.add_parser("validate", help="Pack과 레코드 스키마를 검증합니다")
    q.add_argument("--packs", default=_PACKS)
    q.add_argument("--strict", action="store_true", help="경고도 실패로 처리")
    q.add_argument("--all", action="store_true", help="모든 경고 표시")
    q.set_defaults(func=cmd_kb_validate)

    q = kb.add_parser("manifest", help="Pack·레코드 콘텐츠 해시 manifest를 만듭니다")
    q.add_argument("--packs", default=_PACKS)
    q.add_argument("--output", default="packs/manifest.json")
    q.set_defaults(func=cmd_kb_manifest)

    q = kb.add_parser("diff", help="이전 manifest와 현재 KB를 비교합니다")
    q.add_argument("--packs", default=_PACKS)
    q.add_argument("--before", required=True)
    q.set_defaults(func=cmd_kb_diff)

    p = sub.add_parser("serve", help="판정하는 쪽을 띄웁니다 (수집은 안 합니다)")
    p.add_argument(
        "--packs", default=_PACKS, help=f"팩 디렉터리 (기본: {_PACKS}, T2_PACKS 로도 줍니다)"
    )
    p.add_argument("--db", default=".t2/server.db", help="발생 기록 (기본: .t2/server.db)")
    p.add_argument("--bind", default="127.0.0.1", help="기본은 안쪽만. 바깥은 일부러 적습니다")
    p.add_argument("--port", type=int, default=8420)
    p.add_argument(
        "--otel",
        metavar="URL",
        help="판정을 OTLP/HTTP(JSON)로 내보낼 곳 (http://collector:4318). "
             "T2_OTEL_ENDPOINT · OTEL_EXPORTER_OTLP_ENDPOINT 로도 줍니다. 기본은 안 보냄",
    )
    p.add_argument(
        "--scrape",
        metavar="대상.yaml",
        help="exporter 의 /metrics 를 주기적으로 읽습니다 (노드에 아무것도 안 깔고)",
    )
    p.add_argument(
        "--review-every",
        type=float,
        default=24.0,
        metavar="시간",
        help="버전 검토 주기 (기본 24). 상시 사실이 올라올 때도 한 번 돕니다",
    )
    p.add_argument(
        "--no-keep-unknown",
        action="store_true",
        help="팩에 안 걸린 미분류 장애 수집(1차 거름망)을 끕니다",
    )
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("unknown", help="수집된 미분류(Unknown) 장애 조회 및 AI 팩 초안 생성")
    unk = p.add_subparsers(dest="unknown_command", required=True)

    u = unk.add_parser("list", help="쌓인 미분류 장애 묶음을 조회합니다")
    u.add_argument("--db", default=".t2/server.db", help="로컬 서버 DB 경로")
    u.add_argument("--server", help="원격 T2 서버 URL (예: http://127.0.0.1:8420)")
    u.add_argument("--packs", dest="packs_dir", default=_PACKS, help="팩 디렉터리")
    u.add_argument("--host", help="특정 호스트만 조회")
    u.add_argument("--min-hits", type=int, default=1, help="최소 발생 건수 (기본: 1)")
    u.add_argument("--json", action="store_true", help="JSON 형식으로 출력")
    u.set_defaults(func=cmd_unknown_list)

    u = unk.add_parser("draft", help="미분류 묶음에서 status: draft 팩 레코드와 AI 프롬프트를 생성합니다")
    u.add_argument("--db", default=".t2/server.db", help="로컬 서버 DB 경로")
    u.add_argument("--server", help="원격 T2 서버 URL (예: http://127.0.0.1:8420)")
    u.add_argument("--packs", dest="packs_dir", default=_PACKS, help="팩 디렉터리")
    u.add_argument("--host", help="특정 호스트만 대상")
    u.add_argument("--min-hits", type=int, default=1, help="최소 발생 건수 (기본: 1)")
    u.add_argument("--id", action="append", help="특정 UNK-XXXXXXXX 만 생성 (여러 번 지정 가능)")
    u.add_argument("--out", default=".t2/drafts", help="초안 출력 디렉터리 (기본: .t2/drafts)")
    u.add_argument("--ai", action="store_true", help="외부 AI API 로 제목·원인·조치 초안까지 채웁니다")
    u.add_argument("--model", help="AI 모델명 (T2_AI_MODEL 환경변수로도 지정 가능)")
    u.add_argument("--base-url", help="OpenAI 호환 API 주소 (T2_AI_BASE_URL 환경변수로도 지정 가능)")
    u.set_defaults(func=cmd_unknown_draft)

    p = sub.add_parser("send", help="표준입력의 줄을 서버로 보냅니다")
    p.add_argument("--server", required=True, help="http://t2:8420")
    p.add_argument("--host", required=True, help="어느 서버의 줄인지")
    # 레코드는 커널 링버퍼를 **dmesg** 로 적습니다. 줄을 journalctl -k 로 떠도
    # 같은 스트림이라 이름은 dmesg 입니다 — 팩의 observations 가 dmesg 가 막히면
    # journalctl -k 로 갈아타면서도 소스 이름을 dmesg 로 두는 것과 같은 규칙입니다.
    # 기본값이 journal 이던 때는 dmesg 레코드 642 건이 통째로 안 걸렸습니다 — journal 로
    # 적힌 레코드는 LNX-0001 하나뿐입니다.
    p.add_argument("--source", default="dmesg", help="dmesg 또는 journal (기본: dmesg)")
    p.add_argument("--batch", type=int, default=50, help="이만큼 모이면 보냅니다")
    p.add_argument("--every", type=float, default=2.0, help="이만큼 조용하면 보냅니다 (초)")
    p.add_argument("--timeout", type=float, default=10.0)
    p.set_defaults(func=cmd_send)

    p = sub.add_parser("kube-watch", help="쿠버네티스 Event 및 파드 로그를 T2 서버로 상시 전송합니다")
    p.add_argument(
        "--server",
        default=os.environ.get("T2_SERVER") or "http://127.0.0.1:8420",
        help="T2 서버 주소 (기본: T2_SERVER 또는 http://127.0.0.1:8420)",
    )
    p.add_argument("--host", help="기본 호스트 이름 (생략 시 현재 노드 hostname)")
    p.add_argument("--packs", dest="packs_dir", default=_PACKS, help="파드 로그 소스를 읽을 팩 디렉터리")
    p.add_argument("--kubeconfig", help="kubeconfig 경로 (생략 시 클러스터 내부 SA 또는 기본 kubeconfig)")
    p.add_argument("--context", help="kubeconfig 컨텍스트 이름")
    p.add_argument("--events-only", action="store_true", help="파드 로그 없이 k8s-events 만 수집")
    p.add_argument("--no-events", action="store_true", help="k8s-events 수집을 끄고 파드 로그만 수집")
    p.add_argument(
        "--pod-log",
        action="append",
        metavar="소스=[네임스페이스:]셀렉터",
        help="추가 파드 로그 수집 대상 (예: pod_log=default:app=vllm)",
    )
    p.add_argument("--interval", type=float, default=5.0, help="폴링 주기 초 (기본: 5.0)")
    p.add_argument("--batch", type=int, default=100, help="전송 묶음 크기 (기본: 100)")
    p.add_argument("--timeout", type=float, default=15.0, help="HTTP/API 타임아웃 초")
    p.add_argument("--once", action="store_true", help="한 주기만 수집하고 종료")
    p.add_argument("--include-existing", action="store_true", help="--once 실행 시 기존 Event 도 포함")
    p.add_argument("--dry-run", action="store_true", help="서버 전송 대신 표준출력으로 JSON 출력")
    p.set_defaults(func=cmd_kube_watch)

    args = parser.parse_args(argv)
    # 팩을 읽는 명령은 전부 여기서 한 번 봅니다. 명령마다 흩어 두면 하나가 빠집니다.
    if getattr(args, "packs", None) is not None and (bad := _packs_ready(args.packs)):
        return bad
    return args.func(args)
