#!/usr/bin/env python3
"""GPU 없는 장비에서 dcgm 화면을 띄우기 위한 **가짜 exporter** 입니다.

여기서 나오는 숫자는 전부 지어낸 것입니다. 데모와 화면 작업에만 쓰세요.
진짜 dcgm-exporter 는 NVIDIA 드라이버와 실제 GPU 가 있어야 뜨고, 그게 있는
장비에서는 이 파일을 쓸 이유가 없습니다.

T2 는 숫자의 출처를 모릅니다. :9400/metrics 에서 Prometheus 형식 텍스트를
받으면 그만이라, 팩이 보는 지표 이름만 맞추면 화면이 그대로 삽니다.

    python3 fake-dcgm.py --port 9400 --gpus 2

평소에는 멀쩡한 값을 냅니다. 장애를 보여 줄 때는 깃발 파일을 만듭니다.

    sudo touch /run/t2-demo-dcgm.bad     # 두 번째 GPU 에 DBE 와 remap 실패
    sudo rm   /run/t2-demo-dcgm.bad
"""

import argparse
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BAD = Path("/run/t2-demo-dcgm.bad")

# 팩이 실제로 보는 다섯 개입니다. 더 늘려도 T2 는 안 봅니다.
#   t2 kb 로 확인: packs 안의 metrics.source == dcgm
HELP = {
    "DCGM_FI_DEV_ECC_MODE": ("gauge", "ECC 켜짐 여부"),
    "DCGM_FI_DEV_ECC_SBE_VOL_TOTAL": ("counter", "정정된 단일 비트 오류 누적"),
    "DCGM_FI_DEV_ECC_DBE_VOL_TOTAL": ("counter", "정정 못 한 이중 비트 오류 누적"),
    "DCGM_FI_DEV_ROW_REMAP_FAILURE": ("gauge", "행 재배치 실패"),
    "DCGM_FI_DEV_GPU_TEMP_MARGIN_CELSIUS": ("gauge", "throttle 까지 남은 온도"),
}


def labels(i: int, host: str) -> str:
    return (
        f'gpu="{i}",UUID="GPU-0000face-0000-0000-0000-{i:012d}",'
        f'device="nvidia{i}",modelName="NVIDIA A100-SXM4-40GB",Hostname="{host}"'
    )


def page(gpus: int, host: str, started: float) -> str:
    bad = BAD.exists()
    up = max(0, int(time.time() - started))
    out = []
    for name, (kind, note) in HELP.items():
        out.append(f"# HELP {name} {note}")
        out.append(f"# TYPE {name} {kind}")
        for i in range(gpus):
            lab = labels(i, host)
            if name == "DCGM_FI_DEV_ECC_MODE":
                v = 1
            elif name == "DCGM_FI_DEV_ECC_SBE_VOL_TOTAL":
                # 단일 비트는 멀쩡한 장비에서도 가끔 납니다. 천천히 늘립니다.
                v = up // 600 + i
            elif name == "DCGM_FI_DEV_ECC_DBE_VOL_TOTAL":
                v = 3 if (bad and i == gpus - 1) else 0
            elif name == "DCGM_FI_DEV_ROW_REMAP_FAILURE":
                v = 1 if (bad and i == gpus - 1) else 0
            else:
                v = 8 if (bad and i == gpus - 1) else 31
            out.append(f"{name}{{{lab}}} {v}")
    return "\n".join(out) + "\n"


class Handler(BaseHTTPRequestHandler):
    gpus = 2
    host = "localhost"
    started = time.time()

    def do_GET(self):
        if self.path.split("?")[0] != "/metrics":
            self.send_error(404, "metrics 는 /metrics 에 있습니다")
            return
        body = page(self.gpus, self.host, self.started).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def main():
    import socket

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=9400)
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--gpus", type=int, default=2)
    ap.add_argument("--host", default=socket.gethostname())
    a = ap.parse_args()
    Handler.gpus, Handler.host, Handler.started = a.gpus, a.host, time.time()
    print(f"가짜 dcgm: http://{a.bind}:{a.port}/metrics  GPU {a.gpus}개  호스트 {a.host}")
    ThreadingHTTPServer((a.bind, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
