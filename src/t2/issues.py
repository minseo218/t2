"""GitHub 이슈에서 **기계가 뱉은 줄 하나**를 뽑아 초안을 만듭니다.

이슈 본문은 산문입니다. 산문을 레코드로 바꾸는 건 기계가 못 합니다 — 어느
문장이 증상이고 어느 문장이 조치인지 사람이 읽어야 압니다. 그래서 여기서는
**산문을 안 읽습니다.** 코드 블록 안에서 예외 줄 하나만 집어 옵니다.

    ```
    ...
    RuntimeError: CUDA error: the provided PTX was compiled with an
    unsupported toolchain.
    ```
            ↓
    시그니처 하나. 나머지 14,000 자는 안 봅니다.

**왜 예외 줄만인가.** 그 줄은 사람이 쓴 문장이 아니라 프로그램이 찍은
문자열입니다. 저작권이 걸리지 않고(docs/sources.md §2), 다음에 같은 장애가
나면 **글자 그대로 또 나옵니다.** 산문은 둘 다 아닙니다.

**받아온 건 전부 초안입니다.** 이슈는 한 사람이 자기 환경에서 겪은 것이지
검증된 사실이 아닙니다. 초안은 아무리 잘 맞아도 Possible 까지입니다 —
`t2 verify` 가 원본과 대조해서 통과해야 `verified` 가 됩니다.

**본문은 저장소에 안 담습니다.** 이슈 글은 작성자 것입니다(§2). 담는 건
기계가 뱉은 줄, 버전 범위, 원문 주소뿐이고, 제목도 **우리가 짓습니다** —
이슈 제목은 작성자가 쓴 문장이라 그대로 베끼지 않습니다.

**댓글은 안 봅니다**(§0-1-1). 본문만입니다.

여기도 판정 경로가 아닙니다. 네트워크는 수입할 때만 씁니다.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .models import Axis, IssueRecord, Reference, Severity, Signature, Status
from .normalize import normalize

API = "https://api.github.com/search/issues"
"""검색 API 를 씁니다. `/repos/…/issues` 는 **PR 을 같이 돌려줍니다** —
vllm 의 `label:bug` 100건 중 95건이 PR 이었습니다. `is:issue` 가 그걸 가릅니다."""

PER_PAGE = 100
MAX_PAGES = 10
"""검색 API 는 1,000건까지만 돌려줍니다. 그 너머는 `since` 로 좁힙니다."""

SOURCE = "GitHub issues"
"""`PRODUCES` 가 이 이름으로 철회를 셉니다.

레코드에는 **글자 그대로** 박습니다(`source="GitHub issues"`). 다른 어댑터와
같습니다 — CI 가 소스 파일에서 글자를 찾아 `PRODUCES` 와 대 보기 때문에,
상수로만 쓰면 "어떤 어댑터도 안 쓰는 이름" 으로 걸립니다."""

MIN_MESSAGE = 25
"""예외 메시지가 이보다 짧으면 안 받습니다. 짧으면 아무 데나 걸립니다."""

MAX_SIGNATURE = 200

_FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.S)
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_EXCEPTION = re.compile(r"\b([A-Z][A-Za-z_]*(?:Error|Exception))\s*:\s*(\S.*)$")
_DIGITS = re.compile(r"\d{2,}")

POINTERS = (
    "most recent call last",
    "See root cause above",
    "See stack trace",
    "for the root cause",
    "see above",
    "encountered an issue",
)
"""**다른 줄을 가리키는 줄**입니다. 그 자체로는 아무것도 말하지 않는데
글자는 흔해서, 시그니처로 쓰면 상관없는 장애에 붙습니다."""

GENERIC = (
    "object is not subscriptable",
    "object is not callable",
    "object is not iterable",
    "object has no attribute 'shape'",
    "Connection error",
    "Connection refused",
    "list index out of range",
    "division by zero",
    "unsupported operand type",
    "takes no arguments",
    "got an unexpected keyword argument",
    "positional argument",
    "is not defined",
    "No such file or directory",
    "Permission denied",
)
"""파이썬이 **어디서나** 찍는 말입니다. 이슈에 그렇게 적혀 있었다는 건
사실이지만, 시그니처로 쓰면 그 프로젝트의 아무 트레이스백에나 붙습니다.
초안이라 Known 은 안 되지만 Possible 은 됩니다 — 그게 오탐입니다.

