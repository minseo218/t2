"""발생 기록. **레코드에 걸린 줄만** 들어옵니다.

안 걸린 줄은 지나가고 안 남습니다. 그래서 이 파일에 들어 있는 줄은 전부
**모양을 이미 아는 줄**입니다 — 공개된 레코드의 시그니처에 걸린 것들. 1시간치
dmesg를 통째로 들고 있는 것과는 보안 심사에서 설명이 달라집니다.

표가 둘뿐입니다.

    occurrence  걸린 줄 하나하나. 쌓기만 하고 고치지 않습니다
    finding     스스로 안 풀리는 수치 조건. **쌓지 않고 덮습니다**
    scrape      지표 한 번 받은 요약. **무엇이 안 왔는지**를 들고 있습니다
    standing    호스트별 상시 사실(버전·하드웨어). 덮어씁니다
    recent      최근 줄. **어느 레코드든 시그니처에 걸리는 줄만**, 팩의 `freshness`
                동안만 들고 있다가 지웁니다
    unknown     미분류. 안 걸렸지만 오류 신호가 있는 줄의 **가린 모양**만. 원문은 없습니다

`recent` 가 있는 이유: 서버는 줄을 하나씩 받는데, `times`·`all`·`none` 은 줄 여럿을
같이 봐야 합니다. 메모리에만 두면 서버를 다시 띄운 직후 그 규칙들이 덜 셉니다.
**안 걸린 줄은 여기에도 안 들어옵니다** — 시그니처에 안 걸리는 줄은 어떤 판정도
바꾸지 않으니 들고 있을 이유가 없습니다. 그래서 "모양을 아는 줄만 남긴다" 가 그대로입니다.

`finding` 을 쌓지 않는 이유는 그게 사건이 아니라 **상태**이기 때문입니다.
ECC 가 꺼져 있는 걸 15초마다 쌓으면 하루에 5760건이 되는데, 그건 5760번
일어난 게 아니라 하루 종일 꺼져 있었던 것입니다. 언제부터 그런지와 마지막으로
확인한 때만 있으면 됩니다.

**에피소드 표는 없습니다.** 에피소드는 occurrence 를 묶어 읽은 결과라서
저장할 게 없습니다. open/closed 칸이 없는 것도 같은 이유입니다 — 우리가
못 보는 상태를 들고 있으면 기본값이 틀린 상태가 됩니다.

sqlite 를 씁니다. 표준 라이브러리라 의존성이 안 늘고, 묶어 읽는 건
GROUP BY 가 이미 합니다. 폐쇄망에 파일 하나로 들어갑니다.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS occurrence (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    host      TEXT NOT NULL,
    record_id TEXT NOT NULL,
    entity    TEXT NOT NULL DEFAULT '',
    at        TEXT NOT NULL,
    source    TEXT NOT NULL,
    line      TEXT NOT NULL,
    severity  TEXT NOT NULL,
    verdict   TEXT NOT NULL,
    sha       TEXT NOT NULL DEFAULT '',
    pack      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS occurrence_group
    ON occurrence (host, record_id, entity, at);

CREATE TABLE IF NOT EXISTS finding (
    host      TEXT NOT NULL,
    record_id TEXT NOT NULL,
    entity    TEXT NOT NULL DEFAULT '',
    first_at  TEXT NOT NULL,
    last_at   TEXT NOT NULL,
    severity  TEXT NOT NULL,
    sample    TEXT NOT NULL,
    status    TEXT NOT NULL DEFAULT 'verified',
    sha       TEXT NOT NULL DEFAULT '',
    pack      TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (host, record_id, entity)
);

CREATE TABLE IF NOT EXISTS scrape (
    host    TEXT NOT NULL,
    source  TEXT NOT NULL,
    at      TEXT NOT NULL,
    seen    INTEGER NOT NULL,
    missing TEXT NOT NULL,
    PRIMARY KEY (host, source)
);

CREATE TABLE IF NOT EXISTS recent (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    host   TEXT NOT NULL,
    source TEXT NOT NULL,
    epoch  REAL NOT NULL,
    at     TEXT NOT NULL,
    line   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS recent_window ON recent (host, source, epoch);

CREATE TABLE IF NOT EXISTS standing (
    host TEXT PRIMARY KEY,
    yaml TEXT NOT NULL,
    at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS occurrence_at ON occurrence (at);

-- 줄이 **들어오긴 하는지.** 내용은 안 남기고 건수와 시각만 셉니다.
CREATE TABLE IF NOT EXISTS heard (
    host     TEXT NOT NULL,
    source   TEXT NOT NULL,
    first_at TEXT NOT NULL,
    last_at  TEXT NOT NULL,
    lines    INTEGER NOT NULL DEFAULT 0,
    hits     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (host, source)
);

-- 긁으러 간 곳. 못 긁은 것도 남깁니다 — 화면이 "끊김" 을 말하려면 필요합니다.
CREATE TABLE IF NOT EXISTS target (
    url      TEXT PRIMARY KEY,
    host     TEXT NOT NULL,
    source   TEXT NOT NULL,
    every    INTEGER NOT NULL,
    last_try TEXT,
    last_ok  TEXT,
    error    TEXT,
    fails    INTEGER NOT NULL DEFAULT 0
);

-- 버전 검토 체크리스트. **사람이 정하는 것**이라 T2 가 들고 있습니다.
CREATE TABLE IF NOT EXISTS review (
    key          TEXT PRIMARY KEY,
    record_id    TEXT NOT NULL,
    component    TEXT NOT NULL,
    installed    TEXT NOT NULL,
    hosts        TEXT NOT NULL,
    first_at     TEXT NOT NULL,
    last_at      TEXT NOT NULL,
    gone_at      TEXT,
    state        TEXT NOT NULL DEFAULT 'open',
    decided_at   TEXT,
    decided_by   TEXT,
    note         TEXT,
    decided_hash TEXT,
    flag         TEXT
);
CREATE TABLE IF NOT EXISTS review_log (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    at     TEXT NOT NULL,
    key    TEXT NOT NULL,
    who    TEXT,
    before TEXT,
    after  TEXT NOT NULL,
    note   TEXT
);
CREATE TABLE IF NOT EXISTS review_run (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    at        TEXT NOT NULL,
    hosts     INTEGER NOT NULL,
    items     INTEGER NOT NULL,
    appeared  INTEGER NOT NULL,
    gone      INTEGER NOT NULL,
    added     TEXT NOT NULL,
    changed   TEXT NOT NULL,
    unchecked TEXT NOT NULL
);
-- 지표를 **언제 받았는지** 10분 칸으로. 마지막 한 번만 들고 있으면 "새벽 세 시에
-- 한 시간 끊겼다" 를 아무도 모릅니다. 값은 안 남기고 받았는지·빠졌는지만 셉니다.
CREATE TABLE IF NOT EXISTS pulse (
    host    TEXT NOT NULL,
    source  TEXT NOT NULL,
    slot    INTEGER NOT NULL,
    ok      INTEGER NOT NULL DEFAULT 0,
    partial INTEGER NOT NULL DEFAULT 0,
    failed  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (host, source, slot)
);

-- 화면에 그릴 지표 값. 1분 칸에 마지막 값 하나. 8일 넘은 것은 지웁니다.
CREATE TABLE IF NOT EXISTS reading (
    host   TEXT NOT NULL,
    gauge  TEXT NOT NULL,
    target TEXT NOT NULL,
    minute INTEGER NOT NULL,
    value  REAL NOT NULL,
    PRIMARY KEY (host, gauge, target, minute)
);

CREATE TABLE IF NOT EXISTS record_seen (
    record_id  TEXT PRIMARY KEY,
    sha        TEXT NOT NULL,
    first_at   TEXT NOT NULL,
    changed_at TEXT
);

-- 사람이 적은 것. 확인·조치·영향·종료. T2 가 모르는 자리라 사람에게 받습니다.
-- 고치지 않고 쌓기만 합니다. 틀렸으면 새로 적습니다(누가 언제 바꿨는지가 남게).
CREATE TABLE IF NOT EXISTS incident_note (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    key     TEXT NOT NULL,
    kind    TEXT NOT NULL,
    text    TEXT NOT NULL,
    who     TEXT NOT NULL,
    at      TEXT NOT NULL,
    written TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS incident_note_key ON incident_note (key);

-- 미분류. 어느 레코드에도 안 걸렸지만 **오류 신호가 있는 줄의 가린 모양.**
-- 원본 줄은 없습니다. 신호 없는 줄은 여기에도 안 들어옵니다(src/t2/unknown.py).
CREATE TABLE IF NOT EXISTS unknown (
    host     TEXT NOT NULL,
    source   TEXT NOT NULL,
    shape    TEXT NOT NULL,
    kind     TEXT NOT NULL,
    family   TEXT NOT NULL DEFAULT '',
    code     TEXT NOT NULL DEFAULT '',
    level    INTEGER,
    first_at TEXT NOT NULL,
    last_at  TEXT NOT NULL,
    count    INTEGER NOT NULL DEFAULT 0,
    route    TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (host, source, shape)
);
-- 날짜별 건수. 기준선("7일 중 며칠") 을 셉니다. 14일 넘은 것은 지웁니다.
CREATE TABLE IF NOT EXISTS unknown_day (
    host   TEXT NOT NULL,
    source TEXT NOT NULL,
    shape  TEXT NOT NULL,
    day    TEXT NOT NULL,
    count  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (host, source, shape, day)
);
"""

