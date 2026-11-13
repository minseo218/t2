"""NVIDIA Xid Catalog(xlsx) → packs/nvidia-gpu/issues/GPU-XID-*.yaml

공식 카탈로그 한 장에서 레코드를 만듭니다. 사람이 손으로 쓰는 값은 없습니다.

    pip install openpyxl pyyaml
    python tools/import/xid.py                      # 공식 URL에서 받아서 생성
    python tools/import/xid.py --xlsx Xid-Catalog.xlsx
    python tools/import/xid.py --check              # 생성물이 원본과 같은지만 검사 (CI용)

카탈로그의 Xid를 **전부** 옮깁니다(172건, 2026-11-04 판 기준). 예전 장비·앞으로 들일 장비도 대상이라서입니다.
  - Description이 "Unused"인 Xid(Ampere 이후 GPU에서 안 쓰는 번호)도 넣고, Volta 이전 GPU용 예전 Xid
    목록의 설명과 원인 후보를 붙입니다(xid_catalog_text.json의 pre_ampere_listing).
  - 즉시 조치가 IGNORE인 Xid도 넣습니다 — 찍혔을 때 "알려진 Xid, 조치 불필요"라고 답해야 합니다.
  - 카탈로그에 조치 분류가 아직 없는 Xid(162~172)는 NOT_DEFINED로 표시하고 조치를 지어내지 않습니다.

레코드에 담는 것은 원본의 사실입니다 — 코드, 이름, 설명 한 줄, 적용 GPU, 조치 분류.
workaround에는 공통 확인 명령과 핵심 조치, 복구 확인만 2~4줄로 요약합니다.
상세 설명과 벤더 원문은 workaround에 반복하지 않습니다.
ID는 Xid 번호 그대로입니다(GPU-XID-079). ids.yaml 대장을 쓰지 않습니다.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import re
import sys
import urllib.request
from pathlib import Path

CATALOG_URL = "https://docs.nvidia.com/deploy/xid-errors/Xid-Catalog.xlsx"
PAGE_URL = "https://docs.nvidia.com/deploy/xid-errors/analyzing-xid-catalog.html"
OUT_DIR = Path(__file__).resolve().parents[2] / "packs" / "nvidia-gpu" / "issues"
PREFIX = "GPU-XID-"
TEXT_FILE = Path(__file__).with_name("xid_catalog_text.json")
NVLINK_XIDS = {74, 136, 144, 145, 146, 147, 148, 149, 150, 155}

# 시트 "Xids"의 머리글. 줄바꿈·공백 차이는 무시하고 찾습니다.
COLUMNS = {
    "code": "Code",
    "mnemonic": "Mnemonic",
    "description": "Description",
    "a100": "Applies to A100",
    "h100": "Applies to H100",
    "b100": "Applies to B100",
    "gb200": "Applies to GB200",
    "immediate": "Resolution Bucket (Immediate Action)",
    "investigatory": "Resolution Bucket (Investigatory Action)",
    "xid154": "Xid 154 linkage",
}
GPUS = [("a100", "A100"), ("h100", "H100"), ("b100", "B100"), ("gb200", "GB200")]

# 카탈로그 "Resolution Buckets" 시트의 분류. 모르는 분류가 나오면 멈춥니다 —
# 추측해서 설명을 붙이지 않습니다.
BUCKETS = {
    "CONTACT_SUPPORT": "지원 조직(NVIDIA 또는 서버 벤더)에 추가 조사를 요청합니다.",
    "RESTART_APP": "애플리케이션을 재시작합니다. GPU 리셋이나 서버 재부팅은 필요하지 않습니다.",
    "RESET_GPU": "GPU를 리셋합니다. 서버 재부팅은 필요하지 않습니다. 리셋 가능 조건은 NVIDIA GPU Debug Guidelines를 봅니다.",
    "RESTART_BM": "서버(베어메탈)를 재부팅합니다.",
    "RESTART_VM": "해당 GPU를 쓰는 VM을 재시작합니다. GPU 리셋이나 서버 재부팅은 필요하지 않습니다.",
    "CHECK_MECHANICALS": "GPU 장착 상태와 전원 등 연결부가 단단히 체결돼 있는지 확인합니다.",
    "UPDATE_SWFW": "펌웨어와 소프트웨어를 최신 버전으로 올립니다.",
    "CHECK_UVM": "UVM/vGPU를 쓰면 GPU를 리셋하고, 아니면 조치하지 않습니다.",
    "XID_154": "함께 기록된 Xid 154의 복구 안내를 따릅니다.",
    "WORKFLOW_XID_45": "단독이면 Fabric Manager를 재시작하고, 다른 Xid와 함께 나오면 그 Xid의 조치를 따릅니다.",
    "WORKFLOW_XID_48": "단독이면 GPU를 리셋하고, Xid 63/64와 함께 나오면 드레인 후 리셋합니다.",
    "WORKFLOW_XID_13": "같은 TPC/GPC에서 반복되면 하드웨어 진단(DCGM EUD, 필드 진단)을, 단발이면 애플리케이션을 점검합니다.",
    "WORKFLOW_XID_31": "같은 GPU에 반복되면 하드웨어 진단을, 여러 GPU에 흩어지면 애플리케이션을 점검합니다.",
    "WORKFLOW_NVLINK_ERR": "Xid 메시지의 레지스터 값을 해석해 조치를 정합니다.",
    "WORKFLOW_NVLINK5_ERR": "Xid 메시지를 카탈로그의 \"Xid 144-150 Decode\" 표로 해석해 조치를 정합니다.",
    "CHECK_APP/CUDA": "애플리케이션이 잘못된 데이터나 방식으로 GPU와 통신했을 가능성이 큽니다. 로그의 PID로 원인 프로세스를 찾고, 드라이버 문제로 보이면 이슈를 보고합니다.",
    "INVESTIGATE_SW": "사용자 또는 NVIDIA 소프트웨어 문제를 조사합니다. 로그의 PID로 원인 프로세스를 추적할 수 있습니다.",
    "INVESTIGATE_SW_USER": "예상하지 못한 경우 소프트웨어나 사용자 조작을 조사합니다.",
    "INVESTIGATE_LINK_SI": "GB200 Resiliency Service Flow에 따라 링크 상태를 조사합니다.",
    "IGNORE": "조치가 필요하지 않습니다.",
    "NOT_DEFINED": "NVIDIA 카탈로그에 아직 정해진 조치가 없습니다. NVIDIA 설명(있으면)을 보고 판단하고, 필요하면 지원 조직에 문의합니다.",
    "IGNORE (sympathetic)": "다른 오류에 동반되는 부수 오류입니다. 다른 오류부터 처리하고, 단독으로 나오면 이슈를 보고합니다.",
    "SYMPATHETIC_REPORT_SOLO": "다른 오류에 동반되는 부수 오류입니다. 다른 오류부터 처리하고, 단독으로 나오면 이슈를 보고합니다.",
    "N/A Informational only regarding another Xid": "정보성입니다. 함께 기록된 다른 Xid의 조치를 따릅니다.",
    "Solo: RESTART_FM Not Solo: IGNORE (follow other Xid)": "단독이면 Fabric Manager를 재시작하고, 다른 Xid와 함께 나오면 그 Xid의 조치를 따릅니다.",
    "XID_137_FLOW": "원격 MMU 오류로 대개 애플리케이션 버그입니다. cuda-gdb 등으로 애플리케이션을 점검합니다.",
}


# 분류별 실제 절차 — T2가 nvidia-smi 매뉴얼, NVIDIA GPU Debug Guidelines, Kubernetes 문서를 근거로 썼습니다.
# 여기 없는 분류(WORKFLOW_* 등)는 레코드에 붙는 NVIDIA 원문 절차를 따릅니다.
BUCKET_STEPS = {
    "RESTART_APP": [
        "Xid 메시지의 pid로 원인 프로세스를 찾습니다(nvidia-smi --query-compute-apps=pid,process_name,gpu_bus_id --format=csv).",
        "그 애플리케이션(파드)을 다시 시작합니다 — kubectl -n <네임스페이스> delete pod <파드>. GPU 리셋이나 서버 재부팅은 필요 없습니다.",
    ],
    "RESET_GPU": [
        "kubectl cordon <노드>로 새 작업을 막고, 그 GPU를 쓰는 파드를 옮기거나 끝냅니다(노드 전체면 kubectl drain <노드> --ignore-daemonsets --delete-emptydir-data).",
        "nvidia-smi --query-compute-apps=pid,process_name,gpu_bus_id --format=csv로 그 GPU를 쓰는 프로세스가 없는지 확인합니다. DCGM·모니터링 에이전트가 GPU를 잡고 있으면 잠시 멈춥니다.",
        "nvidia-smi -r -i <PCI 주소>로 GPU를 리셋합니다. 리셋 가능 조건과 제약은 NVIDIA GPU Debug Guidelines를 따릅니다.",
        "리셋이 실패하면 서버를 재부팅합니다. 끝나면 nvidia-smi로 상태를 확인하고 kubectl uncordon <노드>.",
    ],
    "RESTART_BM": [
        "kubectl cordon <노드>, kubectl drain <노드> --ignore-daemonsets --delete-emptydir-data로 워크로드를 옮깁니다.",
        "서버를 재부팅합니다.",
        "재부팅 뒤 nvidia-smi에 모든 GPU가 보이는지, 같은 Xid가 다시 나지 않는지 확인하고 kubectl uncordon <노드>.",
    ],
    "RESTART_VM": [
        "그 GPU를 할당한 VM을 다시 시작합니다. GPU 리셋이나 서버 재부팅은 필요 없습니다(베어메탈 노드에는 해당하지 않습니다).",
    ],
    "CONTACT_SUPPORT": [
        "그 노드에서 nvidia-bug-report.sh를 실행해 로그 묶음(nvidia-bug-report.log.gz)을 만듭니다.",
        "로그 묶음과 Xid 메시지 원문을 NVIDIA 또는 서버 벤더에 보내 조사를 요청합니다.",
    ],
    "CHECK_MECHANICALS": [
        "kubectl drain 후 서버를 끄고, 서버 벤더 절차에 따라 GPU 장착 상태와 보조 전원 케이블 체결을 확인합니다.",
    ],
    "UPDATE_SWFW": [
        "GPU 드라이버와 펌웨어(VBIOS 등)를 지원되는 최신 버전으로 올립니다.",
    ],
    "IGNORE": [
        "조치하지 않습니다. 같은 시각에 다른 Xid가 있으면 그 Xid의 조치를 따릅니다.",
    ],
    "NOT_DEFINED": [
        "NVIDIA 카탈로그에 이 Xid의 조치 분류가 아직 없습니다. T2도 조치를 정하지 않았습니다.",
        "아래 NVIDIA 설명(있으면)을 보고 판단하고, 반복되거나 영향이 있으면 nvidia-bug-report.sh로 로그를 모아 NVIDIA 또는 서버 벤더에 문의합니다.",
    ],
}
BUCKET_STEPS["WORKFLOW_XID_48"] = [
    "같은 시각의 Xid 63·64를 확인합니다. Xid 48만 났으면 GPU를 리셋하고, 63·64와 함께 났으면 노드를 drain한 뒤 리셋합니다(NVIDIA: Solo RESET_GPU, w/ 63 or 64 DRAIN_AND_RESET).",
    *BUCKET_STEPS["RESET_GPU"],
    "반복되면 NVIDIA 원문의 조사 절차(필드 진단, SRAM 임계값 확인)를 따릅니다.",
]
BUCKET_STEPS["WORKFLOW_XID_45"] = [
    "같은 시각에 다른 Xid가 있으면 그 Xid의 조치를 따르고 이 Xid는 무시합니다.",
    "Xid 45만 났으면 Fabric Manager를 다시 시작합니다 — systemctl restart nvidia-fabricmanager (NVSwitch가 있는 HGX 서버).",
]
_RECHECK = "재발하거나 예상하지 못한 경우: "
_XID_171_172_STEPS = [
    "NVIDIA 설명상 Xid 48(복구 불가 ECC 오류)에 덧붙어 DRAM인지 SRAM인지 알려주는 Xid입니다. "
    "같은 시각의 Xid 48 레코드(GPU-XID-048)의 조치를 따릅니다.",
    "Xid 48의 조사 절차에서 FB(DRAM)면 Xid 63/64 안내를, SRAM이면 SRAM 오류 임계값 확인을 "
    "따를 때 이 구분을 씁니다.",
]


def _catalog_text() -> dict:
    return json.loads(TEXT_FILE.read_text(encoding="utf-8"))


def _norm(text: str) -> str:
    return " ".join(text.split())


def _original_bucket(name: str, text: dict) -> str:
    table = {_norm(k): v for k, v in text["resolution_buckets"].items()}
    if _norm(name) not in table:
        raise SystemExit(f"카탈로그 웹 페이지에 없는 조치 분류입니다: {name!r}")
    return table[_norm(name)]


def _steps(name: str) -> list[str]:
    if name in BUCKET_STEPS:
        return BUCKET_STEPS[name]
    return [_bucket(name)]


def workaround_lines(row: dict[str, str], text: dict) -> list[str]:
    del text  # 원문은 생성 검증에 쓰지만 짧은 workaround에는 넣지 않습니다.
    immediate = immediate_of(row)
    summary = _bucket(immediate)
    steps = list(_XID_171_172_STEPS if int(row.get("code", 0)) in (171, 172) else _steps(immediate))
    investigatory = row.get("investigatory", "").strip()
    if (
        investigatory
        and _norm(investigatory) != _norm(immediate)
        and _bucket(investigatory) != summary
    ):
        steps.extend(f"{_RECHECK}{step}" for step in _steps(investigatory))
    lines = [
        summary,
        '(그 노드) journalctl -k -b | grep -i xid   '
        '(Xid 번호·PCI 주소·같은 시각의 다른 Xid. Xid 154가 함께 있으면 그 복구 안내가 우선합니다)',
    ]
    if len(steps) <= 3:
        action = " ".join(steps)
        return [*lines, action]

    primary = next(
        (
            step
            for step in steps[1:]
            if any(
                token in step
                for token in ("nvidia-smi -r", "서버를 재부팅", "다시 시작", "재시작", "올립니다", "교체")
            )
        ),
        steps[1],
    )
    recovery = next(
        (
            step
            for step in reversed(steps)
            if any(token in step for token in ("끝나면", "재부팅 뒤", "리셋이 실패", "복구 후"))
        ),
        steps[-1],
    )
    action = primary if immediate.startswith("WORKFLOW_") else f"{steps[0]} {primary}"
    lines.extend((action, recovery))
    return lines


def _flat(value: object) -> str:
    """셀 값의 줄바꿈과 겹친 공백을 한 칸으로 접습니다."""
    return re.sub(r"\s+", " ", str(value if value is not None else "")).strip()


def read_rows(data: bytes) -> list[dict[str, str]]:
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb["Xids"]
    rows = list(ws.iter_rows(values_only=True))
    header = [_flat(h) for h in rows[0]]
    index = {}
    for key, name in COLUMNS.items():
        if name not in header:
            raise SystemExit(f"카탈로그 형식이 바뀌었습니다. 열을 찾지 못했습니다: {name!r}")
        index[key] = header.index(name)
    out = []
    for raw in rows[1:]:
        if raw is None or raw[index["code"]] in (None, ""):
            continue
        row = {key: _flat(raw[i]) for key, i in index.items()}
        row["code"] = str(int(float(row["code"])))  # 숫자 셀이 79.0으로 읽혀도 79
        out.append(row)
    return out


def selected(row: dict[str, str]) -> bool:
    """전부 옮깁니다. 거르는 기준이 생기면 여기에 둡니다."""
    return True


NOT_DEFINED = "NOT_DEFINED"


def immediate_of(row: dict[str, str]) -> str:
    """카탈로그에 즉시 조치가 비어 있으면 NOT_DEFINED."""
    return row["immediate"] or NOT_DEFINED


def _bucket(name: str) -> str:
    if name not in BUCKETS:
        raise SystemExit(f"모르는 조치 분류입니다: {name!r} — BUCKETS에 추가하세요")
    return BUCKETS[name]


def _q(text: str) -> str:
    """YAML 큰따옴표 문자열. JSON 문자열은 그대로 유효한 YAML입니다."""
    return json.dumps(text, ensure_ascii=False)


def record_id(code: str) -> str:
    return f"{PREFIX}{int(code):03d}"


def title_of(row: dict[str, str], text: dict) -> str:
    """Unused면 예전 GPU 문서의 설명을 괄호로 붙입니다. 그것도 없으면 Unused 그대로."""
    title = f"Xid {int(row['code'])} — {row['description']}"
    if row["description"] == "Unused":
        old = [o["failure"] for o in text.get("pre_ampere_listing", {}).get(row["code"], [])
               if o["failure"] not in ("Unused", "Reserved")]
        if old:
            title += f" (예전 GPU: {' / '.join(old)})"
    return title


def render(row: dict[str, str], retrieved: str, text: dict | None = None) -> str:
    text = text if text is not None else _catalog_text()
    code = int(row["code"])
    aliases = [a.strip() for a in row["mnemonic"].split(" / ") if a.strip()]
    gpus = ", ".join(label for key, label in GPUS if row[key].upper().startswith("Y"))

    details = [f"Mnemonic: {row['mnemonic']}"]
    details.append(f"적용 GPU: {gpus}" if gpus else "적용 GPU: 카탈로그상 A100·H100·B100·GB200 모두 해당 없음")
    if row["description"] == "Unused" and not gpus:
        details.append("카탈로그 표시: Unused — Ampere 이후 GPU에서는 쓰지 않는 번호입니다(Volta 이전 GPU용).")
    elif row["description"] == "Unused":
        details.append("카탈로그 표시: 설명은 Unused이지만 적용 GPU는 위와 같이 표시돼 있습니다. NVIDIA 설명 원문을 함께 봅니다.")
    for old in text.get("pre_ampere_listing", {}).get(str(code), []):
        causes = ", ".join(old["causes"]) or "표시 없음"
        details.append(f"예전 GPU 문서(Volta 이전): {old['failure']} · 원인 후보: {causes}")
    if row["xid154"]:
        details.append(f"Xid 154 연계: {row['xid154']}")

    workaround = workaround_lines(row, text)

    lines = [
        "# 자동 생성 — tools/import/xid.py. 직접 고치지 말고 변환기를 다시 돌리세요.",
        f"id: {record_id(row['code'])}",
        f"title: {_q(title_of(row, text))}",
        "status: verified",
        "decided_by: [signature]",
        "known_when: signature",
        "aliases: [" + ", ".join(aliases) + "]",
        "",
        "# 쉼표까지 넣어야 Xid 13이 Xid 130~139에 걸리지 않습니다.",
        "signatures:",
        "  - source: dmesg",
        f"    pattern: {_q(f'Xid (PCI:<PCI_ADDR>): {code},')}",
        "",
        "details: |",
        *[f"  {d}" for d in details],
        "",
        "workaround: |",
        *[f"  {w}" for w in workaround],
        "",
        "references:",
        f"  - {PAGE_URL}",
        "  - https://docs.nvidia.com/deploy/gpu-debug-guidelines/index.html",
        "",
        "provenance:",
        "  source: NVIDIA Xid Catalog",
        f"  url: {CATALOG_URL}",
        f"  retrieved: \"{retrieved}\"",
        "",
    ]
    return "\n".join(lines)


def verify(path: Path, row: dict[str, str]) -> list[str]:
    """생성물을 다시 읽어 원본과 대조합니다. 하나라도 어긋나면 이유를 돌려줍니다."""
    import yaml

    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    code = int(row["code"])
    wrong = []
    if doc["id"] != record_id(row["code"]):
        wrong.append("id")
    if not doc["title"].startswith(f"Xid {code} — {row['description']}"):
        wrong.append("title")
    if doc["signatures"] != [{"source": "dmesg", "pattern": f"Xid (PCI:<PCI_ADDR>): {code},"}]:
        wrong.append("signatures")
    expected = workaround_lines(row, _catalog_text())
    if doc["workaround"].splitlines() != expected:
        wrong.append("workaround")
    if row["mnemonic"] not in doc["details"]:
        wrong.append("details")
    return wrong


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--xlsx", help="내려받은 카탈로그 파일. 없으면 공식 URL에서 받습니다")
    p.add_argument("--out", default=str(OUT_DIR))
    p.add_argument("--date", default=dt.date.today().isoformat(), help="provenance.retrieved")
    p.add_argument("--check", action="store_true", help="쓰지 않고 기존 파일이 원본과 같은지만 봅니다")
    args = p.parse_args(argv)

    data = Path(args.xlsx).read_bytes() if args.xlsx else urllib.request.urlopen(CATALOG_URL).read()
    print(f"카탈로그 sha256={hashlib.sha256(data).hexdigest()}")

    rows = [r for r in read_rows(data) if selected(r)]
    out = Path(args.out)
    problems: list[str] = []

    if args.check:
        for row in rows:
            path = out / f"{record_id(row['code'])}.yaml"
            if not path.is_file():
                problems.append(f"{path.name}: 없음")
                continue
            problems += [f"{path.name}: {w}" for w in verify(path, row)]
        extra = {f.name for f in out.glob(f"{PREFIX}*.yaml")} - {f"{record_id(r['code'])}.yaml" for r in rows}
        problems += [f"{name}: 원본에 없는 레코드" for name in sorted(extra)]
    else:
        out.mkdir(parents=True, exist_ok=True)
        for old in out.glob(f"{PREFIX}*.yaml"):
            old.unlink()  # 카탈로그에서 빠진 코드가 남지 않게 지우고 다시 씁니다
        for row in rows:
            path = out / f"{record_id(row['code'])}.yaml"
            path.write_text(render(row, args.date), encoding="utf-8")
            problems += [f"{path.name}: {w}" for w in verify(path, row)]

    if problems:
        print("원본과 다릅니다:", *problems, sep="\n  ")
        return 1
    print(f"{len(rows)}건 {'일치' if args.check else '생성·검증 완료'} → {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
