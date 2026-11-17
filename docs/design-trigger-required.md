# trigger / required — 후보 탐색과 확정을 가르는 설계

**글쓴이: 예찬.** 원본은 `docs/design-trigger-required.pdf` (9쪽, 2026-11-11).
**11/11 회의에서 채택했습니다.** 아래는 그 요지를 글로 옮긴 것이고, 숫자나
표현이 원본과 다르면 PDF가 맞습니다.

> **아직 구현 전입니다.** 제안서 자체가 "검토와 스키마 확정 전에는 코드와 팩을
> 변경하지 않는 것을 권장" 한다고 적고 있습니다. 이 문서는 무엇을 하기로 했는지를
> 남겨 두는 것입니다.

---

## 0. 한 문장

> trigger 는 기본적으로 **Possible 후보**를 만들고, 팩이 trigger 자체로 충분하다고
> 검증했거나 required 가 전부 충족될 때 **Known** 이 됩니다.

그리고 **후보가 요구하는 source 만** 자동으로 더 수집합니다. 분야별 수집기는
레코드 단위가 아니라 **재사용 가능한 source 단위**로 만듭니다.

출력은 그대로입니다 — Known / Possible / Unknown 셋. 자동 조치는 범위 밖이고
수집과 판정까지만 자동화합니다.

## 1. 지금 무엇이 문제인가

`signatures` 가 **두 가지 일을 동시에** 합니다.

- 관련 **후보를 찾는** 일
- **Known 을 확정하는** 일

쿠버네티스 예로 보면 분명합니다. `KubePodCrashLooping` 경보가 떴을 때 엔진이
확인한 사실은 "그 경보가 발생했다" 와 "레코드가 verified 다" 뿐입니다.
**OOM 인지, probe 실패인지, 설정 오류인지, 애플리케이션 예외인지는 모릅니다.**
어느 조치를 적용해야 하는지도 모릅니다.

`components.yaml` 에 alertmanager·k8s-events·dmesg·smartd·nvidia-smi·DCGM 같은
source 가 이미 선언돼 있지만, **후보가 필요로 하는 source 를 계산해 자동으로
보강하는 오케스트레이션이 없습니다.**

## 2. 바뀌는 팩 모양

```yaml
id: K8S-2001
title: "KubePodCrashLooping — Pod is crash looping."
status: verified

trigger:                      # 후보를 찾음 → 기본은 Possible
  - source: alertmanager
    pattern: 'alertname="KubePodCrashLooping"'

known_when: required          # 생략하면 required (안전한 기본값)

cases:                        # 원인별로 필요한 증거
  - id: container_oom
    title: 컨테이너 메모리 초과 종료
    required:
      - {source: pod_status, fact: termination.reason, equals: OOMKilled}
      - {source: pod_status, fact: termination.exit_code, equals: 137}
      - {source: target, fact: termination_time_correlated, equals: true}
    supporting:               # 있으면 더 확실해지는 것
      - {source: pod_resources, fact: memory.limit, exists: true}
      - {source: node_status, fact: memory_pressure, equals: true}
    action: limit 부족과 메모리 누수를 구분해 수정

  - id: liveness_probe_failure
    required:
      - {source: pod_events, fact: liveness_probe_failed, equals: true}
      - {source: pod_status, fact: restart_count, greater_than: 0}
    action: probe 설정 또는 endpoint 오류 수정

  - id: application_process_exit
    required:
      - {source: pod_status, fact: termination.reason, equals: Error}
      - {source: previous_logs, fact: fatal_error, exists: true}
    excluding:                # 이게 있으면 이 원인이 아님
      - {source: pod_status, fact: termination.reason, equals: OOMKilled}
    action: 이전 로그의 최초 오류에 따라 수정
```

## 3. trigger 만으로 Known 이 되는 경우

일부 신호는 추가 수집 없이 레코드 자체를 확정합니다. 이때 **빈 required 를
암묵적으로 해석하지 않고** `known_when: trigger` 를 명시합니다.

```yaml
id: GPU-XID-079
trigger:
  - {source: dmesg, pattern: "Xid (PCI:<PCI_ADDR>): 79,"}
known_when: trigger
action:
  - workload 를 다른 노드로 이동
  - 베어메탈 재부팅
  - 재발 시 NVIDIA / 서버 벤더 조사
```

### `known_when: trigger` 를 쓰려면 — 다섯 가지를 다 만족해야

| 검토 항목 | 필수 기준 |
|---|---|
| 식별력 | 공식 오류 코드·고유 event 처럼 다른 문제와 혼동되지 않음 |
| 출처 신뢰성 | source 와 대상이 식별되고 원본 문서에서 의미가 확인됨 |
| 추가 조건 | 버전·환경·다른 로그를 확인하지 않아도 레코드 성립 여부가 안 바뀜 |
| 조치 가능성 | 세부 물리 원인을 몰라도 **안전한 다음 조치**가 결정됨 |
| 검증 상태 | `status: verified` 이고 실제 로그 fixture 로 오탐 검사가 있음 |

