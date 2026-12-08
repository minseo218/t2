"""레코드가 주장하는 것이 **원본에 실제로 있는지** 대조합니다.

수입과 판정 사이에 이게 빠져 있었습니다. 그래서 이런 것들이 조용히 지나갔습니다.

- 지표 이름이 DCGM의 **폐기 예정 별칭**이라 영영 안 걸림
- Xid 시그니처가 `): 8`이라 `): 80` 로그에 **오탐**
- 시그니처 형식을 기억으로 써서 문서 형식과 안 맞음

**양보다 정확도입니다.** 대조가 안 되면 레코드를 늘리지 않습니다.

여기도 판정 경로가 아닙니다. `--online`일 때만 네트워크를 씁니다.
"""

from __future__ import annotations

import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from .models import IssueRecord, Signature

MIN_PROBE = 12
"""이보다 짧은 조각으로는 원본 대조를 하지 않습니다. 짧으면 아무 데나 걸립니다."""

MIN_FRAGMENT = 6
MIN_TOTAL = 18
"""조각을 **여러 개 합쳐서** 확인할 때의 기준.

메시지가 형식 문자열과 인자로 번갈아 짜여 있으면 한 조각이 길게 안 나옵니다.

    커널:  "%s error, dev %s, sector %llu op 0x%x:(%s) ..."
    출력:  I/O error, dev sda, sector 123456 op 0x0:(READ)
    우리:  I/O error, dev <DEVICE>, sector

`I/O`도 `sda`도 인자라서, 글자 그대로인 조각이 `error, dev`(10자)와 `, sector`(8자)로
토막 납니다. 하나씩은 짧지만 **둘 다 그 순서로 있으면** 증거가 됩니다.
"""


@dataclass(frozen=True)
class Problem:
    record_id: str
    kind: str
    detail: str


_LABELLED = re.compile(r'^([A-Za-z_][\w.-]*)="([^"]+)"$')


def labelled(pattern: str) -> tuple[str, str] | None:
    """`alertname="KubePodCrashLooping"` → ("alertname", "KubePodCrashLooping"). 아니면 None.

    이런 시그니처는 **두 가지를 한꺼번에** 주장합니다. 값(경보 이름)은 그 레코드의
    주장이고, `이름="…"` 모양은 **수집기가 찍는 방식**입니다. 출처 문서(경보 규칙, runbook)
    에는 값만 있고 모양은 없습니다 — 통째로 찾으면 117건이 전부 "원본에 없음" 이 됩니다
    (11/24 까지 그랬습니다). 그래서 둘을 갈라 봅니다. 값은 레코드마다 출처에서, 모양은
    소스마다 한 번 팩에서(`unshaped`).
    """
    m = _LABELLED.match(pattern)
    return (m.group(1), m.group(2)) if m else None


def probe_of(sig: Signature) -> str:
    """마스크 자리를 뺀 **글자 그대로인 조각** 중 가장 긴 것. `이름="값"` 이면 값."""
    label = labelled(sig.pattern)
    if label:
        return label[1]
    return max(re.split(r"<[A-Z_]+>", sig.pattern), key=len).strip()


def _found(sig: Signature, body: str) -> list[str] | None:
    """이 시그니처가 원본에 있다고 볼 수 있나. `이름="값"` 이면 **값**이 글자 그대로 있어야 합니다."""
    label = labelled(sig.pattern)
    if label:
        return [label[1]] if label[1] in body else None
    return confirm(sig.pattern, body)


def confirmed_by(probe: str, body: str, minimum: int = MIN_PROBE) -> str | None:
    """원본에 있다고 볼 수 있나. 있으면 **어느 조각으로 확인됐는지** 돌려줍니다.

    글자 그대로 있기를 바랄 수 없습니다. 소스는 형식 문자열로 찍기 때문입니다.

        커널 소스:  pr_err("%s: Killed process %d (%s) total-vm:%lukB", ...)
        실제 출력:  Out of memory: Killed process 1234 (python3) total-vm:...

    우리 시그니처 `Out of memory: Killed process`는 **인자와 형식 문자열에 걸쳐 있어서**
    어디에도 통째로 없습니다. 그래서 **가장 긴 연속 조각**으로 봅니다. 어느 조각으로
    확인됐는지 같이 내보내므로, 증거가 약하면 사람이 바로 압니다.
    """
    if probe in body:
        return probe
    words = probe.split()
    for size in range(len(words) - 1, 1, -1):
        for start in range(len(words) - size + 1):
            fragment = " ".join(words[start : start + size])
            if len(fragment) >= minimum and fragment in body:
                return fragment
    return None