# 예전 파일에 없던 칸. 있으면 건너뜁니다 — 이미 쌓인 기록을 건드리지 않습니다.
@dataclass(frozen=True)
class Via:
    """**어느 길로 들어왔는지.** 판정에는 안 쓰고, 화면에만 적습니다.

    같은 줄이라도 vector 가 `/lines` 로 밀어 넣은 것과 OTel 수집기가
    `/v1/logs` 로 보낸 것과 T2 가 직접 긁어 온 것은 **끊겼을 때 손댈 곳이
    다릅니다.** 안 적어 두면 화면을 보는 사람이 장비에 들어가 봐야 압니다.

    `agent` 는 보낸 쪽이 `User-Agent` 에 적어 보낸 이름입니다. 그쪽이 적은
    말이라 믿을 건 못 되지만, 수집기를 바꿔 끼웠는지는 이걸로 압니다.
    """

    route: str = ""
    """lines · otlp · push · scrape. 빈 값이면 이 칸을 적기 전에 쌓인 기록입니다."""
    agent: str = ""

    def __bool__(self) -> bool:
        return bool(self.route or self.agent)


ROUTE_LABEL = {
    "scrape": "T2 가 긁어옴",
    "otlp": "OTLP 로 받음",
    "push": "밀어 넣음 (POST /metrics)",
    "lines": "밀어 넣음 (POST /lines)",
}
"""길 이름을 화면 말로. 모르는 값은 **그대로 보여줍니다.**"""


COLUMNS = (
    ("scrape", "names", "INTEGER NOT NULL DEFAULT 0"),
    ("scrape", "also", "TEXT NOT NULL DEFAULT '{}'"),
    # 판정 **당시** 근거. 레코드는 팩 갱신으로 바뀌고, 바뀌고 나면 지난 판정이
    # 왜 그렇게 났는지 아무도 못 되짚습니다. 파일 해시와 팩 이름을 그 자리에서
    # 같이 적습니다. 예전 파일에는 빈 값으로 들어갑니다 — 그 시절 판정은
    # 근거를 모른다는 뜻이고, 화면도 그렇게 적습니다.
    ("occurrence", "sha", "TEXT NOT NULL DEFAULT ''"),
    ("occurrence", "pack", "TEXT NOT NULL DEFAULT ''"),
    ("finding", "sha", "TEXT NOT NULL DEFAULT ''"),
    ("finding", "pack", "TEXT NOT NULL DEFAULT ''"),
    # 들어온 길. 예전 기록에는 빈 값으로 들어갑니다 — 그때 것은 길을 모른다는
    # 뜻이고, 화면도 "모름" 이라고 적습니다. 지어내지 않습니다.
    ("occurrence", "route", "TEXT NOT NULL DEFAULT ''"),
    ("occurrence", "agent", "TEXT NOT NULL DEFAULT ''"),
    ("finding", "source", "TEXT NOT NULL DEFAULT ''"),
    ("finding", "route", "TEXT NOT NULL DEFAULT ''"),
    ("finding", "agent", "TEXT NOT NULL DEFAULT ''"),
    ("scrape", "route", "TEXT NOT NULL DEFAULT ''"),
    ("scrape", "agent", "TEXT NOT NULL DEFAULT ''"),
    ("heard", "route", "TEXT NOT NULL DEFAULT ''"),
    ("heard", "agent", "TEXT NOT NULL DEFAULT ''"),
    # 미분류로 남긴 줄 수와, 모양 상한에 막혀 **세기만 한** 줄 수. 예전 기록은 0 입니다.
    ("heard", "unknowns", "INTEGER NOT NULL DEFAULT 0"),
    ("heard", "overflow", "INTEGER NOT NULL DEFAULT 0"),
)