- **생략하면 `required` 로 취급합니다.** trigger-only Known 은 팩 작성자가
  명시하고 검증한 레코드에서만 허용합니다.
- 같은 입력에서 **trigger-only 레코드가 둘 이상** 최종 후보가 되면 하나를 임의로
  고르지 않고 **Possible(복수 후보)** 로 돌려줍니다.

## 4. 자동 추가 수집 — 한 번 실행, 안에서 여러 바퀴

```
① 초기 입력: 경보·로그·버전·기존 env.yaml
② trigger 만 평가해 후보 레코드·case 탐색
③ known_when 이 trigger 면 → 추가 수집 없이 Known
   required 면 → 부족한 source 계산
   후보가 없으면 → Unknown
④ required/supporting source 합집합 + 중복 제거
⑤ 의존성 순서대로 SourceRegistry 에 수집 요청
     예: pod_status → nodeName 확인 → node_status
⑥ 대상 ID·수집 시각·오류 상태를 붙여 스냅샷에 병합
⑦ required/supporting/excluding 재평가
```

**쓰는 사람은 한 번만 실행합니다.** 안에서 후보 탐색과 재평가가 돌아도,
최종 결과와 수집 근거를 한 번에 받습니다.

### 실행 제한

| 제한 | 목적 |
|---|---|
| 같은 source·대상 조합 1회 | 반복 수집 방지 |
| 의존성 단계 최대 3회 | 조건 없는 무한 루프 방지 |
| 호출별·전체 timeout | API·명령 응답 지연 제한 |
| 로그 행·바이트 제한 | 메모리·민감 정보 노출 최소화 |
| **읽기 전용 수집** | 재시작·drain·설정 변경은 자동 실행하지 않음 |

## 5. SourceRegistry

**팩은 임의 shell 명령을 실행하지 않습니다.** 필요한 source 이름만 선언하고,
Registry 가 허용된 수집기 구현을 고릅니다.

```python
@dataclass(frozen=True)
class CollectionRequest:
    source: str
    target: dict[str, str]       # cluster, host, pod_uid, gpu_uuid 등
    since: str | None

@dataclass(frozen=True)
class CollectedSource:
    source: str
    target: dict[str, str]
    collected_at: str
    facts: dict[str, object]
    status: str                  # collected | unavailable | stale
    error: str | None = None

class SourceCollector(Protocol):
    source: str
    dependencies: tuple[str, ...]
    def collect(self, request: CollectionRequest,
                context: CollectionContext) -> CollectedSource: ...
```

```python
needed = planner.required_sources(candidates)
for request in planner.order_by_dependencies(needed):
    snapshot.add(registry.collect(request))
result = judge_candidates(candidates, snapshot)
```

### 기존과 무엇이 같고 무엇이 새로운가

| 구분 | 내용 |
|---|---|
| 그대로 유지 | 정규화, 버전 비교, metric 비교, Evidence 출력, 기존 `judge --env` |
| 재사용 가능 | `components.yaml` 의 기존 source·freshness 개념과 일부 명령 |
| **새로 필요** | trigger 평가, 수집 계획기, SourceRegistry, 구조화 parser, 대상·시간 상관관계 |
| 지양 | 팩 YAML 이 임의 `sh -c` 를 직접 실행하는 방식 → allowlist 수집기로 |

## 6. 분야별 수집기

| 분야 | source | 대상 키 |
|---|---|---|
| Kubernetes | alertmanager · pod_status · previous_logs · pod_events · pod_resources · node_status · k8s_version | cluster, namespace, pod, podUID, container, containerID |
| Linux | dmesg · journal · systemd_status · proc/sysfs · smart_status · block_device · infiniband | host, bootID, service, device major/minor, interface |
| NVIDIA GPU | gpu_kernel_log · nvidia_smi · gpu_identity · pci_status · dcgm_metrics · ecc_status · row_remapper | host, GPU UUID, PCI BDF, MIG UUID, 수집 시각 |

**수집기 수는 레코드 수와 비례하지 않습니다.** 레코드 371건마다 수집기 371개가
아니라, **재사용 source 수집기 15~25개**를 여러 레코드가 나눠 씁니다.

### 의존성 — 먼저 알아야 받을 수 있는 것이 있습니다

| 요청 source | 먼저 필요한 정보 | 수집 순서 |
|---|---|---|
| `node_status` | Pod 의 nodeName | pod_status → node_status |
| GPU ECC | GPU UUID 또는 PCI BDF | gpu_identity → ecc_status |
| SMART 상세 | 로그에 찍힌 block device | dmesg/smartd → block_device → smart_status |

