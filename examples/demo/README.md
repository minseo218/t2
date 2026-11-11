# 데모 3종

WBS 의 **끝났다는 기준**입니다 — 시나리오 셋이 각각 Known / Possible / Unknown 으로
맞게 판정되는 것. `tests/test_demo.py` 와 CI 가 매번 확인합니다.

```bash
t2 judge --env examples/demo/known.yaml
t2 judge --env examples/demo/possible.yaml
t2 judge --env examples/demo/unknown.yaml
```

| | 무엇을 보여주나 |
|---|---|
| `known` | Xid 48 이 찍혔고 카탈로그에서 기계로 만든 레코드가 걸립니다. **조치까지** 나옵니다 |
| `possible` | 걸리기는 하는데 그 레코드가 `draft` 입니다. **"아직 못 믿는다" 와 "안 걸린다" 는 다릅니다** |
| `unknown` | 조용한 노드. **"이상 없음" 이라고 말하지 않습니다** — 아는 것 중에 없다는 뜻입니다 |

## 라이브에서 먼저 보여줄 것

`known` 부터 하세요. **외부 호출이 0회**라 네트워크가 끊겨도 돕니다
(`tests/test_demo.py` 가 판정 경로에 네트워크가 안 끼는 걸 검사합니다).

## 왜 Incomplete 시나리오가 없나

판정은 넷인데(Known / Possible / Unknown / Incomplete) 데모는 셋입니다.

`Incomplete` 는 **"시그니처는 걸렸는데 버전을 못 받아 판정을 못 한다"** 를 위한
것입니다. 그러려면 두 축을 같이 쓰는 레코드가 있어야 하는데, 지금은 보안 공지가
버전만 주고 Xid 카탈로그가 시그니처만 줍니다. **그런 레코드가 하나도 없습니다.**

엔진도 문서도 설명하는 판정인데 도달할 수가 없다는 뜻이라, 그 사실을
`test_incomplete_cannot_be_reached_by_any_record_today` 에 적어 뒀습니다.
두 축 레코드가 생기면 그 테스트가 깨지고, 그때 네 번째 시나리오를 넣으면 됩니다.

> 시나리오를 **실제 장비에서 재현하는 절차**는 WBS 상 예찬님 몫입니다. 여기 있는
> 셋은 판정이 맞게 나오는지 고정해 두는 것입니다.
