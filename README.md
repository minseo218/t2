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

서버에 올리는 건 [`docs/install.md`](docs/install.md)에 있습니다. 여기서는 저장소 안에서 바로 돌려 봅니다.

```bash
pip install -e ".[dev]"
t2 collect --out env.yaml          # 장애 난 서버에서 자료를 뜹니다
t2 judge --env env.yaml

t2 judge --env examples/demo/known.yaml      # 아는 문제입니다
t2 judge --env examples/demo/possible.yaml   # 걸리는데 아직 못 믿습니다
t2 judge --env examples/demo/unknown.yaml    # 아는 것 중엔 없습니다
```

```
Known — 알려진 문제입니다
레코드 1건과 대조했습니다.

  GPU-0001   (판정 축: signature)
    시그니처 일치: Xid (PCI:<PCI_ADDR>): 79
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

Xid 중 일곱 개(144~150)만 **번호가 조치를 말해 주지 않습니다.** 메시지 안의
서브코드와 레지스터를 풀어야 정해집니다 — 같은 `SAW_MVB` 인데 ErrStatus가
`0x1`이면 무시, `0x2`면 GPU 리셋입니다.

```bash
t2 decode --env env.yaml
```

```
  Xid 144 SAW_MVB  Link 05
    IntrInfo 0x00000001  ErrStatus 0x00000002
    → GPU를 리셋합니다. 작업을 내리고 nvidia-smi -r 또는 노드를 드레인합니다.
       조사: NVIDIA 지원에 문의합니다.
       표: Fatal · HW · Local: Xid 48, AppCrash (Xid 45); Remote: PacketLoss(possible)
```

추론이 아니라 **표를 찾는 것**입니다. 표는 팩 안에 있어서 네트워크 없이 돕니다.

서버가 여러 대면 **판정하는 쪽을 하나** 세웁니다. 수집은 여전히 안 합니다 —
줄은 이미 나가고 있는 로그 길로 받고, 버전은 서버가 멀쩡할 때 미리 올립니다.

```bash
t2 serve                                   # 받아서 판정하고 모읍니다
t2 collect --standing | curl -T- .../standing/$(hostname)   # 하루 한 번
journalctl -k -f | t2 send --server ... --host $(hostname)  # 줄은 흘려보냅니다
```

```
  high  LNX-0001   OOM Killer가 프로세스를 종료했습니다
        web-03     11-16 05:45 ~ 05:45   1건   진행중
  high  GPU-XID-048  Xid 48 — Double Bit ECC Error
        gpu-07  PCI:0000:3b:00.0   03:14 ~ 03:52   2건   조용함 1시간 52분
```

화면(`http://t2:8420/`)은 운영하는 순서대로 나뉩니다 — **① 수집**(들어오나, 안 와서
못 보는 레코드, 이슈인지 설정인지, 켜는 법) → **② 감지**(걸린 것, 심각도별) →
**③ 버전 검토**(우리 판에 해당하는 결함·취약점, 패치 필요/불필요 결정) → **④ 설정**,
그리고 인쇄용 보고서. 자세한 건 [`docs/install.md` §6 화면](docs/install.md).

도커 없이 맥에서 화면을 보려면 데모를 띄웁니다. 가짜 exporter 셋과 지난 36시간치
줄을 넣고 진짜 서버 코드로 돕니다.

```bash
.venv/bin/python deploy/sim/local.py      # http://127.0.0.1:8420/
```

**장애 시점에 장애 난 서버에서 돌아야 하는 코드가 없습니다.** 그 서버는 멀쩡하지
않고, 로그는 이미 흘러갔을 수 있습니다.

**안 걸린 줄은 원문이 안 남습니다.** 들고 있는 원문은 공개된 레코드에 걸린 줄뿐입니다.
안 걸렸는데 오류 신호가 있는 줄(보낸 쪽 등급이 err 이상, `Xid 999` 처럼 팩이 아는
모양인데 레코드가 없는 번호, 등급은 낮아도 `failed` 처럼 실패라고 적힌 줄)은 호스트 이름·IP·숫자를 가린 **모양**만 감지 화면의
미분류 칸에 남깁니다. 신호가 없는 줄은 모양도 안 남습니다([판정 규칙](docs/judging.md) §6-3).