def confirm(pattern: str, body: str) -> list[str] | None:
    """시그니처 전체를 **마스크로 나눈 조각들**로 확인합니다. 되면 확인된 조각들.

    조각 하나가 길면 그걸로 끝이고, 토막 나 있으면 **순서대로 다 있는지** 봅니다.
    합쳐서 충분히 길어야 증거로 칩니다.
    """
    runs = [r.strip() for r in re.split(r"<[A-Z_]+>", pattern) if len(r.strip()) >= MIN_FRAGMENT]
    if not runs:
        return None

    longest = max(runs, key=len)
    if len(longest) >= MIN_PROBE and (hit := confirmed_by(longest, body)):
        return [hit]

    found: list[str] = []
    at = 0
    for run in runs:
        where = body.find(run, at)
        if where < 0:
            fragment = confirmed_by(run, body[at:], MIN_FRAGMENT)
            if fragment is None:
                return None
            found.append(fragment)
            at = body.index(fragment, at) + len(fragment)
            continue
        found.append(run)
        at = where + len(run)
    return found if sum(len(f) for f in found) >= MIN_TOTAL else None


def overlapping(records: list[IssueRecord]) -> list[Problem]:
    """한 시그니처가 다른 시그니처의 **앞부분과 같으면** 오탐이 납니다.

    Xid 8의 `): 8,`과 Xid 80의 `): 80,`이 그랬습니다. 부분 문자열로 대조하므로
    짧은 쪽이 긴 쪽의 로그에 같이 걸립니다. 레코드가 늘수록 손으로는 못 찾습니다.
    """
    # 분기 레코드도 그대로 봅니다. 같은 **글자**는 아래에서 건너뛰므로
    # (`pattern == other`) 분기가 걸릴 일은 없고, 접두어 겹침은 분기에도 있습니다.
    seen = [
        (r.id, sig.source, sig.pattern)
        for r in records
        for sig in (*r.signatures, *r.all_of)
    ]
    out: list[Problem] = []
    for rid, source, pattern in seen:
        for other_id, other_source, other in seen:
            if rid == other_id or source != other_source or pattern == other:
                continue
            if other.startswith(pattern):
                out.append(
                    Problem(rid, "겹침", f"{pattern!r} 가 {other_id} 의 {other!r} 에 같이 걸립니다")
                )
    return out


def unsourced(records: list[IssueRecord]) -> list[Problem]:
    """출처가 없는 레코드. **어디서 왔는지 말 못 하면 레코드가 아닙니다.**"""
    return [
        Problem(r.id, "출처 없음", "references가 비어 있습니다")
        for r in records
        if not r.references
    ]


def _get(url: str, timeout: int = 30, tries: int = 3) -> str | None:
    """못 받으면 None. 잠깐 막힌 것(429·일시 오류)은 한 번 더 기다렸다 받습니다.

    받기 실패를 "원본에 없음"으로 보고하면 **멀쩡한 레코드를 의심하게** 됩니다.
    둘은 다른 문제입니다.
    """
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310
                return r.read().decode("utf-8", "replace")
        except (urllib.error.URLError, ValueError, TimeoutError):
            if attempt == tries - 1:
                return None
            time.sleep(2 * (attempt + 1))
    return None


def gone(url: str, timeout: int = 20) -> bool:
    """이 주소가 **없어진** 것인가, 아니면 그냥 못 받은 것인가.

    둘은 다른 문제입니다. 404·410 은 우리가 적어 둔 주소가 틀린 것이고,
    리다이렉트 고리·타임아웃·5xx·429 는 **저쪽 사정**입니다. 저쪽 사정을
    "URL 죽음" 으로 세면 레코드가 멀쩡한데 CI 가 빨개지고, 사람은 레코드를
    고치러 갑니다 — 고칠 게 없는데요.

    11/11에 그랬습니다. NVIDIA 문서가 `/latest/index.html` 을
    `/latest/latest/index.html` 로 돌려보내는 고리에 빠졌습니다.

    못 물어보면 **없어졌다고 하지 않습니다.**
    """
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310
            r.read(1)
    except urllib.error.HTTPError as why:
        return why.code in (404, 410)
    except Exception:  # noqa: BLE001 — 못 물어본 것은 없어진 것이 아닙니다
        return False
    return False