분야별 취득 방식과 parser 는 달라지지만 **반환 형식은 모두 `CollectedSource`** 로
통일합니다. 코드는 다양해지되 폭발하지는 않습니다.

## 7. 최종 판정 원리

```
trigger 후보가 있는가?
  없음 ────────────────────────→ Unknown
  있음 → excluding 충족분 제거
       → required 를 전부 만족한 원인 수
            0개 ──→ Possible  (부족한 source 표시)
            1개 ──→ Known     (근거 + 원인별 action)
            2개+ ─→ Possible  (복수 후보 표시)
```

### 수집에 실패했을 때

trigger 가 이미 맞았다면 권한 부족이나 source 만료는 **"아무 관련 없음" 이
아닙니다.** Possible 로 유지하고 `needs` 에 실패 이유를 넣습니다.

```yaml
verdict: possible
reason: missing_required_evidence
needs:
  - source: pod_events
    error: "Forbidden: cannot list events"
  - source: previous_logs
    error: "previous container log expired"
```

### 모든 경우에 어떻게 끝나는가

| 상황 | 결과 | 설명 |
|---|---|---|
| 규칙과 자료가 충분함 | **Known** | 하나의 원인과 조치를 근거로 제시 |
| 증상만 확인됨 | **Possible** | 추가 수집 후에도 부족한 증거 표시 |
| 필수 권한·API·도구 없음 | **Possible** | 확정하지 않고 실패한 source 와 이유 표시 |
| 복수 원인이 동시에 성립 | **Possible** | 임의 우선순위를 고르지 않음 |
| 팩에 없는 장애 | **Unknown** | 새로운 문제 분석으로 이관 |

## 8. 자동으로 해결할 수 없는 것

- 이미 사라진 로그·Event, 재부팅 전 boot 의 자료
- 권한이나 네트워크 때문에 접근할 수 없는 대상
- 사람의 코드 분석·물리 점검·벤더 분석이 필요한 원인
- 팩에 아직 작성되지 않은 새로운 장애

> **"모든 장애의 원인을 자동 확정" 하는 설계가 아닙니다.** 자료 부족·권한 부족·
> 복수 후보는 Possible 로 안전하게 끝내고, 팩에 없는 새로운 장애는 Unknown 으로
> 끝냅니다.

## 9. 권장 개발 순서

1. **판정 계약 확정** — `known_when: trigger|required`, trigger 없으면 Unknown
2. **스키마와 순수 판정 테스트** — 자동 수집 없이 고정 fixture 로 먼저 검증
3. **SourceRegistry** — timeout·중복 제거·의존성·오류 형식 구현
4. **대표 사례 3개** — KubePodCrashLooping · Linux 디스크 · GPU Xid 79
5. **테스트 클러스터/호스트 검증** — 사람 판정과 비교해 오진률·미확정률 측정
6. **점진 확대** — 재사용 source 수집기 추가, 팩 required 규칙 확장

---

## 10. 지금 저장소에 비춰 보면 (민서 메모)

채택은 했지만 지금 레코드에 당장 무슨 일이 생기는지는 적어 둘 필요가 있습니다.

- **지금 907건 중 대부분은 `known_when: trigger` 로 그대로 남습니다.**
  공식 Xid·SXid·NVMe·SCSI 는 전부 "코드가 사건을 직접 식별하고 조치가 정해지는"
  것이라 위 다섯 기준을 만족합니다. 다만 **검증 상태** 기준("실제 로그 fixture 로
  오탐 검사") 은 지금 전수로는 없습니다 — 거기가 먼저 할 일입니다.
- **version 축 레코드 202건은 이 설계와 결이 다릅니다.** trigger 가 로그 신호인데
  CVE 레코드는 "깔린 버전이 범위 안" 이라 사건이 아닙니다. 그쪽은 `t2 scan`
  (점검) 이 계속 맡습니다.
- **`supporting` 은 지금 아예 없는 개념입니다.** 레코드에 "있으면 더 확실해지는
  것" 을 적는 칸이 없습니다. (점검 결과의 `watch` 는 이름만 비슷하고 출력 쪽
  칸이라 다릅니다.)
- **`cases` 가 들어오면 `alone` 은 흡수됩니다.** "이 레코드만 걸렸을 때의 조치" 를
  적는 칸인데 지금 쓰는 레코드가 1건뿐이라, case 하나로 옮기면 됩니다.
- **오탐 fixture 는 전수로 없습니다.** `examples/nvlink5.sample.log` 처럼 데모용
  로그는 있지만 레코드마다 "이 로그에는 안 걸려야 한다" 를 거는 검사는 없습니다.
  위 다섯 기준 중 **검증 상태**가 지금 제일 약한 데입니다.
