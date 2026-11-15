# 수집기

`t2 collect`는 Pack이 요구하는 구성 요소 버전, 관측 로그, 외부 지표를 하나의 환경
스냅샷으로 만듭니다.

```bash
t2 collect --pack nvidia-gpu --output env.yaml
t2 judge --env env.yaml
```

## 실행 경계

- Pack은 `components.yaml`에 component 이름과 observation source만 선언합니다.
- 실제 명령과 출력 parser는 `src/t2/collector.py`의 allowlist registry가 소유합니다.
- Pack에 `cmd`나 `version_cmd`를 추가해도 실행되지 않습니다.
- registry 명령은 조회만 수행하며 재시작, drain, 설정 변경을 하지 않습니다.

새로운 source 종류를 지원할 때는 Pack에 셸 명령을 넣지 않고 코드에 collector와 테스트를
추가합니다. 이미 등록된 source를 새 Pack에서 사용하는 데에는 엔진 변경이 필요하지 않습니다.

## 실패와 자원 제한

명령마다 새 프로세스 그룹을 만들며 다음 제한을 적용합니다.

| 제한 | 기본 동작 |
|---|---|
| 구성 요소 명령 timeout | 8초 |
| 관측 명령 timeout | 15초 |
| 전체 deadline | 60초 (`--deadline`) |
| 관측 출력 | source별 마지막 1 MiB (`--max-bytes`) |
| stderr | 마지막 16 KiB |

timeout이면 프로세스 그룹에 TERM, 이어서 KILL을 보냅니다. D-state처럼 종료 신호에 응답하지
않아도 해당 source만 `timed_out`으로 남기고 다음 수집을 계속합니다. 출력은 계속 drain하되
메모리에는 제한된 tail만 보관하므로 대량의 커널 로그가 들어와도 출력 크기만큼 메모리가
증가하지 않습니다.

`env.yaml`의 `collection`에는 source별 다음 정보가 기록됩니다.

- `status`: `collected`, `unavailable`, `timed_out`, `failed`, `skipped`
- 실행 시간과 종료 코드
- 원래 stdout 바이트 수와 잘림 여부
- 실패 이유

실패 전에 stdout이 일부 생성됐다면 해당 관측도 버리지 않습니다. 따라서 `nvidia-smi`가
멈춰도 먼저 수집된 버전이나 다른 로그는 결과에 남습니다.

## Push 방식 지표

DCGM처럼 모니터링 시스템이 보유한 지표는 값과 수집 시각을 YAML로 전달합니다.

```bash
t2 collect \
  --pack nvidia-gpu \
  --metrics examples/metrics.dcgm.sample.yaml \
  --output env.yaml
```

지표 입력이 없으면 해당 source는 `skipped`로 기록됩니다. 값을 0으로 만들어 내지 않습니다.

## 실제 GPU 검증 체크리스트

자동 테스트는 hang, 비정상 종료, 200 KB 출력, 부분 결과 보존을 재현합니다. 실제 장비에서는
다음 항목을 별도로 기록합니다.

1. 정상 노드에서 driver/CUDA 버전, dmesg, `nvidia-smi -q`, DCGM 지표가 함께 수집되는가
2. `nvidia-smi`가 timeout일 때 제한 시간 안에 반환하고 dmesg 결과를 보존하는가
3. Xid 79/154와 ECC 오류 시 원문 로그 및 수집 시각이 보존되는가
4. 큰 dmesg에서 프로세스 RSS가 출력 크기에 비례해 증가하지 않고 `truncated: true`가 남는가
5. 권한 부족과 명령 부재가 `Unknown`으로 숨지 않고 collection 상태로 설명되는가

물리 장애를 만들기 위한 GPU reset, PCIe hot-unplug, 드라이버 unload는 수집기가 자동 실행하지
않습니다. 장비 운영자의 승인된 실험 절차로 장애를 만들고 T2는 읽기 전용으로 관측합니다.
