# 실 사용 플로우 구성도

설치(엔진 → 대상 서버) → 장애 판정까지 한 바퀴를 한 장으로 본 것입니다.

- `docs/t2-flow.pdf` — 보여줄 때 쓰는 것 (A4 세로 1쪽)
- `docs/t2-flow.html` — 그 원본. **내용이 바뀌면 여기를 고칩니다.**

## 다시 뽑는 법

```
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --headless --disable-gpu --no-pdf-header-footer \
  --print-to-pdf=docs/t2-flow.pdf \
  "file://$PWD/docs/t2-flow.html"
```

크롬 계열이면 아무거나 됩니다. 1쪽에 맞추려고 `body { zoom: .92 }` 를 걸어 두었습니다 —
내용을 늘리면 쪽수부터 확인하세요.

## 내용이 어디서 나오나

| 쪽의 내용 | 원본 |
|---|---|
| 서버 둘, 설치 옵션 | [deploy/README.md](../deploy/README.md) |
| 수집이 막히는 자리, 서버 운영 | [install.md](install.md) |
| 판정 규칙 | [judging.md](judging.md) |
| pull 이 아니라 push 인 이유 | [decisions.md](decisions.md) · [roadmap.md](roadmap.md) |

레코드 수는 `t2 verify --packs packs | head -1` 로 확인합니다.