def unconfirmed(records: list[IssueRecord], get=_get, asking=gone) -> list[Problem]:
    """출처 URL을 열어서 **시그니처 글자가 거기 실제로 있는지** 봅니다.

    없으면 그 레코드는 "출처가 있다"고 말할 자격이 없습니다. 죽은 URL도 여기서 걸립니다.

    **표에서 만든 레코드는 건너뜁니다.** 시그니처가 표의 코드 칸과 문서의 메시지 형식을
    조합해 만든 것이라 어느 한 쪽에 글자 그대로 있지 않습니다. 그쪽은 `drifted()`가
    표를 다시 받아 대조합니다. 대조하는 대상이 다른 것이지 안 하는 게 아닙니다.
    """
    out: list[Problem] = []
    pages: dict[str, str | None] = {}

    for record in records:
        if record.source:
            continue  # 표에서 온 것 — drifted()가 봅니다
        # 조각으로 적어 둔 레코드는 **조각마다** 봅니다. 커널은 접두어를 매크로로
        # 붙여서, 합쳐진 글자는 한 군데도 그렇게 적혀 있지 않습니다. 통째로 찾으면
        # 멀쩡한 레코드가 "원본에 없음" 이 됩니다.
        probes = (
            list(record.assembled_from)
            if record.assembled_from
            else [p for p in (probe_of(s) for s in record.signatures) if len(p) >= MIN_PROBE]
        )
        if not probes or not record.references:
            continue

        bodies: list[str] = []
        for ref in record.references:
            if ref.url not in pages:
                pages[ref.url] = get(ref.url)
            body = pages[ref.url]
            if body is None:
                # 못 받은 것과 **없어진** 것을 가릅니다. 없어진 것만 우리 잘못입니다.
                kind = "URL 죽음" if asking(ref.url) else UNREACHED
                out.append(Problem(record.id, kind, ref.url))
            else:
                bodies.append(body)

        if not bodies:
            # 출처를 하나도 못 받았습니다. 레코드가 틀린 게 아니라 **우리가 못 본** 겁니다.
            continue

        if record.assembled_from:
            # 조각은 **어느 참조에 있든** 됩니다. 매크로가 파일마다 흩어져 있습니다.
            for piece in record.assembled_from:
                if not any(piece in body for body in bodies):
                    out.append(
                        Problem(record.id, "원본에 없음", f"조각 {piece!r} 를 출처에서 못 찾았습니다")
                    )
            continue

        for sig in record.signatures:
            probe = probe_of(sig)
            if len(probe) < MIN_FRAGMENT:
                continue
            if not any(_found(sig, body) for body in bodies):
                out.append(Problem(record.id, "원본에 없음", f"{probe!r} 를 출처에서 못 찾았습니다"))
    return out


UNREACHED = "대조 못 함"
"""바깥 문서를 못 받았습니다. **레코드 잘못이 아닙니다.**

보고는 합니다 — 안 적으면 대조한 줄 알게 됩니다. 실패로는 안 셉니다 —
비행기에서 돌렸다고, 사이트가 429 를 줬다고 레코드가 틀린 게 되면 안 됩니다.
"""


RAW_CODE = re.compile(r"NVIDIA 분류:|DCGM_FR_|DCGM_ERROR_|^[A-Z][A-Z0-9_/]{5,}$")
"""사람이 읽을 칸에 **벤더 내부 코드가 그대로** 새어 나온 흔적.

조치를 보려고 보는 칸에 `WORKFLOW_NVLINK5_ERR` 이 찍히면 레코드가 아니라
파싱이 덜 된 것입니다. 어댑터에 분류 하나가 빠지면 조용히 이렇게 나갑니다.
"""


def leaking(records: list[IssueRecord]) -> list[Problem]:
    """조치·설명 칸에 벤더 내부 코드가 남아 있는 레코드."""
    out: list[Problem] = []
    for record in records:
        for where, text in (("조치", record.workaround), ("설명", record.details)):
            if text and RAW_CODE.search(text):
                out.append(Problem(record.id, "원문 코드 노출", f"{where} 칸에 {text[:60]!r}"))
    return out


