# 시뮬레이션용 바탕. 실제 서버에 가깝게 **아무것도 안 깔린 상태**에서 시작합니다.
# t2 를 미리 넣어 두지 않습니다 — install.sh 가 하는 일을 보려는 것이라서입니다.
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-venv python3-pip \
        curl ca-certificates procps tini \
    && rm -rf /var/lib/apt/lists/*

ENTRYPOINT ["/usr/bin/tini", "--"]
