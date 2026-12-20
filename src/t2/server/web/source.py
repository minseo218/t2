"""보고서 **원문**. 화면이 아니라 다음 사람(또는 다음 도구)이 쓸 재료입니다.

/second/report 는 사람이 읽고 인쇄하는 한 장입니다. 그 한 장으로는 사고
보고서를 못 씁니다 — 표에서 값을 눈으로 옮겨 적다 보면 시각이 어긋나고,
레코드가 적어 둔 조치 문구가 요약되면서 중요한 단서가 빠집니다. 그래서
같은 재료를 **가공 전 상태로** 내보냅니다.

네 칸으로 담습니다. 보고서가 늘 묻는 것들입니다.

  1. 장애 원인    무엇이 났고 왜 그렇게 판정했는가
  2. 장애 영향도  얼마나 급한지, 어디까지 번졌는지, 얼마나 이어졌는지
  3. 조치 방법    레코드가 적어 둔 조치
  4. 조치한 시각  **사람만 아는 것.** 사람이 적은 것만 넣습니다(notes.py)

**빈 칸을 채우지 않습니다.** T2 는 장애가 끝났다고 말하지 않습니다(줄이 안
오는 것과 끝난 것은 다릅니다). 매출이 얼마 빠졌는지도 모릅니다. 모르는 자리에
그럴듯한 문장을 넣으면, 그 보고서를 읽는 사람은 T2 가 확인한 사실과 누군가
지어낸 문장을 구별할 수 없게 됩니다. 비어 있는 게 틀린 것보다 낫습니다.
"""

from __future__ import annotations

import json
from datetime import timedelta

from . import kit
from . import notes as notes_box
from .context import Ctx
from .detect import LIVE

SCHEMA = 1

# 이 재료로 보고서를 쓰는 사람(또는 모델)에게 **먼저 읽히는 줄**입니다.
# 여기 없는 말을 보고서에 쓰면 그건 T2 가 확인한 게 아닙니다.
LIMITS = [
    "T2 는 장애가 끝났다고 말하지 않습니다. 줄이 안 오는 것은 끝난 것일 수도, "
    "로그 길이 끊긴 것일 수도 있습니다. 'still' 이 quiet 이어도 해소로 적지 마세요.",
    "'사람이_적은_것' 과 '조치한_시각' · '사업_영향' 은 사람이 화면이나 POST /second/note 로 "
    "적은 것만 들어갑니다. T2 가 확인한 사실이 아닙니다. 비어 있으면 아무도 안 적은 것입니다.",
    "T2 는 서비스·매출·사용자 수를 모릅니다. 아는 것은 어느 호스트에서 몇 번, "
    "언제부터 언제까지 났는가까지입니다.",
    "'종료' 는 사람이 끝났다고 적은 것입니다. T2 의 '지금' 은 그것과 따로 갑니다.",
    "'종료_뒤_다시_남' 이 true 면 사람이 종료를 적은 뒤에도 같은 장치에서 줄이 왔습니다. "
    "그 종료로 끝났다고 적지 마세요.",
    "severity 는 레코드가 정한 급한 정도이지 사업 영향이 아닙니다.",
    "grounds.still 이 changed 면 판정 뒤에 레코드가 바뀐 것입니다. "
    "지금 레코드 문구로 그때 판정을 설명하면 어긋납니다.",
]


def _state(last_at: str | None, now) -> tuple[str, str | None]:
    """(live | quiet | unknown, 조용해진 지 얼마나)."""
    gap = kit.since(last_at, now)
    if gap is None:
        return "unknown", None
    if gap < LIVE:
        return "live", None
    return "quiet", kit.gap(gap)


def _how_long(first_at: str | None, last_at: str | None) -> str | None:
    a, b = kit.parse(first_at), kit.parse(last_at)
    if a is None or b is None:
        return None
    if a.tzinfo is None and b.tzinfo is not None:
        a = a.replace(tzinfo=b.tzinfo)
    if b.tzinfo is None and a.tzinfo is not None:
        b = b.replace(tzinfo=a.tzinfo)
    delta = b - a
    return kit.span(delta) if delta > timedelta(0) else "한 번"


def _matched_on(record) -> list[str]:
    """무엇을 보고 걸렸는가. 원인 칸의 **기술 쪽 근거**입니다."""
    if record is None:
        return []
    out = []
    for m in getattr(record, "metrics", []) or []:
        out.append(f"지표 {m.name} {m.condition}")
    # signatures 만 보면 all_of · none_of 로 적힌 레코드가 "근거 없음" 으로
    # 나갑니다. Xid 규칙표가 통째로 그쪽입니다.
    seen: set[str] = set()
    for sig in getattr(record, "every_signature", []) or []:
        where = getattr(sig, "source", None) or "로그"
        if where not in seen:
            seen.add(where)
            out.append(f"{where} 패턴")
    for a in getattr(record, "affected", []) or []:
        out.append(f"버전 {a.component} {a.versions}")
    return out


