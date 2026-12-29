"""웹 화면 한 장. **읽기만 합니다.**

끝났다고 표시하는 버튼이 없습니다. 누르는 순간 T2가 소유하는 상태가 생기기
때문입니다. 끝났다는 선언은 담당자가 자기 시스템에서 합니다.

좁혀 보기(호스트·팩·판정·기간·검색)는 상태를 만들지 않습니다 — 주소에
적히고, 새로고침하면 그대로고, 서버에는 아무것도 안 남습니다.

바깥에서 아무것도 안 받아옵니다. CSS 와 스크립트는 이 폴더의 파일을 페이지에
**그대로 박아 넣습니다.** 폐쇄망에 올리는 게 전제라 CDN 한 줄이 섞이면 화면이
깨집니다. 스크립트는 손잡이일 뿐이라(자동 갱신·즉시 검색·단축키) 꺼져 있어도
화면은 다 읽힙니다.

    model.py   무엇을 보여줄지 계산 (HTML 없음)
    words.py   문구와 시각 표기
    draw.py    HTML 조각
    style.css  스타일
    app.js     자동 갱신·검색·단축키
"""

from __future__ import annotations

from datetime import datetime
from html import escape
from importlib.resources import files

from ..store import Episode, Finding, Moment, Scrape
from . import draw, words
from .model import View, build

__all__ = ["View", "render", "export_csv"]

_HERE = files(__package__)
CSS = (_HERE / "style.css").read_text(encoding="utf-8")
JS = (_HERE / "app.js").read_text(encoding="utf-8")


def render(
    episodes: list[Episode],
    titles: dict[str, str],
    hosts: list[tuple[str, str | None]],
    record_count: int,
    now: datetime | None = None,
    findings: list[Finding] | None = None,
    packs: list | tuple = (),
    pack_of: dict[str, str] | None = None,
    view: View | None = None,
    moments: dict[tuple[str, str, str], list[Moment]] | None = None,
    records: dict | None = None,
    cap: int = 200,
    scrapes: list[Scrape] | None = None,
    standing: tuple[str, str] | None = None,
    heards: list[dict] | None = None,
    unknowns: int = 0,
) -> str:
    """화면 한 장. **받는 건 항상 전부입니다** — 좁히는 건 `model.build` 가 합니다.

    `standing` 은 호스트 상세(`?tab=hosts&host=`)에서만 씁니다: (yaml, 받은 때).
    `unknowns` 는 미분류 수(평소에도 나는 오류 제외)입니다. 목록은 감지 화면에 있고,
    여기는 판정 칸의 "미분류" 수와 한 줄 안내만 씁니다.
    """
    now = now or datetime.now().astimezone()
    view = view or View()
    findings = findings or []
    scrapes = scrapes or []
    moments = moments or {}
    records = records or {}
    titles = titles or {}

    b = build(
        episodes, titles, hosts, record_count, now, findings,
        pack_of or {}, view, records, scrapes, packs, lines=heards,
    )
    if unknowns:
        b.counts["unknown"] = b.counts.get("unknown", 0) + unknowns

    all_live = sum(1 for e in episodes if words.is_live(e.last_at, now))
    all_total = len(episodes) + len(findings)
    pill, title = draw.status(
        b, all_live=all_live, all_total=all_total,
        all_gaps=sum(1 for s in scrapes if s.missing),
    )
    # 자동 갱신이 갈아 끼우는 건 #results 뿐입니다. 검색창은 치는 중에 안 바뀝니다.
    lead = ""
    if view.tab == "hosts" and view.host:
        results = draw.host_detail(b, view.host, standing, titles)
    elif view.tab == "hosts":
        results = draw.hosts(b)
    elif view.tab == "collect":
        results = draw.collect(b)
    elif view.tab == "packs":
        results = draw.packs(b, packs)
    else:
        lead = draw.filters(b, [h.name for h in b.hosts], packs)
        listing = (
            draw.by_problem(b, titles, records) if view.by == "record"
            else draw.incidents(b, titles, moments, records, cap)
        )
        results = draw.banner(b) + draw.strays(unknowns) + (
            listing + draw.checks(b, titles, records)
            if b.shown or b.found
            else draw.nothing(b)
        )
    body = f'{lead}<div id="results">{results}</div>'

    # 구간을 고른 화면은 **스스로 갱신하지 않습니다.** 과거 한 토막을 보고
    # 있는데 30초마다 다시 긁어 봐야 같은 그림이고, 살아 있는 화면처럼
    # 보이기만 합니다.
    beat = 0 if (view.start or view.end) else words.REFRESH
    refresh_meta = f'<meta http-equiv="refresh" content="{beat}">' if beat else ""

    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<noscript>{refresh_meta}</noscript>
<title>{escape(title)}</title><style>{CSS}</style></head>
<body data-refresh="{beat}" data-live="{all_live}" data-total="{all_total}">
{draw.header(pill)}
<main class="wrap">
{draw.tabs(b, packs)}
<div id="board">
{body}
</div>
{draw.FOOT}
</main>
<script>{JS}</script>
</body></html>"""


CSV_HEAD = (
    "구분", "판정", "심각도", "레코드", "제목", "분류", "호스트", "장치",
    "처음", "마지막", "건수", "상태", "대표 로그",
)


def export_csv(
    episodes: list[Episode],
    titles: dict[str, str],
    hosts: list[tuple[str, str | None]],
    record_count: int,
    now: datetime | None = None,
    findings: list[Finding] | None = None,
    packs: list | tuple = (),
    pack_of: dict[str, str] | None = None,
    view: View | None = None,
    records: dict | None = None,
    scrapes: list[Scrape] | None = None,
) -> str:
    """지금 화면에 보이는 목록 그대로 CSV. 엑셀이 한글을 읽게 BOM 을 붙입니다."""
    import csv
    import io

    now = now or datetime.now().astimezone()
    pack_of = pack_of or {}
    b = build(
        episodes, titles or {}, hosts, record_count, now, findings or [],
        pack_of, view or View(), records or {}, scrapes or [], packs,
    )
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(CSV_HEAD)
    for e in b.shown:
        w.writerow((
            "장애", words.VERDICT_LABEL.get(e.verdict, e.verdict), words.sev_label(e.severity),
            e.record_id, titles.get(e.record_id, ""), words.category(pack_of.get(e.record_id)),
            e.host, e.label if e.entity else "", e.first_at, e.last_at, e.hits,
            words.state(e.last_at, now)[1], e.sample,
        ))
    for f in b.found:
        w.writerow((
            "점검", "초안" if f.status != "verified" else "알려진 문제", words.sev_label(f.severity),
            f.record_id, titles.get(f.record_id, ""), words.category(pack_of.get(f.record_id)),
            f.host, f.label if f.entity else "", f.first_at, f.last_at, "",
            "점검 필요", f.sample,
        ))
    return "\ufeff" + out.getvalue()
