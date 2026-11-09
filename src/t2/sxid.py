"""NVSwitch SXid 오류표에서 레코드 초안을 만듭니다.

SXid는 NVSwitch(HGX·DGX)의 Xid입니다. 멀티 GPU 장비에서 GPU끼리 못 통신하면
여기에 찍힙니다. 단일 GPU 작업은 멀쩡해서 늦게 발견됩니다.

**코드 목록**은 열려 있는 헤더에 있습니다.

    src/common/nvswitch/interface/ctrl_dev_nvswitch.h
    NVSWITCH_ERR_HW_NPORT_INGRESS_CMDDECODEERR = 11001,

**메시지 형식**은 Fabric Manager 사용자 가이드에 있습니다.

    nvidia-nvswitch3: SXid (PCI:0000:c1:00.0): 28006, Non-fatal, Link 46 ...
    https://docs.nvidia.com/datacenter/tesla/fabric-manager-user-guide/

둘 다 문서·소스라 추론이 없습니다. 그래서 `verified`로 냅니다.
Xid와 똑같이 **번호 뒤 쉼표**를 넣습니다 — 안 넣으면 `: 11001,`이 `: 110010`에 걸립니다.

심각도는 **달지 않습니다**(기본 보통). 가이드가 Fatal/Non-Fatal을 나눠놓긴 했는데
그 표를 아직 안 읽었습니다. 추측해서 올리지 않습니다.
"""

from __future__ import annotations

import re
import urllib.request

from .models import Axis, IssueRecord, Reference, Signature, Status

HEADER = (
    "https://raw.githubusercontent.com/NVIDIA/open-gpu-kernel-modules/main"
    "/src/common/nvswitch/interface/ctrl_dev_nvswitch.h"
)
GUIDE = "https://docs.nvidia.com/datacenter/tesla/fabric-manager-user-guide/"

_ENUM = re.compile(r"(NVSWITCH_ERR_HW_[A-Z_0-9]+)\s*=\s*(\d+)")


def fetch(url: str = HEADER, timeout: int = 60) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 — 고정된 https 주소
        return r.read().decode("utf-8", "replace")


def to_records(header: str, guide: str = GUIDE, source: str = HEADER) -> list[IssueRecord]:
    """헤더의 enum 한 줄을 레코드 한 건으로.

    1000의 배수는 **구간 기준점**이지 실제 오류가 아닙니다(`..._HW_NPORT_INGRESS = 11000`).
    건너뜁니다 — 안 그러면 안 나는 오류의 레코드가 생깁니다.
    """
    records: list[IssueRecord] = []
    for name, raw in _ENUM.findall(header):
        code = int(raw)
        if code % 1000 == 0:
            continue

        mnemonic = name.removeprefix("NVSWITCH_ERR_HW_")
        records.append(
            IssueRecord(
                id=f"GPU-SXID-{code}",
                title=f"SXid {code} ({mnemonic})",
                status=Status.VERIFIED,  # 코드도 형식도 문서·소스에서 왔습니다
                decided_by=(Axis.SIGNATURE,),
                signatures=[Signature(source="dmesg", pattern=f"SXid (<PCI_ADDR>): {code},")],
                details=(
                    f"NVSwitch SXid {code}. 식별자 {name}. "
                    "멀티 GPU 장비(HGX·DGX)의 스위치에서 나는 오류입니다. "
                    "자세한 분류는 참조의 Fabric Manager 가이드를 보세요."
                ),
                references=[
                    Reference(url=source, type="ADVISORY"),
                    Reference(url=guide, type="ADVISORY"),
                ],
                source="NVIDIA NVSwitch header",
            )
        )
    return records