def as_json(ctx: Ctx, *, days: int = 7) -> dict:
    """원문 한 덩어리. **키를 바꾸지 마세요** — 밖에서 이걸로 대조합니다."""
    days = days if days in (1, 7, 30) else 7
    now = ctx.now
    since = now - timedelta(days=days)
    hub = ctx.hub
    titles = hub.titles()

    def recent(text) -> bool:
        when = kit.parse(text)
        if when is None:
            return False
        if when.tzinfo is None:
            when = when.replace(tzinfo=now.tzinfo)
        return when >= since

    eps = [e for e in ctx.episodes if recent(e.last_at)]
    found = list(ctx.findings)
    book = hub.store.notes()

    # 같은 레코드가 여러 호스트에서 났으면 영향도 칸에 그 수를 적습니다.
    spread: dict[str, set[str]] = {}
    for x in [*eps, *found]:
        spread.setdefault(x.record_id, set()).add(x.host)

    items = []
    for x in sorted([*eps, *found], key=lambda y: (kit.sev_rank(y.severity), y.record_id, y.host)):
        record = hub.by_id.get(x.record_id)
        sha = getattr(x, "sha", "") or ""
        here = hub.record_sha.get(x.record_id)
        still = ("unknown" if not sha else
                 "gone" if here is None else
                 "same" if here == sha else "changed")
        state, quiet_for = _state(x.last_at, now)
        rows = book.get(notes_box.key_of(x), [])
        people = notes_box.summary(rows)
        _, reopened = notes_box.current(rows, x.last_at)
        last_action = people["조치"][-1] if people["조치"] else None
        impacts = [i["내용"] for i in people["영향"] if i["내용"]]
        items.append({
            "key": f"{x.host}|{x.record_id}|{x.label}",
            "kind": "episode" if hasattr(x, "hits") else "finding",
            "record_id": x.record_id,
            "title": titles.get(x.record_id) or (record.title if record else None),
            "pack": getattr(x, "pack", "") or hub.pack_of.get(x.record_id, ""),
            "severity": x.severity,
            "verdict": getattr(x, "verdict", None),
            "host": x.host,
            "device": x.label or None,

            "원인": {
                "무엇": titles.get(x.record_id) or (record.title if record else None),
                "설명": (record.details if record else None),
                "무엇을_보고": _matched_on(record),
                "실제로_들어온_줄": getattr(x, "sample", None) or None,
            },
            "영향도": {
                "심각도": x.severity,
                "심각도가_뜻하는_것": kit.sev_label(x.severity),
                "이_호스트": x.host,
                "같은_레코드가_걸린_호스트_수": len(spread.get(x.record_id, ())),
                "처음": x.first_at,
                "마지막": x.last_at,
                "이어진_시간": _how_long(x.first_at, x.last_at),
                "건수": getattr(x, "hits", None),
                "지금": state,
                "조용해진_지": quiet_for,
                "종료_뒤_다시_남": reopened,
                "사업_영향": " / ".join(impacts) or None,
            },
            "조치_방법": {
                "레코드가_적어_둔_것": (record.workaround if record else None),
                "이것만_걸렸을_때": (record.alone if record else None),
            },
            "조치한_시각": {
                # 마지막 조치 한 건. 전부는 '사람이_적은_것.조치' 에 있습니다.
                "한_일": last_action["한_일"] if last_action else None,
                "시각": last_action["시각"] if last_action else None,
                "적은_사람": last_action["적은_사람"] if last_action else None,
            },
            "사람이_적은_것": people,
            "근거": {
                "판정_때_레코드": sha or None,
                "지금_레코드와": still,
                "판_수": getattr(x, "packs", 1),
                "원문": [r.url for r in (record.references if record else [])],
            },
        })

    return {
        "schema": SCHEMA,
        "뽑은_때": now.isoformat(timespec="seconds"),
        "기간": {"부터": since.isoformat(timespec="seconds"),
                 "까지": now.isoformat(timespec="seconds"), "일수": days},
        "대조한_것": {
            "레코드": hub.record_count,
            "팩": [p.name for p in hub.packs],
            "호스트": sorted({x.host for x in [*eps, *found]}),
        },
        "읽기_전에": LIMITS,
        "장애": items,
    }