def unkinded_metrics(records: list[IssueRecord]) -> list[Problem]:
    """수치 조건이 **스스로 풀리는 종류인지** 적혀 있나.

    안 적으면 엔진이 게이지와 래치를 똑같이 봅니다. 온도 여유처럼 도로 풀리는
    조건과 ECC 가 꺼져 있는 상태가 같은 자리에 섞여서, 상태 쪽이 영원히
    "진행중" 으로 남습니다. **모르는 채로 두면 조용히 어긋나는 자리**라
    여기서 막습니다 — `version_re` 를 안 적으면 막는 것과 같은 이유입니다.
    """
    out = []
    for record in records:
        for check in record.metrics:
            if check.kind is None:
                out.append(
                    Problem(
                        record.id,
                        "지표 종류 없음",
                        f"{check.name} 에 kind 가 없습니다 — gauge(스스로 풀림) "
                        f"또는 latched(누가 손대야 풀림)",
                    )
                )
    return out


def unshaped(packs) -> list[Problem]:
    """`이름="값"` 모양의 시그니처가 보는 소스가 **정말 그 모양으로 찍히는지**, 팩이 말했나.

    소스마다 한 번 봅니다. 둘 중 하나면 됩니다.

    - 팩의 수집 명령이 그 모양을 직접 만든다 — k8s 이벤트의 go-template
      `reason="{{.reason}}"` 처럼. 그러면 `reason="` 가 명령 안에 있습니다.
    - 팩의 근거(`grounds.yaml`)에 `labels: <소스>` 로 "이 소스는 라벨을 `이름="값"`
      으로 찍는다" 를 걸었다 — amtool 처럼 남의 도구가 찍는 경우. 그 근거는
      `t2 verify --online` 이 원본에서 확인합니다.

    둘 다 없으면 **모양을 아무도 받치지 않은 것**입니다. 수집기를 바꾸는 날 레코드
    백여 건이 조용히 안 걸립니다.
    """
    import yaml

    out: list[Problem] = []
    for pack in sorted(packs or []):
        issues = pack / "issues"
        if not issues.is_dir():
            continue
        from .loader import load_pack

        records, _, _ = load_pack(pack)
        wanted: dict[tuple[str, str], str] = {}
        for record in records:
            if record.withdrawn:
                continue
            for sig in record.every_signature:
                label = labelled(sig.pattern)
                if label:
                    wanted.setdefault((sig.source, label[0]), record.id)
        if not wanted:
            continue

        raw = {}
        if (pack / "components.yaml").is_file():
            raw = yaml.safe_load((pack / "components.yaml").read_text(encoding="utf-8")) or {}
        commands = {
            one.get("source"): " ".join(str(c) for c in (one.get("cmd") or []))
            for one in raw.get("observations", [])
        }
        grounds = {}
        if (pack / "grounds.yaml").is_file():
            grounds = yaml.safe_load((pack / "grounds.yaml").read_text(encoding="utf-8")) or {}
        vouched = {g.get("labels") for g in grounds.get("grounds", []) if g.get("labels")}

        for (source, key), example in sorted(wanted.items()):
            if f'{key}="' in commands.get(source, "") or source in vouched:
                continue
            out.append(
                Problem(
                    f"{pack.name}/{source}",
                    "모양 근거 없음",
                    f'{source} 줄이 {key}="…" 모양이라는 근거가 없습니다 (예: {example}). '
                    f"수집 명령에 그 모양을 쓰거나 grounds.yaml 에 `labels: {source}` 근거를 거세요",
                )
            )
    return out


def check(records: list[IssueRecord], get=None) -> list[Problem]:
    """오프라인 검사부터. `get`을 주면 원본 대조까지 합니다."""
    found = (
        overlapping(records)
        + unsourced(records)
        + leaking(records)
        + unkinded_metrics(records)
    )
    if get is not None:
        found += unconfirmed(records, get)
    return found


FIELDS = "https://raw.githubusercontent.com/NVIDIA/DCGM/master/dcgmlib/dcgm_fields.h"


