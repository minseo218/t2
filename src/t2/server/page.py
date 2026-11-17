"""웹 화면 한 장. **읽기만 합니다.**

버튼이 없습니다. 누를 게 없어서가 아니라, 누르는 순간 T2가 소유하는 상태가
생기기 때문입니다. 끝났다는 선언은 담당자가 자기 시스템에서 합니다.

**링크는 있습니다.** 팩·판정·호스트로 좁혀 보는 건 상태를 만들지 않습니다 —
주소에 적히고, 새로고침하면 그대로고, 서버에는 아무것도 안 남습니다. 좁힌
화면도 **같은 자료를 덜 보여주는 것**이지 다른 답이 아닙니다.

바깥에서 아무것도 안 받아옵니다 — CSS도 글꼴도 안에 있습니다. 폐쇄망에
올리는 게 전제라 CDN 한 줄이 섞이면 화면이 깨집니다. 자바스크립트도
없습니다. 좁히는 건 링크, 근거를 펴는 건 <details> 가 합니다.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from html import escape
from urllib.parse import quote

from ..models import SEVERITY_LABEL, Severity
from .store import Episode, Finding, Moment, Scrape

# 마지막 줄이 이보다 최근이면 아직 오는 중으로 봅니다. 팩이 적어 둔 freshness
# (10분)와 같은 크기입니다 — 그보다 길게 잡으면 끝난 걸 진행중으로 보여주고,
# 짧게 잡으면 띄엄띄엄 나는 장애가 매번 새로 시작한 것처럼 보입니다.
LIVE = timedelta(minutes=10)

# 엔진이 내놓은 판정을 사람 말로. **심각도와 섞지 않습니다** — 심각도는
# 얼마나 급한지고, 판정은 얼마나 믿을 수 있는지입니다. 급한데 못 믿는 것과
# 안 급한데 확실한 것은 전혀 다르게 다뤄야 합니다.
VERDICT_LABEL = {
    "known": "아는 문제",
    "possible": "가능성",
    "incomplete": "정보 부족",
    "unknown": "모름",
}
VERDICT_NOTE = {
    "known": "검증된 레코드에 그대로 걸렸습니다.",
    "possible": "걸리기는 하는데 레코드가 아직 초안입니다. 확정으로 읽지 마십시오.",
    "incomplete": "판정에 필요한 것이 안 올라왔습니다.",
    "unknown": "아는 것 중에는 없습니다.",
}
VERDICT_ORDER = ("known", "possible", "incomplete", "unknown")

# 근거 칸에 찍는 건수 상한. 넘으면 **넘었다고 적습니다.**
SHOW_MOMENTS = 50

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
/* 색은 **토큰으로만** 씁니다. 밝은 화면과 어두운 화면이 같은 자리를 두 벌로
   들고 있으면, 한쪽만 고쳐 놓고 몇 달 뒤에 새벽 당직이 못 읽는 화면을 봅니다. */
:root {
  color-scheme: light dark;
  --bg: #f5f5f7;
  --surface: #ffffff;
  --sunken: #fafafc;
  --text: #1d1d1f;
  --muted: #6e6e73;
  --faint: #86868b;
  --hairline: rgba(0, 0, 0, .09);
  --accent: #0071e3;
  --red: #d7262c;
  --amber: #a85c00;
  --radius: 18px;
  --radius-sm: 12px;
  --pill: 980px;
  --shadow: 0 1px 2px rgba(0, 0, 0, .04), 0 10px 30px rgba(0, 0, 0, .06);
  --shadow-up: 0 2px 6px rgba(0, 0, 0, .06), 0 18px 44px rgba(0, 0, 0, .10);
  --gutter: 1.5rem;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #000000;
    --surface: #1c1c1e;
    --sunken: #141416;
    --text: #f5f5f7;
    --muted: #a1a1a6;
    --faint: #86868b;
    --hairline: rgba(255, 255, 255, .11);
    --accent: #2997ff;
    --red: #ff6b60;
    --amber: #ffb340;
    --shadow: 0 1px 2px rgba(0, 0, 0, .5), 0 10px 30px rgba(0, 0, 0, .45);
    --shadow-up: 0 2px 6px rgba(0, 0, 0, .55), 0 18px 44px rgba(0, 0, 0, .55);
  }
}

* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font: 400 16px/1.55 -apple-system, BlinkMacSystemFont, "SF Pro Text",
        "Helvetica Neue", "Segoe UI", "Noto Sans KR", "Apple SD Gothic Neo", sans-serif;
  -webkit-font-smoothing: antialiased;
  -moz-osx-font-smoothing: grayscale;
  letter-spacing: -.01em;
}
a { color: inherit; text-decoration: none; }
.wrap { max-width: 72rem; margin: 0 auto; padding: 0 var(--gutter); }

/* ── 상단 바 ──────────────────────────────────────────────
   붙어 있습니다. 표가 길어지면 지금 무엇을 보고 있었는지가 스크롤 위로
   사라지는데, 새벽에 그걸 다시 찾아 올라가게 하면 안 됩니다. */
.bar {
  position: sticky; top: 0; z-index: 20;
  background: color-mix(in srgb, var(--bg) 72%, transparent);
  backdrop-filter: saturate(180%) blur(20px);
  -webkit-backdrop-filter: saturate(180%) blur(20px);
  border-bottom: 1px solid var(--hairline);
}
.bar .inner {
  max-width: 72rem; margin: 0 auto; padding: .8rem var(--gutter);
  display: flex; align-items: center; gap: 1rem;
}
.bar .mark { font-size: 1.05rem; font-weight: 600; letter-spacing: -.02em; }
.bar .stats { margin-left: auto; font-size: .8rem; color: var(--muted);
              white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

/* ── 상태 타일 ────────────────────────────────────────────
   표를 읽기 전에 "지금 괜찮은가" 가 끝나야 합니다. 운영 중에 여는 화면이라
   큰 글씨 한 줄보다 **셀 수 있는 숫자 몇 개**가 낫습니다. */
.kpis { display: grid; gap: .6rem; margin: 1.5rem 0 1.25rem;
        grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr)); }
.kpi { padding: .9rem 1rem; border-radius: var(--radius-sm);
       background: var(--surface); box-shadow: var(--shadow); }
.kpi .k { display: block; font-size: .74rem; color: var(--faint);
          letter-spacing: .02em; }
.kpi .v { display: block; margin-top: .25rem; font-size: 1.75rem; font-weight: 600;
          letter-spacing: -.03em; line-height: 1.1; font-variant-numeric: tabular-nums; }
.kpi .v small { font-size: .9rem; font-weight: 500; color: var(--muted);
                margin-left: .2rem; letter-spacing: 0; }
.kpi .u { display: block; margin-top: .2rem; font-size: .76rem; color: var(--faint); }
.kpi.hot .v { color: var(--red); }
.kpi.warm .v { color: var(--amber); }
.kpi.calm .v { color: var(--muted); font-size: 1.25rem; }

/* ── 도구줄 ──────────────────────────────────────────────
   상단 바 바로 밑에 같이 붙습니다. 표가 길어지면 무엇으로 좁혀 둔 상태였는지가
   스크롤 위로 사라지는데, 그걸 모르는 채 0건을 보는 게 제일 위험합니다. */
.toolbar { position: sticky; top: 3.1rem; z-index: 15;
           display: flex; flex-wrap: wrap; align-items: center; gap: .6rem;
           margin: 0 0 1.5rem; padding: .6rem 0;
           background: color-mix(in srgb, var(--bg) 82%, transparent);
           backdrop-filter: saturate(180%) blur(20px);
           -webkit-backdrop-filter: saturate(180%) blur(20px); }
.toolbar .lead { font-size: .78rem; color: var(--faint); }
.scope-pill { display: inline-flex; align-items: center; gap: .5rem;
              padding: .3rem .4rem .3rem .8rem; border-radius: var(--pill);
              background: var(--surface); box-shadow: var(--shadow);
              font-size: .8rem; }
.scope-pill .what { font-weight: 600; }
.scope-pill .clear { padding: .18rem .65rem; border-radius: var(--pill);
                     background: color-mix(in srgb, var(--text) 8%, transparent);
                     color: var(--muted); font-size: .76rem; }
.scope-pill .clear:hover { color: var(--text); }

/* 비어 있는 자리. **흐리게 두지 않습니다** — 이것도 답입니다. */
.nothing { padding: 2.5rem 1.2rem; text-align: center; background: var(--surface);
           border-radius: var(--radius); box-shadow: var(--shadow); }
.nothing .big { font-size: 1.125rem; font-weight: 600; letter-spacing: -.02em; }
.nothing .why-not { margin: .5rem auto 0; max-width: 32rem; font-size: .88rem;
                    color: var(--muted); line-height: 1.55; }

section.block { padding: 1.25rem 0 2rem; }
.sect { display: flex; align-items: baseline; gap: .6rem; margin: 0 0 1rem; }
.sect h2 { margin: 0; font-size: 1.375rem; font-weight: 600; letter-spacing: -.02em; }
.sect .say { font-size: .85rem; color: var(--faint); }

/* ── 카드 ────────────────────────────────────────────────── */
.grid { display: grid; gap: .75rem;
        grid-template-columns: repeat(auto-fit, minmax(16rem, 1fr)); }
.tile {
  display: block; padding: 1.1rem 1.2rem; border-radius: var(--radius);
  background: var(--surface); box-shadow: var(--shadow);
  border: 1px solid transparent;
  transition: transform .22s ease, box-shadow .22s ease, border-color .22s ease;
}
.tile:hover { transform: translateY(-2px); box-shadow: var(--shadow-up); }
.tile.on { border-color: color-mix(in srgb, var(--accent) 55%, transparent); }
.tile .nm { font-size: 1.0625rem; font-weight: 600; letter-spacing: -.015em; }
.tile .cnt { float: right; font-size: .8rem; color: var(--faint);
             font-variant-numeric: tabular-nums; }
.tile .desc { display: block; margin-top: .3rem; font-size: .85rem;
              color: var(--muted); }
.tile .mark-hit { display: inline-block; margin-top: .8rem; padding: .2rem .65rem;
                  border-radius: var(--pill); font-size: .78rem; font-weight: 600;
                  background: color-mix(in srgb, var(--red) 14%, transparent);
                  color: var(--red); }
.tile .mark-none { display: inline-block; margin-top: .8rem; font-size: .8rem;
                   color: var(--faint); }
.tile .mark-empty { display: inline-block; margin-top: .8rem; font-size: .8rem;
                    color: var(--amber); }
.tile .seen { display: block; margin-top: .45rem; font-size: .78rem;
              color: var(--faint); }
.tile .seen.warn { color: var(--amber); }
.tile.bad { border-color: color-mix(in srgb, var(--red) 40%, transparent); }
.host .nm { font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, monospace;
            font-size: .98rem; }

/* ── 세그먼트 (판정 고르기) ──────────────────────────────── */
.seg { display: inline-flex; flex-wrap: wrap; gap: 2px; padding: 3px;
       border-radius: var(--pill);
       background: color-mix(in srgb, var(--text) 7%, transparent); }
.seg a { padding: .32rem .9rem; border-radius: var(--pill); font-size: .84rem;
         color: var(--muted); transition: background .2s, color .2s; }
.seg a:hover { color: var(--text); }
.seg a.on { background: var(--surface); color: var(--text); font-weight: 600;
            box-shadow: 0 1px 3px rgba(0, 0, 0, .14); }
.seg .num { font-variant-numeric: tabular-nums; opacity: .55; margin-left: .25rem; }

/* ── 표 ──────────────────────────────────────────────────
   칸 폭을 고정합니다. 안 그러면 원본 줄(단일 폭 글꼴에 긴 한 줄)이 칸을
   끝없이 넓혀서 표가 화면 밖으로 나갑니다. */
.card { background: var(--surface); border-radius: var(--radius);
        box-shadow: var(--shadow); overflow: hidden; }
table { width: 100%; border-collapse: collapse; table-layout: fixed; font-size: .9rem; }
th { text-align: left; font-weight: 500; font-size: .76rem; color: var(--faint);
     padding: .9rem 1.1rem .7rem; background: var(--sunken);
     border-bottom: 1px solid var(--hairline); letter-spacing: 0; }
td { padding: 1rem 1.1rem; border-top: 1px solid var(--hairline);
     vertical-align: top; overflow-wrap: anywhere; }
tbody tr:first-child td { border-top: 0; }
tbody tr { transition: background .15s; }
tbody tr:hover { background: color-mix(in srgb, var(--text) 3%, transparent); }
.id { font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, monospace;
      font-size: .84rem; font-weight: 600; letter-spacing: -.01em; }
.title { display: block; color: var(--muted); font-size: .86rem; margin-top: .15rem; }
/* 줄은 **접습니다.** 잘라서 숨기면 하필 뒤쪽에 있는 pid 나 주소가 사라지는데,
   그게 어느 장비인지 말해 주는 자리입니다. */
.line { font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, monospace;
        font-size: .78rem; color: var(--faint); margin-top: .45rem;
        background: var(--sunken); border-radius: var(--radius-sm);
        padding: .5rem .65rem; }
.sev { display: inline-block; padding: .18rem .6rem; border-radius: var(--pill);
       font-size: .74rem; font-weight: 600; white-space: nowrap; }
.sev-critical, .sev-high { background: color-mix(in srgb, var(--red) 15%, transparent);
                           color: var(--red); }
.sev-medium { background: color-mix(in srgb, var(--amber) 16%, transparent);
              color: var(--amber); }
.sev-low, .sev-info { background: color-mix(in srgb, var(--text) 8%, transparent);
                      color: var(--muted); }
.live { color: var(--red); font-weight: 600; }
.quiet { color: var(--faint); }
.hits { font-variant-numeric: tabular-nums; font-weight: 600; }
.when { font-variant-numeric: tabular-nums; white-space: nowrap; color: var(--muted);
        font-size: .84rem; }
.host-link { font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, monospace;
             font-size: .84rem; color: var(--accent); }
.host-link:hover { text-decoration: underline; }
.draft { margin-left: .4rem; padding: .08rem .45rem; border-radius: var(--pill);
         font-size: .7rem; color: var(--muted);
         background: color-mix(in srgb, var(--text) 9%, transparent); }

/* ── 근거 ────────────────────────────────────────────────
   접어 둡니다. 펴는 데 자바스크립트가 필요 없는 <details> 입니다. */
details.why { margin-top: .7rem; }
details.why > summary { cursor: pointer; list-style: none; display: inline-flex;
                        align-items: center; gap: .3rem; font-size: .78rem;
                        font-weight: 500; color: var(--accent);
                        padding: .25rem .7rem; border-radius: var(--pill);
                        background: color-mix(in srgb, var(--accent) 10%, transparent);
                        transition: background .2s; }
details.why > summary::-webkit-details-marker { display: none; }
details.why > summary::after { content: "⌄"; font-size: .9em; line-height: 1;
                               transform: translateY(-1px); }
details.why[open] > summary::after { content: "⌃"; transform: translateY(2px); }
details.why > summary:hover { background: color-mix(in srgb, var(--accent) 18%, transparent); }
details.why[open] > summary { margin-bottom: .9rem; }
.why-box { background: var(--sunken); border-radius: var(--radius-sm);
           padding: .9rem 1rem; margin-bottom: .6rem; }
.why-box h4 { margin: 0 0 .5rem; font-size: .72rem; font-weight: 600;
              color: var(--faint); letter-spacing: .04em; text-transform: uppercase; }
.why-box p { margin: 0 0 .5rem; font-size: .85rem; white-space: pre-wrap;
             line-height: 1.55; }
.why-box p:last-of-type { margin-bottom: 0; }
.why-box code { font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, monospace;
                font-size: .78rem; background: color-mix(in srgb, var(--text) 7%, transparent);
                padding: .1rem .35rem; border-radius: .3rem; }
.src { display: block; font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, monospace;
       font-size: .74rem; color: var(--muted); overflow-wrap: anywhere;
       padding: .1rem 0; }
/* 건건이. 시각이 **왼쪽에 줄 맞춰** 섭니다 — 간격을 눈으로 재는 칸입니다. */
.moments { list-style: none; margin: 0; padding: 0; font-size: .8rem; }
.moments li { padding: .18rem 0; border-top: 1px solid var(--hairline); }
.moments li:first-child { border-top: 0; }
.moments .t { font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, monospace;
              font-variant-numeric: tabular-nums; }
.moments .s { color: var(--faint); margin-left: .6rem; font-size: .74rem; }
.moments .l { display: block; font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, monospace;
              font-size: .74rem; color: var(--faint); overflow-wrap: anywhere; }
.more { font-size: .76rem; color: var(--faint); margin: .5rem 0 0; }
.spark { display: block; width: 100%; height: 56px; color: var(--red); }
.spark-cap { display: flex; justify-content: space-between; gap: .5rem;
             font-size: .72rem; color: var(--faint); margin: .3rem 0 .8rem;
             font-variant-numeric: tabular-nums; }
.spark-cap .mid { color: var(--muted); }
.burst { font-size: .84rem; margin: 0 0 .6rem; }

.note { margin: 0; padding: 2.5rem 0 4rem; font-size: .8rem; color: var(--faint);
        line-height: 1.75; border-top: 1px solid var(--hairline); max-width: 46rem; }

/* 좁으면 표를 **접습니다.** 칸 폭이 rem 으로 박혀 있어서 폰에서는 글자가
   세로로 한 자씩 서 버립니다. 가로로 미는 표보다 한 건씩 쌓는 쪽이 낫습니다. */
@media (max-width: 48rem) {
  :root { --gutter: 1rem; }
  .hero { padding: 2.5rem 0 1.75rem; }
  table, tbody, tr, td { display: block; width: auto; }
  thead { display: none; }
  tbody tr { border-top: 1px solid var(--hairline); padding: 1rem 1.1rem; }
  tbody tr:first-child { border-top: 0; }
  tbody tr:hover { background: none; }
  td { border: 0; padding: .12rem 0; }
  td[data-label]::before { content: attr(data-label) " "; color: var(--faint);
                           font-size: .74rem; }
  .grid { grid-template-columns: 1fr; }
}
@media (prefers-reduced-motion: reduce) {
  * { transition: none !important; }
  .tile:hover { transform: none; }
}
"""


