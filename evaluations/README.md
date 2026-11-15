# 판정 평가 데이터

`t2 eval --cases evaluations/cases`는 같은 입력으로 판정 결과를 재현하고 다음을 측정합니다.

- 전체 정답 일치율
- Known 정밀도·재현율·오탐 수
- Known이어야 했지만 Possible/Incomplete/Unknown으로 남은 수
- 버전 조건이 있는 사례에서 버전을 제거했을 때 잘못 Known이 되는 수
- `external`, `synthetic`, `pack-derived` 출처별 사례 수

평가 파일은 다음 형태입니다.

```yaml
schema_version: 1
cases:
  - id: external-gpu-001
    origin:
      kind: external
      reference: "내부 사고 티켓 또는 공개 원문 URL"
    description: "팀 외부에서 작성한 사례"
    environment:
      components: {nvidia-driver: "535.129.03"}
      observations:
        - {source: dmesg, text: "..."}
    expected:
      verdict: known
      records: [GPU-XID-079]
```

`external`에는 반드시 추적 가능한 `reference`가 있어야 합니다. 공개할 수 없는 내부 사고는
티켓 번호처럼 원문을 찾을 수 있는 식별자를 사용합니다. `pack-derived` 사례만으로 성능을
주장하지 않으며, CI용 smoke 사례와 실제 성능 보고용 외부 사례를 구분합니다.

민감정보가 포함된 원본 로그는 이 디렉터리에 커밋하지 않습니다. 3단계의 전송용 마스킹을
적용한 사본이나 접근 통제된 별도 데이터 저장소를 사용합니다.