def unknown_metrics(records: list[IssueRecord], get) -> list[Problem]:
    """레코드가 거는 **지표 이름이 실제로 있는 이름인지** 봅니다.

    지표 이름을 틀리면 조건이 영영 안 맞습니다. 값이 안 와서 `UNKNOWN` 이 되고,
    그건 "괜찮다"처럼 보입니다. **조용히 놓칩니다.**

    예전에 레코드 3건이 안 쓰는 옛 이름(`GPU_TEMP`, `ROW_REMAP_FAILURE`,
    `ECC_CURRENT`)을 쓰고 있었습니다. 그때는 손으로 찾았습니다. 이제 기계가 봅니다.
    """
    wanted = sorted({m.name for r in records for m in r.metrics})
    if not wanted:
        return []
    body = get(FIELDS)
    if body is None:
        return []  # 못 받은 것을 레코드 탓으로 돌리지 않습니다
    return [
        Problem(
            next(r.id for r in records if any(m.name == name for m in r.metrics)),
            "없는 지표 이름",
            f"{name!r} 가 DCGM 필드 목록에 없습니다",
        )
        for name in wanted
        if name not in body
    ]


DECLARED = "unconfirmable.yaml"


def declared_unconfirmable(packs) -> dict[str, str]:
    """팩이 "대조할 수 없다"고 **적어 둔** 레코드. {id: 이유}

    비공개 소스라 못 맞추는 게 있습니다. 매번 경고로 올리면 그 경고가 쌓여서
    **진짜 경고를 묻습니다.** 적어 두면 아는 상태가 되고, **안 적힌 것이
    나왔을 때 실패합니다.**
    """
    import yaml

    out: dict[str, str] = {}
    for pack in packs or []:
        path = pack / DECLARED
        if not path.is_file():
            continue
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        out.update(raw.get("unconfirmable", {}))
    return out


def ungrounded(get, packs=None) -> list[Problem]:
    """어댑터가 쓰는 **상수마다 근거가 아직 있는지** 봅니다.

    레코드를 늘릴 때마다 손으로 다듬는 건 지속되지 않습니다. 상수마다 출처를
    한 번 적어 두고 여기서 매번 확인합니다. 레코드가 몇 건이든 비용은 같습니다.
    """
    from . import (
        bulletin, claims, cuda, dcgm, issues, nvlink5, nvme, release, scsi, sxid, xid,
    )

    every = [
        c
        for mod in (nvme, xid, sxid, dcgm, nvlink5, bulletin, cuda, scsi, release, issues)
        for c in mod.CLAIMS
    ]
    for pack in sorted((packs or []) if packs else []):
        every += claims.from_pack(pack)
    return [
        Problem(claim.what, "근거가 사라짐", f"{why} — {claim.why}")
        for claim, why in claims.unproven(every, get)
    ]


def reworded(pack_dir, live: dict[str, str] | None = None) -> list[Problem]:
    """**우리가 우리 말로 옮긴 조치**가 낡았는지 봅니다.

    기계는 우리 한국어가 맞는지 못 봅니다. 대신 **원문이 바뀌었는지는 봅니다.**
    바뀌면 사람이 다시 읽어야 합니다. `기억으로 쓴 것`을 잡는 유일한 자물쇠입니다.

    - 팩에 받아 둔 원문과 지금 원문이 다르면 → 다시 읽으세요
    - 우리 말 표에 있는데 원문에 없는 분류가 있으면 → 우리가 지어낸 것입니다
    """
    from .xid import ACTIONS, BUCKETS_FILE, load_buckets

    stored = load_buckets(pack_dir / BUCKETS_FILE)
    out: list[Problem] = []

    if stored:
        invented = sorted(set(ACTIONS) - set(stored))
        for name in invented:
            out.append(
                Problem("xid.ACTIONS", "원문에 없는 분류", f"{name!r} 가 카탈로그 분류표에 없습니다")
            )

    if live is None:
        return out

    for name, text in sorted(live.items()):
        was = stored.get(name)
        if was is None:
            out.append(Problem("xid.ACTIONS", "새 분류", f"{name!r} 가 생겼습니다 — 우리 말이 필요합니다"))
        elif was != text:
            out.append(
                Problem("xid.ACTIONS", "원문이 바뀜", f"{name!r} 의 정의가 달라졌습니다 — 우리 말을 다시 보세요")
            )
    for name in sorted(set(stored) - set(live)):
        out.append(Problem("xid.ACTIONS", "사라진 분류", f"{name!r} 가 카탈로그에서 빠졌습니다"))
    return out