# 장치 이름으로 **보여줄** 라벨. 앞에 있는 것부터 씁니다.
# dcgm-exporter 는 한 줄에 라벨을 다섯 개까지 답니다(gpu, UUID, pci_bus_id,
# modelName, device). 묶는 키로는 전부 써야 맞지만, 화면에 다 뿌리면 칸이
# 세 줄이 됩니다. 사람이 카드를 집을 때 쓰는 건 하나면 됩니다.
SHOWN_FIRST = ("pci_bus_id", "PCI_ADDR", "UUID", "gpu", "device")


def _shown_label(entity: dict[str, str]) -> str:
    for name in SHOWN_FIRST:
        if entity.get(name):
            return entity[name]
    if len(entity) == 1:
        return next(iter(entity.values()))
    return " ".join(f"{k}={v}" for k, v in entity.items())


# 엔진이 내놓은 판정을 센 순서. 한 묶음 안에 섞여 있으면 **제일 확실한
# 것**을 그 묶음의 판정으로 씁니다. 한 번 Known 으로 선 것이 나중 줄 때문에
# 가능성으로 내려가면, 보는 사람은 확인된 장애가 사라진 것으로 읽습니다.
VERDICT_RANK = ("known", "possible", "incomplete", "unknown")


@dataclass(frozen=True)
class Episode:
    """한 묶음. **조회할 때 계산합니다.**"""

    host: str
    record_id: str
    entity: dict[str, str]
    first_at: str
    last_at: str
    hits: int
    severity: str
    sample: str
    """원본 줄 하나. 어느 장비인지는 가린 값이 아니라 이 줄에 있습니다."""
    sha: str = ""
    """판정이 선 순간 그 레코드 파일의 sha256. **마지막 한 건의 것**입니다.
    빈 값이면 근거를 안 적던 시절에 쌓인 기록입니다."""
    packs: int = 1
    """이 묶음 안에서 레코드 내용이 몇 판이었는지. 1 보다 크면 팩이 갱신되는
    동안 쌓인 묶음이라, 처음 건과 마지막 건의 근거가 서로 다릅니다."""
    pack: str = ""
    source: str = ""
    """어느 소스의 줄이었는지(dmesg · k8s-events · dcgm …). 마지막 한 건 기준입니다."""
    via: "Via" = field(default_factory=lambda: Via())
    """들어온 길. 마지막 한 건 기준입니다."""
    verdict: str = "possible"
    """엔진이 이 묶음에 준 판정. 화면이 **확실한 것과 아닌 것을 갈라**
    보여주는 데 씁니다. 심각도와 다른 축입니다 — 심각도는 얼마나 급한지고
    이건 얼마나 믿을 수 있는지입니다."""

    @property
    def label(self) -> str:
        """사람에게 보여줄 장치 이름 하나. 묶는 키는 그대로 전부 씁니다."""
        return _shown_label(self.entity)

    @property
    def key(self) -> tuple[str, str, str]:
        """이 묶음을 가리키는 키. `moments()` 가 돌려주는 것과 같은 모양입니다."""
        return (self.host, self.record_id, _entity_key(self.entity))


@dataclass(frozen=True)
class Moment:
    """걸린 줄 **한 건**. 묶음이 아니라 그 안의 하나입니다.

    처음과 마지막만 보여주면 2건이 1분 안에 난 것인지 열 시간에 걸쳐 두 번
    난 것인지 구분이 안 됩니다. 둘은 전혀 다른 장애입니다.
    """

    at: str
    source: str
    line: str


@dataclass(frozen=True)
class Finding:
    """스스로 안 풀리는 조건 하나. **에피소드가 아닙니다.**

    "진행중"도 "조용함"도 안 붙입니다. 시간이 지난다고 달라지지 않아서,
    마지막으로 확인한 때만 적습니다.
    """

    host: str
    record_id: str
    entity: dict[str, str]
    first_at: str
    last_at: str
    severity: str
    sample: str
    sha: str = ""
    pack: str = ""
    status: str = "verified"
    """레코드가 아직 초안이면 화면에 그렇게 적습니다. **초안은 Known 이
    안 됩니다** — 숨기지도 않지만 확정처럼 보이게 두지도 않습니다."""
    source: str = ""
    """어느 소스의 지표였는지(dcgm · node …)."""
    via: "Via" = field(default_factory=lambda: Via())
    """들어온 길. 마지막 확인 때 기준입니다."""

    @property
    def label(self) -> str:
        return _shown_label(self.entity)


@dataclass(frozen=True)
class Scrape:
    """지표를 한 번 받은 결과. **안 온 이름**이 본론입니다."""

    host: str
    source: str
    at: str
    seen: int
    missing: list[str]
    names: int = 0
    """글에 있던 이름 수(우리가 안 보는 것까지). 0 이면 exporter 가 빈 글을 냈습니다."""
    also: dict[str, str] = field(default_factory=dict)
    """안 온 이름 대신 **다른 이름으로** 온 것. {팩이 보는 이름: 실제로 온 이름}.
    exporter 판이 바뀌면 이름이 통째로 바뀝니다 — 설정이 아니라 판 차이입니다."""
    via: "Via" = field(default_factory=lambda: Via())
    """들어온 길. 긁어 온 것인지 밀어 넣은 것인지."""


