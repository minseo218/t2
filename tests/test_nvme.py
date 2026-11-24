"""리눅스 NVMe 상태 코드표 → 레코드. 네트워크 없이 도는 부분만 봅니다.

문자열은 `constants.c`, 숫자 값은 `nvme.h`, 출력 형식은 `core.c` 에 있습니다.
셋 다 커널 소스라 추론이 없습니다.
"""

from t2.models import Severity, Status
from t2.nvme import to_records

CONSTANTS = '''
static const char * const nvme_ops[] = {
	[nvme_cmd_read] = "Read",
};

static const char * const nvme_statuses[] = {
	[NVME_SC_SUCCESS] = "Success",
	[NVME_SC_INVALID_OPCODE] = "Invalid Command Opcode",
	[NVME_SC_WRITE_FAULT] = "Write Fault",
	[NVME_SC_MYSTERY] = "Mystery Status",
};
'''

HEADER = """
enum nvme_status_code {
	NVME_SC_SUCCESS		= 0x0,
	NVME_SC_INVALID_OPCODE	= 0x1,
	NVME_SC_WRITE_FAULT	= 0x280,
};
"""


def test_success_is_not_a_record() -> None:
    """오류가 아닙니다. 레코드로 만들면 목록만 늘어납니다."""
    assert "LNX-NVME-0000" not in [r.id for r in to_records(CONSTANTS, HEADER)]


def test_statuses_without_a_value_are_skipped() -> None:
    """값을 모르면 분류도 모릅니다. 모르는 채로 레코드를 늘리지 않습니다."""
    assert [r.id for r in to_records(CONSTANTS, HEADER)] == ["LNX-NVME-0001", "LNX-NVME-0280"]


def test_the_signature_is_anchored_to_nvme() -> None:
    """`Internal Error` 같은 흔한 말이 아무 로그에나 걸리면 안 됩니다.

    커널이 `"%s (sct 0x%x / sc 0x%x)"` 로 찍으므로 그 뒤를 붙여 NVMe 줄에서만 걸리게 합니다.
    """
    by_id = {r.id: r for r in to_records(CONSTANTS, HEADER)}
    assert by_id["LNX-NVME-0280"].signatures[0].pattern == "Write Fault (sct 0x2 / sc 0x80)"


def test_two_statuses_with_the_same_name_stay_apart() -> None:
    """커널 표에는 이름이 같은 상태가 있습니다(`Reserved` 가 0x17 과 0x104).

    이름에서 끊으면 두 레코드가 글자까지 같아서 **한 줄에 둘 다** 걸립니다.
    번호까지 넣으면 커널이 찍은 그 코드 하나만 걸립니다.
    """
    from t2.judge import judge
    from t2.models import Environment, Observation

    constants = (
        "static const char * const nvme_statuses[] = {\n"
        '\t[NVME_SC_A] = "Reserved",\n\t[NVME_SC_B] = "Reserved",\n'
        '\t[NVME_SC_C] = "Some Error",\n};\n'
    )
    header = "NVME_SC_A = 0x17,\nNVME_SC_B = 0x104,\nNVME_SC_C = 0x1,\n"
    records = to_records(constants, header)
    patterns = [r.signatures[0].pattern for r in records]
    assert len(set(patterns)) == len(patterns), patterns

    line = "nvme0n1: Read(0x2) @ LBA 0, 8 blocks, Reserved (sct 0x1 / sc 0x4) DNR"
    env = Environment(observations=[Observation(source="dmesg", text=line)])
    got = judge(records, env)
    assert [e.record_id for e in got.evidence] == ["LNX-NVME-0104"]

    # `sc 0x1` 이 `sc 0x17` 의 앞부분이라도 닫는 괄호가 막습니다.
    line = "nvme0n1: Read(0x2) @ LBA 0, 8 blocks, Some Error (sct 0x0 / sc 0x17)"
    env = Environment(observations=[Observation(source="dmesg", text=line)])
    assert judge(records, env).evidence == []


def test_severity_reads_the_status_class() -> None:
    """값의 윗바이트가 분류입니다. 0x280 → 분류 2 = Media and Data Integrity.

    종류를 말하는 분류지 조치를 말하지 않아서 `high` 까지만 올립니다 —
    "하드웨어를 바꿔라"는 우리 판단이라 못 합니다.
    """
    by_id = {r.id: r for r in to_records(CONSTANTS, HEADER)}
    assert by_id["LNX-NVME-0280"].severity is Severity.HIGH
    assert by_id["LNX-NVME-0001"].severity is Severity.MEDIUM


def test_everything_is_promoted() -> None:
    assert all(r.status is Status.VERIFIED for r in to_records(CONSTANTS, HEADER))


def test_both_kernel_files_are_referenced() -> None:
    urls = [r.url for r in to_records(CONSTANTS, HEADER)[0].references]
    assert any("constants.c" in u for u in urls)
    assert any("nvme.h" in u for u in urls)