@dataclass(frozen=True)
class View:
    """지금 무엇으로 좁혀 보고 있는가. **주소에 전부 적혀 있습니다.**

    서버가 기억하는 게 아니라 링크가 들고 다닙니다. 그래서 화면을 그대로
    복사해 붙여 넣으면 상대도 같은 화면을 봅니다 — 새벽에 넘길 때 "거기서
    위에 두 번째 칸 눌러" 가 안 나옵니다.
    """

    host: str | None = None
    pack: str | None = None
    verdict: str | None = None

    def link(self, **changes) -> str:
        """지금 화면에서 한 가지만 바꾼 주소."""
        now = replace(self, **changes)
        parts = [
            f"{key}={quote(value)}"
            for key, value in (
                ("host", now.host), ("pack", now.pack), ("verdict", now.verdict)
            )
            if value
        ]
        return "?" + "&".join(parts) if parts else "./"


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


def _span(delta: timedelta) -> str:
    """길이. `_gap` 과 달리 **초를 보여줍니다** — 한 칸이 몇 초인지는 자주
    초 단위입니다."""
    total = delta.total_seconds()
    if total < 60:
        return f"{total:.0f}초" if total >= 1 else "1초 미만"
    return _gap(delta)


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


def _sev_label(value: str) -> str:
    """심각도를 한국말로. 모르는 값이면 **그대로 보여줍니다** — 우리가 모르는
    말이 들어왔다는 것 자체가 봐야 할 사실입니다."""
    try:
        return SEVERITY_LABEL[Severity(value)]
    except (ValueError, KeyError):
        return value


