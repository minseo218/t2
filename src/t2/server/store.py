"""발생 기록. **레코드에 걸린 줄만** 들어옵니다.

안 걸린 줄은 지나가고 안 남습니다. 그래서 이 파일에 들어 있는 줄은 전부
**모양을 이미 아는 줄**입니다 — 공개된 레코드의 시그니처에 걸린 것들. 1시간치
dmesg를 통째로 들고 있는 것과는 보안 심사에서 설명이 달라집니다.

표가 둘뿐입니다.

    occurrence  걸린 줄 하나하나. 쌓기만 하고 고치지 않습니다
    standing    호스트별 상시 사실(버전·하드웨어). 덮어씁니다

**에피소드 표는 없습니다.** 에피소드는 occurrence 를 묶어 읽은 결과라서
저장할 게 없습니다. open/closed 칸이 없는 것도 같은 이유입니다 — 우리가
못 보는 상태를 들고 있으면 기본값이 틀린 상태가 됩니다.

sqlite 를 씁니다. 표준 라이브러리라 의존성이 안 늘고, 묶어 읽는 건
GROUP BY 가 이미 합니다. 폐쇄망에 파일 하나로 들어갑니다.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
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
    verdict   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS occurrence_group
    ON occurrence (host, record_id, entity, at);

CREATE TABLE IF NOT EXISTS standing (
    host TEXT PRIMARY KEY,
    yaml TEXT NOT NULL,
    at   TEXT NOT NULL
);
"""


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

    @property
    def label(self) -> str:
        """사람에게 보여줄 장치 이름.

        하나뿐이면 **값만** 보여줍니다. `PCI_ADDR=PCI:0000:3b:00.0` 에서
        앞쪽 이름은 값이 이미 말하고 있습니다. 둘 이상이면 어느 게 어느
        것인지 알아야 하니 이름을 붙입니다.
        """
        if len(self.entity) == 1:
            return next(iter(self.entity.values()))
        return " ".join(f"{k}={v}" for k, v in self.entity.items())


class Store:
    """발생 기록 한 파일.

    연결을 들고 있지 않고 **쓸 때마다 엽니다.** HTTP 서버가 스레드를 여러 개
    쓰는데 sqlite 연결은 스레드를 건너 쓰면 안 됩니다. 파일 하나에 붙었다
    떼는 비용은 이 규모에서 문제가 안 됩니다.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            # 읽는 쪽이 쓰는 쪽을 안 막습니다. 화면을 열어 둔 채로 줄이 들어옵니다.
            db.execute("PRAGMA journal_mode=WAL")
            yield db
            db.commit()
        finally:
            db.close()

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
                ") GROUP BY host ORDER BY host"
            ).fetchall()
        return [(r["host"], r["at"]) for r in rows]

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
    ) -> None:
        """걸린 줄 하나. **고치지 않고 쌓기만 합니다.**"""
        with self._db() as db:
            db.execute(
                "INSERT INTO occurrence "
                "(host, record_id, entity, at, source, line, severity, verdict) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    host,
                    record_id,
                    _entity_key(entity),
                    at,
                    source,
                    line,
                    severity,
                    verdict,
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
                   (SELECT line FROM occurrence x
                     WHERE x.host = o.host AND x.record_id = o.record_id
                       AND x.entity = o.entity
                     ORDER BY x.at DESC, x.id DESC LIMIT 1) AS sample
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
            )
            for r in rows
        ]

    def count(self) -> int:
        with self._db() as db:
            return int(db.execute("SELECT COUNT(*) AS n FROM occurrence").fetchone()["n"])


def _entity_key(entity: dict[str, str]) -> str:
    """묶음 키로 쓰는 글. **키 순서를 고정**해야 같은 장비가 두 줄로 안 갈립니다."""
    return json.dumps(entity, sort_keys=True, ensure_ascii=False) if entity else ""


def _entity_read(text: str) -> dict[str, str]:
    if not text:
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {}
