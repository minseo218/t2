"""**화면끼리 말이 맞아야 합니다.**

새벽에 두 화면을 나란히 열었을 때 같은 말이 다른 숫자를 가리키거나, 한쪽이
"정상" 이라는데 다른 쪽이 "16건 누락" 이라고 하면, 그 순간부터 아무도 이
화면을 안 믿습니다. 틀린 쪽을 고르느라 시간을 씁니다.

여기서 못 박는 것은 셋입니다.

1. "감지" 숫자는 어디서든 **무엇을 센 것인지** 같이 적는다.
2. 오다가 멎은 로그 소스는 **호스트 줄에서** 보인다.
3. 첫 화면과 감지 화면은 **같은 규칙으로** 묶는다.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from t2.server.watch import LOG_QUIET, Host, Line

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def iso(ago: timedelta) -> str:
    return (NOW - ago).strftime("%Y-%m-%dT%H:%M:%SZ")


def line(source: str, ago: timedelta) -> Line:
    return Line(host="node-7", source=source, first_at=iso(timedelta(days=9)),
                last_at=iso(ago), lines=100, hits=3)


# ── 오다가 멎은 소스 ────────────────────────────────────────


def test_a_source_that_stopped_is_found():
    h = Host(name="node-7", standing_at=None, standing="ok",
             lines=[line("dmesg", timedelta(minutes=20)), line("k8s-events", timedelta(days=3))])
    assert [x.source for x in h.quiet_logs(NOW)] == ["k8s-events"]


def test_a_fresh_source_does_not_hide_a_stopped_one():
    """제일 최근 소스만 보고 "마지막 수신 20분 전" 이라고 쓰면 사흘째 안
    오는 소스가 그 뒤에 숨습니다."""
    h = Host(name="node-7", standing_at=None, standing="ok",
             lines=[line("dmesg", timedelta(minutes=1)), line("k8s-events", timedelta(days=5))])
    assert h.quiet_logs(NOW)


def test_quiet_for_a_while_is_not_stopped():
    """dmesg 는 조용한 게 정상입니다. 몇 시간 비는 걸로 놀라면 안 됩니다."""
    h = Host(name="node-7", standing_at=None, standing="ok",
             lines=[line("dmesg", LOG_QUIET - timedelta(minutes=1))])
    assert h.quiet_logs(NOW) == []


def test_the_oldest_comes_first():
    h = Host(name="node-7", standing_at=None, standing="ok",
             lines=[line("a", timedelta(days=2)), line("b", timedelta(days=6))])
    assert [x.source for x in h.quiet_logs(NOW)] == ["b", "a"]


def test_the_host_row_says_it(tmp_path):
    from t2.server.web.collect import quiet_tag

    class Ctx:
        now = NOW

    h = Host(name="node-7", standing_at=None, standing="ok",
             lines=[line("dmesg", timedelta(minutes=20)), line("k8s-events", timedelta(days=3))])
    tag = quiet_tag(Ctx(), h)
    assert "끊김 1" in tag
    assert "k8s-events" in tag


def test_nothing_said_when_everything_is_coming():
    from t2.server.web.collect import quiet_tag

    class Ctx:
        now = NOW

    h = Host(name="node-7", standing_at=None, standing="ok",
             lines=[line("dmesg", timedelta(minutes=20))])
    assert quiet_tag(Ctx(), h) == ""


# ── 감지 숫자 ───────────────────────────────────────────────


def test_the_badge_says_what_it_counted():
    from t2.server.web.kit import Nav, shell

    text = shell(active="home", title="요약", lede="", body="",
                 now=NOW, nav=Nav(detect_hot=19, detect_all=34))
    assert "심각·높음 19건 · 전체 34건" in text


def test_the_badge_with_nothing_urgent_still_says_so():
    from t2.server.web.kit import Nav, shell

    text = shell(active="home", title="요약", lede="", body="",
                 now=NOW, nav=Nav(detect_hot=0, detect_all=7))
    assert "전체 7건" in text


def test_the_report_names_its_period():
    """다른 화면의 "감지" 는 지금까지 전부입니다. 보고서 숫자는 고른 기간
    안의 것이라, 이름이 같으면 둘 중 하나가 틀려 보입니다."""
    from pathlib import Path

    text = Path("src/t2/server/web/report.py").read_text()
    assert 'kit.tile("이 기간 감지"' in text


# ── 첫 화면도 같은 규칙으로 묶습니다 ────────────────────────


def test_the_summary_groups_like_the_detect_screen(tmp_path):
    from t2.server.store import Episode
    from t2.server.web.detect import bursts

    def ep(rid, minutes, sev="medium"):
        when = NOW - timedelta(minutes=minutes)
        at = when.strftime("%Y-%m-%dT%H:%M:%SZ")
        return Episode(host="node-7", record_id=rid, entity={}, first_at=at, last_at=at,
                       hits=1, severity=sev, sample="x")

    # 한 줄기 네 건과, 한참 뒤에 따로 난 한 건
    storm = [ep("LNX-0016", 300), ep("LNX-0009", 298, "critical"),
             ep("LNX-0029", 297, "high"), ep("K8S-4018", 290)]
    alone = [ep("LNX-0001", 10)]
    assert len(bursts(storm + alone, [])) == 2