def _finding_verdict(f: Finding) -> str:
    """점검 한 건의 판정. `_verdict_of()` 와 **같은 규칙**입니다 — 검증된
    레코드만 아는 문제이고, 초안은 아무리 잘 맞아도 가능성까지입니다."""
    return "known" if f.status == "verified" else "possible"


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
) -> str:
    """화면 한 장.

    **받는 건 항상 전부입니다.** 좁히는 건 여기서 합니다 — 호스트 칸과 팩
    칸이 "다른 데는 몇 건인지"를 같이 답해야 하는데, 이미 걸러진 것만 받으면
    그 수를 만들어 낼 수가 없습니다. 좁혀 놓고 "전체 0건"이라고 적는 화면이
    제일 위험합니다.
    """
    now = now or datetime.now().astimezone()
    view = view or View()
    pack_of = pack_of or {}
    findings = findings or []
    moments = moments or {}
    records = records or {}

    # 호스트까지만 좁힌 것. 팩 칸의 건수는 이걸로 셉니다 — 팩을 하나 고른
    # 상태에서 다른 팩이 전부 0건으로 보이면 고를 이유가 없어집니다.
    at_host = [e for e in episodes if not view.host or e.host == view.host]
    found_at_host = [f for f in findings if not view.host or f.host == view.host]

    # 팩까지 좁힌 것. 판정 칸의 건수는 이걸로 셉니다.
    at_pack = [e for e in at_host if _in_pack(e.record_id, view.pack, pack_of)]
    found_at_pack = [
        f for f in found_at_host if _in_pack(f.record_id, view.pack, pack_of)
    ]

    # 다 좁힌 것. 표에 들어갑니다.
    shown = [e for e in at_pack if not view.verdict or e.verdict == view.verdict]
    found = [
        f for f in found_at_pack
        if not view.verdict or _finding_verdict(f) == view.verdict
    ]

    # **좁히기 전 전체**로 묶습니다. 이력은 "지금 보고 있는 것" 이 아니라
    # "이 레코드가 지금까지" 라서, 호스트로 좁혔다고 과거가 줄어들면 안 됩니다.
    family: dict[str, list[Episode]] = {}
    for one in episodes:
        family.setdefault(one.record_id, []).append(one)

    body = (
        _levels(shown, titles, now, view, moments, records, cap, family)
        if shown
        else ""
    )
    if not shown and not found:
        body = _nothing(record_count, view)

    live = sum(1 for e in shown if _state(e.last_at, now)[0] == "live")
    hurt = {x.host for x in list(episodes) + list(findings)}

    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>T2</title><style>{CSS}</style></head>
