"""미분류(Unknown) 장애 수집 거름망과 AI 팩 초안 생성 파이프라인.

판정 엔진(`judge.py`)은 건드리지 않습니다. 판정은 여전히 규칙만 쓰고 LLM 을
부르지 않습니다(`tests/test_judge_has_no_llm.py`).

이 모듈이 맡는 자리는 **판정 바깥의 두 단계**입니다.

  1. **1차 거름망 (`is_trouble`)** — 어떤 레코드 시그니처에도 걸리지 않은 줄 중
     정상 로그 99% 는 즉시 버리고, 소스 고유 등급(`k8s-events` 의 `type="Warning"`,
     OTLP `ERROR` 이상, Alertmanager 동반 ±5분)과 확실한 장애 토큰이 있는 줄만
     `UNK-<8자리>` 미분류 묶음으로 남깁니다.
  2. **팩 초안 제작 (`generate_drafts`)** — 쌓인 미분류 묶음에서 신원을 가린 뒤(`redact`),
     시그니처 후보가 들어 있는 `status: draft` 레코드 YAML 과 AI 프롬프트 번들을
     만들고, 설정된 경우 외부 AI API(표준 라이브러리 `urllib` 호출)로 제목·설명·조치
     초안을 채웁니다. AI 가 만든 결과도 무조건 `status: draft` 로 고정되어 사람·원문
     검증(`t2 verify`) 없이는 절대 `Known` 이 되지 않습니다.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import yaml

from .loader import load_masks, record_from
from .models import Mask
from .normalize import normalize
from .redact import redact

UNKNOWN_PREFIX = "UNK-"
UNKNOWN_SEVERITY = "unrated"

ALERT_BONUS_SECONDS = 300.0
"""Alertmanager 경보가 울린 호스트에서 전후 5분(300초) 안에 찍힌 경고성 미매칭 줄은 살립니다."""

# OTel severityNumber: 13~16 WARN, 17~20 ERROR, 21~24 FATAL
OTEL_WARN_MIN = 13
OTEL_ERROR_MIN = 17

_ERROR_LEVELS = frozenset({
    "ERROR", "ERR", "CRITICAL", "CRIT", "FATAL", "ALERT", "EMERG", "EMERGENCY", "PANIC",
})
_WARN_LEVELS = frozenset({"WARN", "WARNING"})

# error=0, errors: 0, failed=0, 0 errors, no error 같은 정상 상태 보고를 먼저 지웁니다.
_ZERO_COUNTER = re.compile(
    r"\b(?:errors?|failed|failures?|faults?|dropped)\s*[:=]\s*0\b"
    r"|\b(?:0|no|without)\s+(?:errors?|failures?|faults?)\b",
    re.IGNORECASE,
)

# 확실한 장애 신호 토큰 (단어 경계 기준)
_HARD_TROUBLE = re.compile(
    r"\b("
    r"panic|fatal|segfault|oom-killer|out of memory|call trace|oops"
    r"|uncorrectable|unrecoverable|corrupt(?:ed|ion)?|timed out|hung_task"
    r"|rejected|bug|deadlock|aborted"
    r")\b"
    r"|(?-i:Traceback \(most recent call last\))"
    r"|(?-i:\b[A-Z][A-Za-z0-9_]*(?:Error|Exception):)"
    r"|\b(?:error|failed|failure)\s*:"
    r"|\b(?:failed to|unable to|cannot|can't|could not)\s+[a-z]"
    r"|apparmor=\"DENIED\"",
    re.IGNORECASE,
)

# Alert 동반 보너스 시간 창(±5분) 안에서 추가로 통과시킬 보조 이상 신호
_BONUS_TROUBLE = re.compile(
    r"\b(warn(?:ing)?|denied|throttl\w*|evict\w*|drop(?:ped|ping)|backoff|back-off|retry|timeout|refused|unreachable)\b",
    re.IGNORECASE,
)

_K8S_EVENT_RE = re.compile(
    r'^(?P<ns>[^/\s]+)/(?P<kind>[^/\s]+)/(?P<name>\S+)\s+type="(?P<type>[^"]+)"\s+reason="(?P<reason>[^"]+)"\s+message="(?P<message>.*)"\s*$'
)

_KUBE_GPU_SOURCES = frozenset({
    "nvidia-device-plugin-logs",
    "gpu-operator-device-plugin-logs",
    "gpu-operator-validator-logs",
    "gpu-operator-logs",
    "nvidia-dra-driver-logs",
    "hami-scheduler-logs",
})

_AMBIGUOUS_K8S_REASONS = frozenset({
    "Failed", "BackOff", "Unhealthy", "FailedMount", "FailedSync", "UnexpectedAdmissionError",
})


def is_trouble(
    source: str,
    line: str,
    *,
    severity_number: int = 0,
    severity_text: str = "",
    alert_nearby: bool = False,
) -> bool:
    """1차 거름망. 팩에 안 걸린 줄 중 미분류 장애로 남길 만한 줄인지 판별합니다."""
    text = (line or "").strip()
    if not text:
        return False

    # 1) K8s Event: 쿠버네티스가 직접 가른 type 등급을 최우선으로 씁니다.
    if source == "k8s-events":
        if 'type="Normal"' in text:
            return False
        if 'type="Warning"' in text:
            return True

    # 2) Alertmanager: 해소 전용 줄이 아닌 경보 줄은 그 자체로 이상 신호입니다.
    if source == "alertmanager":
        if "alertname=" in text and 'status="resolved"' not in text:
            return True

    # 3) OTLP / 수집기 고유 심각도 등급 (ERROR 이상 즉시 통과)
    lvl = (severity_text or "").strip().upper()
    if severity_number >= OTEL_ERROR_MIN or lvl in _ERROR_LEVELS:
        return True

    cleaned = _ZERO_COUNTER.sub(" ", text)
    if _HARD_TROUBLE.search(cleaned):
        return True

    # 4) Alert 동반 보너스: 전후 5분 안에 경보가 울린 호스트의 경고성 로그
    if alert_nearby:
        if severity_number >= OTEL_WARN_MIN or lvl in _WARN_LEVELS:
            return True
        if _BONUS_TROUBLE.search(cleaned):
            return True

    return False


def infer_pack(source: str, line: str = "") -> str:
    """미분류 줄이 어느 팩 영역에 가까운지 고릅니다."""
    if source in _KUBE_GPU_SOURCES:
        return "kube-gpu"
    if source == "k8s-events":
        low = line.lower()
        if any(k in low for k in ("nvidia.com/", "gpu-operator", "dra-driver", "mig", "nvml")):
            return "kube-gpu"
        return "kubernetes"
    if source == "alertmanager":
        return "kubernetes"
    if source == "pod_log":
        return "vllm"
    if source in {"nvidia-smi", "dcgm"}:
        return "nvidia-gpu"
    if source in {"dmesg", "journal", "systemd"}:
        low = line.lower()
        if any(k in low for k in ("nvrm", "xid", "sxid", "nvidia", "nvlink")):
            return "nvidia-gpu"
        return "linux"
    return "linux"


def shape_unknown(line: str, masks: list[Mask], source: str, *, host: str = "") -> str:
    """같은 종류의 미분류 장애가 한 묶음(UNK-xxxx)이 되도록 가변 값을 정규화합니다."""
    text = (line or "").strip()
    if host and len(host) >= 3:
        text = text.replace(host, "<HOST>")
    m = _K8S_EVENT_RE.match(text) if source == "k8s-events" else None
    if m:
        kind = m.group("kind")
        ev_type = m.group("type")
        reason = m.group("reason")
        msg = normalize(m.group("message"), masks, source)
        msg = re.sub(r'\\"[^"\\]{1,120}\\"|"[^"]{1,120}"', '"<NAME>"', msg)
        msg = re.sub(r"\([0-9a-f-]{20,}\)", "(<UUID>)", msg)
        msg = re.sub(r"0x[0-9a-fA-F]+", "<HEX>", msg)
        msg = re.sub(r"\b\d+\b", "#", msg)
        msg = re.sub(r"\s+", " ", msg).strip()
        return f'{kind} type="{ev_type}" reason="{reason}" message="{msg}"'

    text = normalize(text, masks, source)
    # systemd 임시 scope, 커널 주소, 숫자, 따옴표 안 식별자를 일반화합니다.
    text = re.sub(r"run-r[0-9a-f]{16,32}\.scope", "run-<SCOPE>.scope", text)
    text = re.sub(r"0x[0-9a-fA-F]+", "<HEX>", text)
    text = re.sub(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "<UUID>", text)
    text = re.sub(r'\\"[^"\\]{1,80}\\"|"[^"]{1,80}"', '"<NAME>"', text)
    text = re.sub(r"\b\d+\b", "#", text)
    return re.sub(r"\s+", " ", text).strip()


def unknown_id(shaped: str) -> str:
    digest = hashlib.sha1(shaped.encode("utf-8")).hexdigest()[:8].upper()
    return f"{UNKNOWN_PREFIX}{digest}"


def unknown_title(source: str, line: str) -> str:
    """대시보드와 목록에서 사람이 바로 알아볼 수 있는 한 줄 제목을 만듭니다."""
    text = (line or "").strip()
    m = _K8S_EVENT_RE.match(text) if source == "k8s-events" else None
    if m:
        kind = m.group("kind")
        reason = m.group("reason")
        msg = m.group("message").strip()
        head = msg.split(":", 2)
        hint = ":".join(head[:2]).strip() if len(head) >= 2 and reason in _AMBIGUOUS_K8S_REASONS else msg
        hint = re.sub(r"\s+", " ", hint)
        if len(hint) > 56:
            hint = hint[:55] + "…"
        return f"미분류 K8s Warning ({kind} · {reason}) — {hint}"

    snippet = re.sub(r"^\d{4}-\d{2}-\d{2}T\S+\s+\S+\s+kernel:\s*", "", text)
    snippet = re.sub(r"^\[\s*\d+\.\d+\]\s*", "", snippet)
    snippet = re.sub(r"\s+", " ", snippet).strip()
    if len(snippet) > 68:
        snippet = snippet[:67] + "…"
    return f"미분류 ({source}) — {snippet}"


# ── 미분류 묶음 요약 및 팩 초안 생성 ─────────────────────────────────────


@dataclass(frozen=True)
class UnknownCluster:
    """DB 에 쌓인 미분류 묶음 하나."""

    unknown_id: str
    pack: str
    source: str
    title: str
    hits: int
    hosts: list[str]
    first_at: str
    last_at: str
    pattern_candidate: str
    samples: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "unknown_id": self.unknown_id,
            "pack": self.pack,
            "source": self.source,
            "title": self.title,
            "hits": self.hits,
            "hosts": self.hosts,
            "first_at": self.first_at,
            "last_at": self.last_at,
            "pattern_candidate": self.pattern_candidate,
            "samples": self.samples,
        }


def extract_candidate_pattern(source: str, sample: str, masks: list[Mask]) -> str:
    """관측된 샘플 줄에서 T2 레코드 `signatures[].pattern` 초안 문자열을 뽑습니다."""
    text = (sample or "").strip()
    m = _K8S_EVENT_RE.match(text) if source == "k8s-events" else None
    if m:
        reason = m.group("reason")
        msg = normalize(m.group("message").strip(), masks, source)
        if reason not in _AMBIGUOUS_K8S_REASONS:
            return f'reason="{reason}"'
        # Failed 처럼 여러 장애가 공유하는 reason 은 메시지 앞머리를 함께 붙입니다.
        # 따옴표(이스케이프 포함)로 감싼 리소스 이름 직전까지만 잘라 일반성을 유지합니다.
        prefix = re.split(r'[\\"\'(<0-9]', msg, maxsplit=1)[0].strip()
        if len(prefix) >= 8:
            return f'reason="{reason}" message="{prefix}'
        return f'reason="{reason}"'

    masked_line = normalize(text, masks, source)
    # 앞쪽 커널 타임스탬프나 호스트 접두어를 걷어냅니다.
    masked_line = re.sub(r"^<TIMESTAMP>\s+\S+\s+kernel:\s*", "", masked_line)
    masked_line = re.sub(r"^<KTIME>\s*", "", masked_line)
    # 임시 cgroup 경로 등 가변 꼬리를 자르고 안정적인 앞부분을 남깁니다.
    if " in /" in masked_line:
        masked_line = masked_line.split(" in /", 1)[0] + " in "
    return masked_line[:120].strip() or text[:80]


def collect_unknown_clusters(
    episodes: list,
    moments: dict,
    packs_dir: Path,
    *,
    min_hits: int = 1,
) -> list[UnknownCluster]:
    """Store 의 에피소드 목록에서 `UNK-*` 항목만 모아 초안 제작용 묶음으로 정돈합니다."""
    masks_by_pack: dict[str, list[Mask]] = {}
    all_masks: list[Mask] = []
    if packs_dir.is_dir():
        for d in sorted(packs_dir.iterdir()):
            if d.is_dir() and (d / "issues").is_dir():
                m = load_masks(d)
                masks_by_pack[d.name] = m
                all_masks.extend(m)

    grouped: dict[str, list] = {}
    for ep in episodes:
        if ep.verdict == "unknown" or ep.record_id.startswith(UNKNOWN_PREFIX):
            grouped.setdefault(ep.record_id, []).append(ep)

    clusters: list[UnknownCluster] = []
    for uid, eps in grouped.items():
        total_hits = sum(e.hits for e in eps)
        if total_hits < min_hits:
            continue
        hosts = sorted({e.host for e in eps})
        first_at = min(e.first_at for e in eps)
        last_at = max(e.last_at for e in eps)

        raw_samples: list[str] = []
        source = ""
        for e in eps:
            for mom in moments.get(e.key, []):
                if not source and mom.source:
                    source = mom.source
                if mom.line and mom.line not in raw_samples:
                    raw_samples.append(mom.line)
            if e.sample and e.sample not in raw_samples:
                raw_samples.append(e.sample)
        sample0 = raw_samples[0] if raw_samples else ""
        if not source:
            source = "k8s-events" if _K8S_EVENT_RE.match(sample0) else "dmesg"
        pack = eps[0].pack if getattr(eps[0], "pack", "") else infer_pack(source, sample0)
        pmasks = masks_by_pack.get(pack) or all_masks

        known_hosts = sorted((h for h in hosts if len(h) >= 3), key=len, reverse=True)
        redacted_samples = [
            redact(s, known_hosts).text for s in raw_samples[:5]
        ]
        pattern = extract_candidate_pattern(source, redacted_samples[0] if redacted_samples else sample0, pmasks)
        clusters.append(UnknownCluster(
            unknown_id=uid,
            pack=pack,
            source=source,
            title=unknown_title(source, redacted_samples[0] if redacted_samples else sample0),
            hits=total_hits,
            hosts=hosts,
            first_at=first_at,
            last_at=last_at,
            pattern_candidate=pattern,
            samples=redacted_samples,
        ))

    clusters.sort(key=lambda c: (-c.hits, -len(c.hosts), c.unknown_id))
    return clusters


_PACK_PREFIX = {
    "kubernetes": "K8S-DRAFT",
    "kube-gpu": "KGPU-DRAFT",
    "linux": "LNX-DRAFT",
    "nvidia-gpu": "GPU-DRAFT",
    "vllm": "VLLM-DRAFT",
}


def suggested_record_id(cluster: UnknownCluster) -> str:
    prefix = _PACK_PREFIX.get(cluster.pack, "DRAFT")
    suffix = cluster.unknown_id.removeprefix(UNKNOWN_PREFIX)
    return f"{prefix}-{suffix}"


def build_draft_dict(cluster: UnknownCluster) -> dict:
    """검증 가능한 T2 `status: draft` 레코드 사전을 만듭니다."""
    rid = suggested_record_id(cluster)
    clean_title = cluster.title.split(" — ", 1)[-1] if " — " in cluster.title else cluster.title
    return {
        "id": rid,
        "title": f"[초안] {clean_title[:70]}",
        "status": "draft",
        "severity": "medium",
        "decided_by": ["signature"],
        "signatures": [
            {
                "source": cluster.source,
                "pattern": cluster.pattern_candidate,
            }
        ],
        "details": (
            f"미분류 수집({cluster.unknown_id})에서 자동 생성된 초안입니다.\n"
            f"관측 횟수: {cluster.hits}회 · 수집 소스: {cluster.source}\n"
            f"대표 관측 줄(마스킹됨): {cluster.samples[0] if cluster.samples else ''}\n"
        ),
        "workaround": (
            "TODO: 업스트림 원문에서 발생 조건과 검증된 조치를 확인해 기입하세요.\n"
        ),
        "references": [
            "https://kubernetes.io/docs/reference/" if cluster.pack in {"kubernetes", "kube-gpu"}
            else "https://docs.kernel.org/"
        ],
    }


def build_ai_prompt(cluster: UnknownCluster, masks: list[Mask]) -> str:
    """LLM(Claude / Antigravity / 사내 AI)에 바로 넣어 팩 레코드 초안을 완성할 프롬프트."""
    mask_lines = "\n".join(f"- `<{m.name}>`: `{m.pattern}`" for m in masks) or "- (선언된 마스크 없음)"
    sample_block = "\n".join(cluster.samples)
    skeleton = yaml.safe_dump(build_draft_dict(cluster), allow_unicode=True, sort_keys=False)
    return f"""# T2 Known Issue 레코드 초안 작성 요청 ({cluster.unknown_id})

