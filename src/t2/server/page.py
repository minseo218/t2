"""웹 화면 한 장. **읽기만 합니다.**

버튼이 없습니다. 누를 게 없어서가 아니라, 누르는 순간 T2가 소유하는 상태가
생기기 때문입니다. 끝났다는 선언은 담당자가 자기 시스템에서 합니다.

바깥에서 아무것도 안 받아옵니다 — CSS도 글꼴도 안에 있습니다. 폐쇄망에
올리는 게 전제라 CDN 한 줄이 섞이면 화면이 깨집니다.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from html import escape

from ..models import Severity
from .store import Episode, Finding, Scrape

# 마지막 줄이 이보다 최근이면 아직 오는 중으로 봅니다. 팩이 적어 둔 freshness
# (10분)와 같은 크기입니다 — 그보다 길게 잡으면 끝난 걸 진행중으로 보여주고,
# 짧게 잡으면 띄엄띄엄 나는 장애가 매번 새로 시작한 것처럼 보입니다.
LIVE = timedelta(minutes=10)

COLS = (
    "<colgroup>"
    '<col style="width:5.5rem">'   # 심각도
    '<col>'                        # 레코드 — 남는 폭을 전부
    '<col style="width:11rem">'    # 호스트
    '<col style="width:6.5rem">'   # 처음
    '<col style="width:6.5rem">'   # 마지막
    '<col style="width:4rem">'     # 건수
    '<col style="width:8rem">'     # 상태
    "</colgroup>"
)

CSS = """
:root { color-scheme: light dark; }
* { box-sizing: border-box; }
body { margin: 0; padding: 2rem 1.5rem; background: Canvas; color: CanvasText;
       font: 15px/1.6 -apple-system, BlinkMacSystemFont, "Segoe UI",
             "Noto Sans KR", sans-serif; }
.wrap { max-width: 68rem; margin: 0 auto; }
h1 { font-size: 1.25rem; margin: 0 0 .25rem; letter-spacing: -.01em; }
.sub { opacity: .65; font-size: .875rem; margin: 0 0 1.75rem; }
/* 칸 폭을 고정합니다. 안 그러면 원본 줄(단일 폭 글꼴에 긴 한 줄)이 칸을
   끝없이 넓혀서 표가 화면 밖으로 나갑니다. */
table { width: 100%; border-collapse: collapse; font-size: .9rem; table-layout: fixed; }
th { text-align: left; font-weight: 600; opacity: .55; font-size: .78rem;
     text-transform: none; padding: 0 .6rem .5rem; }
td { padding: .7rem .6rem; border-top: 1px solid color-mix(in srgb, CanvasText 12%, transparent);
     vertical-align: top; overflow-wrap: anywhere; }
tr:hover td { background: color-mix(in srgb, CanvasText 4%, transparent); }
.id { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: .82rem; }
.title { display: block; opacity: .7; font-size: .82rem; margin-top: .15rem; }
/* 줄은 **접습니다.** 잘라서 숨기면 하필 뒤쪽에 있는 pid 나 주소가 사라지는데,
   그게 어느 장비인지 말해 주는 자리입니다. */
.line { font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
        font-size: .76rem; opacity: .55; margin-top: .3rem; }
.sev { display: inline-block; padding: .1rem .45rem; border-radius: .25rem;
       font-size: .72rem; font-weight: 600; white-space: nowrap; }
