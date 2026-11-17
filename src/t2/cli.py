"""t2 명령어."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .collector import (
    collect_environment,
    load_collection_plan,
    load_metric_files,
    write_environment,
)
from .evaluation import evaluate, load_cases
from .judge import judge
from .kb import (
    build_manifest,
    diff_manifests,
    load_manifest,
    validate_kb,
    write_manifest,
)
from .loader import load_environment, load_packs
from .models import (
    Applies,
    Axis,
    Environment,
    Finding,
    ScanDiff,
    ScanResult,
    Status,
    Verdict,
)
from .privacy import (
    EgressDenied,
    load_privacy_policy,
    prepare_export,
    redact_environment,
)
from .scan import diff, scan, snapshot, upgrade_options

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


def cmd_judge(args: argparse.Namespace) -> int:
    packs_path = Path(args.packs)
    records, masks, freshness = load_packs(packs_path)
    env = load_environment(Path(args.env))
    result = judge(records, env, masks, freshness)
    by_id = {record.id: record for record in records}
    manifest = build_manifest(packs_path)

    print(_LABEL[result.verdict])
    print(f"레코드 {len(records)}건과 대조했습니다.")
    versions = ", ".join(
        f"{name}@{item['version']}" for name, item in sorted(manifest["packs"].items())
    )
    print(f"KB {manifest['kb_sha256'][:12]} · {versions}")

    for e in result.evidence:
        axes = ", ".join(a.value for a in e.axes)
        print(f"\n  {e.record_id}   (판정 축: {axes})")
        for note in e.notes:
            print(f"    {note}")
        workaround = (by_id[e.record_id].workaround or "").strip()
        if workaround:
            print("    ── 조치")
            for line in workaround.splitlines():
                print(f"      {line}")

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


def _record_matches(record, query: str) -> bool:
    """ID와 별칭은 대소문자를 무시하고 정확히 일치시킵니다."""
    wanted = query.casefold()
    return record.id.casefold() == wanted or any(alias.casefold() == wanted for alias in record.aliases)


def cmd_show(args: argparse.Namespace) -> int:
    """ID 또는 별칭으로 레코드 한 건과 전체 조치를 보여줍니다."""
    records, _, _ = load_packs(Path(args.packs))
    found = [record for record in records if _record_matches(record, args.record)]

    if not found:
        print(f"그런 레코드가 없습니다: {args.record}")
        return 1
    if len(found) > 1:
        print(f"별칭이 여러 레코드와 겹칩니다: {args.record}")
        for record in found:
            print(f"  {record.id}  {record.title}")
        return 1

    record = found[0]
    print(f"{record.id} — {record.title}")
    print(f"상태: {record.status.value}")
    print(f"판정 축: {', '.join(axis.value for axis in record.decided_by)}")
    if record.known_when:
        print(f"Known 기준: {record.known_when.value}")
    if record.aliases:
        print(f"별칭: {', '.join(record.aliases)}")

    if record.workaround:
        print("\n── 조치")
        for line in record.workaround.strip().splitlines():
            print(f"  {line}")

    if record.details:
        print("\n── 상세")
        for line in record.details.strip().splitlines():
            print(f"  {line}")

    if record.affected:
        print("\n── 영향 범위")
        for affected in record.affected:
            versions = affected.versions or "범위 미지정"
            print(f"  {affected.component}: {versions} ({affected.scheme})")

    signatures = record.every_signature
    if signatures:
        print("\n── 시그니처")
        for signature in signatures:
            print(f"  [{signature.source}] {signature.pattern}")

    if record.references:
        print("\n── 참고")
        for reference in record.references:
            print(f"  {reference.url}")
    if record.provenance:
        print("\n── 출처")
        print(f"  {record.provenance.source} · {record.provenance.url}")
        print(f"  수집: {record.provenance.retrieved}")
    if record.duplicate_of:
        print(f"\n중복 레코드: {record.duplicate_of}")
    if record.supersedes:
        print(f"\n대체한 레코드: {', '.join(record.supersedes)}")
    if record.related:
        print(f"\n관련 레코드: {', '.join(record.related)}")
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
            print(f"      {f.record_id}{draft}  {f.title}")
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
    groups = {a: [f for f in result.findings if f.applies is a] for a in Applies}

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

    if options := upgrade_options(result.findings, env):
        print()
        print("한 번에 해소되는 것")
        for u in options:
            print(f"  {u.component} {u.installed} → {u.to}   {u.of}건 중 {u.resolves}건")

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
    manifest = build_manifest(Path(args.packs))
    print(f"KB {manifest['kb_sha256'][:12]}")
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

    return _exit_code({f.applies for f in result.findings})


def _ratio(value: float | None) -> str:
    return "N/A" if value is None else f"{value:.1%}"


def cmd_eval(args: argparse.Namespace) -> int:
    """출처가 명시된 장애 사례로 Known 오탐과 미해결을 측정합니다."""
    records, masks, freshness = load_packs(Path(args.packs))
    cases = load_cases(Path(args.cases))
    report = evaluate(cases, records, masks, freshness)

    if args.format == "json":
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"평가 — {report.total}건 중 {report.passed}건 통과 ({report.verdict_accuracy:.1%})")
        print(
            f"Known 정밀도 {_ratio(report.known_precision)} · "
            f"재현율 {_ratio(report.known_recall)} · 오탐 {report.known_false_positives}건"
        )
        print(
            f"버전 누락 시험 {report.version_ablation_cases}건 · "
            f"버전 없이 Known {report.unsafe_known_without_version}건"
        )
        origins = ", ".join(f"{name} {count}건" for name, count in sorted(report.origins.items()))
        print(f"데이터 출처: {origins or '없음'}")
        failed = [result for result in report.results if not result.passed or result.unsafe_known_without_version]
        if failed:
            print("\n실패 사례")
            for result in failed:
                print(
                    f"  {result.case_id}: {result.expected_verdict} {list(result.expected_records)}"
                    f" → {result.actual_verdict} {list(result.actual_records)}"
                )
                if result.unsafe_known_without_version:
                    print("    버전을 제거해도 Known이 됐습니다")
    return 0 if report.ok else 1


def cmd_verify(args: argparse.Namespace) -> int:
    """팩의 오프라인 불변식과 선택적인 외부 근거 URL을 검사합니다."""
    from . import nvlink5
    from .verify import offline, online

    packs_path = Path(args.packs)
    records, _, _ = load_packs(packs_path)
    problems = offline(records)
    unreachable = []
    if args.online:
        remote, unreachable = online(
            records,
            packs_dir=packs_path,
            extra_urls=(nvlink5.TRACEPOINT, nvlink5.EVENTS),
        )
        problems.extend(remote)

    mode = "외부 근거 URL까지" if args.online else "오프라인"
    print(f"검증 — 레코드 {len(records)}건, {mode}")
    if unreachable:
        print(f"외부 사정으로 대조하지 못한 URL {len(unreachable)}개 (실패로 처리하지 않음)")
        for item in unreachable[:20]:
            print(f"  {item.url} — {item.detail}")
    if not problems:
        print("문제 없습니다.")
        return 0

    for problem in problems:
        print(f"  {problem.kind}: {problem.record_id} — {problem.detail}")
    return EXIT_FINDING


_NVLINK_ACTIONS = {
    "IGNORE": "조치가 필요하지 않습니다.",
    "RESET_GPU": "GPU를 리셋합니다.",
    "RESTART_BM": "서버를 재부팅합니다.",
    "CONTACT_SUPPORT": "지원 조직에 추가 조사를 요청합니다.",
    "RUN_FIELDDIAG": "NVIDIA Field Diagnostic을 실행합니다.",
}


def cmd_decode(args: argparse.Namespace) -> int:
    """Xid 144~150 로그를 공식 NVLink5 디코드 표와 대조합니다."""
    from . import nvlink5

    pack = Path(args.pack)
    table = nvlink5.load(pack / nvlink5.FILE)
    if not table:
        print(f"{pack / nvlink5.FILE}가 없습니다.")
        return EXIT_INCOMPLETE

    environment = load_environment(Path(args.env)) if args.env else None
    driver = args.driver or (
        environment.components.get("nvidia-driver") if environment else None
    )
    lines: list[str] = []
    if environment:
        lines.extend(
            line
            for observation in environment.observations
            for line in observation.text.splitlines()
        )
    if args.log:
        log = Path(args.log)
        if not log.is_file():
            print(f"{log}를 열 수 없습니다.")
            return EXIT_INCOMPLETE
        lines.extend(log.read_text(encoding="utf-8", errors="replace").splitlines())

    events = [event for event in (nvlink5.parse(line) for line in lines) if event]
    if not events:
        print("Xid 144~150 줄이 없습니다. 디코드할 것이 없습니다.")
        return 0

    print(f"NVLink5 Xid {len(events)}건 — 공식 표 {len(table)}줄과 대조합니다")
    if not driver:
        print("  드라이버 버전을 몰라 R575 전후 해석을 모두 확인합니다.")

    unsettled = 0
    for event in events:
        decoded = nvlink5.decode(event, table, driver)
        print(f"\nXid {event.xid} {event.subcode} · Link {event.link}")
        print(f"  IntrInfo 0x{event.intr_info:08x} · ErrStatus 0x{event.err_status:08x}")
        if not decoded.rows:
            unsettled += 1
            print(f"  → {decoded.note or '표에 맞는 줄이 없습니다'}")
            continue
        if not decoded.settled:
            unsettled += 1
            print(f"  → 표에서 {len(decoded.rows)}줄이 걸려 하나로 고르지 않습니다.")
        for matched in decoded.rows:
            print(f"  → {_NVLINK_ACTIONS.get(matched.immediate, matched.immediate)}")
            if matched.investigatory and matched.investigatory != matched.immediate:
                action = _NVLINK_ACTIONS.get(matched.investigatory, matched.investigatory)
                print(f"     조사: {action}")
            print(f"     표: {matched.severity} · {matched.hw_sw} · {matched.impact[:80]}")
        if decoded.note:
            print(f"  ! {decoded.note}")
    return EXIT_INCOMPLETE if unsettled else 0


def cmd_collect(args: argparse.Namespace) -> int:
    """Pack 선언을 코드 allowlist 수집기로 실행해 부분 실패까지 env.yaml에 남깁니다."""
    if args.deadline <= 0:
        raise SystemExit("--deadline은 0보다 커야 합니다")
    if args.max_bytes <= 0:
        raise SystemExit("--max-bytes는 0보다 커야 합니다")
    selected = set(args.pack) if args.pack else None
    plan = load_collection_plan(Path(args.packs), selected)
    metric_samples = load_metric_files(args.metrics, plan.metrics)
    env = collect_environment(
        plan,
        deadline=args.deadline,
        max_observation_bytes=args.max_bytes,
        metrics=metric_samples,
    )

    output = None if args.output == "-" else Path(args.output)
    text = write_environment(env, output)
    if output is None:
        print(text, end="")
    else:
        counts: dict[str, int] = {}
        for item in env.collection:
            counts[item.status] = counts.get(item.status, 0) + 1
        summary = ", ".join(f"{key} {value}" for key, value in sorted(counts.items()))
        print(f"수집 결과를 {output}에 저장했습니다. {summary}")
        for item in env.collection:
            if item.status in {"failed", "timed_out", "unavailable"}:
                print(f"  {item.kind}/{item.name}: {item.status} — {item.error}", file=sys.stderr)

    # 전체 팩 수집은 의도적으로 부분 성공을 허용합니다. Kubernetes가 없는 호스트에서
    # kubectl이 실패해도 kernel/dmesg 결과는 쓸 수 있으며, 실패 상태는 env.yaml에
    # 빠짐없이 남습니다. 아무 소스도 얻지 못했을 때만 재수집이 필요한 종료 코드입니다.
    collected = any(item.status == "collected" for item in env.collection)
    return 0 if collected else EXIT_INCOMPLETE


def cmd_redact(args: argparse.Namespace) -> int:
    """로컬 원본은 유지하고 외부 검토용 마스킹 사본을 만듭니다."""
    source = Path(args.env)
    env = load_environment(source)
    policy = load_privacy_policy(Path(args.policy) if args.policy else None)
    report = redact_environment(env, policy)
    write_environment(report.environment, Path(args.output))
    summary = ", ".join(f"{key} {value}" for key, value in sorted(report.counts.items()))
    print(f"마스킹 사본을 {args.output}에 저장했습니다. {summary or '민감정보 없음'}")
    return 0


def cmd_prepare_export(args: argparse.Namespace) -> int:
    """정책과 매회 승인을 검사한 뒤 전송하지 않은 반출 검토 패키지를 만듭니다."""
    source = Path(args.env)
    raw = source.read_bytes()
    env = load_environment(source)
    policy = load_privacy_policy(Path(args.policy) if args.policy else None)
    try:
        bundle = prepare_export(
            env,
            input_bytes=raw,
            destination=args.destination,
            policy=policy,
            approved=args.approve,
            output=Path(args.output),
            audit=Path(args.audit),
        )
    except EgressDenied as exc:
        print(f"반출 거부: {exc}", file=sys.stderr)
        return 3
    print(
        f"반출 검토 패키지를 {args.output}에 저장했습니다. 실제 전송은 하지 않았습니다. "
        f"마스킹 {sum(bundle['redactions'].values())}건"
    )
    return 0


def cmd_kb_validate(args: argparse.Namespace) -> int:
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


def cmd_kb_manifest(args: argparse.Namespace) -> int:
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


def cmd_kb_diff(args: argparse.Namespace) -> int:
    before = load_manifest(Path(args.before))
    after = build_manifest(Path(args.packs))
    result = diff_manifests(before, after)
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
    p.add_argument("--packs", default="packs", help="팩 디렉터리 (기본: packs)")
    p.set_defaults(func=cmd_judge)

    p = sub.add_parser("show", help="ID나 별칭으로 레코드와 전체 조치를 봅니다")
    p.add_argument("record", help="레코드 ID 또는 별칭")
    p.add_argument("--packs", default="packs", help="팩 디렉터리 (기본: packs)")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("scan", help="장애가 나기 전에 지금 걸리는 레코드를 봅니다")
    p.add_argument("--env", help="t2 collect가 만든 env.yaml")
    p.add_argument(
        "--target",
        action="append",
        metavar="이름=버전",
        help="env.yaml 없이 버전만 봅니다. 여러 번 줄 수 있습니다",
    )
    p.add_argument("--packs", default="packs", help="팩 디렉터리 (기본: packs)")
    p.add_argument("--all", action="store_true", help="접어둔 조건부까지 전부 펼칩니다")
    p.add_argument(
        "--state",
        metavar="경로",
        help="지난 결과와 비교해 **달라진 것만** 출력합니다. 안 바뀌었으면 아무것도 안 찍습니다",
    )
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("eval", help="골든 데이터셋으로 판정 정확도와 Known 오탐을 측정합니다")
    p.add_argument("--cases", default="evaluations/cases", help="평가 YAML 파일 또는 디렉터리")
    p.add_argument("--packs", default="packs", help="팩 디렉터리 (기본: packs)")
    p.add_argument("--format", choices=("text", "json"), default="text")
    p.set_defaults(func=cmd_eval)

    p = sub.add_parser("verify", help="팩 규칙과 외부 근거의 생존 여부를 검증합니다")
    p.add_argument("--packs", default="packs", help="팩 디렉터리 (기본: packs)")
    p.add_argument("--online", action="store_true", help="외부 provenance URL도 확인")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("decode", help="NVLink5 Xid 144~150 로그를 공식 표로 풉니다")
    p.add_argument("--pack", default="packs/nvidia-gpu", help="NVIDIA GPU 팩 경로")
    p.add_argument("--log", help="dmesg 또는 journal 로그 파일")
    p.add_argument("--env", help="t2 collect가 만든 env.yaml")
    p.add_argument("--driver", help="NVIDIA 드라이버 버전")
    p.set_defaults(func=cmd_decode)

    p = sub.add_parser("collect", help="Pack이 요구하는 버전·로그·지표를 안전하게 수집합니다")
    p.add_argument("--packs", default="packs", help="팩 디렉터리 (기본: packs)")
    p.add_argument("--pack", action="append", help="수집할 Pack 이름. 여러 번 지정할 수 있습니다")
    p.add_argument("--output", default="env.yaml", help="출력 YAML 경로. - 이면 표준 출력")
    p.add_argument("--deadline", type=float, default=60.0, help="전체 수집 제한 시간(초)")
    p.add_argument(
        "--max-bytes", type=int, default=1024 * 1024,
        help="관측 소스별 보관할 최대 바이트. 초과분은 앞부분부터 버립니다",
    )
    p.add_argument(
        "--metrics", action="append", default=[], metavar="YAML",
        help="Prometheus/DCGM 등 push 방식 지표 스냅샷. 여러 번 지정할 수 있습니다",
    )
    p.set_defaults(func=cmd_collect)

    p = sub.add_parser("redact", help="env.yaml의 민감정보를 제거한 로컬 사본을 만듭니다")
    p.add_argument("--env", required=True, help="원본 환경 YAML")
    p.add_argument("--output", required=True, help="마스킹된 환경 YAML")
    p.add_argument("--policy", help="추가 호스트·고객 식별자가 담긴 개인정보 정책 YAML")
    p.set_defaults(func=cmd_redact)

    p = sub.add_parser(
        "prepare-export", help="외부 반출 정책을 검사하고 마스킹된 검토 패키지를 만듭니다"
    )
    p.add_argument("--env", required=True, help="원본 환경 YAML")
    p.add_argument("--destination", required=True, help="예정 목적지 URL 또는 local-review")
    p.add_argument("--output", required=True, help="반출 검토 패키지 YAML")
    p.add_argument("--policy", help="외부 허용 정책 YAML. 없으면 local_only")
    p.add_argument("--approve", action="store_true", help="이번 외부 반출을 명시적으로 승인")
    p.add_argument("--audit", default=".t2/egress-audit.jsonl", help="append-only 감사 로그")
    p.set_defaults(func=cmd_prepare_export)

    p = sub.add_parser("kb", help="KB Pack 검증, manifest, 변경 비교")
    kb = p.add_subparsers(dest="kb_command", required=True)

    q = kb.add_parser("validate", help="Pack과 레코드의 출처·관계·스키마를 검증합니다")
    q.add_argument("--packs", default="packs")
    q.add_argument("--strict", action="store_true", help="경고도 실패로 처리")
    q.add_argument("--all", action="store_true", help="모든 경고 표시")
    q.set_defaults(func=cmd_kb_validate)

    q = kb.add_parser("manifest", help="Pack·레코드 콘텐츠 해시 manifest를 만듭니다")
    q.add_argument("--packs", default="packs")
    q.add_argument("--output", default="packs/manifest.json")
    q.set_defaults(func=cmd_kb_manifest)

    q = kb.add_parser("diff", help="이전 manifest와 현재 KB를 비교합니다")
    q.add_argument("--packs", default="packs")
    q.add_argument("--before", required=True)
    q.set_defaults(func=cmd_kb_diff)

    args = parser.parse_args(argv)
    return args.func(args)
