# T2

장애가 나면 인프라 엔지니어는 원인을 좁혀 갑니다. 그 과정에서 어떤 장애든 같은 질문을 한 번은 거칩니다.

**이거 이미 알려진 문제인가.**

알려진 문제면 검증된 해결책이 있으니 거기서 끝나고, 아니면 처음부터 파야 합니다.
이 확인이 빠를수록 장애 시간이 짧아지는데, 지금은 전부 수작업입니다. 티켓과 GitHub 이슈와 릴리스 노트를 하나씩 보고 버전을 직접 비교합니다.

T2는 이 대조를 자동화합니다. 환경을 수집해서 Known Issue 레코드와 맞춰 보고 **Known / Possible / Unknown**을 근거와 함께 냅니다.

> 이름의 T2는 2선 지원(Tier 2)입니다. 1선이 장애를 접수하고, 2선이 알려진 문제인지 대조해 검증된 해결책을 적용하고, 막히면 3선으로 넘깁니다. 자동화하려는 게 정확히 이 2선의 일입니다.

## 약속한 것

이 네 가지는 범위를 줄이더라도 지킵니다.

| | |
|---|---|
| **판정에 LLM이 개입하지 않습니다** | 판정은 규칙입니다. 같은 입력이면 같은 결과가 나옵니다. CI가 이걸 강제합니다 |
| **검증된 레코드만 Known이 됩니다** | `status: draft`는 아무리 잘 맞아도 Possible까지입니다. 초안은 원문 교차검증을 통과해야 `verified`가 됩니다 |
| **Known이면 외부 호출이 0회입니다** | 오프라인에서도 돕니다 |
| **오탐 0건이 1순위 지표입니다** | 애매하면 Known이 아닌 쪽으로 틀립니다 |

버전을 확인하지 못한 경우를 "영향 없음"으로 바꾸지 않습니다. 확인하지 못한 것은 Possible까지만 가고,
무엇을 확인하지 못했는지 같이 알려줍니다. 수집이 망가진 채로 조용히 Unknown이 나오는 쪽이 더 위험합니다.

## 해보기

```bash
pip install -e ".[dev]"
t2 judge --env examples/env.sample.yaml
```

```
Known — 알려진 문제입니다
레코드 1건과 대조했습니다.

  GPU-0001   (판정 축: signature)
    시그니처 일치: Xid (PCI:<PCI_ADDR>): 79
    ── 조치
      서버를 재부팅합니다.
```

ID나 별칭으로 Pack 레코드의 판정 조건과 전체 조치만 따로 볼 수도 있습니다.

```bash
t2 show GPU-XID-079
t2 show KubeletDown
```

현장 입력도 Pack 선언을 바탕으로 수집할 수 있습니다. Pack YAML의 임의 명령은 실행하지 않고,
코드에서 검토한 읽기 전용 collector만 사용합니다. 한 소스가 멈추거나 출력이 커져도 timeout과
바이트 제한을 적용하고 다른 소스의 결과를 `env.yaml`에 보존합니다.

```bash
t2 collect --pack nvidia-gpu --output env.yaml
t2 judge --env env.yaml
```

수집 결과에는 소스별 `collected / unavailable / timed_out / failed / skipped` 상태와 출력 잘림
여부가 포함됩니다. DCGM처럼 모니터링이 push하는 지표는 별도 스냅샷으로 합칠 수 있습니다.

```bash
t2 collect --pack nvidia-gpu --metrics examples/metrics.dcgm.sample.yaml --output env.yaml
```

원본 환경 파일은 로컬에 유지합니다. 공유가 필요하면 호스트명, IP, token, 고객 식별자를
제거한 사본을 별도로 만듭니다. 기본 정책은 모든 외부 목적지를 거부합니다.

```bash
t2 redact --env env.yaml --output env.redacted.yaml
t2 prepare-export --env env.yaml --destination local-review --output export.yaml
```

KB 변경은 Pack 버전과 콘텐츠 manifest로 추적합니다.

```bash
t2 kb validate
t2 kb manifest --output packs/manifest.json
t2 kb diff --before previous-manifest.json
```

장애가 나기 **전에** 보는 모드도 있습니다. 로그가 없으니 버전만 봅니다.