<body>
<header class="bar"><div class="inner">
<span class="mark">T2</span>
<span class="stats">레코드 {record_count}건과 대조하고 있습니다 · 팩 {len(packs)}개 · 호스트 {len(hosts)}대</span>
</div></header>
<main class="wrap">
{_kpis(shown, found, hosts, hurt, live, record_count, len(packs))}
<div class="toolbar">{_scope(view)}{_verdicts(at_pack, found_at_pack, view)}</div>
{body}
{_findings(found, titles, view, records)}
{_hosts(hosts, episodes, findings, now, view)}
{_packs(packs, at_host, view)}
{_scrapes(scrapes or [], now)}
<p class="note">
끝났다는 표시는 없습니다. 줄이 안 들어오는 건 끝난 것일 수도, 로그 길이
끊긴 것일 수도, journald 가 폭주를 억제하고 있는 것일 수도 있습니다.
T2 는 <strong>마지막 줄이 언제였는지</strong>까지 답합니다.
</p>
</main></body></html>"""


def _kpis(
    shown: list[Episode],
    found: list[Finding],
    hosts: list,
    hurt: set[str],
    live: int,
    record_count: int,
    pack_count: int,
) -> str:
    """맨 위 숫자 몇 개. **표를 읽기 전에 끝나야 하는 질문들입니다.**

    운영 중에 여는 화면이라 "지금 괜찮은가 / 지금도 오고 있는가 / 어디를
    봐야 하는가" 세 가지가 먼저입니다. 나머지는 밑에서 찾습니다.
    """
    total = len(shown) + len(found)
    state = (
        f'<span class="v">{total}<small>건</small></span>'
        if total
        else '<span class="v">감지 안됨</span>'
    )
    tiles = [
        f'<div class="kpi {"hot" if total else "calm"}">'
        f'<span class="k">걸린 것</span>{state}'
        f'<span class="u">묶음 기준입니다</span></div>',
        f'<div class="kpi {"hot" if live else ""}"><span class="k">진행중</span>'
        f'<span class="v">{live}<small>건</small></span>'
        f'<span class="u">10분 안에 줄이 들어왔습니다</span></div>',
        f'<div class="kpi {"warm" if found else ""}"><span class="k">점검</span>'
        f'<span class="v">{len(found)}<small>건</small></span>'
        f'<span class="u">스스로 풀리지 않습니다</span></div>',
        f'<div class="kpi"><span class="k">호스트</span>'
        f'<span class="v">{len(hosts)}<small>대</small></span>'
        f'<span class="u">이상 {len(hurt)}대</span></div>',
        f'<div class="kpi"><span class="k">레코드</span>'
        f'<span class="v">{record_count}<small>건</small></span>'
        f'<span class="u">팩 {pack_count}개</span></div>',
    ]
    return f'<div class="kpis">{"".join(tiles)}</div>'


def _in_pack(record_id: str, pack: str | None, pack_of: dict[str, str]) -> bool:
    return not pack or pack_of.get(record_id) == pack


# ── 좁히기 ───────────────────────────────────────────────────


def _scope(view: View) -> str:
    """지금 무엇만 보고 있는지 한 줄. **안 적으면 0건이 거짓말이 됩니다.**"""
    bits = []
    if view.host:
        bits.append(f'호스트 <span class="what">{escape(view.host)}</span>')
    if view.pack:
        bits.append(f'팩 <span class="what">{escape(view.pack)}</span>')
    if view.verdict:
        label = VERDICT_LABEL.get(view.verdict, view.verdict)
        bits.append(f'판정 <span class="what">{escape(label)}</span>')
    if not bits:
        return ""
    return (
        f'<span class="scope-pill">{" · ".join(bits)} 만'
        '<a class="clear" href="./">전체 보기</a></span>'
    )


def _packs(packs, episodes: list[Episode], view: View) -> str:
    """들고 있는 팩. **걸린 게 없어도 늘 보여줍니다.**

    이 칸이 없으면 빈 화면이 두 가지를 똑같이 그립니다 — 아무 일도 없는 것과
    볼 줄 아는 게 없는 것. 레코드 0건인 팩을 숨기지 않는 것도 같은 이유입니다.
    """
    if not packs:
        return ""
    ids = {p.name: set(p.record_ids) for p in packs}
    hit: dict[str, int] = {}
    for e in episodes:
        for name, members in ids.items():
            if e.record_id in members:
                hit[name] = hit.get(name, 0) + 1
    cards = []
    for pack in packs:
        on = " on" if view.pack == pack.name else ""
        # 고른 걸 또 누르면 풀립니다. 되돌아갈 길을 따로 찾게 하지 않습니다.
        href = view.link(pack=None if view.pack == pack.name else pack.name)
        if pack.records == 0:
            mark = '<span class="mark-empty">레코드 없음 — 아직 아는 게 없습니다</span>'
        elif hit.get(pack.name):
            mark = f'<span class="mark-hit">걸린 것 {hit[pack.name]}건</span>'
        else:
            mark = '<span class="mark-none">감지 안됨</span>'
        cards.append(
            f'<a class="tile pack{on}" href="{escape(href)}">'
            f'<span class="cnt">{pack.records}건</span>'
            f'<span class="nm">{escape(pack.name)}</span>'
            f'<span class="desc">{escape(pack.description)}</span>'
            f"{mark}</a>"
        )
    return (
        '<section class="block"><div class="sect"><h2>팩</h2>'
        '<span class="say">무엇을 보고 있는지. 누르면 그 팩만 봅니다.</span></div>'
        f'<div class="grid">{"".join(cards)}</div></section>'
    )


def _verdicts(episodes: list[Episode], findings: list[Finding], view: View) -> str:
    """판정으로 좁히는 줄. 엔진이 가른 그대로입니다."""
    counts: dict[str, int] = {}
    for e in episodes:
        counts[e.verdict] = counts.get(e.verdict, 0) + 1
    for f in findings:
        key = _finding_verdict(f)
        counts[key] = counts.get(key, 0) + 1
    if not counts:
        return ""
    total = sum(counts.values())
    chips = [
        f'<a class="{"" if view.verdict else "on"}" '
        f'href="{escape(view.link(verdict=None))}">전체'
        f'<span class="num">{total}</span></a>'
    ]
    for key in VERDICT_ORDER:
        if key not in counts:
            continue
        on = "on" if view.verdict == key else ""
        href = view.link(verdict=None if view.verdict == key else key)
        chips.append(
            f'<a class="{on}" href="{escape(href)}">{escape(VERDICT_LABEL[key])}'
            f'<span class="num">{counts[key]}</span></a>'
        )
    return (
        '<span class="lead">판정</span>'
        f'<span class="seg">{"".join(chips)}</span>'
    )


# ── 발생 ─────────────────────────────────────────────────────


def _levels(
    episodes: list[Episode],
    titles,
    now: datetime,
    view: View,
    moments: dict[tuple[str, str, str], list[Moment]],
    records: dict,
    cap: int,
    family: dict[str, list[Episode]] | None = None,
) -> str:
    """판정 레벨마다 따로 쌓습니다. **한 표에 섞지 않습니다.**

    아는 문제와 가능성을 같은 표에 두면 심각도 순으로 섞여서, 초안 레코드에
    걸린 심각 한 건이 검증된 높음 위에 옵니다. 지금 당장 조치할 것을 고르는
    화면에서 그 순서는 틀립니다. 믿을 수 있는 것부터 쌓고, 그 안에서 급한
    것부터 올립니다.
    """
    blocks = []
    for key in VERDICT_ORDER:
        group = [e for e in episodes if e.verdict == key]
        if not group:
            continue
        group = sorted(
            group, key=lambda e: (_severity_rank(e.severity), _desc(e.last_at))
        )
        rows = "\n".join(
            _row(e, titles, now, view, moments.get(e.key, []),
                 records.get(e.record_id), cap,
                 (family or {}).get(e.record_id, []))
            for e in group
        )
        blocks.append(
            '<section class="block"><div class="sect">'
            f"<h2>{escape(VERDICT_LABEL[key])} {len(group)}건</h2>"
            f'<span class="say">{escape(VERDICT_NOTE[key])}</span></div>'
            f'<div class="card"><table>{COLS}<thead><tr>'
            f"<th>심각도</th><th>레코드</th><th>호스트</th>"
            f"<th>처음</th><th>마지막</th><th>건수</th><th>상태</th>"
            f"</tr></thead><tbody>{rows}</tbody></table></div></section>"
        )
    return "".join(blocks)


def _row(
    e: Episode,
    titles: dict[str, str],
    now: datetime,
    view: View,
    moments: list[Moment] | None = None,
    record=None,
    cap: int = 200,
    family: list[Episode] | None = None,
) -> str:
    cls, text = _state(e.last_at, now)
    title = titles.get(e.record_id, "")
    # 호스트 이름은 **누를 수 있습니다.** 표에서 하나를 보고 그 장비 안으로
    # 들어가는 길이 여기 말고는 없습니다.
    where = (
        f'<a class="host-link" href="{escape(view.link(host=e.host))}">'
        f"{escape(e.host)}</a>"
        + (f'<span class="title">{escape(e.label)}</span>' if e.entity else "")
    )
    return (
        "<tr>"
        f'<td><span class="sev sev-{escape(e.severity)}">'
        f"{escape(_sev_label(e.severity))}</span></td>"
        f'<td><span class="id">{escape(e.record_id)}</span>'
        f'<span class="title">{escape(title)}</span>'
        f'<div class="line">{escape(e.sample)}</div>'
        f"{_why(e, moments or [], record, cap, family or [])}</td>"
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


def _nothing(record_count: int, view: View) -> str:
    """**감지 안됨.** 흐린 글씨 한 줄로 두지 않습니다 — 이것도 답입니다.

    다만 "아무 일 없음"이라고는 안 적습니다. 우리가 아는 레코드에 안 걸렸다는
    뜻이지, 장애가 없다는 뜻이 아닙니다. 몇 건과 대조해서 안 걸린 건지를
    같이 적어야 그 차이가 읽힙니다.
    """
    where = []
    if view.host:
        where.append(f"호스트 {view.host}")
    if view.pack:
        where.append(f"{view.pack} 팩")
    if view.verdict:
        where.append(VERDICT_LABEL.get(view.verdict, view.verdict))
    scope = " · ".join(where)
    lead = f"{scope} — 감지 안됨" if scope else "감지 안됨"
    if not record_count:
        why = "대조할 레코드가 없습니다. 팩이 비어 있습니다."
    elif scope:
        why = (
            f"레코드 {record_count}건과 대조했습니다. "
            "좁혀 둔 것이 있으니 전체에는 걸린 것이 있을 수 있습니다."
        )
    else:
        why = (
            f"레코드 {record_count}건과 대조했습니다. "
            "걸린 게 없다는 뜻이지, 아무 일도 없다는 뜻은 아닙니다."
        )
    return (
        '<section class="block"><div class="nothing">'
        f'<div class="big">{escape(lead)}</div>'
        f'<p class="why-not">{escape(why)}</p></div></section>'
    )


# ── 근거 ─────────────────────────────────────────────────────


def _why(
    e: Episode,
    moments: list[Moment],
    record,
    cap: int,
    family: list[Episode] | None = None,
) -> str:
    """한 묶음의 근거. **접어 둡니다.**

    표는 "지금 어디가 아픈가"를 답하는 자리라 한 줄이 짧아야 합니다. 그런데
    조치하려면 **왜 이게 걸렸는지**와 **무엇을 하라는 건지**가 같은 화면에
    있어야 합니다 — 레코드 id 를 들고 다른 창에서 찾게 하면 새벽에 그걸
    안 합니다. 그래서 접어서 같이 둡니다.

    <details> 라 자바스크립트가 없습니다. 펴고 접는 건 브라우저가 합니다.
    """
    parts = [_when(e, moments, cap), _before(e, family or [])]
    if record is not None:
        parts += [_matched(record), _action(record), _sources(record)]
    inner = "".join(x for x in parts if x)
    if not inner:
        return ""
    return f'<details class="why"><summary>근거 · 발생 {e.hits}건</summary>{inner}</details>'


def _when(e: Episode, moments: list[Moment], cap: int) -> str:
    """건건이 언제였나. **처음·마지막만으로는 모자랍니다.**

    2건이 1분 안에 난 것과 열 시간에 걸쳐 두 번 난 것은 전혀 다른 장애인데,
    처음과 마지막 두 칸은 둘을 똑같이 적습니다. 건건이 찍고, 2건 이상이면
    시간에 따른 건수를 같이 그립니다.
    """
    if not moments:
        return ""
    newest = list(reversed(moments))  # 저장소는 오래된 것부터 줍니다
    shown, rest = newest[:SHOW_MOMENTS], max(0, len(newest) - SHOW_MOMENTS)
    items = []
    for m in shown:
        # 줄이 묶음 대표와 같으면 다시 안 찍습니다. 다르면 **반드시** 찍습니다 —
        # pid 나 주소가 거기서 갈립니다.
        extra = f'<span class="l">{escape(m.line)}</span>' if m.line != e.sample else ""
        items.append(
            f'<li><span class="t">{escape(_stamp(m.at))}</span>'
            f'<span class="s">{escape(m.source)}</span>{extra}</li>'
        )
    tail = f'<p class="more">…외 {rest}건</p>' if rest else ""
    if e.hits > len(moments):
        # 상한에 걸렸습니다. 조용히 자르면 건수와 목록이 안 맞는데, 보는
        # 사람은 그걸 버그로 읽습니다.
        tail += (
            f'<p class="more">{e.hits}건 중 최근 {len(moments)}건만 들고 있습니다 '
            f"(묶음당 {cap}건까지).</p>"
        )
    return (
        '<div class="why-box"><h4>언제</h4>'
        f'{_spark([m.at for m in moments])}'
        f'<ul class="moments">{"".join(items)}</ul>{tail}</div>'
    )


def _before(e: Episode, family: list[Episode]) -> str:
    """전에도 났었나. **T2 가 받은 기록 안에서만** 답합니다.

    허브를 세우기 전의 일은 모릅니다. "처음입니다" 라고 적으면 그게 사실인
    것처럼 읽히니, 어디까지가 우리가 본 범위인지 같이 적습니다.

    같은 레코드가 **다른 장비**에서도 났는지가 제일 중요합니다. 한 대만
    그러면 그 장비 문제고, 여러 대면 드라이버나 설정 쪽입니다 — 조치가
    통째로 달라집니다.
    """
    if not family:
        return ""
    others = [x for x in family if x.key != e.key]
    total = sum(x.hits for x in family)
    hosts = {x.host for x in family}
    firsts = [t for t in (_parse(x.first_at) for x in family) if t]
    bits = []
    if e.hits == 1 and not others:
        bits.append("<p>T2 가 받은 기록 안에서는 이번이 처음입니다.</p>")
    else:
        first = min(firsts).strftime("%m-%d %H:%M") if firsts else "모름"
        bits.append(
            f"<p>이 레코드는 지금까지 <strong>{total}건</strong>, "
            f"호스트 {len(hosts)}대에서 났습니다. 처음 본 것은 {escape(first)} 입니다.</p>"
        )
    if others:
        rows = "".join(
            f'<li><span class="t">{escape(x.host)}</span>'
            + (f'<span class="s">{escape(x.label)}</span>' if x.entity else "")
            + f'<span class="s">{x.hits}건 · 마지막 {escape(_short(x.last_at))}</span></li>'
            for x in sorted(others, key=lambda x: _desc(x.last_at))
        )
        bits.append(f'<ul class="moments">{rows}</ul>')
    bits.append(
        '<p class="more">허브가 받기 시작한 뒤의 기록만 봅니다. '
        "그 전 일은 T2 가 모릅니다.</p>"
    )
    return f'<div class="why-box"><h4>전에도</h4>{"".join(bits)}</div>'


def _stamp(text: str) -> str:
    """초까지 찍습니다. 같은 분 안에 몇 건이 몰렸는지는 초가 있어야 보입니다."""
    when = _parse(text)
    return when.strftime("%m-%d %H:%M:%S") if when else text


def _spark(times: list[str], width: int = 640, height: int = 40, buckets: int = 36) -> str:
    """시간에 따른 건수. **인라인 SVG 입니다** — 받아오는 게 없습니다.

    한 건이면 안 그립니다. 점 하나짜리 그래프는 아무 말도 안 하면서 자리만
    차지합니다. 전부 같은 시각이면 그래프 대신 **몰렸다고 적습니다** — 폭이
    0인 축에 막대를 세우면 거짓말이 됩니다.
    """
    good = sorted(x for x in (_parse(t) for t in times) if x)
    if len(good) < 2:
        return ""
    lo, hi = good[0], good[-1]
    span = (hi - lo).total_seconds()
    if span <= 0:
        return (
            f'<p class="burst">{len(good)}건이 <strong>같은 시각</strong>에 '
            "몰렸습니다. 한 번에 쏟아진 것입니다.</p>"
        )
    counts = [0] * buckets
    for one in good:
        counts[int((one - lo).total_seconds() / span * (buckets - 1))] += 1
    top = max(counts)
    step = width / buckets
    bars = "".join(
        f'<rect x="{i * step:.1f}" y="{height - max(3.0, height * c / top):.1f}" '
        f'width="{step * 0.72:.1f}" height="{max(3.0, height * c / top):.1f}" rx="1"/>'
        for i, c in enumerate(counts)
        if c
    )
    each = timedelta(seconds=span / buckets)
    return (
        f'<svg class="spark" viewBox="0 0 {width} {height}" preserveAspectRatio="none" '
        f'role="img" aria-label="시간에 따른 건수">'
        f'<g fill="currentColor">{bars}</g></svg>'
        f'<p class="spark-cap"><span>{escape(_stamp(lo.isoformat()))}</span>'
        f'<span class="mid">한 칸 {escape(_span(each))} · 최대 {top}건</span>'
        f"<span>{escape(_stamp(hi.isoformat()))}</span></p>"
    )


def _matched(record) -> str:
    """왜 걸렸나. **레코드가 무엇을 보고 있는지** 그대로 보여줍니다.

    어느 패턴에 걸렸는지는 안 적습니다 — 저장할 때 안 남겼고, 화면에서
    다시 맞춰 보면 그 사이에 팩이 바뀌었을 때 **없는 근거를 지어냅니다.**
    레코드가 보는 것 전부와 실제 줄을 나란히 두면 사람이 바로 집습니다.
    """
    bits = []
    axes = ", ".join(a.value for a in record.decided_by)
    if axes:
        bits.append(f"<p>판정 축: <code>{escape(axes)}</code></p>")
    for sig in record.every_signature:
        more = f" ×{sig.times}" if sig.times > 1 else ""
        bits.append(
            f"<p><code>{escape(sig.source)}</code> "
            f"<code>{escape(sig.pattern)}</code>{escape(more)}</p>"
        )
    for check in record.metrics:
        bits.append(f"<p><code>{escape(check.name)} {escape(check.condition)}</code></p>")
    if record.details:
        bits.append(f"<p>{escape(record.details.strip())}</p>")
    if not bits:
        return ""
    return f'<div class="why-box"><h4>왜 걸렸나</h4>{"".join(bits)}</div>'


def _action(record) -> str:
    """조치. 레코드가 안 적었으면 **비워 둡니다** — 지어내지 않습니다."""
    bits = []
    if record.workaround:
        bits.append(f"<p>{escape(record.workaround.strip())}</p>")
    if record.alone:
        bits.append(f"<p>이것만 걸렸을 때: {escape(record.alone.strip())}</p>")
    if not bits:
        return ""
    return f'<div class="why-box"><h4>조치</h4>{"".join(bits)}</div>'


def _sources(record) -> str:
    """출처. **누를 수 없게 둡니다.**

    폐쇄망에서 뜨는 화면이라 눌러도 안 열립니다. 링크로 두면 눌러 보고
    "깨졌다"고 읽습니다. 주소를 글로 두면 밖에 나가서 찾습니다.
    """
    urls = [r.url for r in record.references if r.url]
    if not urls:
        return ""
    lines = "".join(f'<span class="src">{escape(u)}</span>' for u in urls)
    return f'<div class="why-box"><h4>출처</h4>{lines}</div>'


def _why_state(record) -> str:
    """점검 한 건의 근거. **"언제"가 없습니다** — 사건이 아니라 상태라
    발생 시각이라는 게 없습니다. 조건과 조치만 답합니다."""
    if record is None:
        return ""
    inner = _matched(record) + _action(record) + _sources(record)
    return f'<details class="why"><summary>근거</summary>{inner}</details>' if inner else ""


# ── 점검 ─────────────────────────────────────────────────────


def _findings(
    findings: list[Finding],
    titles: dict[str, str],
    view: View | None = None,
    records: dict | None = None,
) -> str:
    """점검 칸. **진행중도 조용함도 안 붙입니다.**

    여기 있는 건 사건이 아니라 상태입니다. 시간이 지난다고 달라지지 않아서
    "마지막 확인" 만 적습니다. 발생 기록과 같은 표에 두면 영원히 진행중으로
    남아서, 보는 사람이 급한 것과 오래된 것을 못 가립니다.
    """
    if not findings:
        return ""
    view = view or View()
    records = records or {}
    rows = "\n".join(
        "<tr>"
        f'<td><span class="sev sev-{escape(f.severity)}">'
        f"{escape(_sev_label(f.severity))}</span></td>"
        f'<td data-label="레코드"><span class="id">{escape(f.record_id)}</span>'
        # 초안은 숨기지 않습니다. 다만 확정처럼 보이게 두지도 않습니다.
        + ('<span class="draft">초안</span>' if f.status != "verified" else "")
        + f'<span class="title">{escape(titles.get(f.record_id, ""))}</span>'
        f'<div class="line">{escape(f.sample)}</div>'
        f"{_why_state(records.get(f.record_id))}</td>"
        f'<td data-label="호스트">'
        f'<a class="host-link" href="{escape(view.link(host=f.host))}">'
        f"{escape(f.host)}</a>"
        + (f'<span class="title">{escape(f.label)}</span>' if f.entity else "")
        + "</td>"
        f'<td class="when" data-label="처음">{escape(_short(f.first_at))}</td>'
        f'<td class="when" data-label="마지막 확인">{escape(_short(f.last_at))}</td>'
        "</tr>"
        for f in sorted(findings, key=lambda f: (_severity_rank(f.severity), f.record_id))
    )
    return (
        '<section class="block"><div class="sect"><h2>점검</h2>'
        '<span class="say">스스로 풀리지 않는 것. 누가 손대기 전까지 그대로라 '
        "진행중·조용함을 붙이지 않습니다.</span></div>"
        '<div class="card"><table>'
        '<colgroup><col style="width:5.5rem"><col><col style="width:11rem">'
        '<col style="width:6.5rem"><col style="width:6.5rem"></colgroup>'
        "<thead><tr><th>심각도</th><th>레코드</th><th>호스트</th>"
        "<th>처음</th><th>마지막 확인</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div></section>"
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


# ── 호스트 ───────────────────────────────────────────────────


def _hosts(
    hosts: list[tuple[str, str | None]],
    episodes: list[Episode] | None = None,
    findings: list[Finding] | None = None,
    now: datetime | None = None,
    view: View | None = None,
) -> str:
    """호스트 목록. **건수는 좁히기 전 전체로 셉니다.**

    팩 하나로 좁혀 둔 채 호스트 목록까지 같이 좁히면, 다른 팩에서 걸린 장비가
    목록에서 멀쩡해 보입니다. 여기는 "어디를 봐야 하는가"를 답하는 자리라
    늘 전체를 셉니다.
    """
    now = now or datetime.now().astimezone()
    view = view or View()
    if not hosts:
        return (
            '<section class="block"><div class="sect"><h2>호스트</h2></div>'
            '<div class="nothing"><div class="big">올라온 것이 없습니다</div>'
            '<p class="why-not">줄을 보내는 호스트도, 상시 사실을 올린 호스트도 '
            "아직 없습니다. 버전 축 레코드는 답에 안 쓰입니다.</p></div></section>"
        )
    bad: dict[str, int] = {}
    worst: dict[str, int] = {}
    for item in list(episodes or []) + list(findings or []):
        bad[item.host] = bad.get(item.host, 0) + 1
        worst[item.host] = min(worst.get(item.host, 99), _severity_rank(item.severity))

    cards = []
    for host, at in sorted(hosts, key=lambda h: (worst.get(h[0], 99), h[0])):
        on = " on" if view.host == host else ""
        hurt = bad.get(host, 0)
        danger = " bad" if worst.get(host, 99) <= Severity.HIGH.rank else ""
        href = view.link(host=None if view.host == host else host)
        state = (
            f'<span class="mark-hit">걸린 것 {hurt}건</span>'
            if hurt
            else '<span class="mark-none">감지 안됨</span>'
        )
        when = _parse(at) if at else None
        if when is None:
            # 줄은 들어오는데 상시 사실이 없는 호스트. 버전 축이 꺼져 있습니다.
            seen = '<span class="seen warn">상시 사실 올라온 적 없음</span>'
        else:
            ref = now.astimezone(when.tzinfo) if when.tzinfo else now
            gap = ref - when
            # 하루 넘으면 경고합니다. 드라이버를 올린 직후가 제일 위험한데 상시
            # 사실이 그 전 것이면 버전 축이 **어제 기준으로 자신 있게 답합니다.**
            mark = " warn" if gap > timedelta(days=1) else ""
            seen = f'<span class="seen{mark}">상시 사실 {_gap(gap)} 전</span>'
        cards.append(
            f'<a class="tile host{on}{danger}" href="{escape(href)}">'
            f'<span class="nm">{escape(host)}</span>{state}{seen}</a>'
        )
    return (
        '<section class="block"><div class="sect"><h2>호스트</h2>'
        '<span class="say">누르면 그 장비만 봅니다. 건수는 팩·판정으로 좁히기 '
        "전의 전체입니다.</span></div>"
        f'<div class="grid">{"".join(cards)}</div></section>'
    )