def drifted(
    records: list[IssueRecord], masks=None, fetch_xid=None, fetch_dcgm=None, fetch_sxid=None, fetch_nvme=None, fetch_bulletin=None
) -> list[Problem]:
    """표에서 만든 레코드가 **지금 표에도 있는지** 다시 받아 대조합니다.

    표는 갱신됩니다. 코드가 빠지거나 조치 분류가 바뀌면 우리 레코드가 낡은 것을
    말하게 됩니다. 사람이 안 보니까 **조용히** 낡습니다.
    """
    from .normalize import normalize

    out: list[Problem] = []
    tables: dict[str, set[str]] = {}

    def mark(record) -> set[str]:
        """레코드가 **무엇을 주장하는지**를 한 줄로. 시그니처든 버전 범위든 바뀌면 드러납니다.

        버전형 레코드(보안 공지)는 시그니처가 없습니다. 시그니처만 보면 그쪽은
        **아무것도 대조하지 않는 것**이 됩니다.
        """
        # 수입할 때 팩의 마스크를 적용했으므로 대조도 같은 모양으로 해야 합니다.
        claims = {normalize(s.pattern, masks or [], s.source) for s in record.signatures}
        claims |= {f"{a.component} {a.versions}" for a in record.affected}
        return claims

    def patterns(made):
        return {m for r in made for m in mark(r)}

    # 받다 실패한 표는 **그 표만** 건너뜁니다. 하나가 429 를 맞았다고 대조 전체가
    # 역추적을 토하고 죽으면, 멀쩡한 네 표도 안 봅니다. 그리고 못 본 것을 조용히
    # 넘기지도 않습니다 — "대조 못 함" 으로 적습니다. 실패로는 세지 않습니다:
    # 바깥 사이트가 막은 것은 우리 레코드 잘못이 아닙니다.
    def gather(name: str, fetch) -> None:
        if fetch is None:
            return
        try:
            tables[name] = patterns(fetch())
        except Exception as why:  # noqa: BLE001 — 못 받은 모든 경우
            out.append(Problem(name, UNREACHED, " ".join(str(why).split())[:90]))

    gather("NVIDIA Xid Catalog", fetch_xid)
    gather("NVIDIA DCGM", fetch_dcgm)
    gather("NVIDIA NVSwitch header", fetch_sxid)
    gather("Linux NVMe status table", fetch_nvme)
    gather("NVIDIA security bulletin", fetch_bulletin)

    for record in records:
        if record.source not in tables:
            continue
        # **철회된 레코드는 표에 없는 게 정상입니다.** 표에서 빠져서 철회한 것입니다.
        # 이걸 "표에서 사라짐" 으로 세면 철회할 때마다 CI 가 빨개집니다(11/24 Xid 152·153).
        if record.withdrawn:
            continue
        for claim in sorted(mark(record)):
            if claim not in tables[record.source]:
                out.append(
                    Problem(record.id, "표에서 사라짐", f"{claim!r} 가 지금 표에 없습니다")
                )
    return out


def confirmed(records: list[IssueRecord], get=_get) -> dict[str, list[str]]:
    """출처에서 **모든 시그니처가 확인된** 레코드. {id: 확인된 조각들}

    11/3에 정한 교차검증 자동 승격이 이겁니다 — 원문에 실제로 있으면 사람 손 없이
    올라갑니다. 다른 점은 "원문"이 이제 **소스 파일**이라는 것뿐입니다.
    """
    out: dict[str, list[str]] = {}
    pages: dict[str, str | None] = {}

    for record in records:
        if record.source or not record.references:
            continue
        probes = [p for p in (probe_of(s) for s in record.signatures) if len(p) >= MIN_PROBE]
        if not probes:
            continue

        bodies = []
        for ref in record.references:
            if ref.url not in pages:
                pages[ref.url] = get(ref.url)
            if pages[ref.url] is not None:
                bodies.append(pages[ref.url])

        proof: list[str] = []
        for sig in record.signatures:
            hit = next((_found(sig, b) for b in bodies if _found(sig, b)), None)
            if hit is None:
                break
            proof += hit
        else:
            out[record.id] = proof
    return out


def promote(pack_dir, ids: set[str]) -> list[str]:
    """대조를 통과한 레코드를 `verified`로 올립니다. 파일의 status 한 줄만 바꿉니다."""
    moved = []
    for path in sorted((pack_dir / "issues").glob("*.yaml")):
        text = path.read_text(encoding="utf-8")
        if path.stem not in ids or "\nstatus: draft" not in text:
            continue
        path.write_text(text.replace("\nstatus: draft", "\nstatus: verified", 1), encoding="utf-8")
        moved.append(path.stem)
    return moved
