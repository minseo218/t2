"""GitHub 이슈 어댑터 — 지켜야 하는 선들.

이슈는 산문입니다. 산문을 레코드로 바꾸는 건 기계가 못 합니다. 그래서 여기서
못 박는 것은 "얼마나 많이 뽑느냐"가 아니라 **무엇을 안 뽑느냐**입니다.

1. 코드 블록 **밖**은 안 봅니다. 산문은 사람이 쓴 문장입니다.
2. 본문·제목을 **안 베낍니다**(docs/sources.md §2). 담는 건 기계가 뱉은 줄과 주소뿐.
3. 받아온 건 **전부 초안**입니다. 이슈는 한 사람이 자기 환경에서 겪은 것입니다.
4. **어디서나 나오는 말은 안 받습니다.** 초안도 Possible 은 되고, 그게 오탐입니다.
5. 가린 뒤에도 숫자가 남으면 **버립니다.** 그 숫자는 환경이지 장애가 아닙니다.
6. PR 은 이슈가 아닙니다.
"""

from __future__ import annotations

import pytest

from t2 import issues
from t2.loader import load_masks
from t2.models import Status
from pathlib import Path

PACKS = Path(__file__).resolve().parent.parent / "packs"

GOOD = "RuntimeError: CUDA error: the provided PTX was compiled with an unsupported toolchain."


def body(*lines: str, fenced: bool = True) -> str:
    inside = "\n".join(lines)
    return f"```\n{inside}\n```" if inside else ""


def issue(text: str, number: int = 1) -> issues.Issue:
    return issues.Issue(number=number, url=f"https://github.com/o/r/issues/{number}", body=text)


# ── 무엇을 보나 ─────────────────────────────────────────────────────────


def test_only_code_blocks_are_read():
    """산문은 사람이 쓴 문장입니다. 안 봅니다."""
    assert issues.exceptions(f"저는 이렇게 됐습니다. {GOOD} 라고 나옵니다.") == []
    assert issues.exceptions(body(GOOD)) == [GOOD]


def test_the_log_prefix_is_cut_off():
    """머리말은 그 사람의 그 실행입니다. 남기면 그 줄은 영영 안 걸립니다."""
    noisy = f"(Worker_TP0_EP0 pid=3639) ERROR 11-28 18:44:21 [multiproc_executor.py:1091] {GOOD}"
    assert issues.exceptions(body(noisy)) == [GOOD]


def test_the_last_exception_wins():
    """감싼 예외가 먼저, 진짜 원인이 마지막에 찍힙니다."""
    wrapped = "ValueError: wrapper around the real problem below"
    text = body(wrapped, GOOD)
    assert issues.signature_of(text) == GOOD


def test_a_short_message_is_not_a_signature():
    assert issues.exceptions(body("ValueError: nope")) == []


# ── 무엇을 안 뽑나 ──────────────────────────────────────────────────────


@pytest.mark.parametrize("line", [
    "TypeError: 'NoneType' object is not subscriptable",
    "IndexError: list index out of range  (어딘가에서 났습니다)",
    "RuntimeError: Engine core failed. See root cause above for details",
    "ConnectionError: Connection refused by the upstream server",
])
def test_what_happens_everywhere_is_not_a_signature(line):
    """초안도 Possible 은 됩니다. 그게 오탐입니다 — 애매하면 안 받습니다."""
    assert issues.exceptions(body(line)) == []


def test_a_format_string_is_source_not_output():
    """로그에는 %s 자리에 값이 찍혀 나옵니다. 그대로 두면 영영 안 걸립니다."""
    assert issues.exceptions(body("RuntimeError: ('Cubin not found at %s', 'x')")) == []
    assert issues.exceptions(body("ValueError: could not open {} for writing now")) == []


def test_numbers_that_survive_masking_are_dropped():
    """2048 도 16 도 다음에는 다른 숫자입니다."""
    line = "RuntimeError: The size of tensor a (2048) must match tensor b (16) here"
    assert issues.exceptions(body(line)) == [line]   # 줄로는 보입니다
    assert issues.signature_of(body(line)) is None   # 시그니처로는 안 씁니다


def test_a_pack_can_name_its_own_wrappers():
    """어느 말이 그 프로젝트의 겉포장인지는 그 프로젝트를 아는 쪽이 압니다."""
    line = "RuntimeError: Worker failed with error 'something specific happened'"
    assert issues.signature_of(body(line)) == line
    assert issues.signature_of(body(line), drop=("Worker failed with error",)) is None


