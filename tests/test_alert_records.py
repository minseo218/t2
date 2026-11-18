"""Prometheus 경보에서 만든 Kubernetes 레코드(K8S-2xxx/3xxx)를 검사합니다."""

from __future__ import annotations

from pathlib import Path

from t2.judge import judge
from t2.loader import load_packs
from t2.models import Axis, Environment, Observation, Status, Verdict
from t2.normalize import normalize

ROOT = Path(__file__).resolve().parents[1]
RECORDS, MASKS, _ = load_packs(ROOT / "packs")
ALERTS = [
    r for r in RECORDS
    if r.id.startswith("K8S-") and any(s.source == "alertmanager" for s in r.signatures)
]


def _line(name: str) -> str:
    # amtool -o extended 한 줄의 모양
    return f'{name}  alertname="{name}" namespace="inference" severity="warning"  summary=...  2026-11-08 09:00:00 KST'


def test_alert_records_look_right() -> None:
    assert len(ALERTS) >= 60
    for r in ALERTS:
        # main은 verified 시그니처를 Known으로 판정합니다. 경보 이름만으로 원인을
        # 확정하지 않도록 alert 후보는 draft여야 합니다.
        assert r.status is Status.DRAFT
        assert r.decided_by == (Axis.SIGNATURE,)
        (sig,) = r.signatures
        assert sig.source == "alertmanager"
        assert sig.pattern == f'alertname="{r.aliases[0]}"'
        assert r.id[:5] in ("K8S-2", "K8S-3"), r.id


def test_each_alert_hits_only_its_own_record() -> None:
    for r in ALERTS:
        text = normalize(_line(r.aliases[0]), MASKS)
        hits = {x.id for x in ALERTS if x.signatures[0].pattern in text}
        assert hits == {r.id}, (r.id, hits)


def test_firing_alert_is_possible_until_required_evidence_is_collected() -> None:
    env = Environment(observations=[Observation(source="alertmanager", text=_line("KubeletDown"))])
    result = judge(RECORDS, env, MASKS)
    assert result.verdict is Verdict.POSSIBLE
    kubelet_down = next(r.id for r in ALERTS if r.aliases == ["KubeletDown"])
    assert [e.record_id for e in result.evidence] == [kubelet_down]