class Store:
    """발생 기록 한 파일.

    연결은 **스레드마다 하나**를 들고 돌려씁니다. sqlite 연결은 스레드를 건너
    쓰면 안 되고, 그렇다고 쓸 때마다 열면 한 요청에 50줄이 들어올 때 50번
    열고 닫습니다.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self._local = threading.local()
        with self._db() as db:
            # WAL 은 파일에 적히는 설정이라 **한 번만** 걸면 됩니다. 연결마다
            # 걸면 줄마다 문장이 하나씩 더 나갑니다.
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            for table, column, kind in COLUMNS:
                have = {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}
                if column not in have:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")

    def _connect(self) -> sqlite3.Connection:
        """스레드마다 **연결 하나**를 들고 돌려씁니다.

        sqlite 연결은 스레드를 건너 쓰면 안 되니 스레드별로 둡니다. 쓸 때마다
        새로 열면 `t2 send` 가 50줄을 한 요청으로 보낼 때 연결을 50번 열고
        닫습니다 — 폭주할 때 그 비용이 그대로 처리량이 됩니다.
        """
        db = getattr(self._local, "db", None)
        if db is None:
            db = sqlite3.connect(self.path, timeout=10)
            db.row_factory = sqlite3.Row
            self._local.db = db
        return db

    @contextmanager
    def _db(self):
        db = self._connect()
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise

    # ── 상시 사실 ─────────────────────────────────────────────

    def put_standing(self, host: str, yaml_text: str, at: str) -> None:
        """호스트의 상시 사실을 덮어씁니다. 하루 한 번 올라옵니다."""
        with self._db() as db:
            db.execute(
                "INSERT INTO standing (host, yaml, at) VALUES (?, ?, ?) "
                "ON CONFLICT(host) DO UPDATE SET yaml=excluded.yaml, at=excluded.at",
                (host, yaml_text, at),
            )

    def get_standing(self, host: str) -> tuple[str, str] | None:
        """(yaml, 올라온 시각). 없으면 None."""
        with self._db() as db:
            row = db.execute(
                "SELECT yaml, at FROM standing WHERE host = ?", (host,)
            ).fetchone()
        return (row["yaml"], row["at"]) if row else None

    def hosts(self) -> list[tuple[str, str | None]]:
        """(호스트, 상시 사실이 올라온 때). **줄만 들어온 호스트도 넣습니다.**

        상시 사실이 없으면 버전 축 레코드가 그 호스트에서 답에 안 쓰입니다.
        목록에서 아예 빼 버리면 그 사실이 **조용히** 숨습니다 — 화면은
        멀쩡해 보이는데 절반만 보고 있는 겁니다. 그래서 at 을 None 으로
        두고 같이 보여줍니다.
        """
        with self._db() as db:
            rows = db.execute(
                "SELECT host, MAX(at) AS at FROM ("
                "  SELECT host, at FROM standing"
                "  UNION ALL"
                "  SELECT DISTINCT host, NULL AS at FROM occurrence"
                "  UNION ALL"
                "  SELECT DISTINCT host, NULL AS at FROM heard"
                "  UNION ALL"
                "  SELECT DISTINCT host, NULL AS at FROM scrape"
                "  UNION ALL"
                "  SELECT DISTINCT host, NULL AS at FROM target"
                ") GROUP BY host ORDER BY host"
            ).fetchall()
        return [(r["host"], r["at"]) for r in rows]

    # ── 최근 줄 ───────────────────────────────────────────────

    def remember(
        self, *, host: str, source: str, at: str, epoch: float, line: str, keep_after: float
    ) -> None:
        """줄 하나를 넣고, 그 호스트·소스에서 `keep_after` 보다 오래된 줄을 지웁니다."""
        with self._db() as db:
            db.execute(
                "INSERT INTO recent (host, source, epoch, at, line) VALUES (?, ?, ?, ?, ?)",
                (host, source, epoch, at, line),
            )
            db.execute(
                "DELETE FROM recent WHERE host = ? AND source = ? AND epoch < ?",
                (host, source, keep_after),
            )

    def recent(self, host: str, source: str, since: float, cap: int) -> list[tuple[str, str]]:
        """`since` 이후의 (받은 시각, 줄), 들어온 순서대로. 많으면 **최근 것** `cap` 줄.

        시각을 같이 돌려줍니다 — `within`("10분 안에 세 번")은 줄마다 시각이 있어야 셉니다.
        """
        with self._db() as db:
            rows = db.execute(
                "SELECT at, line FROM ("
                "  SELECT id, at, line FROM recent WHERE host = ? AND source = ? AND epoch >= ?"
                "  ORDER BY id DESC LIMIT ?"
                ") ORDER BY id",
                (host, source, since, cap),
            ).fetchall()
        return [(r["at"], r["line"]) for r in rows]

    # ── 발생 기록 ─────────────────────────────────────────────

    def add(
        self,
        *,
        host: str,
        record_id: str,
        entity: dict[str, str],
        at: str,
        source: str,
        line: str,
        severity: str,
        verdict: str,
        sha: str = "",
        pack: str = "",
        via: "Via | None" = None,
    ) -> None:
        """걸린 줄 하나. **고치지 않고 쌓기만 합니다.**

        `sha` 는 판정이 선 순간의 레코드 파일 해시입니다. 레코드는 팩 갱신으로
        바뀝니다 — 지금 파일을 다시 읽어도 그때 무엇과 대 봤는지는 안 나옵니다.
        """
        with self._db() as db:
            db.execute(
                "INSERT INTO occurrence "
                "(host, record_id, entity, at, source, line, severity, verdict, sha, pack, "
                " route, agent) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    host,
                    record_id,
                    _entity_key(entity),
                    at,
                    source,
                    line,
                    severity,
                    verdict,
                    sha,
                    pack,
                    (via or Via()).route,
                    (via or Via()).agent,
                ),
            )

    def episodes(self, host: str | None = None) -> list[Episode]:
        """(호스트, 레코드, 장치)로 묶습니다.

        **같은 레코드라도 장치가 다르면 다른 에피소드입니다.** GPU 3번과 5번이
        둘 다 Xid 48이면 조치할 카드가 둘입니다.
        """
        sql = """
            SELECT host, record_id, entity,
                   MIN(at) AS first_at, MAX(at) AS last_at,
                   COUNT(*) AS hits,
                   severity,
                   MIN(CASE verdict WHEN 'known' THEN 0 WHEN 'possible' THEN 1
                                    WHEN 'incomplete' THEN 2 ELSE 3 END) AS vrank,
                   (SELECT line FROM occurrence x
                     WHERE x.host = o.host AND x.record_id = o.record_id
                       AND x.entity = o.entity
                     ORDER BY x.at DESC, x.id DESC LIMIT 1) AS sample,
                   (SELECT sha FROM occurrence x
                     WHERE x.host = o.host AND x.record_id = o.record_id
                       AND x.entity = o.entity
                     ORDER BY x.at DESC, x.id DESC LIMIT 1) AS sha,
                   (SELECT pack FROM occurrence x
                     WHERE x.host = o.host AND x.record_id = o.record_id
                       AND x.entity = o.entity
                     ORDER BY x.at DESC, x.id DESC LIMIT 1) AS pack,
                   -- 소스와 들어온 길은 **마지막 한 건** 기준입니다. 묶음
                   -- 중간에 수집기를 바꿔 끼우면 앞부분은 다른 길로 온 것인데,
                   -- 한 칸에 둘을 적을 수 없으니 최신 것을 적습니다.
                   (SELECT source FROM occurrence x
                     WHERE x.host = o.host AND x.record_id = o.record_id
                       AND x.entity = o.entity
                     ORDER BY x.at DESC, x.id DESC LIMIT 1) AS last_source,
                   (SELECT route FROM occurrence x
                     WHERE x.host = o.host AND x.record_id = o.record_id
                       AND x.entity = o.entity
                     ORDER BY x.at DESC, x.id DESC LIMIT 1) AS route,
                   (SELECT agent FROM occurrence x
                     WHERE x.host = o.host AND x.record_id = o.record_id
                       AND x.entity = o.entity
                     ORDER BY x.at DESC, x.id DESC LIMIT 1) AS agent,
                   COUNT(DISTINCT sha) AS packs
              FROM occurrence o
             {where}
             GROUP BY host, record_id, entity
             ORDER BY last_at DESC
        """.format(where="WHERE host = ?" if host else "")
        with self._db() as db:
            rows = db.execute(sql, (host,) if host else ()).fetchall()
        return [
            Episode(
                host=r["host"],
                record_id=r["record_id"],
                entity=_entity_read(r["entity"]),
                first_at=r["first_at"],
                last_at=r["last_at"],
                hits=r["hits"],
                severity=r["severity"],
                sample=r["sample"] or "",
                sha=r["sha"] or "",
                pack=r["pack"] or "",
                packs=int(r["packs"] or 1),
                source=r["last_source"] or "",
                via=Via(route=r["route"] or "", agent=r["agent"] or ""),
                verdict=VERDICT_RANK[min(r["vrank"], len(VERDICT_RANK) - 1)],
            )
            for r in rows
        ]

    # ── 상태(스스로 안 풀리는 조건) ──────────────────────────

    def note(
        self,
        *,
        host: str,
        record_id: str,
        entity: dict[str, str],
        at: str,
        severity: str,
        sample: str,
        status: str = "verified",
        sha: str = "",
        pack: str = "",
        source: str = "",
        via: "Via | None" = None,
    ) -> None:
        """봤다고 적습니다. 이미 있으면 **마지막 확인 때만** 고칩니다."""
        with self._db() as db:
            db.execute(
                "INSERT INTO finding "
                "(host, record_id, entity, first_at, last_at, severity, sample, status, sha, pack, "
                " source, route, agent) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(host, record_id, entity) DO UPDATE SET "
                "  last_at=excluded.last_at, severity=excluded.severity, "
                "  sample=excluded.sample, status=excluded.status, "
                "  sha=excluded.sha, pack=excluded.pack, source=excluded.source, "
                "  route=excluded.route, agent=excluded.agent",
                (host, record_id, _entity_key(entity), at, at, severity, sample, status, sha, pack,
                 source, (via or Via()).route, (via or Via()).agent),
            )

    def findings(self, host: str | None = None) -> list[Finding]:
        sql = (
            "SELECT * FROM finding "
            + ("WHERE host = ? " if host else "")
            + "ORDER BY last_at DESC"
        )
        with self._db() as db:
            rows = db.execute(sql, (host,) if host else ()).fetchall()
        return [
            Finding(
                host=r["host"],
                record_id=r["record_id"],
                entity=_entity_read(r["entity"]),
                first_at=r["first_at"],
                last_at=r["last_at"],
                severity=r["severity"],
                sample=r["sample"],
                status=r["status"],
                sha=r["sha"] or "",
                pack=r["pack"] or "",
                source=r["source"] or "",
                via=Via(route=r["route"] or "", agent=r["agent"] or ""),
            )
            for r in rows
        ]

    def moments(self, cap: int = 200) -> dict[tuple[str, str, str], list[Moment]]:
        """묶음마다 **건건이** 언제였는지. 최신 것부터 묶음당 `cap` 건.

        한 번에 다 읽습니다. 묶음마다 따로 물으면 화면 한 장에 쿼리가 수십
        개 나가는데, 폭주하는 중에 화면을 여는 게 제일 흔한 상황입니다.

        묶음당 상한을 두는 건 한 레코드가 하루에 수만 건 쌓이는 일이 실제로
        있기 때문입니다. 상한에 걸리면 화면이 **그 사실을 적습니다** — 조용히
        자르면 건수와 목록이 안 맞는데, 보는 사람은 그걸 버그로 읽습니다.
        """
        sql = """
            SELECT host, record_id, entity, at, source, line FROM (
                SELECT host, record_id, entity, at, source, line,
                       ROW_NUMBER() OVER (
                           PARTITION BY host, record_id, entity
                           ORDER BY at DESC, id DESC
                       ) AS rn
                  FROM occurrence
            ) WHERE rn <= ?
            ORDER BY at ASC
        """
        with self._db() as db:
            rows = db.execute(sql, (cap,)).fetchall()
        out: dict[tuple[str, str, str], list[Moment]] = {}
        for r in rows:
            out.setdefault((r["host"], r["record_id"], r["entity"]), []).append(
                Moment(at=r["at"], source=r["source"], line=r["line"])
            )
        return out

    # ── 지표가 들어오긴 하는가 ───────────────────────────────

    def pulse(self, *, host: str, source: str, at: str, kind: str) -> None:
        """10분 칸 하나에 한 번 더. kind 는 ok · partial · failed."""
        slot = _slot(at)
        if slot is None or kind not in {"ok", "partial", "failed"}:
            return
        with self._db() as db:
            db.execute(
                f"INSERT INTO pulse (host, source, slot, {kind}) VALUES (?, ?, ?, 1) "
                f"ON CONFLICT(host, source, slot) DO UPDATE SET {kind}={kind} + 1",
                (host, source, slot),
            )
            # 8일 넘은 칸은 지웁니다. 화면은 7일까지만 그립니다.
            db.execute("DELETE FROM pulse WHERE slot < ?", (slot - 8 * 144,))

    def pulses(self, since_slot: int) -> dict[tuple[str, str], dict[int, tuple[int, int, int]]]:
        """(호스트, 소스) → {칸: (ok, partial, failed)}."""
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM pulse WHERE slot >= ? ORDER BY slot", (since_slot,)
            ).fetchall()
        out: dict[tuple[str, str], dict[int, tuple[int, int, int]]] = {}
        for r in rows:
            out.setdefault((r["host"], r["source"]), {})[r["slot"]] = (r["ok"], r["partial"], r["failed"])
        return out

    def saw_metrics(
        self,
        *,
        host: str,
        source: str,
        at: str,
        seen: int,
        missing: list[str],
        names: int = 0,
        also: dict[str, str] | None = None,
        complete: bool | None = None,
        via: "Via | None" = None,
    ) -> None:
        """한 번 받은 결과를 덮어씁니다. **안 온 이름을 들고 있는 게 본론입니다.**

        레코드가 거는 지표가 애초에 안 오면 그 레코드는 영영 안 걸립니다.
        그런데 화면에는 아무 일도 없어 보입니다 — 발생 기록에 안 남는 거니까요.
        오탐이 아니라 **미탐**이고, 조용해서 더 위험합니다.
        """
        with self._db() as db:
            db.execute(
                "INSERT INTO scrape (host, source, at, seen, missing, names, also, route, agent) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(host, source) DO UPDATE SET "
                "  at=excluded.at, seen=excluded.seen, missing=excluded.missing, "
                "  names=excluded.names, also=excluded.also, "
                "  route=excluded.route, agent=excluded.agent",
                (
                    host,
                    source,
                    at,
                    seen,
                    json.dumps(missing, ensure_ascii=False),
                    names,
                    json.dumps(also or {}, ensure_ascii=False),
                    (via or Via()).route,
                    (via or Via()).agent,
                ),
            )
        whole = (not missing) if complete is None else complete
        self.pulse(host=host, source=source, at=at, kind="ok" if whole else "partial")

    def keep_readings(self, host: str, at: str, rows: list[tuple[str, str, float]]) -> None:
        """그릴 값들을 1분 칸에 덮어씁니다."""
        minute = _minute(at)
        if minute is None or not rows:
            return
        with self._db() as db:
            db.executemany(
                "INSERT INTO reading (host, gauge, target, minute, value) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(host, gauge, target, minute) DO UPDATE SET value=excluded.value",
                [(host, g, t, minute, v) for g, t, v in rows],
            )
            # 열 칸에 한 번만 지웁니다. 매번 지우면 수집마다 표를 훑습니다.
            if minute % 10 == 0:
                db.execute("DELETE FROM reading WHERE minute < ?", (minute - 8 * 1440,))

    def readings(self, since_minute: int, host: str | None = None,
                 until_minute: int | None = None) -> list[sqlite3.Row]:
        """(host, gauge, target, minute, value) 줄들. 시각 순.

        `until_minute` 는 **지나간 때를 들여다볼 때** 씁니다. 안 주면 지금까지.
        """
        sql = "SELECT * FROM reading WHERE minute >= ?"
        args: list = [since_minute]
        if until_minute is not None:
            sql += " AND minute <= ?"
            args.append(until_minute)
        if host:
            sql += " AND host = ?"
            args.append(host)
        with self._db() as db:
            return db.execute(sql + " ORDER BY minute", args).fetchall()

    def scrapes(self) -> list[Scrape]:
        with self._db() as db:
            rows = db.execute("SELECT * FROM scrape ORDER BY host, source").fetchall()
        out = []
        for r in rows:
            try:
                missing = json.loads(r["missing"])
            except json.JSONDecodeError:
                missing = []
            try:
                also = json.loads(r["also"] or "{}")
            except json.JSONDecodeError:
                also = {}
            out.append(
                Scrape(
                    host=r["host"],
                    source=r["source"],
                    at=r["at"],
                    seen=r["seen"],
                    missing=missing,
                    names=r["names"] or 0,
                    also=also,
                    via=Via(route=r["route"] or "", agent=r["agent"] or ""),
                )
            )
        return out

    def standings(self) -> dict[str, tuple[str, str]]:
        """호스트마다 (yaml, 올라온 때). 화면이 호스트 수만큼 따로 묻지 않게."""
        with self._db() as db:
            rows = db.execute("SELECT host, yaml, at FROM standing").fetchall()
        return {r["host"]: (r["yaml"], r["at"]) for r in rows}

    # ── 줄이 들어오긴 하는가 ─────────────────────────────────

    def heard(self, *, host: str, source: str, at: str, lines: int, hits: int,
              via: "Via | None" = None, unknowns: int = 0, overflow: int = 0) -> None:
        """요청 하나에 한 번. **줄 내용은 안 남깁니다** — 건수와 시각뿐입니다.

        안 걸린 줄은 안 남긴다는 약속이 있습니다. 여기는 "몇 줄이 언제 왔다"
        까지라 그 약속 안입니다. 이게 없으면 화면이 "조용함" 과 "줄이 아예 안
        온다" 를 가르지 못합니다.
        """
        with self._db() as db:
            db.execute(
                "INSERT INTO heard (host, source, first_at, last_at, lines, hits, route, agent, "
                "  unknowns, overflow) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(host, source) DO UPDATE SET last_at=excluded.last_at, "
                "  lines=heard.lines + excluded.lines, hits=heard.hits + excluded.hits, "
                "  unknowns=heard.unknowns + excluded.unknowns, "
                "  overflow=heard.overflow + excluded.overflow, "
                "  route=excluded.route, agent=excluded.agent",
                (host, source, at, at, lines, hits,
                 (via or Via()).route, (via or Via()).agent, unknowns, overflow),
            )

    # ── 미분류 ───────────────────────────────────────────────

    def unknown_seen(
        self, *, host: str, source: str, shape: str, kind: str, family: str = "",
        code: str = "", level: int | None = None, at: str, day: str,
        via: "Via | None" = None, cap: int = 500, keep_days: int = 14,
    ) -> bool:
        """미분류 모양 하나를 셉니다. **모양만 받습니다** — 원문은 여기까지 안 옵니다.

        처음 보는 모양인데 그 호스트·소스의 모양이 이미 `cap` 개면, `keep_days` 넘게 안 본
        모양을 먼저 지우고 다시 셉니다. 그래도 차 있으면 안 남기고 False 를 돌려줍니다.
        부르는 쪽이 넘친 수를 셉니다. 아는 모양은 상한과 상관없이 셉니다. 묵은 모양을
        안 지우면 몇 달 뒤엔 상한이 옛 모양으로 차서 새 오류가 전부 넘칩니다.

        등급은 **본 것 중 가장 나쁜 것**을 들고 있습니다. 같은 모양이 warning 으로
        오다가 한 번 crit 로 오면 crit 입니다.
        """
        route = (via or Via()).route
        with self._db() as db:
            had = db.execute(
                "SELECT 1 FROM unknown WHERE host=? AND source=? AND shape=?",
                (host, source, shape),
            ).fetchone()
            if had is None:
                (count,) = db.execute(
                    "SELECT COUNT(*) FROM unknown WHERE host=? AND source=?", (host, source)
                ).fetchone()
                if count >= cap:
                    since = (host, source, day, f"-{keep_days} days")
                    db.execute(
                        "DELETE FROM unknown_day WHERE host=? AND source=? AND shape IN ("
                        "  SELECT shape FROM unknown WHERE host=? AND source=? "
                        "  AND last_at < date(?, ?))",
                        (host, source, *since),
                    )
                    db.execute(
                        "DELETE FROM unknown WHERE host=? AND source=? AND last_at < date(?, ?)",
                        since,
                    )
                    (count,) = db.execute(
                        "SELECT COUNT(*) FROM unknown WHERE host=? AND source=?", (host, source)
                    ).fetchone()
                if count >= cap:
                    return False
                db.execute(
                    "INSERT INTO unknown (host, source, shape, kind, family, code, level, "
                    "  first_at, last_at, count, route) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
                    (host, source, shape, kind, family, code, level, at, at, route),
                )
            else:
                db.execute(
                    "UPDATE unknown SET count=count + 1, route=?, "
                    "  first_at=MIN(first_at, ?), last_at=MAX(last_at, ?), "
                    "  level=CASE WHEN level IS NULL THEN ? WHEN ? IS NULL THEN level "
                    "             ELSE MIN(level, ?) END, "
                    # 낱말로만 남던 모양이 err 로도 오면 등급으로 남긴 것이 됩니다.
                    "  kind=CASE WHEN kind='wording' THEN ? ELSE kind END "
                    "WHERE host=? AND source=? AND shape=?",
                    (route, at, at, level, level, level, kind, host, source, shape),
                )
            db.execute(
                "INSERT INTO unknown_day (host, source, shape, day, count) VALUES (?, ?, ?, ?, 1) "
                "ON CONFLICT(host, source, shape, day) DO UPDATE SET count=unknown_day.count + 1",
                (host, source, shape, day),
            )
            # 묵은 날짜는 그 모양을 다시 볼 때 지웁니다. 따로 도는 청소가 없어도
            # 표가 안 부풉니다 — 안 오는 모양의 날짜는 기준선에 어차피 안 쓰입니다.
            db.execute(
                "DELETE FROM unknown_day WHERE host=? AND source=? AND shape=? "
                "  AND day < date(?, ?)",
                (host, source, shape, day, f"-{keep_days} days"),
            )
        return True

    def unknowns(self, *, today: str, window_days: int = 7) -> list:
        """미분류 모양 전부와 기준선 숫자. `today` 는 기준 날짜(YYYY-MM-DD)입니다.

        "지난 7일 중 며칠" 은 오늘을 넣어 셉니다. 화면을 그리는 때가 아니라
        **줄의 날짜**로 쌓았으므로, 오늘은 부르는 쪽이 정해 줍니다.
        """
        from ..unknown import Seen

        with self._db() as db:
            rows = db.execute(
                "SELECT u.*, "
                "  (SELECT COUNT(*) FROM unknown_day d WHERE d.host=u.host AND d.source=u.source "
                "     AND d.shape=u.shape AND d.day > date(?, ?) AND d.day <= ?) AS days, "
                "  (SELECT d.count FROM unknown_day d WHERE d.host=u.host AND d.source=u.source "
                "     AND d.shape=u.shape ORDER BY d.day DESC LIMIT 1) AS today "
                "FROM unknown u ORDER BY u.last_at DESC",
                (today, f"-{window_days} days", today),
            ).fetchall()
        return [
            Seen(
                host=r["host"], source=r["source"], shape=r["shape"], kind=r["kind"],
                family=r["family"], code=r["code"], level=r["level"],
                first_at=r["first_at"], last_at=r["last_at"], count=r["count"],
                days=r["days"] or 0, today=r["today"] or 0, route=r["route"],
            )
            for r in rows
        ]

    def heards(self) -> list[dict]:
        with self._db() as db:
            rows = db.execute("SELECT * FROM heard ORDER BY host, source").fetchall()
        return [dict(r) for r in rows]

    # ── 긁으러 간 곳 ─────────────────────────────────────────

    def tried(
        self, *, url: str, host: str, source: str, every: int, at: str, error: str | None
    ) -> None:
        """한 번 긁어 본 결과. 된 것은 error 가 None 입니다."""
        with self._db() as db:
            if error is None:
                db.execute(
                    "INSERT INTO target (url, host, source, every, last_try, last_ok, error, fails) "
                    "VALUES (?, ?, ?, ?, ?, ?, NULL, 0) "
                    "ON CONFLICT(url) DO UPDATE SET host=excluded.host, source=excluded.source, "
                    "  every=excluded.every, last_try=excluded.last_try, "
                    "  last_ok=excluded.last_ok, error=NULL, fails=0",
                    (url, host, source, every, at, at),
                )
            else:
                db.execute(
                    "INSERT INTO target (url, host, source, every, last_try, last_ok, error, fails) "
                    "VALUES (?, ?, ?, ?, ?, NULL, ?, 1) "
                    "ON CONFLICT(url) DO UPDATE SET host=excluded.host, source=excluded.source, "
                    "  every=excluded.every, last_try=excluded.last_try, "
                    "  error=excluded.error, fails=target.fails + 1",
                    (url, host, source, every, at, error),
                )
        if error is not None:
            self.pulse(host=host, source=source, at=at, kind="failed")

    def targets(self) -> list[dict]:
        with self._db() as db:
            rows = db.execute("SELECT * FROM target ORDER BY host, url").fetchall()
        return [dict(r) for r in rows]

    # ── 시간에 따른 건수 ─────────────────────────────────────

    def hits_over_time(self, cap: int = 200_000) -> list[tuple[str, str, str]]:
        """(시각, 심각도, 호스트). 최신 것부터 `cap` 건. 시간 막대가 씁니다.

        시각이 글이라 SQL 로 자르지 않습니다 — 보내는 쪽마다 `Z` 와 `+09:00` 을
        섞어 적어서 글자 비교가 시간 비교가 아닙니다. 읽어서 파이썬이 셉니다.
        """
        with self._db() as db:
            rows = db.execute(
                "SELECT at, severity, host FROM occurrence ORDER BY id DESC LIMIT ?", (cap,)
            ).fetchall()
        return [(r["at"], r["severity"], r["host"]) for r in rows]

    # ── 버전 검토 ────────────────────────────────────────────

    def reviews(self) -> list[dict]:
        with self._db() as db:
            rows = db.execute("SELECT * FROM review ORDER BY key").fetchall()
        out = []
        for r in rows:
            one = dict(r)
            one["hosts"] = _json_list(one["hosts"])
            out.append(one)
        return out

    def review_put(self, row: dict) -> None:
        """한 줄을 통째로 씁니다. 수명 규칙은 review.py 가 정합니다."""
        data = dict(row)
        data["hosts"] = json.dumps(sorted(data.get("hosts") or []), ensure_ascii=False)
        cols = (
            "key", "record_id", "component", "installed", "hosts", "first_at", "last_at",
            "gone_at", "state", "decided_at", "decided_by", "note", "decided_hash", "flag",
        )
        values = [data.get(c) for c in cols]
        with self._db() as db:
            db.execute(
                f"INSERT OR REPLACE INTO review ({', '.join(cols)}) "
                f"VALUES ({', '.join('?' for _ in cols)})",
                values,
            )

    def review_log_add(
        self, *, at: str, key: str, who: str | None, before: str | None, after: str, note: str | None
    ) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO review_log (at, key, who, before, after, note) VALUES (?, ?, ?, ?, ?, ?)",
                (at, key, who, before, after, note),
            )

    def review_logs(self, limit: int = 50) -> list[dict]:
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM review_log ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def review_run_add(self, **row) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO review_run (at, hosts, items, appeared, gone, added, changed, unchecked) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["at"], row["hosts"], row["items"], row["appeared"], row["gone"],
                    json.dumps(row.get("added") or [], ensure_ascii=False),
                    json.dumps(row.get("changed") or [], ensure_ascii=False),
                    json.dumps(row.get("unchecked") or [], ensure_ascii=False),
                ),
            )

    def review_runs(self, limit: int = 30) -> list[dict]:
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM review_run ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        out = []
        for r in rows:
            one = dict(r)
            for key in ("added", "changed", "unchecked"):
                one[key] = _json_list(one[key])
            out.append(one)
        return out

    def first_review_at(self) -> str | None:
        with self._db() as db:
            row = db.execute("SELECT at FROM review_run ORDER BY id ASC LIMIT 1").fetchone()
        return row["at"] if row else None

    def seen_records(self) -> dict[str, dict]:
        with self._db() as db:
            rows = db.execute("SELECT * FROM record_seen").fetchall()
        return {r["record_id"]: dict(r) for r in rows}

    def see_records(self, rows: list[tuple[str, str, str, str | None]]) -> None:
        """(id, sha, 처음 본 때, 바뀐 때)."""
        with self._db() as db:
            db.executemany(
                "INSERT INTO record_seen (record_id, sha, first_at, changed_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(record_id) DO UPDATE SET sha=excluded.sha, changed_at=excluded.changed_at",
                rows,
            )

    def count(self) -> int:
        with self._db() as db:
            return int(db.execute("SELECT COUNT(*) AS n FROM occurrence").fetchone()["n"])

    # ── 사람이 적은 것 ─────────────────────────────────────────

    def note_add(self, *, key: str, kind: str, text: str, who: str, at: str, written: str) -> int:
        """확인·조치·영향·종료 한 줄. `at` 은 일이 있었던 때, `written` 은 적은 때입니다."""
        with self._db() as db:
            cur = db.execute(
                "INSERT INTO incident_note (key, kind, text, who, at, written) VALUES (?, ?, ?, ?, ?, ?)",
                (key, kind, text, who, at, written),
            )
            return int(cur.lastrowid)

    def notes(self, key: str | None = None) -> dict[str, list[dict]]:
        """{키: [줄, ...]}. 줄은 일이 있었던 때 순입니다."""
        sql = "SELECT * FROM incident_note"
        args: list = []
        if key:
            sql += " WHERE key = ?"
            args.append(key)
        with self._db() as db:
            rows = db.execute(sql + " ORDER BY at, id", args).fetchall()
        out: dict[str, list[dict]] = {}
        for r in rows:
            out.setdefault(r["key"], []).append(dict(r))
        return out


def _entity_key(entity: dict[str, str]) -> str:
    """묶음 키로 쓰는 글. **키 순서를 고정**해야 같은 장비가 두 줄로 안 갈립니다."""
    return json.dumps(entity, sort_keys=True, ensure_ascii=False) if entity else ""


SLOT = 600
"""pulse 칸 하나의 길이(초)."""


def _slot(at: str | None) -> int | None:
    from datetime import UTC, datetime

    if not at:
        return None
    try:
        when = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return int(when.timestamp() // SLOT)


def _minute(at: str | None) -> int | None:
    slot_s = _seconds(at)
    return None if slot_s is None else int(slot_s // 60)


def _seconds(at: str | None) -> float | None:
    from datetime import UTC, datetime

    if not at:
        return None
    try:
        when = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.timestamp()


def _json_list(text: str | None) -> list:
    try:
        value = json.loads(text or "[]")
    except json.JSONDecodeError:
        return []
    return value if isinstance(value, list) else []


def _entity_read(text: str) -> dict[str, str]:
    if not text:
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {}