**오탐 0건이 1순위**라서, 애매하면 안 받는 쪽으로 틉니다."""

FORMAT = re.compile(r"%[sdrfi]\b|\{\}|\{\d+\}")
"""형식 문자열입니다. 사람이 소스를 붙여 넣은 것이지 **출력이 아닙니다** —
로그에는 `%s` 자리에 값이 찍혀 나와서 영영 안 걸립니다."""

DROP = POINTERS + GENERIC


@dataclass(frozen=True)
class Issue:
    """이슈 하나에서 **우리가 쓰는 것만.** 본문은 안 들고 있습니다."""

    number: int
    url: str
    body: str
    labels: tuple[str, ...] = ()
    closed_at: str | None = None


def _token() -> str | None:
    return os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or None


def _get(url: str, timeout: int = 60) -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        # GitHub 는 User-Agent 가 없으면 403 을 돌려줍니다.
        "User-Agent": "t2-ingest",
    }
    if (token := _token()):
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as answer:  # noqa: S310
        return json.loads(answer.read())


def query(repo: str, *, labels=(), state: str = "closed", since: str | None = None) -> str:
    """검색어 한 줄. **`is:issue` 가 PR 을 가릅니다.**"""
    parts = [f"repo:{repo}", "is:issue"]
    if state in {"open", "closed"}:
        parts.append(f"state:{state}")
    parts += [f'label:"{one}"' for one in labels]
    if since:
        parts.append(f"created:>={since}")
    return " ".join(parts)


def fetch(repo: str, *, labels=(), state: str = "closed", since: str | None = None,
          most: int = 100, timeout: int = 60) -> list[Issue]:
    """이슈를 받습니다. **인증 없이도 돕니다** — 검색은 분당 10회입니다.

    `GITHUB_TOKEN` 이 있으면 씁니다(분당 30회). 배치는 토큰을 주는 쪽이 낫지만,
    없다고 안 도는 건 아닙니다.
    """
    out: list[Issue] = []
    search = query(repo, labels=labels, state=state, since=since)
    for page in range(1, MAX_PAGES + 1):
        if len(out) >= most:
            break
        url = f"{API}?" + urllib.parse.urlencode({
            "q": search, "per_page": PER_PAGE, "page": page, "sort": "created", "order": "desc",
        })
        try:
            body = _get(url, timeout)
        except urllib.error.HTTPError as why:
            if why.code in (403, 429) and page > 1:
                # 분당 한도입니다. **받은 데까지 씁니다** — 한 페이지 더 받으려고
                # 배치를 세워 두면 나머지 소스까지 같이 늦습니다.
                break
            raise
        items = body.get("items") or []
        if not items:
            break
        for raw in items:
            if raw.get("pull_request"):
                continue
            out.append(Issue(
                number=int(raw.get("number", 0)),
                url=str(raw.get("html_url") or ""),
                body=str(raw.get("body") or ""),
                labels=tuple(str(l.get("name", "")) for l in raw.get("labels") or []),
                closed_at=raw.get("closed_at"),
            ))
        if len(items) < PER_PAGE:
            break
        time.sleep(2)  # 검색 API 는 분당 한도가 짧습니다
    return out[:most]


def exceptions(body: str) -> list[str]:
    """본문의 코드 블록에서 예외 줄만. **산문은 안 봅니다.**

    예외 이름 앞은 통째로 버립니다. 로그 머리말(`(Worker_TP0 pid=3639) ERROR
    11-28 18:44:21 [multiproc_executor.py:1091]`)은 판마다 달라서, 남겨 두면
    그 줄은 그 사람의 그 실행에만 걸립니다.
    """
    out: list[str] = []
    for block in _FENCE.findall(body or ""):
        for raw in block.splitlines():
            found = _EXCEPTION.search(_ANSI.sub("", raw).rstrip())
            if not found:
                continue
            name, message = found.group(1), found.group(2).strip()
            if len(message) < MIN_MESSAGE:
                continue
            line = f"{name}: {message}"[:MAX_SIGNATURE]
            if any(skip.lower() in line.lower() for skip in DROP):
                continue
            if FORMAT.search(line):
                continue
            out.append(line)
    return out


def signature_of(body: str, masks: list | None = None, source: str = "pod_log",
                 drop: tuple[str, ...] = ()) -> str | None:
    """이슈 하나에서 시그니처 하나. 없으면 None.

    **마지막 예외를 씁니다.** 파이썬 트레이스백은 감싼 예외를 먼저 찍고 진짜
    원인을 마지막에 찍습니다. 첫 줄을 쓰면 감싼 쪽이 걸려서, 원인이 다른 장애
    여럿이 한 레코드로 뭉칩니다.

    **가린 뒤에도 숫자가 남아 있으면 버립니다.** 그 숫자는 그 사람의 환경이지
    장애가 아닙니다 — `tensor a (2048) must match tensor b (16)` 은 다음에
    2048 도 16 도 아닙니다.
    """
    found = [one for one in exceptions(body)
             if not any(skip.lower() in one.lower() for skip in drop)]
    if not found:
        return None
    line = found[-1]
    if masks:
        line = normalize(line, masks, source)
    if _DIGITS.search(line):
        return None
    return line


TITLE_WIDTH = 90


def title_of(repo: str, number: int, signature: str) -> str:
    """제목은 **우리가 짓습니다.** 이슈 제목은 작성자가 쓴 문장입니다(§2).

    대신 기계가 뱉은 줄을 줄여 씁니다. 예외 이름만 적으면 `RuntimeError` 가
    열 건이 되어서, 화면에서 어느 게 무엇인지 안 보입니다.
    """
    short = signature if len(signature) <= TITLE_WIDTH else signature[:TITLE_WIDTH].rstrip() + "…"
    return f"{repo.split('/')[-1]} #{number} {short}"


def to_records(found: list[Issue], *, repo: str, prefix: str, source: str = "pod_log",
               masks: list | None = None, severity: Severity = Severity.MEDIUM,
               drop: tuple[str, ...] = ()) -> list[IssueRecord]:
    """이슈 목록을 초안 레코드로. **뽑을 게 없는 이슈는 그냥 건너뜁니다.**

    27%쯤 걸립니다(vllm 100건 기준). 나머지는 코드 블록이 없거나, 예외 줄이
    아니거나, 가린 뒤에도 숫자가 남은 것입니다. 억지로 올리지 않습니다 —
    안 걸리는 레코드 73건보다 걸리는 27건이 낫습니다.
    """
    records: list[IssueRecord] = []
    seen: set[str] = set()
    for one in found:
        line = signature_of(one.body, masks, source, drop=drop)
        if line is None or line in seen:
            # 같은 줄이 여러 이슈에 나오면 **먼저 난 것 하나만** 둡니다.
            # 레코드가 둘이면 한 장애에 조치가 둘로 보입니다.
            continue
        seen.add(line)
        records.append(IssueRecord(
            id=f"{prefix}-{one.number}",
            title=title_of(repo, one.number, line),
            # **이슈는 검증이 아닙니다.** 한 사람이 자기 환경에서 겪은 것입니다.
            status=Status.DRAFT,
            severity=severity,
            decided_by=(Axis.SIGNATURE,),
            signatures=[Signature(source=source, pattern=line)],
            details=(
                f"{repo} 에 올라온 이슈에서 받은 초안입니다. "
                "원문 주소는 참조에 있습니다. 조치는 아직 안 적혀 있습니다."
            ),
            references=[Reference(url=one.url, type="REPORT")],
            source="GitHub issues",
            # 글을 안 담았으니 조건도 안 답니다. 담은 건 기계가 뱉은 줄과
            # 주소뿐이고, 사실에는 저작권이 없습니다(docs/sources.md §2).
            license=None,
            modified=one.closed_at,
        ))
    return records


from .claims import Claim  # noqa: E402

CLAIMS = (
    Claim(
        what="GitHub 검색 API",
        url="https://api.github.com/search/issues?q=repo:vllm-project/vllm+is:issue&per_page=1",
        probe='"total_count"',
        why="이슈를 여기서 받습니다. 모양이 바뀌면 초안이 0건이 됩니다",
    ),
)
