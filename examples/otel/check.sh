#!/usr/bin/env bash
# T2 의 OTLP 입구를 **수집기 없이** 확인합니다. curl 과 python3 만 씁니다.
#
#     examples/otel/check.sh                      # http://127.0.0.1:8420
#     examples/otel/check.sh http://t2:8420
#
# 수집기를 먼저 세우고 안 보이면 원인이 둘입니다 — 수집기가 안 보낸 것인지,
# T2 가 안 받은 것인지. 여기서 T2 쪽부터 끊어 놓고 봅니다.
set -u

T2="${1:-${T2:-http://127.0.0.1:8420}}"
here="$(cd "$(dirname "$0")" && pwd)"

say() { printf '\n== %s\n' "$1"; }

say "살아 있나  $T2/health"
curl -fsS "$T2/health" || { echo "서버가 안 떴습니다"; exit 1; }
echo

say "로그 보내기  POST $T2/v1/logs"
python3 "$here/payload.py" logs "$here/sample.log" \
  | curl -fsS -XPOST -H 'Content-Type: application/json' --data-binary @- "$T2/v1/logs"
echo

say "지표 보내기  POST $T2/v1/metrics"
python3 "$here/payload.py" metrics \
  | curl -fsS -XPOST -H 'Content-Type: application/json' --data-binary @- "$T2/v1/metrics"
echo

say "호스트를 안 적으면  (버리고 200 + partialSuccess)"
python3 "$here/payload.py" nohost \
  | curl -fsS -XPOST -H 'Content-Type: application/json' --data-binary @- "$T2/v1/logs"
echo

say "들어왔나  GET $T2/episodes"
curl -fsS "$T2/episodes" | python3 "$here/payload.py" show

say "스스로 안 풀리는 조건  GET $T2/findings"
curl -fsS "$T2/findings" | python3 "$here/payload.py" show

printf '\n끝. 화면은 %s/ 에 있습니다.\n' "$T2"