**`해소`가 없습니다.** 줄이 안 들어오는 건 끝난 것일 수도, 로그 길이 끊긴 것일
수도, journald가 폭주를 억제하고 있는 것일 수도 있습니다. T2는 **마지막 줄이
언제였는지**까지 답하고, 끝났다는 선언은 담당자가 합니다.

**무엇을 뜰지는 팩이 정합니다**(`components.yaml`). 수집기는 "팩이 적어 둔 명령을
돌리고 받은 것을 적는다"까지만 압니다.

안 깔린 명령은 **실패가 아닙니다.** 못 뜬 것은 이유와 같이 파일에 적고 나머지를
계속 뜹니다 — `dcgmi` 하나 없다고 전부 포기하면 장애 때 못 씁니다.

```
수집 — 구성 요소 4개, 로그 1개, 못 뜬 것 7개
  dcgm 버전: 명령이 없습니다 — dcgmi
```

**버전 칸에 산문을 넣지 않습니다.** `nvcc --version` 은 네 줄을 뱉습니다. 어디를
읽을지 팩이 `version_re` 로 말하고, 안 맞으면 못 읽었다고 적습니다. 모르는 채
적으면 버전 대조가 영영 어긋난 채 조용히 돕니다.

레코드를 손으로만 쓰지 않습니다. **팩이 자기 소스를 선언하고** 수입기가 그걸 돕니다.

```bash
t2 ingest --pack packs/nvidia-gpu --out drafts/
```

```
packs/nvidia-gpu — 팩이 선언한 소스에서 받았습니다
받은 것 109건, 안 받은 것 1건
```

GPU는 NVIDIA Xid 카탈로그, 쿠버네티스는 osv.dev입니다. **어디서 받을지는 팩이 정합니다.**

**아무 소스나 받지 않습니다.** 라이선스가 맞는 것만 받고, 안 받은 건 이유를 보여줍니다
([데이터 소스](docs/sources.md)).

레코드가 **원본과 맞는지** 대조합니다. 통과한 것만 올라갑니다.

```bash
t2 verify --packs packs                      # 겹침·출처 검사 (CI가 돌립니다)
t2 verify --packs packs --online --promote   # 원본 대조 후 통과분만 verified로
```

**양보다 정확도입니다.** 대조가 안 되면 레코드를 늘리지 않습니다.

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

## 작업 방식

각자 브랜치에서 작업하고 PR로 올립니다. **main에 직접 푸시하지 않습니다.**

```bash
git config core.hooksPath .githooks    # 한 번만. main 으로 바로 올릴 때 한 줄 알립니다
```

> GitHub 쪽 브랜치 보호는 private 저장소라 Pro 없이 못 겁니다.
> **12월 공개 때 서버에서 겁니다** — PR 필수 + 승인 1건 + CI 통과.
> 그때까지는 위 훅이 대신하므로 **각자 켜야** 합니다.

## 문서

| | |
|---|---|
| [설치](deploy/README.md) | 한 줄 설치, 옵션과 기본값, 사양 |
| [판정 규칙](docs/judging.md) | Known / Possible / Unknown을 어떻게 내는지 |
| [OpenTelemetry 연동](docs/otel.md) | 이미 도는 수집기에 붙이기, 판정을 바깥 도구로 내보내기 |
| [결정 기록](docs/decisions.md) | 무엇을 왜 그렇게 정했는지 |
| [받은 피드백](docs/feedback.md) | 밖에서 받은 지적과 처리 |
| [데이터 소스](docs/sources.md) | 어디서 가져와도 되는지, 레코드 라이선스 |
| [디벨롭할 것](docs/roadmap.md) | 설계에서 빈 곳과 상용화를 볼 때 정할 것 |
| [WBS](docs/wbs.md) | 일정과 진행 상황 |

## 지금 상태

v0.1을 12월 말에 공개할 계획입니다. 지금은 뼈대만 있습니다.

## 라이선스

Apache License 2.0
