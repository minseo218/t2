"""처리 기록. **사람이 적는 칸**입니다.

T2 는 장애가 났다는 것과 언제부터 언제까지 줄이 왔는지만 압니다. 누가 언제 봤는지,
무엇을 했는지, 사업에 얼마나 번졌는지, 끝났다고 누가 판단했는지는 모릅니다.
보고서가 늘 묻는 자리인데 비워서 내보내고 있었습니다(source.py).

그 자리를 사람에게 받습니다. 화면의 창에서 적거나, 다른 도구가 JSON 으로 넣습니다.
받은 것은 **사람이 적은 것** 으로 표시해서 내보냅니다. T2 가 확인한 사실과 섞지
않습니다. 고치지 않고 쌓기만 합니다. 잘못 적었으면 새 줄로 다시 적습니다.
"""

from __future__ import annotations

from contextvars import ContextVar
from datetime import datetime
from html import escape

from . import kit

KINDS = {
    "ack": "확인",
    "action": "조치",
    "impact": "영향",
    "closed": "종료",
}
"""적을 수 있는 것. 키는 밖(JSON)에서 쓰고 값은 화면에 씁니다."""

PAGE: ContextVar[tuple[dict[str, list[dict]], str, str] | None] = ContextVar("t2_notes", default=None)
"""(키별 기록, 담당자 이름, 돌아올 주소). 감지 화면을 그리는 동안만 섭니다.
`kit.CLOCK` 과 같은 방식입니다. 창 하나 그리는 데까지 인자를 줄줄이 넘기지 않습니다."""

MAX_TEXT = 500
MAX_WHO = 40
MAX_KEY = 300


def key_of(x) -> str:
    """장애 하나를 가리키는 글. report.json 의 `key` 와 같습니다."""
    return f"{x.host}|{x.record_id}|{x.label}"


def when_ok(text: str | None) -> str | None:
    """사람이 준 시각을 ISO 로. 못 읽으면 None."""
    if not text:
        return None
    raw = text.strip()
    try:
        when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.astimezone()  # 화면의 datetime-local 은 서버 시각대로 봅니다
    return when.isoformat(timespec="seconds")


def check(key: str, kind: str, text: str, who: str) -> str | None:
    """받을 수 없는 이유. 받을 수 있으면 None."""
    if not key or len(key) > MAX_KEY or key.count("|") < 2:
        return "어느 장애인지(key)가 없습니다"
    if kind not in KINDS:
        return f"kind 는 {', '.join(KINDS)} 중 하나입니다"
    if not who:
        return "적은 사람(who)이 있어야 합니다"
    if kind in {"action", "impact"} and not text:
        return "무엇을 했는지(text)가 없습니다" if kind == "action" else "영향(text)이 없습니다"
    return None


def summary(rows: list[dict]) -> dict:
    """report.json 의 사람 칸 세 개."""
    def pick(kind: str) -> list[dict]:
        return [{"한_일" if kind == "action" else "내용": r["text"] or None,
                 "시각": r["at"], "적은_사람": r["who"], "적은_때": r["written"]}
                for r in rows if r["kind"] == kind]

    acks = [r for r in rows if r["kind"] == "ack"]
    closes = [r for r in rows if r["kind"] == "closed"]
    return {
        "인지": ({"시각": acks[0]["at"], "누가": acks[0]["who"], "적은_때": acks[0]["written"]}
                if acks else None),
        "조치": pick("action"),
        "영향": pick("impact"),
        "종료": ({"시각": closes[-1]["at"], "누가": closes[-1]["who"], "메모": closes[-1]["text"] or None}
                if closes else None),
    }


def current(rows: list[dict], last_at: str | None) -> tuple[list[dict], bool]:
    """지금 일에 해당하는 기록, 그리고 사람이 `종료` 를 적은 뒤에 다시 났는지.

    처리 기록은 그때그때의 발생이 아니라 장애 키(호스트 · 레코드 · 장치)에 붙습니다.
    같은 장치에서 같은 일이 다시 나면 같은 키로 들어옵니다. 종료 기록만 보고
    `종료` 로 그리면 재발을 놓칩니다. 그래서 마지막 종료보다 뒤에 줄이 왔으면
    그 종료는 지난 일로 두고, 그 뒤에 적은 것만 지금 일로 봅니다.
    시각을 못 읽으면 종료를 그대로 둡니다.
    """
    last = max((i for i, r in enumerate(rows) if r["kind"] == "closed"), default=None)
    if last is None:
        return rows, False
    closed_at, seen = _aware(rows[last]["at"]), _aware(last_at)
    if closed_at is None or seen is None or seen <= closed_at:
        return rows, False
    return rows[last + 1:], True