아래 관측 로그는 운영 중 T2 1차 거름망이 포착한 **미분류(Unknown) 장애 묶음**입니다.
T2 레코드 편입 3원칙을 적용해 `packs/{cluster.pack}/issues/` 에 넣을 YAML 초안을 작성해 주세요.

## 1. T2 편입 3원칙 (먼저 판별할 것)
1. **오탐 0건**: 정상/유휴 상태에서도 찍히는 로그라면 레코드로 만들지 말고 `REJECT` 사유를 답하세요.
2. **업스트림 원문 근거**: 커널/쿠버네티스/벤더 공식 소스 코드나 문서에 해당 문자열이 실제로 존재해야 합니다 (`references` 에 원문 URL 기입).
3. **단일·검증된 조치**: 엔지니어가 실행할 확인 명령과 해결 절차가 명확해야 합니다.
4. **`status` 는 반드시 `draft` 유지**: 사람 및 `t2 verify --online` 교차검증 전에는 `verified` 로 올리지 않습니다.

## 2. 대상 팩(`{cluster.pack}`)의 정규화 마스크 (`normalize.yaml`)
시그니처 `pattern` 안의 가변 값은 반드시 아래 자리표시자 형태로 적어야 합니다:
{mask_lines}

## 3. 관측 요약 (민감정보 마스킹 완료)
- 묶음 ID: `{cluster.unknown_id}`
- 대상 팩: `{cluster.pack}`
- 수집 소스: `{cluster.source}`
- 발생 건수: {cluster.hits}회 (호스트 {len(cluster.hosts)}대, {cluster.first_at} ~ {cluster.last_at})