.sev-critical, .sev-high { background: #b4232333; color: #d1484a; }
.sev-medium { background: #9a6b0033; color: #b07d12; }
.sev-low, .sev-info { background: color-mix(in srgb, CanvasText 10%, transparent); opacity: .75; }
.live { color: #c0392b; font-weight: 600; }
.quiet { opacity: .6; }
.hits { font-variant-numeric: tabular-nums; }
.when { font-variant-numeric: tabular-nums; white-space: nowrap; opacity: .8; }
.empty { padding: 3rem 0; opacity: .6; }
.findings { margin-top: 3rem; }
.draft { margin-left: .4rem; padding: .05rem .35rem; border-radius: .25rem;
         font-size: .68rem; background: color-mix(in srgb, CanvasText 10%, transparent);
         opacity: .7; }
.findings h2 { font-size: .95rem; margin: 0 0 .25rem; font-weight: 600; }
.hint { opacity: .55; font-size: .82rem; margin: 0 0 1rem; }
.hosts { margin-top: 2.5rem; font-size: .84rem; opacity: .7; }
.hosts h2 { font-size: .8rem; opacity: .7; margin: 0 0 .5rem; font-weight: 600; }
.warn { color: #b07d12; }
.note { margin-top: 2.5rem; font-size: .8rem; opacity: .5; line-height: 1.7; }

/* 좁으면 표를 **접습니다.** 칸 폭이 rem 으로 박혀 있어서 폰에서는 글자가
   세로로 한 자씩 서 버립니다. 가로로 미는 표보다 한 건씩 쌓는 쪽이 낫습니다. */
@media (max-width: 48rem) {
  body { padding: 1.5rem 1rem; }
  table, tbody, tr, td { display: block; width: auto; }
  thead { display: none; }
  tr { border-top: 1px solid color-mix(in srgb, CanvasText 12%, transparent);
       padding: .9rem 0; }
  tr:hover td { background: none; }
  td { border: 0; padding: .1rem 0; }
  td[data-label]::before { content: attr(data-label) " "; opacity: .45;
                           font-size: .74rem; }
  .line { margin-top: .4rem; }
}
"""


def _parse(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def _gap(delta: timedelta) -> str:
    """얼마나 지났는지 한국말로. 초 단위는 안 보여줍니다 — 쓸 데가 없습니다."""
    total = int(delta.total_seconds())
    if total < 60:
        return "방금"
    if total < 3600:
        return f"{total // 60}분"
    if total < 86400:
        hours, mins = divmod(total // 60, 60)
        return f"{hours}시간 {mins}분" if mins else f"{hours}시간"
    return f"{total // 86400}일"


def _state(last_at: str, now: datetime) -> tuple[str, str]:
    """(class, 글). **해소는 없습니다.** 안 들어오는 건 확인 못 한 것입니다."""
    when = _parse(last_at)
    if when is None:
        return "quiet", "시각 모름"
    if when.tzinfo and now.tzinfo is None:
        now = now.astimezone(when.tzinfo)
    gap = now - when
    if gap < LIVE:
        return "live", "진행중"
    return "quiet", f"조용함 {_gap(gap)}"


def _desc(text: str) -> tuple:
    """최근 것이 앞에 오도록. 시각을 못 읽으면 맨 뒤로 보냅니다."""
    when = _parse(text)
    return (0, -when.timestamp()) if when else (1, 0.0)


def _severity_rank(value: str) -> int:
    try:
        return Severity(value).rank
    except ValueError:
        return 99


def render(
    episodes: list[Episode],
    titles: dict[str, str],
    hosts: list[tuple[str, str | None]],
    record_count: int,
    now: datetime | None = None,
    findings: list[Finding] | None = None,
    scrapes: list[Scrape] | None = None,
) -> str:
    now = now or datetime.now().astimezone()
    # 급한 것이 위로, 같은 심각도면 **최근 것이 위로**. 새벽에 보는 화면이라
    # 지금 오고 있는 줄이 스크롤 아래에 있으면 안 됩니다.
    episodes = sorted(episodes, key=lambda e: (_severity_rank(e.severity), _desc(e.last_at)))
    rows = "\n".join(_row(e, titles, now) for e in episodes)
    body = (
        f"<table>{COLS}<thead><tr>"
        f"<th>심각도</th><th>레코드</th><th>호스트</th>"
        f"<th>처음</th><th>마지막</th><th>건수</th><th>상태</th>"
        f"</tr></thead><tbody>{rows}</tbody></table>"
        if episodes
        else f'<p class="empty">걸린 것 없음 — 레코드 {record_count}건과 대조했습니다.</p>'
    )
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>T2</title><style>{CSS}</style></head>
<body><div class="wrap">
<h1>T2</h1>
<p class="sub">레코드 {record_count}건과 대조하고 있습니다 · 호스트 {len(hosts)}대</p>
{body}
{_findings(findings or [], titles)}
{_hosts(hosts, now)}
{_scrapes(scrapes or [], now)}
<p class="note">
끝났다는 표시는 없습니다. 줄이 안 들어오는 건 끝난 것일 수도, 로그 길이
끊긴 것일 수도, journald 가 폭주를 억제하고 있는 것일 수도 있습니다.
T2 는 <strong>마지막 줄이 언제였는지</strong>까지 답합니다.
</p>
</div></body></html>"""


def _row(e: Episode, titles: dict[str, str], now: datetime) -> str:
    cls, text = _state(e.last_at, now)
    title = titles.get(e.record_id, "")
    where = escape(e.host) + (
        f'<span class="title">{escape(e.label)}</span>' if e.entity else ""
    )
    return (
        "<tr>"
        f'<td><span class="sev sev-{escape(e.severity)}">{escape(e.severity)}</span></td>'
        f'<td><span class="id">{escape(e.record_id)}</span>'
        f'<span class="title">{escape(title)}</span>'
        f'<div class="line">{escape(e.sample)}</div></td>'
        f'<td data-label="호스트">{where}</td>'
        f'<td class="when" data-label="처음">{escape(_short(e.first_at))}</td>'
        f'<td class="when" data-label="마지막">{escape(_short(e.last_at))}</td>'
        f'<td class="hits" data-label="건수">{e.hits}</td>'
        f'<td class="{cls}" data-label="상태">{escape(text)}</td>'
        "</tr>"
    )


def _short(text: str) -> str:
    when = _parse(text)
    return when.strftime("%m-%d %H:%M") if when else text


def _findings(findings: list[Finding], titles: dict[str, str]) -> str:
    """점검 칸. **진행중도 조용함도 안 붙입니다.**

    여기 있는 건 사건이 아니라 상태입니다. 시간이 지난다고 달라지지 않아서
    "마지막 확인" 만 적습니다. 발생 기록과 같은 표에 두면 영원히 진행중으로
    남아서, 보는 사람이 급한 것과 오래된 것을 못 가립니다.
    """
    if not findings:
        return ""
    rows = "\n".join(
        "<tr>"
        f'<td><span class="sev sev-{escape(f.severity)}">{escape(f.severity)}</span></td>'
        f'<td data-label="레코드"><span class="id">{escape(f.record_id)}</span>'
        # 초안은 숨기지 않습니다. 다만 확정처럼 보이게 두지도 않습니다.
        + ('<span class="draft">초안</span>' if f.status != "verified" else "")
        + f'<span class="title">{escape(titles.get(f.record_id, ""))}</span>'
        f'<div class="line">{escape(f.sample)}</div></td>'
        f'<td data-label="호스트">{escape(f.host)}'
        + (f'<span class="title">{escape(f.label)}</span>' if f.entity else "")
        + "</td>"
        f'<td class="when" data-label="처음">{escape(_short(f.first_at))}</td>'
        f'<td class="when" data-label="마지막 확인">{escape(_short(f.last_at))}</td>'
        "</tr>"
        for f in sorted(findings, key=lambda f: (_severity_rank(f.severity), f.record_id))
    )
    return (
        '<div class="findings"><h2>점검 — 스스로 풀리지 않는 것</h2>'
        '<p class="hint">누가 손대기 전까지 그대로입니다. 사건이 아니라 상태라 '
        "진행중·조용함을 붙이지 않습니다.</p>"
        "<table>"
        '<colgroup><col style="width:5.5rem"><col><col style="width:11rem">'
        '<col style="width:6.5rem"><col style="width:6.5rem"></colgroup>'
        "<thead><tr><th>심각도</th><th>레코드</th><th>호스트</th>"
        "<th>처음</th><th>마지막 확인</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div>"
    )


def _scrapes(scrapes: list[Scrape], now: datetime) -> str:
    """지표가 들어오긴 하는지. **안 오는 이름을 적어 둡니다.**

    레코드가 거는 지표가 애초에 안 오면 그 레코드는 영영 안 걸립니다. 그런데
    발생 기록에는 아무것도 안 남으니 화면이 멀쩡해 보입니다 — 오탐이 아니라
    미탐이고, 조용해서 더 위험합니다.

    dcgm-exporter 는 기본 설정에서 우리가 보는 필드를 대부분 주석 처리해
    둡니다(`etc/default-counters.csv`). 고객사에서 그대로 쓰면 수치 레코드가
    통째로 죽습니다. 그걸 여기서 말합니다.
    """
    if not scrapes:
        return ""
    lines = []
    for one in scrapes:
        when = _parse(one.at)
        ago = ""
        if when is not None:
            ref = now.astimezone(when.tzinfo) if when.tzinfo else now
            ago = f" · {_gap(ref - when)} 전"
        where = f"{escape(one.host)} · {escape(one.source)}"
        if one.missing:
            lines.append(
                f'<div class="warn">{where} — 선언한 지표 {len(one.missing)}개가 '
                f"안 옵니다{ago}"
                f'<div class="line">{escape(", ".join(one.missing))}</div></div>'
            )
        else:
            lines.append(f"<div>{where} — {one.seen}줄{ago}</div>")
    return '<div class="hosts"><h2>지표</h2>' + "".join(lines) + "</div>"


def _hosts(hosts: list[tuple[str, str | None]], now: datetime) -> str:
    if not hosts:
        return (
            '<div class="hosts"><h2>상시 사실</h2>'
            "올라온 것이 없습니다. 버전 축 레코드는 답에 안 쓰입니다.</div>"
        )
    lines = []
    for host, at in hosts:
        when = _parse(at) if at else None
        if when is None:
            # 줄은 들어오는데 상시 사실이 없는 호스트. 버전 축이 꺼져 있습니다.
            lines.append(f'<span class="warn">{escape(host)} — 올라온 적 없음</span>')
            continue
        ref = now.astimezone(when.tzinfo) if when.tzinfo else now
        gap = ref - when
        # 하루 넘으면 경고합니다. 드라이버를 올린 직후가 제일 위험한데 상시
        # 사실이 그 전 것이면 버전 축이 **어제 기준으로 자신 있게 답합니다.**
        mark = ' class="warn"' if gap > timedelta(days=1) else ""
        lines.append(f"<span{mark}>{escape(host)} — {_gap(gap)} 전</span>")
    return '<div class="hosts"><h2>상시 사실</h2>' + " · ".join(lines) + "</div>"