def _aware(text: str | None) -> datetime | None:
    when = kit.parse(text)
    if when is not None and when.tzinfo is None:
        when = when.astimezone()  # 시각대 없는 글은 서버 시각대로 봅니다 (when_ok 와 같은 선)
    return when


def box(key: str, rows: list[dict], *, first_at: str, state: tuple[str, str],
        who: str = "", back: str = "detect", last_at: str | None = None, again: str = "종료 뒤 재발") -> str:
    """창 안의 처리 기록. 흐름 한 줄 + 적는 칸.

    `again` 은 종료를 적은 뒤에 다시 났을 때 현재 줄에 붙일 말입니다.
    상태로 걸린 것(Finding)은 사라지지 않고 이어진 것이라 '종료 뒤 지속' 으로 받습니다.
    """
    cls, text = state
    now_rows, reopened = current(rows, last_at)
    steps = [
        ("감지", _stamp(first_at), "T2", ""),
    ]
    for r in rows:
        label = KINDS.get(r["kind"], r["kind"])
        steps.append((label, _stamp(r["at"]), r["who"], r["text"]))
    items = "".join(
        f'<li><b>{escape(label)}</b><span class="when">{escape(at)}</span>'
        f'<span class="sub">{escape(by)}</span>'
        + (f'<span class="memo">{escape(body)}</span>' if body else "")
        + "</li>"
        for label, at, by, body in steps
    )
    now = f'<span class="{cls}">{escape(text)}</span>'
    if reopened:
        now += f' <span class="tag flag">{escape(again)}</span>'
    elif any(r["kind"] == "closed" for r in rows):
        now += ' <span class="sub">· 종료 기록 있음</span>'
    items += f"<li><b>현재</b>{now}</li>"

    pick = _next(now_rows)
    options = "".join(
        f'<option value="{k}"{" selected" if k == pick else ""}>{v}</option>' for k, v in KINDS.items()
    )
    form = (
        f'<form class="note-form" method="post" action="note">'
        f'<input type="hidden" name="key" value="{escape(key)}">'
        f'<input type="hidden" name="back" value="{escape(back)}">'
        f'<select name="kind" aria-label="종류">{options}</select>'
        f'<input name="text" maxlength="{MAX_TEXT}" placeholder="한 일 · 영향 · 메모" aria-label="내용">'
        f'<input name="who" maxlength="{MAX_WHO}" value="{escape(who)}" placeholder="이름" aria-label="이름" required>'
        '<input name="at" type="datetime-local" aria-label="시각 (비우면 지금)">'
        '<button type="submit">기록</button>'
        "</form>"
    )
    return f'<div class="why-box notes"><h4>처리 기록</h4><ol class="flow">{items}</ol>{form}</div>'


def _next(rows: list[dict]) -> str:
    """다음에 적을 것으로 미리 고를 종류. 확인 전이면 확인, 그다음은 조치."""
    kinds = {r["kind"] for r in rows}
    if "ack" not in kinds:
        return "ack"
    if "action" not in kinds:
        return "action"
    return "closed"


def _stamp(text: str | None) -> str:
    when = kit.parse(text)
    if when is None:
        return text or ""
    return when.astimezone().strftime("%m-%d %H:%M")


CSS = """
.notes .flow { list-style: none; margin: 0 0 .6rem; padding: 0; display: grid; gap: .25rem; }
.notes .flow li { display: flex; gap: .6rem; align-items: baseline; flex-wrap: wrap; font-size: .86rem; }
.notes .flow b { min-width: 2.6rem; }
.notes .flow .memo { flex-basis: 100%; padding-left: 3.2rem; color: var(--ink, inherit); }  /* .note 는 kit 의 각주 칸(위 선·여백)과 겹칩니다 */
.note-form { display: flex; gap: .4rem; flex-wrap: wrap; }
.note-form input[name=text] { flex: 1 1 14rem; }
.note-form input[name=who] { width: 7rem; }
.note-form select, .note-form input, .note-form button { font: inherit; font-size: .84rem; padding: .25rem .4rem; }
"""