```text
{sample_block}
```

## 4. 기본 YAML 골격 (이 형식을 유지해 완성된 YAML 만 출력)
```yaml
{skeleton.strip()}
```
"""


def _extract_yaml_block(text: str) -> str:
    m = re.search(r"```(?:yaml|yml)?\s*\n(.*?)```", text, re.S)
    return m.group(1).strip() if m else text.strip()


def call_ai_for_draft(
    prompt: str,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    timeout: float = 30.0,
) -> dict:
    """표준 라이브러리 `urllib` 만 사용해 OpenAI 호환(Solar Pro / OpenAI / vLLM) 또는 Anthropic API 로 초안을 보강합니다."""
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY")
    key = api_key or os.environ.get("T2_AI_API_KEY") or os.environ.get("OPENAI_API_KEY") or anthropic_key
    if not key:
        raise RuntimeError(
            "AI API 키가 설정되지 않았습니다 (T2_AI_API_KEY, OPENAI_API_KEY 또는 ANTHROPIC_API_KEY)."
        )

    use_anthropic = bool(anthropic_key and key == anthropic_key and not base_url and not os.environ.get("T2_AI_BASE_URL"))
    if use_anthropic:
        url = "https://api.anthropic.com/v1/messages"
        chosen_model = model or os.environ.get("T2_AI_MODEL") or "claude-sonnet-4-20250514"
        payload = {
            "model": chosen_model,
            "max_tokens": 1200,
            "messages": [{"role": "user", "content": prompt}],
        }
        headers = {
            "Content-Type": "application/json",
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
        }
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        reply = "".join(part.get("text", "") for part in body.get("content", []) if isinstance(part, dict))
    else:
        root = (base_url or os.environ.get("T2_AI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        url = root if root.endswith("/chat/completions") else f"{root}/chat/completions"
        chosen_model = model or os.environ.get("T2_AI_MODEL") or "gpt-4o-mini"
        payload = {
            "model": chosen_model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": "You write valid T2 Known Issue YAML records in Korean. Output only a YAML code block with status: draft."},
                {"role": "user", "content": prompt},
            ],
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        }
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        reply = body["choices"][0]["message"]["content"]

    parsed = yaml.safe_load(_extract_yaml_block(reply))
    if not isinstance(parsed, dict):
        raise ValueError("AI 응답에서 YAML 레코드 객체를 읽지 못했습니다")
    return parsed


@dataclass(frozen=True)
class DraftArtifact:
    unknown_id: str
    record_id: str
    pack: str
    yaml_path: Path
    prompt_path: Path
    used_ai: bool


def generate_drafts(
    clusters: list[UnknownCluster],
    packs_dir: Path,
    out_dir: Path,
    *,
    use_ai: bool = False,
    ai_caller=None,
) -> list[DraftArtifact]:
    """미분류 묶음들로부터 `status: draft` 레코드 YAML 과 AI 프롬프트 번들을 생성합니다."""
    out_dir.mkdir(parents=True, exist_ok=True)
    caller = ai_caller or call_ai_for_draft
    artifacts: list[DraftArtifact] = []

    for cluster in clusters:
        pack_dir = packs_dir / cluster.pack
        masks = load_masks(pack_dir) if pack_dir.is_dir() else []
        prompt = build_ai_prompt(cluster, masks)
        base_doc = build_draft_dict(cluster)
        used_ai = False

        if use_ai:
            candidate = caller(prompt)
            # 안전장치: AI 가 status: verified 를 적어 내도 무조건 draft 로 강등합니다.
            candidate["status"] = "draft"
            candidate.setdefault("id", base_doc["id"])
            candidate.setdefault("decided_by", ["signature"])
            # 시그니처 정규화 보장
            for sig in candidate.get("signatures") or []:
                if isinstance(sig, dict) and "pattern" in sig:
                    sig["pattern"] = normalize(str(sig["pattern"]), masks, sig.get("source"))
            # 실제 T2 로더 스키마 검증을 통과해야만 채택합니다.
            record_from(candidate)
            doc = candidate
            used_ai = True
        else:
            record_from(base_doc)
            doc = base_doc

        pack_out = out_dir / cluster.pack
        pack_out.mkdir(parents=True, exist_ok=True)
        rid = str(doc["id"])
        yaml_path = pack_out / f"{rid}.yaml"
        prompt_path = pack_out / f"{rid}.prompt.md"

        header = (
            f"# Generated at {datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')} "
            f"from {cluster.unknown_id} (hits={cluster.hits}, pack={cluster.pack})\n"
            "# status: draft — t2 verify 및 사람 검토 전에는 Known 판정에 쓰이지 않습니다.\n"
        )
        yaml_path.write_text(
            header + yaml.safe_dump(doc, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        prompt_path.write_text(prompt, encoding="utf-8")
        artifacts.append(DraftArtifact(
            unknown_id=cluster.unknown_id,
            record_id=rid,
            pack=cluster.pack,
            yaml_path=yaml_path,
            prompt_path=prompt_path,
            used_ai=used_ai,
        ))

    return artifacts
