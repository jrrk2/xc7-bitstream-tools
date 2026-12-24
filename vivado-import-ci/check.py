#!/usr/bin/env python3
"""check.py <design> <result.json>: compare run.sh's result with the design's limits in designs.json.

Exits 0 when the import finished, wrote a bitstream, and no figure is above its limit; otherwise names
each figure that is, and exits 1.  A figure the result lacks (no vivado.bit, so no bit counts) is reported
as not measured, not as a failure.
"""
import json
import os
import sys

here = os.path.dirname(os.path.abspath(__file__))


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    name, path = sys.argv[1], sys.argv[2]
    design = json.load(open(os.path.join(here, "designs.json")))[name]
    r = json.load(open(path))
    bad = []
    if "failed_at" in r:
        bad.append("the flow stopped at %s" % r["failed_at"])
    else:
        if r.get("nextpnr_rc") != 0:
            bad.append("nextpnr exited %s: %s" % (r.get("nextpnr_rc"), r.get("error", "")))
        if not r.get("bitstream"):
            bad.append("no bitstream")
    for k, limit in design["max"].items():
        v = r.get(k)
        if v is None:
            print("  %-18s not measured (limit %d)" % (k, limit))
        elif v > limit:
            print("  %-18s %d  OVER the limit %d" % (k, v, limit))
            bad.append("%s %d > %d" % (k, v, limit))
        else:
            print("  %-18s %d  (limit %d)" % (k, v, limit))
    if bad:
        print("FAIL %s: %s" % (name, "; ".join(bad)))
        return 1
    print("PASS %s (%ss)" % (name, r.get("seconds", "?")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