def json_text(ctx: Ctx, *, days: int = 7) -> str:
    return json.dumps(as_json(ctx, days=days), ensure_ascii=False, indent=2)


def _block(label: str, text: str | None) -> list[str]:
    if not text:
        return [f"{label}: (없음)"]
    lines = [line.rstrip() for line in str(text).strip().splitlines()]
    return [f"{label}:"] + [f"  {line}" if line else "" for line in lines]


def as_markdown(ctx: Ctx, *, days: int = 7) -> str:
    """사람이 바로 손볼 수 있는 초안. 칸은 JSON 과 같습니다."""
    data = as_json(ctx, days=days)
    w = data["기간"]
    out = [
        f"# T2 장애 보고 원문 ({w['부터'][:16]} ~ {w['까지'][:16]})",
        "",
        f"레코드 {data['대조한_것']['레코드']}건과 대조했습니다. "
        f"호스트 {len(data['대조한_것']['호스트'])}대, 감지 {len(data['장애'])}건.",
        "",
        "## 이 글을 쓰기 전에",
        "",
    ]
    out += [f"- {line}" for line in data["읽기_전에"]]
    out.append("")

    if not data["장애"]:
        out += ["## 감지된 장애 없음", "",
                f"기간 안에 걸린 것이 없습니다. 레코드 {data['대조한_것']['레코드']}건과 대조한 결과입니다."]
        return "\n".join(out)

    for i, x in enumerate(data["장애"], 1):
        imp, cause = x["영향도"], x["원인"]
        out += [
            "---", "",
            f"## {i}. {x['title'] or x['record_id']}",
            "",
            f"`{x['record_id']}` · {kit.sev_label(x['severity'])} · {x['host']}"
            + (f" · {x['device']}" if x["device"] else ""),
            "",
            "### 1. 장애 원인", "",
        ]
        out += _block("무엇이 났나", cause["무엇"])
        out.append("")
        out += _block("왜 그렇게 봤나", "\n".join(cause["무엇을_보고"]) or None)
        out.append("")
        out += _block("들어온 줄", cause["실제로_들어온_줄"])
        out.append("")
        out += _block("레코드 설명", cause["설명"])
        out += ["", "### 2. 장애 영향도", "",
                f"- 심각도: {kit.sev_label(imp['심각도'])}",
                f"- 처음: {imp['처음']}",
                f"- 마지막: {imp['마지막']}",
                f"- 이어진 시간: {imp['이어진_시간'] or '모름'}",
                f"- 건수: {imp['건수'] if imp['건수'] is not None else '상태로 걸린 것이라 건수 없음'}",
                f"- 같은 문제가 걸린 호스트: {imp['같은_레코드가_걸린_호스트_수']}대",
                f"- 지금: {'진행중' if imp['지금'] == 'live' else ('마지막 발생 ' + imp['조용해진_지'] + ' 전') if imp['조용해진_지'] else '모름'}",
                f"- 사업 영향: {imp['사업_영향'] or ''}".rstrip(),
                "", "### 3. 조치 방법", ""]
        out += _block("레코드가 적어 둔 것", x["조치_방법"]["레코드가_적어_둔_것"])
        if x["조치_방법"]["이것만_걸렸을_때"]:
            out.append("")
            out += _block("이것만 걸렸을 때", x["조치_방법"]["이것만_걸렸을_때"])
        people = x["사람이_적은_것"]
        out += ["", "### 4. 조치한 시각", ""]
        if people["인지"]:
            out.append(f"- 확인: {people['인지']['시각']} · {people['인지']['누가']}")
        if people["조치"]:
            out += [f"- 조치: {a['시각']} · {a['적은_사람']} · {a['한_일']}" for a in people["조치"]]
        else:
            out += ["- 한 일:", "- 시각:", "- 적은 사람:"]
        if people["종료"]:
            close = people["종료"]
            out.append(f"- 종료: {close['시각']} · {close['누가']}" + (f" · {close['메모']}" if close["메모"] else ""))
            if imp.get("종료_뒤_다시_남"):
                out.append(f"- 종료 뒤에 다시 났습니다. 마지막 발생 {imp['마지막']}")
        if people["인지"] or people["조치"] or people["종료"]:
            out.append("- (사람이 적은 것)")
        out.append("")
        g = x["근거"]
        if g["원문"]:
            out += ["### 근거", ""] + [f"- {u}" for u in g["원문"]]
            if g["지금_레코드와"] == "changed":
                out.append("- 판정한 뒤에 이 레코드가 바뀌었습니다. 지금 문구로 그때를 설명하면 어긋납니다.")
            out.append("")
    return "\n".join(out)
