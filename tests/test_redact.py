"""바깥으로 보내기 전에 신원을 지웁니다.

`normalize` 와 목적이 반대입니다. 그건 **비교용**이라 뜻을 지켜야 하고(Xid 번호를
가리면 레코드가 안 걸립니다), 이건 **전송용**이라 신원을 지워야 합니다.

제일 위험한 건 **지운 척만 하는 도구**입니다. 그래서 "안 남는다"를 먼저 봅니다.
"""

from __future__ import annotations

from t2.models import Environment, MetricSample, Observation
from t2.redact import known_values, redact

LOG = """Nov 10 06:20 gpu-node-07 kernel: NVRM: Xid (PCI:0000:3b:00): 48, DBE
gpu-node-07 dcgm: GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee at 10.0.3.14
admin ops@whatap.io dumped /home/minseo/nvidia-bug-report.log mac 00:1b:44:11:3a:b7
"""


def test_a_known_name_never_survives() -> None:
    """제일 중요한 성질입니다. 하나라도 남으면 도구를 쓸 이유가 없습니다."""
    got = redact(LOG, known=["gpu-node-07"])
    assert "gpu-node-07" not in got.text


def test_shapes_never_survive() -> None:
    got = redact(LOG, known=[])
    for leaked in ("10.0.3.14", "ops@whatap.io", "00:1b:44:11:3a:b7", "minseo"):
        assert leaked not in got.text, f"{leaked} 가 남았습니다"


def test_the_same_value_gets_the_same_placeholder() -> None:
    """`<ID1>` 이 두 줄에 나오면 같은 호스트라는 뜻입니다.

    관계는 남기고 신원은 지웁니다. 매번 다른 이름을 주면 "같은 장비에서 두 번
    났다" 를 읽을 수 없습니다.
    """
    got = redact(LOG, known=["gpu-node-07"])
    assert got.text.count("<ID1>") == 2


def test_two_different_hosts_do_not_collapse_into_one() -> None:
    text = "a gpu-node-07 b gpu-node-11 c"
    got = redact(text, known=["gpu-node-07", "gpu-node-11"])
    assert "<ID1>" in got.text and "<ID2>" in got.text


def test_the_pci_address_stays() -> None:
    """어느 슬롯인지는 **신원이 아닙니다.**

    지우면 GPU 가 여덟 장 꽂힌 서버에서 어느 카드 이야기인지 알 수 없습니다.
    모양이 IPv6 와 닮아서 일부러 먼저 빼 둡니다.
    """
    got = redact(LOG, known=["gpu-node-07"])
    assert "0000:3b:00" in got.text


def test_the_meaning_stays() -> None:
    """Xid 번호와 오류 문구가 남아야 LLM 이 읽을 게 있습니다."""
    got = redact(LOG, known=["gpu-node-07"])
    assert "Xid" in got.text and "48," in got.text and "DBE" in got.text


def test_a_longer_name_goes_first() -> None:
    """짧은 것부터 지우면 긴 이름의 **일부만** 지워지고 나머지가 남습니다."""
    text = "gpu-node-7 and gpu-node-77 both"
    got = redact(text, known=sorted(["gpu-node-7", "gpu-node-77"], key=len, reverse=True))
    assert "gpu-node-7" not in got.text and "gpu-node-77" not in got.text


def test_ipv6_is_not_cut_in_half_by_ipv4() -> None:
    """`::ffff:10.0.0.1` 에서 IPv4 를 먼저 지우면 앞부분이 남습니다."""
    got = redact("peer ::ffff:10.0.0.1 down", known=[])
    assert "10.0.0.1" not in got.text


def test_it_says_what_it_removed() -> None:
    """보고가 없으면 보내기 전에 확인할 수가 없습니다."""
    got = redact(LOG, known=["gpu-node-07"])
    assert got.total > 0
    assert set(got.counts) >= {"KNOWN", "EMAIL", "IP4", "MAC"}


def test_the_environment_tells_us_its_own_names() -> None:
    """호스트명이 어떻게 생겼는지 **추측하지 않습니다.** 환경이 이미 말했습니다."""
    env = Environment(
        resource={"host.name": "gpu-node-07", "k8s.cluster.name": "inference-prod"},
        observations=[Observation(source="dmesg", text=LOG)],
        metrics=[
            MetricSample(
                source="dcgm",
                name="X",
                value=1,
                entity={"gpu": "3", "Hostname": "gpu-node-07", "UUID": "GPU-aaaa"},
            )
        ],
    )
    known = known_values(env)
    assert "gpu-node-07" in known and "inference-prod" in known
    # 카드 번호는 신원이 아닙니다. 지우면 어느 카드인지 알 수 없습니다.
    assert "3" not in known


def test_known_values_come_longest_first() -> None:
    env = Environment(resource={"a": "node-1", "b": "node-1-worker"})
    assert known_values(env)[0] == "node-1-worker"


def test_redacting_needs_no_network() -> None:
    """보내기 전 단계가 바깥을 부르면 말이 안 됩니다."""
    from pathlib import Path

    text = Path("src/t2/redact.py").read_text(encoding="utf-8")
    assert "urllib" not in text and "requests" not in text and "socket" not in text
