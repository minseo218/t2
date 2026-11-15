# 민감정보 보호와 외부 반출

T2의 기본 모드는 로컬 전용입니다. 판정과 수집은 네트워크 클라이언트를 사용하지 않으며,
외부 LLM이나 GitHub로 데이터를 보내는 기능도 v0.1에 포함하지 않습니다.

## 로컬 마스킹 사본

원본은 진단 재현을 위해 로컬에 보관하고, 공유할 사본만 별도로 만듭니다.

```bash
t2 redact \
  --env env.yaml \
  --policy examples/privacy-policy.sample.yaml \
  --output env.redacted.yaml
```

기본으로 제거하는 값:

- OTel resource의 `host.name`, `k8s.node.name`, `k8s.cluster.name`
- IPv4·IPv6 주소와 이메일
- Bearer token, JWT
- token, password, secret, API key 형식의 값
- 정책에 추가한 호스트명과 고객 식별자

버전과 PCI 주소는 진단 근거이므로 보존합니다. 자리표시자는 `<IP_1>`, `<HOST_1>`처럼 한
스냅샷 안에서 일관되게 사용합니다.

## 반출 검토 패키지

`prepare-export`는 실제 전송을 하지 않습니다. 마스킹된 YAML과 감사 기록을 만들어 사람이
내용을 검토할 수 있게 합니다.

```bash
t2 prepare-export \
  --env env.yaml \
  --destination local-review \
  --output export.yaml
```

외부 목적지는 다음 두 조건을 모두 충족해야 합니다.

1. 정책에서 `local_only: false`이고 목적지 hostname이 `allowed_destinations`에 있음
2. 해당 실행에 `--approve`를 명시함

외부는 HTTPS만 허용하며 URL credential, query, fragment는 거부합니다. 정책 허용은 관리자의
지속 설정이고 `--approve`는 매회 사용자의 승인입니다. 어느 하나라도 없으면 패키지를 만들지
않고 거부 사실만 감사 로그에 남깁니다.

## 감사 기록

기본 감사 경로는 `.t2/egress-audit.jsonl`입니다. 각 이벤트에는 다음이 포함됩니다.

- 시각, 목적지, 승인·거부 결과
- 원본과 반출 패키지의 SHA-256
- 유형별 마스킹 건수
- `transmitted: false`
- 이전 이벤트 해시와 현재 이벤트 해시

로그 원문이나 token 값은 감사 기록에 쓰지 않습니다. 감사 파일은 생성 시 소유자만 읽고 쓸
수 있는 권한을 사용합니다.