# ── 무엇을 담나 ─────────────────────────────────────────────────────────


def test_everything_from_an_issue_is_a_draft():
    """이슈는 한 사람이 자기 환경에서 겪은 것이지 검증이 아닙니다."""
    made = issues.to_records([issue(body(GOOD))], repo="o/r", prefix="X-GH")
    assert [r.status for r in made] == [Status.DRAFT]


def test_the_prose_is_not_copied():
    """본문도 제목도 작성자 것입니다(docs/sources.md §2)."""
    prose = "This is my own sentence describing the bug in detail."
    made = issues.to_records([issue(f"{prose}\n\n{body(GOOD)}")], repo="o/r", prefix="X-GH")
    one = made[0]
    assert prose not in one.title
    assert prose not in (one.details or "")
    assert prose not in str(one.vendor)
    # 담은 건 기계가 뱉은 줄과 주소뿐이라 조건이 안 붙습니다.
    assert one.license is None
    assert [r.url for r in one.references] == ["https://github.com/o/r/issues/1"]


def test_the_title_says_which_error():
    """예외 이름만 적으면 RuntimeError 가 열 건이 됩니다."""
    one = issues.to_records([issue(body(GOOD), 42)], repo="o/r", prefix="X-GH")[0]
    assert "#42" in one.title
    assert "CUDA error" in one.title


def test_one_record_per_distinct_line():
    """같은 줄이 이슈 둘에 나오면 레코드가 둘이면 안 됩니다."""
    made = issues.to_records(
        [issue(body(GOOD), 1), issue(body(GOOD), 2)], repo="o/r", prefix="X-GH"
    )
    assert len(made) == 1


def test_an_issue_with_nothing_usable_is_skipped():
    assert issues.to_records([issue("그냥 글만 있습니다")], repo="o/r", prefix="X-GH") == []


def test_masks_are_applied_before_the_number_check():
    """팩이 가려 주면 살아남습니다. 그래서 마스크를 여기서 겁니다."""
    masks = load_masks(PACKS / "linux")
    line = "RuntimeError: failed on device nvme0n1 while draining the queue"
    got = issues.signature_of(body(line), masks, "dmesg")
    assert got is not None
    assert "nvme0n1" not in got


# ── 받는 쪽 ─────────────────────────────────────────────────────────────


def test_the_query_asks_for_issues_not_pull_requests():
    """`/repos/…/issues` 는 PR 을 같이 돌려줍니다. vllm 은 100건 중 95건이 PR 이었습니다."""
    q = issues.query("vllm-project/vllm", labels=["bug"], state="closed", since="2025-01-01")
    assert "is:issue" in q
    assert "repo:vllm-project/vllm" in q
    assert 'label:"bug"' in q
    assert "state:closed" in q
    assert "created:>=2025-01-01" in q


def test_pull_requests_are_dropped_even_if_they_come_back(monkeypatch):
    pages = [{"items": [
        {"number": 1, "html_url": "u1", "body": body(GOOD), "pull_request": {"url": "p"}},
        {"number": 2, "html_url": "u2", "body": body(GOOD)},
    ]}]
    monkeypatch.setattr(issues, "_get", lambda url, timeout=60: pages.pop(0))
    got = issues.fetch("o/r", most=10)
    assert [one.number for one in got] == [2]


def test_a_rate_limit_keeps_what_was_already_taken(monkeypatch):
    """한 페이지 더 받으려고 배치를 세워 두면 나머지 소스까지 같이 늦습니다."""
    import urllib.error

    calls = {"n": 0}

    def flaky(url, timeout=60):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"items": [
                {"number": n, "html_url": f"u{n}", "body": body(GOOD)}
                for n in range(issues.PER_PAGE)
            ]}
        raise urllib.error.HTTPError(url, 403, "rate limit", None, None)

    monkeypatch.setattr(issues, "_get", flaky)
    monkeypatch.setattr(issues.time, "sleep", lambda *_: None)
    got = issues.fetch("o/r", most=500)
    assert len(got) == issues.PER_PAGE


def test_the_adapter_is_registered():
    """이름이 어긋나면 배치가 엉뚱한 레코드를 철회합니다."""
    from t2.ingest import PRODUCES

    assert PRODUCES["github_issues"] == issues.SOURCE
