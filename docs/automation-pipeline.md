# 자동화 파이프라인 구성도

- `docs/automation-pipeline.pdf` — 보여줄 때 쓰는 것 (A4 가로 2쪽)
- `docs/automation-pipeline.html` — 그 원본. **숫자가 바뀌면 여기를 고칩니다.**

## 다시 뽑는 법

```
"/Applications/Brave Browser.app/Contents/MacOS/Brave Browser" \
  --headless --disable-gpu --no-pdf-header-footer \
  --print-to-pdf=docs/automation-pipeline.pdf \
  "file://$PWD/docs/automation-pipeline.html"
```

크롬 계열이면 아무거나 됩니다. 별도 의존성을 안 넣으려고 이렇게 합니다 —
구성도 하나 때문에 `weasyprint` 를 `pyproject.toml` 에 올리지 않습니다.

## 숫자는 어디서 나오나

```
t2 verify --packs packs | head -1              # 전체 레코드 수
grep -h '^source:' packs/*/issues/*.yaml | sort | uniq -c | sort -rn
```
