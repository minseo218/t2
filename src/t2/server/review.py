"""매일 버전 검토. **점검(`t2 scan`)을 호스트마다 돌려 체크리스트로 남깁니다.**

판정은 새로 만들지 않습니다. `scan()` 을 그대로, **버전 축만** 줘서 부릅니다 —
`t2 scan --target` 과 같은 규칙입니다(안 준 축은 요구하지 않습니다). 서버가
더하는 것은 두 가지뿐입니다.

1. **여러 날에 걸친 기억.** 언제 처음 걸렸는지, 범위 밖으로 언제 나갔는지,
   팩이 갱신되면서 새로 걸린 것이 무엇인지.
2. **사람의 결정.** "패치 필요 / 패치 불필요". T2 가 관측할 수 없는 것이라
   담당자가 정합니다.

**결정은 감지 화면의 "해소" 와 다릅니다.** 장애가 끝났는지는 T2 가 못 보는
사실이라 선언을 안 받습니다. 패치할지는 사실이 아니라 **결정**이고, 그 결정을
남겨 두지 않으면 매일 같은 목록을 처음부터 다시 봐야 합니다 —
docs/decisions.md 2026-11-06 "둘째 날부터 아무도 안 읽습니다".

항목의 키는 `(레코드, 구성 요소, 깔린 버전)` 입니다. 같은 드라이버 판을 쓰는
호스트는 한 항목으로 묶입니다 — 사람이 움직이는 단위가 판이라서입니다.
"""

from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

from ..models import Applies, Axis, Environment, IssueRecord
from ..scan import scan, upgrade_options
from ..versions import upper_bounds

STATES = ("open", "needed", "not_needed")
STATE_LABEL = {"open": "미확인", "needed": "패치 필요", "not_needed": "패치 불필요"}


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def key_of(record_id: str, component: str, installed: str) -> str:
    return f"{record_id}|{component}|{installed}"


@dataclass
class Item:
    """지금 걸린 항목 하나(이번 점검에서 계산한 것)."""

    record_id: str
    component: str
    installed: str
    hosts: set[str] = field(default_factory=set)

    @property
    def key(self) -> str:
        return key_of(self.record_id, self.component, self.installed)


@dataclass(frozen=True)
class Outcome:
    at: str
    hosts: int
    items: int
    appeared: list[str]
    gone: list[str]
    added: list[str]
    changed: list[str]


def record_hashes(packs_dir: Path) -> dict[str, str]:
    """레코드 파일마다 sha256. **팩이 갱신되면서 무엇이 새로 왔는지** 여기서 갈립니다.

    레코드의 `modified` 는 비어 있고 `retrieved` 는 "받은 날" 이라 내용이 바뀐
    날이 아닙니다. 파일을 그대로 해시하는 쪽이 정직합니다. 파일 이름이 레코드
    id 입니다.
    """
    out: dict[str, str] = {}
    for path in sorted(Path(packs_dir).glob("*/issues/*.yaml")):
        out[path.stem] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def fixed_in(record: IssueRecord, component: str, installed: str) -> list[str]:
    """이 레코드가 말하는 "이 판 이상이면 범위 밖" 후보. 범위의 위쪽 경계입니다.

    추측이 아니라 레코드에 적힌 범위의 `<` 쪽 숫자입니다. 깔린 판보다 큰 것만.
    """
    from ..versions import VersionMatch, version_state

    out: list[str] = []
    for aff in [*record.affected, *record.affected_all]:
        if aff.component != component or not aff.versions:
            continue
        if version_state(installed, aff.versions, aff.scheme) is not VersionMatch.AFFECTED:
            continue
        for bound in upper_bounds(aff.versions, aff.scheme):
            if bound not in out:
                out.append(bound)
    return out


