# 공유용 문서

| 파일 | 누구에게 |
|---|---|
| `t2-overview.pdf` (5쪽) | **처음 보는 사람.** T2가 뭔지 → 팩 구조 → 자동화 → CI → 회의 결정 |
| `automation-pipeline.pdf` (2쪽) | 파이프라인과 CI만 자세히 |
| `design-trigger-required.md` + `.pdf` | **채택한 설계** (예찬 작성). 구현 전 |

둘 다 옆의 `.html` 에서 뽑습니다. **숫자가 바뀌면 HTML을 고치고 다시 뽑습니다.**

```
"/Applications/Brave Browser.app/Contents/MacOS/Brave Browser" \
  --headless --disable-gpu --no-pdf-header-footer \
  --print-to-pdf=docs/t2-overview.pdf \
  "file://$PWD/docs/t2-overview.html"
```

크롬 계열이면 아무거나 됩니다. 구성도 하나 때문에 `weasyprint` 를
`pyproject.toml` 에 올리지 않으려고 이렇게 합니다.

## 숫자는 어디서

```
t2 verify --packs packs | head -1
grep -h '^source:' packs/*/issues/*.yaml | sort | uniq -c | sort -rn
```
