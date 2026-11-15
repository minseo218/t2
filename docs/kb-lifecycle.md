# KB 선별, 검증, 갱신

KB의 품질은 레코드 수가 아니라 `Known`을 안전하게 선언할 수 있는 근거로 판단합니다.

## 레코드 선별 기준

다음 필수 조건을 모두 만족하는 사례를 우선 수집합니다.

1. 공식 advisory, 벤더 문서, upstream 코드·이슈처럼 추적 가능한 원천이 있음
2. 사용자가 관측할 수 있는 버전, 로그, 지표, 설정 조건이 있음
3. 확인하거나 실행할 수 있는 해결책 또는 다음 조사 절차가 있음
4. 라이선스와 재사용 범위가 확인됨

우선순위 신호는 `selection.signals`에 기록합니다.

- 중복 리포트 수와 반응 수
- 해결·수정 버전 존재 여부
- 실제 운영 장애 또는 외부 평가 사례 존재 여부
- 오류 유형, 컴포넌트, GPU 할당 계층 등의 태그

원천 사이트의 모든 글을 그대로 `Known`으로 올리지 않습니다. 공식 카탈로그처럼 전체 코드가
제품 의미를 갖는 자료는 전체 수집할 수 있지만, GitHub 이슈·포럼은 위 신호로 선별합니다.

```yaml
selection:
  reason: repeated-production-incident
  tags: [gpu, pcie, kubernetes]
  signals:
    duplicate_reports: 4
    reactions: 17
    fixed_release: true
```

## 검증 단계

`status` 하나로 원문 확인과 판정 정확도를 섞지 않습니다.

```yaml
verification:
  source_verified: true
  rule_validated: true
  reviewer: reviewer@example.com
  reviewed_at: "2026-11-15"
  cases: [external-gpu-001, hard-negative-gpu-004]
```

| 단계 | 의미 |
|---|---|
| draft | 아직 검토되지 않은 초안 |
| `source_verified` | 버전·시그니처·조치가 원문에 실제로 존재함 |
| `rule_validated` | 독립 양성 사례와 hard negative에서 규칙을 시험함 |
| verified + rule validated | `Known` 승격 가능 |

명시적인 `verification`이 있는 새 레코드는 `rule_validated: true`가 아니면 `Known`이 되지
않습니다. 기존 371건은 호환을 위해 legacy `status: verified`로 동작하지만 `t2 kb validate
--strict`가 모두 이행될 때까지 경고합니다.

## 출처와 관계

모든 verified 레코드는 `provenance`와 `references`를 가집니다.

```yaml
provenance:
  source: upstream project
  url: https://example.com/issue/123
  commit: abc123
  retrieved: "2026-11-15"
  license: Apache-2.0

duplicate_of: GPU-0001
supersedes: [GPU-OLD-0001]
related: [GPU-XID-079]
```

업스트림 이슈가 중복으로 닫히면 파일을 삭제하지 않고 `duplicate_of`로 canonical 레코드를
가리킵니다. 중복·철회 레코드는 과거 판정 재현을 위해 남지만 새 `judge`와 `scan`에서는
제외됩니다.

## Pack 버전과 재현성

각 `pack.yaml`은 다음을 선언합니다.

- `version`, `schema_version`
- 호환 엔진 버전 범위
- maintainer와 갱신일

```bash
t2 kb validate --packs packs
t2 kb manifest --packs packs --output packs/manifest.json
t2 kb diff --packs packs --before previous-manifest.json
```

manifest에는 판정에 영향을 주는 모든 Pack 파일과 각 레코드의 SHA-256이 들어갑니다. `judge`
출력에도 KB 전체 해시와 Pack 버전이 표시됩니다. Pack 내용이 바뀌면 버전을 올리고 manifest를
재생성합니다. `kb diff`는 내용이 바뀌었는데 버전이 그대로인 Pack을 실패 처리합니다.

## 갱신 책임과 흐름

1. maintainer가 source 변경분을 수집하고 raw snapshot을 보존
2. 추가·수정·철회·중복 diff 생성
3. 원문 교차검증 후 `source_verified`
4. 외부 평가 사례와 반례를 추가해 `t2 eval`
5. reviewer가 `rule_validated`와 적용 버전 범위를 승인
6. Pack version 상승, manifest 생성, CI 검증
7. 변경된 KB로 동일 환경을 재판정하고 이전 결과와 해시를 함께 보관

수정 버전이 새로 나오면 기존 레코드의 영향 범위와 `modified`를 갱신합니다. 사실이 철회되면
`withdrawn`을 기록하며 파일과 과거 해시는 삭제하지 않습니다.