class Reviewer:
    """버전 검토를 돌리고 결정을 받습니다. 스레드 하나가 정해진 주기로 돕니다."""

    def __init__(self, hub, every_hours: float = 24.0) -> None:
        self.hub = hub
        self.every = max(0.05, float(every_hours)) * 3600
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last: Outcome | None = None
        self.next_at: str | None = None
        self.error: str | None = None

    # ── 돌리기 ───────────────────────────────────────────────

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="review", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run()
                self.error = None
            except Exception as exc:  # noqa: BLE001 — 검토가 터져도 서버는 삽니다
                self.error = f"{exc.__class__.__name__}: {exc}"
            stamp = datetime.now(UTC).timestamp() + self.every
            self.next_at = datetime.fromtimestamp(stamp, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            self._stop.wait(self.every)

    def soon(self) -> None:
        """상시 사실이 막 올라왔습니다. 기다리지 않고 한 번 돕니다(뒤에서)."""
        threading.Thread(target=self._quiet_run, name="review-now", daemon=True).start()

    def _quiet_run(self) -> None:
        try:
            self.run()
        except Exception as exc:  # noqa: BLE001
            self.error = f"{exc.__class__.__name__}: {exc}"

    # ── 한 번 ────────────────────────────────────────────────

    def envs(self) -> dict[str, Environment]:
        """상시 사실이 올라온 호스트마다 환경 하나. 로그와 지표는 버립니다."""
        out: dict[str, Environment] = {}
        for host in sorted(self.hub.store.standings()):
            out[host] = self.hub.standing_env(host)
        return out

    def run(self, at: str | None = None) -> Outcome:
        """한 바퀴. 같은 순간에 둘이 돌지 않게 잠급니다."""
        with self._lock:
            return self._run(at or _now())

    def _run(self, at: str) -> Outcome:
        hub = self.hub
        store = hub.store
        records = [r for r in hub.records if Axis.VERSION in r.decided_by]
        envs = self.envs()

        # 팩이 갱신되며 새로 온 것 / 바뀐 것. **처음 돌 때는 기준만 잡습니다** —
        # 1000건이 전부 "새로 왔다" 로 뜨면 아무도 안 읽습니다.
        hashes = record_hashes(hub.packs_dir)
        seen = store.seen_records()
        first = not seen
        added = [] if first else sorted(i for i in hashes if i not in seen)
        changed = (
            []
            if first
            else sorted(i for i in hashes if i in seen and seen[i]["sha"] != hashes[i])
        )
        store.see_records(
            [
                (rid, sha, seen.get(rid, {}).get("first_at") or at,
                 at if rid in changed else seen.get(rid, {}).get("changed_at"))
                for rid, sha in hashes.items()
                if rid not in seen or seen[rid]["sha"] != sha
            ]
        )

        current: dict[str, Item] = {}
        unchecked: list[dict] = []
        for host, env in envs.items():
            result = scan(records, env, hub.masks, hub.freshness, axes=frozenset({Axis.VERSION}))
            for f in result.findings:
                if f.applies is Applies.UNCHECKED:
                    unchecked.append({"host": host, "record_id": f.record_id, "needs": f.needs})
                    continue
                matched = f.matched
                component = matched[0].component if matched else _first_component(hub.by_id.get(f.record_id))
                installed = env.components.get(component) or "?"
                item = Item(f.record_id, component, str(installed))
                current.setdefault(item.key, item).hosts.add(host)

        rows = {r["key"]: r for r in store.reviews()}
        appeared, gone = [], []
        for key, item in current.items():
            row = rows.get(key)
            sha = hashes.get(item.record_id)
            if row is None:
                store.review_put(
                    {
                        "key": key, "record_id": item.record_id, "component": item.component,
                        "installed": item.installed, "hosts": item.hosts, "first_at": at,
                        "last_at": at, "gone_at": None, "state": "open",
                    }
                )
                appeared.append(key)
                continue
            row = dict(row)
            before_hosts = set(row["hosts"])
            row["hosts"], row["last_at"] = item.hosts, at
            flags = []
            if row["gone_at"]:
                # 범위 밖으로 나갔다가 다시 들어왔습니다(되돌린 판 등). 다시 봅니다.
                row["gone_at"] = None
                if row["state"] != "open":
                    store.review_log_add(at=at, key=key, who="T2", before=row["state"],
                                         after="open", note="다시 범위 안으로 들어왔습니다")
                row["state"] = "open"
                appeared.append(key)
            if row["state"] != "open":
                new_hosts = item.hosts - before_hosts
                if new_hosts and row["state"] == "not_needed":
                    # "필요 없다" 는 그때 본 호스트에 대한 결정입니다. 새 호스트는
                    # 아무도 안 봤습니다 — 다시 미확인으로 둡니다.
                    store.review_log_add(at=at, key=key, who="T2", before=row["state"],
                                         after="open",
                                         note="호스트가 늘었습니다: " + ", ".join(sorted(new_hosts)))
                    row["state"] = "open"
                elif new_hosts:
                    flags.append("호스트 추가")
                if row["state"] != "open" and row.get("decided_hash") and sha and row["decided_hash"] != sha:
                    flags.append("레코드가 바뀜")
            row["flag"] = ", ".join(flags) or None
            store.review_put(row)

        for key, row in rows.items():
            if key in current or row["gone_at"]:
                continue
            row = dict(row)
            row["gone_at"] = at
            store.review_put(row)
            gone.append(key)

        store.review_run_add(
            at=at, hosts=len(envs), items=len(current), appeared=len(appeared),
            gone=len(gone), added=added, changed=changed, unchecked=unchecked,
        )
        self.last = Outcome(at, len(envs), len(current), appeared, gone, added, changed)
        return self.last

    # ── 결정 ────────────────────────────────────────────────

    def decide(self, keys: list[str], state: str, who: str, note: str, at: str | None = None) -> int:
        """담당자의 결정. **누가 언제 무엇을** 남깁니다. 고친 수를 돌려줍니다."""
        if state not in STATES:
            raise ValueError(f"모르는 상태입니다: {state}")
        at = at or _now()
        hashes = record_hashes(self.hub.packs_dir)
        rows = {r["key"]: r for r in self.hub.store.reviews()}
        done = 0
        with self._lock:
            for key in keys:
                row = rows.get(key)
                if row is None:
                    continue
                before = row["state"]
                row = dict(row)
                row["state"] = state
                row["flag"] = None
                if state == "open":
                    row["decided_at"] = row["decided_by"] = row["decided_hash"] = None
                else:
                    row["decided_at"], row["decided_by"] = at, who or None
                    row["decided_hash"] = hashes.get(row["record_id"])
                if note:
                    row["note"] = note
                self.hub.store.review_put(row)
                self.hub.store.review_log_add(
                    at=at, key=key, who=who or None, before=before, after=state, note=note or None
                )
                done += 1
        return done


def _first_component(record: IssueRecord | None) -> str:
    if record is None:
        return "?"
    for aff in [*record.affected, *record.affected_all]:
        return aff.component
    return "?"


def groups(rows: list[dict], by_id: dict) -> list[dict]:
    """(구성 요소, 깔린 판) 으로 묶습니다. **사람이 움직이는 단위는 판입니다.**

    묶음마다 "이 판으로 올리면 몇 건 중 몇 건이 범위 밖" 을 같이 냅니다.
    `upgrade_options()` 를 그대로 씁니다 — 같은 비교를 후보 판으로 다시 돌린
    결과라 추측이 아닙니다.
    """
    from ..models import Finding, Status

    bucket: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        bucket.setdefault((row["component"], row["installed"]), []).append(row)
    out = []
    for (component, installed), items in bucket.items():
        findings = []
        for row in items:
            record = by_id.get(row["record_id"])
            if record is None:
                continue
            matched = [
                a for a in [*record.affected, *record.affected_all]
                if a.component == component and fixed_in(replace(record, affected=[a], affected_all=[]), component, installed)
            ]
            findings.append(
                Finding(
                    record_id=record.id, title=record.title, applies=Applies.YES,
                    status=record.status if isinstance(record.status, Status) else Status.VERIFIED,
                    severity=record.severity, matched=matched,
                )
            )
        options = upgrade_options(findings, Environment(components={component: installed}))
        hosts = sorted({h for row in items for h in row["hosts"]})
        out.append(
            {
                "component": component,
                "installed": installed,
                "items": items,
                "hosts": hosts,
                "upgrade": options[0] if options else None,
            }
        )
    return out
