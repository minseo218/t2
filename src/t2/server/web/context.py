"""화면 한 장을 그리는 데 필요한 것을 **한 번만** 읽어 둡니다.

화면마다 저장소를 따로 물으면 같은 요청 안에서도 숫자가 어긋날 수 있습니다 —
내비는 3건이라는데 본문은 4건인 화면은 버그로 읽힙니다. 요청 하나에 한 번
읽고, 그린 것은 전부 같은 순간의 숫자입니다.
"""

from __future__ import annotations

from datetime import datetime
from functools import cached_property

from ..review import Reviewer
from ..watch import Watch, watch
from . import kit


class Ctx:
    def __init__(self, hub, now: datetime | None = None) -> None:
        self.hub = hub
        self.now = now or datetime.now().astimezone()
        self.who = ""
        kit.CLOCK.set(self.now)
        """검토 폼에 미리 채울 담당자 이름(쿠키). 없으면 빈 글."""

    @property
    def reviewer(self) -> Reviewer:
        found = getattr(self.hub, "reviewer", None)
        if found is None:
            found = Reviewer(self.hub)
            self.hub.reviewer = found
        return found

    @cached_property
    def episodes(self):
        return self.hub.store.episodes()

    @cached_property
    def findings(self):
        return self.hub.store.findings()

    @cached_property
    def hosts(self):
        return self.hub.store.hosts()

    @cached_property
    def scrapes(self):
        return self.hub.store.scrapes()

    @cached_property
    def watch(self) -> Watch:
        return watch(self.hub, self.now)

    @cached_property
    def reviews(self) -> list[dict]:
        return self.hub.store.reviews()

    @cached_property
    def active(self) -> list[dict]:
        """지금도 범위 안인 검토 항목."""
        return [r for r in self.reviews if not r["gone_at"]]

    @cached_property
    def runs(self) -> list[dict]:
        return self.hub.store.review_runs()

    @cached_property
    def first_run(self) -> str | None:
        return self.hub.store.first_review_at()

    def is_new(self, row: dict) -> bool:
        """처음 점검 **뒤에** 걸린 것. 처음 점검에서 본 것은 새것이 아닙니다 —
        첫날 수백 건이 전부 "신규" 이면 그 말이 아무 뜻이 없어집니다."""
        first = kit.parse(self.first_run)
        mine = kit.parse(row["first_at"])
        return bool(first and mine and mine > first)

    @cached_property
    def hot(self) -> int:
        return sum(
            1 for x in [*self.episodes, *self.findings] if x.severity in {"critical", "high"}
        )

    @cached_property
    def nav(self) -> kit.Nav:
        w = self.watch
        return kit.Nav(
            records=self.hub.record_count,
            packs=len(self.hub.packs),
            hosts=len(self.hosts),
            collect_bad=w.bad + (1 if w.blind_records else 0),
            collect_warn=w.warn,
            detect_hot=self.hot,
            detect_all=len(self.episodes) + len(self.findings),
            review_open=len({(r["component"], r["installed"]) for r in self.active if r["state"] == "open"}),
        )

    def severity_of(self, record_id: str) -> str:
        record = self.hub.by_id.get(record_id)
        return record.severity.value if record else "unknown"
