from pathlib import Path

from t2.nvlink5 import decode, load, parse


def _line(err_status: int) -> str:
    return (
        "NVRM: Xid (PCI:0000:3b:00): 144, SAW_MVB Fatal XC0 i0 Link 05 "
        f"(0x00000001 0x{err_status:08x} 0x0 0x0 0x0 0x0)"
    )


def test_same_xid_uses_error_status_to_choose_action() -> None:
    table = load(Path("packs/nvidia-gpu/nvlink5.yaml"))
    ignored = decode(parse(_line(1)), table, driver="575.51.02")
    reset = decode(parse(_line(2)), table, driver="575.51.02")

    assert ignored.settled and ignored.rows[0].immediate == "IGNORE"
    assert reset.settled and reset.rows[0].immediate == "RESET_GPU"


def test_non_nvlink5_xid_is_not_decoded() -> None:
    assert parse("NVRM: Xid (PCI:0000:3b:00): 79, GPU has fallen off the bus") is None
