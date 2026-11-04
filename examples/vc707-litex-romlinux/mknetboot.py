#!/usr/bin/env python3
"""A TFTP directory for a network-booted SoC: boot.json, the kernel, OpenSBI and a device tree
that mounts its root over NFS.

    mknetboot.py --csr build/csr.json --kernel Image --opensbi opensbi.bin --out tftp \
                 --server 192.168.1.106 --nfsroot /home/jonathan/vc707-nfsroot

The device tree comes from the SoC's own csr.json, so the ISA string and CSR addresses are
that SoC's.  Same load addresses as mkpayload.py; there is no initramfs.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

KERNEL, DTB, OPENSBI = 0x40000000, 0x40770000, 0x40780000
here = os.path.dirname(os.path.abspath(__file__))
tools = os.path.join(here, "..", "..")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csr", required=True)
    ap.add_argument("--kernel", required=True)
    ap.add_argument("--opensbi", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--server", default="192.168.1.106")
    ap.add_argument("--client", default="192.168.1.50")
    ap.add_argument("--gateway", default="192.168.1.254")
    ap.add_argument("--nfsroot", default=os.path.expanduser("~/vc707-nfsroot"))
    ap.add_argument("--sys-clk", type=int, help="the system clock if the BIOS retimes it (mmcm): timer and CPU frequencies")
    a = ap.parse_args()
    if os.path.getsize(a.kernel) > DTB - KERNEL:
        sys.exit("kernel is %d bytes and the device tree sits %d bytes after its start" %
                 (os.path.getsize(a.kernel), DTB - KERNEL))
    os.makedirs(a.out, exist_ok=True)
    py = os.path.join(tools, ".venv", "bin", "python")
    dts = subprocess.run([py, os.path.join(tools, "litex-deps/litex/litex/tools/litex_json2dts_linux.py"), a.csr],
                         check=True, capture_output=True, text=True).stdout
    uart = re.search(r"earlycon=liteuart,(0x[0-9a-f]+)", dts).group(1)
    args = ("console=liteuart earlycon=liteuart,%s rootwait root=/dev/nfs rw "
            "nfsroot=%s:%s,vers=3,tcp,nolock init=/sbin/init ip=%s:%s:%s:255.255.255.0::eth0:off" %
            (uart, a.server, a.nfsroot, a.client, a.server, a.gateway))
    dts, n = re.subn(r'bootargs = "[^"]*"', 'bootargs = "%s"' % args, dts)
    assert n == 1
    dts, n = re.subn(r"\s*linux,initrd-(start|end)\s*=\s*<[^>]*>;", "", dts)
    assert n == 2, "expected the two initrd properties"
    # json2dts reserves OpenSBI at its own link address; this one reserves its own memory,
    # so only the device tree's page is reserved here (as mkpayload.py)
    dts, n = re.subn(r"opensbi@[0-9a-f]+ \{\s*reg = <0x[0-9a-f]+ 0x[0-9a-f]+>;",
                     "opensbi@%x {\n                reg = <0x%x 0x10000>;" % (DTB, DTB), dts)
    assert n == 1, "json2dts output has no opensbi reservation to move"
    if a.sys_clk:
        built = int(re.search(r"timebase-frequency = <(\d+)>", dts).group(1))
        dts, n = re.subn(r"(<)%d(>)" % built, r"\g<1>%d\g<2>" % a.sys_clk, dts)
        assert n >= 2, "expected the timebase and the CPU clock"
        dts = dts.replace("clock-%d" % built, "clock-%d" % a.sys_clk)
    open(os.path.join(a.out, "netboot.dts"), "w").write(dts)
    subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", os.path.join(a.out, "netboot.dtb"),
                    os.path.join(a.out, "netboot.dts")], check=True)
    shutil.copy(a.kernel, os.path.join(a.out, "Image"))
    shutil.copy(a.opensbi, os.path.join(a.out, "opensbi.bin"))
    with open(os.path.join(a.out, "boot.json"), "w") as f:
        json.dump({"Image": hex(KERNEL), "netboot.dtb": hex(DTB), "opensbi.bin": hex(OPENSBI)}, f, indent=4)
    print(args)


if __name__ == "__main__":
    main()