```bash
t2 scan --env examples/scan.sample.yaml
t2 scan --target nvidia-driver=550.90           # 올릴 버전을 미리
t2 scan --env ... --state .t2/last.json         # 매일: 달라진 것만
```

```
  조건부   GPU-0002  ECC 복구 불가 오류가 보고되지 않는 드라이버 결함
      nvidia-driver 535.129.03 (>=535.0,<550.54) — 영향 범위 안
      증상이 나면 이 레코드입니다 — dmesg: Xid (PCI:<PCI_ADDR>): 48
```

## 구조

```
src/t2/          엔진. 어떤 분야인지 모릅니다
  models.py      레코드와 환경의 자료 구조
  loader.py      팩과 env.yaml 읽기
  normalize.py   팩이 준 마스크를 적용
  versions.py    팩이 고른 체계로 버전 비교
  judge.py       판정 (LLM 없음)
  cli.py         t2 명령어
packs/           분야별 지식. 엔진 코드를 고치지 않고 늘립니다
  nvidia-gpu/
    normalize.yaml   무엇을 가릴지
    components.yaml  무엇을 수집할지
    issues/*.yaml    레코드
  kubernetes/        Kubernetes 코어·스케줄러·런타임
  kube-gpu/          Kubernetes의 GPU 할당·DRA·디바이스 계층
  vllm/
examples/        샘플 입력
```

엔진은 메커니즘만 압니다. 내용은 전부 팩이 줍니다.

| 엔진이 아는 것 | 팩·레코드가 주는 것 |
|---|---|
| 흔적을 **가린 뒤** 대조한다 | **무엇을** 가릴지 (`normalize.yaml`) |
| 버전이 식에 맞는지 본다 | **어떤 체계**로 비교할지 (`scheme`) |
| 값이 수치 조건에 맞는지 본다 | **어떤 숫자**를 볼지 (`metrics`) |
| 선언된 것보다 묵으면 못 본 걸로 친다 | **얼마나 묵으면** 묵은 건지 (`freshness`) |
| 선언된 축을 전부 만족하면 Known | **어떤 축**을 볼지 (`decided_by`) |

새 분야를 지원할 때 파이썬은 건드리지 않습니다.

### 레코드가 판정 기준을 고릅니다

장애마다 결정적인 게 다릅니다. Xid 79는 전원·접촉·하드웨어에서 나는 사건이라
드라이버 버전 범위에 묶이지 않습니다. 그런 레코드는 버전을 보지 않는다고 적습니다.

```yaml
decided_by: [signature]           # 버전과 무관한 사건
decided_by: [signature, version]  # 기본. 적지 않으면 이것
decided_by: [metric]              # 로그에도 버전에도 안 나오고 숫자가 말해주는 것

pattern: "Xid (PCI:<PCI_ADDR>): 79"   # 시그니처는 가려진 형태로 저장
versions: ">=535.0,<550.54"           # 버전은 식으로
condition: "> 0"                      # 수치 조건도 식으로
```

전체 규칙은 **[판정 규칙](docs/judging.md)** 에 있습니다.

## 문서

| | |
|---|---|
| [판정 규칙](docs/judging.md) | Known / Possible / Unknown을 어떻게 내는지 |
| [결정 기록](docs/decisions.md) | 무엇을 왜 그렇게 정했는지 |
| [받은 피드백](docs/feedback.md) | 밖에서 받은 지적과 처리 |
| [수집기](docs/collector.md) | timeout·출력 제한·부분 실패와 실제 GPU 검증 절차 |
| [민감정보 보호](docs/privacy.md) | 로컬 전용 기본값, 마스킹, 반출 승인과 감사 기록 |
| [KB 수명주기](docs/kb-lifecycle.md) | 선별·검증·중복·갱신·Pack 버전과 재현성 |
| [데이터 소스](docs/sources.md) | 어디서 가져와도 되는지, 레코드 라이선스 |
| [디벨롭할 것](docs/roadmap.md) | 설계에서 빈 곳과 상용화를 볼 때 정할 것 |
| [WBS](docs/wbs.md) | 일정과 진행 상황 |

## 지금 상태

v0.1을 12월 말에 공개할 계획입니다. 지금은 뼈대만 있습니다.

## 라이선스

Apache License 2.0
