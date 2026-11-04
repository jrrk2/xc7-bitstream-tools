#!/usr/bin/env python3
"""The partial-reconfiguration harness (vc707_atspeed.py) with an FPU, booted over the network.

VexRiscv with --with-fpu --with-rvc (RV32GC, ilp32d in the BIOS), and a small ROM holding only the
BIOS: the kernel, device tree and OpenSBI come by TFTP (boot.json) and the root filesystem
over NFS, so nothing here needs rebuilding when they change.  Everything else, the window, the
test MMCM, the ICAP streamer and the console on its own clock, is the harness's.

Same arguments as vc707_litex.py; --kernel and friends are gone with the ROM payload.
"""
import os
import sys

import vc707_atspeed as at

rl = at.rl
base = rl.base

ROM_SIZE = 0x20000   # the BIOS alone
BOOT_MMCM = tuple(int(v) for v in os.environ.get("BOOT_MMCM", "5,1").split(","))    # (5, 1) is 83.3 MHz; the device tree must say the same (mknetboot.py --sys-clk)


class AtSpeedFpuSoC(at.AtSpeedSoC):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # No ROM payload to boot: the BIOS goes straight to its network boot
        for name in ("ROM_BOOT_ADDRESS", "ROM_TEST_ADDRESS", "ROM_BOOT_PRIORITY", "ROM_BOOT_TIMEOUT"):
            self.constants.pop(name, None)
        # The FPU's paths do not close at the 100 MHz the MMCM is built for: the BIOS retimes it
        # first thing (all outputs together, so the DDR's 1:4 ratio stays), sys = 200 * M / (12 * D)
        self.add_constant("BOOT_MMCM_MULT", BOOT_MMCM[0])
        self.add_constant("BOOT_MMCM_DIV", BOOT_MMCM[1])


def main():
    rest = sys.argv[1:]
    given = {a.split("=")[0] for a in rest if a.startswith("--")}
    defaults = [("--cpu-type", "vexriscv_smp"), ("--cpu-variant", "linux"), ("--cpu-count", "1"),
                ("--hardware-breakpoints", "0"), ("--with-fpu", None), ("--with-rvc", None), ("--with-wishbone-memory", None),
                ("--with-ddr", None), ("--with-ddr64", None), ("--with-ethmin-phy", None),
                ("--l2-size", "131072"), ("--with-led-chaser", None), ("--integrated-rom-size", hex(ROM_SIZE))]
    argv = []
    for opt, value in defaults:
        if opt not in given:
            argv += [opt] if value is None else [opt, value]
    sys.argv = [sys.argv[0]] + argv + rest
    if "--csr-json" not in given:
        out = rest[rest.index("--output-dir") + 1] if "--output-dir" in rest else "build"
        sys.argv += ["--csr-json", os.path.join(out, "csr.json")]
    base.BaseSoC = AtSpeedFpuSoC
    base.main()


if __name__ == "__main__":
    main()
