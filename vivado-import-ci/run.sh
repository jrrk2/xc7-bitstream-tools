#!/bin/bash
# run.sh <capture dir> <work dir>: nextpnr's Vivado placement and route import, from captured files to a
# bitstream, with no Vivado and no RapidWright.  The capture holds what those two wrote (capture/README.md):
#
#   route.edf[.xz]     Vivado's netlist of the routed checkpoint (write_edif)
#   route.xml[.xz]     RapidWright's dump of its sites, cells, bels and pins
#   route.routes[.xz]  RapidWright's dump of the pips of each net
#   pins.xdc           the ports' package pins and I/O standards
#   vivado.bit[.xz]    optional: Vivado's bitstream, to count the bits that differ
#
# The steps: edif2json -> constbits -> match -> mkpre, vivroutes2nx, ffroutethru -> nextpnr with Vivado's
# placement and routes locked -> FASM -> frames -> bitstream -> bit comparison.  It writes result.json in the work
# dir, which check.py compares with the design's expected figures.
#
# Tools, by environment (defaults are this repository's own builds):
#   NEXTPNR_SRC   nextpnr source tree; its himbaechel/uarch/xilinx/vivado_import has the import scripts
#   NEXTPNR       nextpnr-himbaechel built from it, with the xc7vx485t chipdb
#   CHIPDB        that chipdb (default: next to NEXTPNR, as the build puts it)
#   PRJXRAY_DB    prjxray-db checkout
#   EDIF2JSON     System-Verilog-suite's edif2json.exe
#   PYTHON        a Python with prjxray's requirements (make setup)
#   FASM2FRAMES   command "<fasm> <frames>" to assemble frames (default: prjxray's fasm2frames, fast parser)
#   XRAY_TOOLS    directory with prjxray's xc7frames2bit and bitread
#   THREADS       nextpnr threads (default 4)
set -euo pipefail
CAP=$(realpath "$1"); W=$2
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd); ROOT=$(dirname "$HERE")
: "${NEXTPNR_SRC:=$ROOT/nextpnr}"
: "${NEXTPNR:=$ROOT/build/nextpnr-himbaechel}"
: "${CHIPDB:=$(dirname "$NEXTPNR")/himbaechel/uarch/xilinx/chipdb-xc7vx485t.bin}"
: "${PRJXRAY_DB:?set PRJXRAY_DB to a prjxray-db checkout}"
: "${EDIF2JSON:=$ROOT/System-Verilog-suite/_build/default/edif2json/edif2json.exe}"
: "${PYTHON:=$ROOT/.venv/bin/python}"
: "${XRAY_TOOLS:=$ROOT/prjxray/build/tools}"
: "${THREADS:=4}"
# the steps run in the work dir: make every path absolute
for v in NEXTPNR_SRC NEXTPNR CHIPDB PRJXRAY_DB EDIF2JSON XRAY_TOOLS; do
  printf -v "$v" '%s' "$(realpath -ms "${!v}")"
done
case $PYTHON in */*) PYTHON=$(realpath -ms "$PYTHON");; esac
W=$(realpath -ms "$W")
PART=xc7vx485tffg1761-2
DB=$PRJXRAY_DB/virtex7; PARTYAML=$DB/$PART/part.yaml; TG=$DB/xc7vx485t/tilegrid.json
V=$NEXTPNR_SRC/himbaechel/uarch/xilinx/vivado_import
mkdir -p "$W"; cd "$W"
T0=$(date +%s)
step() { echo "== $(date +%T) +$(( $(date +%s) - T0 ))s $*"; }
fail() { echo "FAILED at $1"; python3 - "$1" <<'PY'
import json,sys
json.dump({"failed_at": sys.argv[1]}, open("result.json","w"), indent=1)
PY
exit 1; }

echo "nextpnr $NEXTPNR"; echo "chipdb $CHIPDB"; echo "prjxray-db $PRJXRAY_DB"; echo "edif2json $EDIF2JSON"
echo "python $PYTHON"; echo "assembler ${FASM2FRAMES:-prjxray fasm2frames}"
step "unpack $CAP"
for f in route.edf route.xml route.routes vivado.bit; do
  if [ -f "$CAP/$f.xz" ]; then xz -dc "$CAP/$f.xz" > $f
  elif [ -f "$CAP/$f" ]; then ln -sf "$CAP/$f" $f; fi
done
cp "$CAP/pins.xdc" pins.xdc
for f in route.edf route.xml route.routes; do [ -s $f ] || fail "unpack ($f missing)"; done
TOP=$(head -c 2000 route.xml | grep -o 'top="[^"]*"' | head -1 | cut -d'"' -f2)
XPART=$(head -c 2000 route.xml | grep -o 'part="[^"]*"' | head -1 | cut -d'"' -f2)
[ "$XPART" = "$PART" ] || fail "part ($XPART; only $PART is supported)"
echo "top $TOP"

step edif2json
"$EDIF2JSON" route.edf "$TOP" top.json > edif2json.log 2>&1 || fail edif2json
python3 "$V/constbits.py" top.json top_c.json > constbits.log 2>&1 || fail constbits

step "match and inputs"
python3 "$V/match.py" route.xml top_c.json route.match.preplaced > match.log 2>&1 || fail match
python3 "$V/mkpre.py" route.match.preplaced top_c.json route.preplaced > mkpre.log 2>&1 || fail mkpre
python3 "$V/vivroutes2nx.py" route.routes "$TG" route.vroutes > vivroutes2nx.log 2>&1 || fail vivroutes2nx
python3 "$V/ffroutethru.py" route.xml route.ffroutethru > ffroutethru.log 2>&1 || fail ffroutethru
for f in route.match.lutpins route.match.carrydi route.match.routethru; do [ -e $f ] || : > $f; done
# Vivado's bus ports are "p[0]"; the netlist edif2json writes may call them "p_0_"
python3 - <<'PY' || fail xdc
import json, re
m = json.load(open("top_c.json"))["modules"]; ports = set(m[next(iter(m))]["ports"])
def ren(mm):
    n = mm.group(1); alt = re.sub(r"\[(\d+)\]$", r"_\1_", n)
    return "[get_ports {%s}]" % (alt if n not in ports and alt in ports else n)
open("top.xdc", "w").write(re.sub(r"\[get_ports \{([^}]*)\}\]", ren, open("pins.xdc").read()))
PY

step "nextpnr (Vivado's placement and routes locked)"
set +e
"$NEXTPNR" --device $PART --chipdb "$CHIPDB" -o xdc=top.xdc --json top_c.json \
  --placer-heap-timingweight 100 --placer-heap-congestion-spread --placer-heap-cell-placement-timeout 360000 -v \
  -o clock-tree=on -o bram-place=on --router router2 --timing-allow-fail --threads "$THREADS" \
  -o preplaced=route.preplaced -o preplaced-share=1 -o preplaced-why=why.txt -o ff-x-share-5ff=on \
  -o ff-routethru-ref=route.ffroutethru \
  -o vivado-routes=route.vroutes -o vivado-routes-why=vr_why.txt -o lut-pins=route.match.lutpins \
  -o carry-di-ref=route.match.carrydi -o lut-routethru-ref=route.match.routethru \
  -o vivado-routes-strength=locked -o fasm=top.fasm > pnr.log 2>&1
rc=$?
set -e
if [ $rc -ne 0 ] || [ ! -s top.fasm ]; then
  grep -m1 '^ERROR' pnr.log || tail -3 pnr.log
fi

if [ $rc -eq 0 ] && [ -s top.fasm ]; then
  step "FASM -> frames -> bitstream"
  if [ -n "${FASM2FRAMES:-}" ]; then
    $FASM2FRAMES top.fasm top.frames > fasm2frames.log 2>&1 || fail fasm2frames
  else
    "$PYTHON" "$ROOT/scripts/fasm2frames_fast.py" --db-root "$DB" --part $PART top.fasm top.frames \
      > fasm2frames.log 2>&1 || fail fasm2frames
  fi
  # NoWait: the DCI wait xc7frames2bit adds for a design that uses DCI hangs startup on this board's designs
  "$XRAY_TOOLS/xc7frames2bit" --part_file "$PARTYAML" --part_name $PART --match_cycle NoWait \
    --frm_file top.frames --output_file nextpnr.bit > frames2bit.log 2>&1 || fail xc7frames2bit
  if [ -s vivado.bit ]; then
    step "bit comparison with Vivado's"
    for b in nextpnr vivado; do
      "$XRAY_TOOLS/bitread" -part_file "$PARTYAML" -o $b.raw -z -y $b.bit > /dev/null 2>&1 || fail "bitread $b"
      LC_ALL=C sort -u $b.raw > $b.bits; rm -f $b.raw
    done
  fi
fi

step result
python3 - "$rc" "$TOP" "$(( $(date +%s) - T0 ))" <<'PY'
import json, os, re, subprocess, sys
rc, top, secs = int(sys.argv[1]), sys.argv[2], int(sys.argv[3])
r = {"top": top, "nextpnr_rc": rc, "seconds": secs}
r["refused"] = sum(1 for l in open("why.txt") if l.startswith("refused")) if os.path.exists("why.txt") else None
log = open("pnr.log", errors="replace").read()
m = re.search(r"Vivado routes: sinks (\d+): (\d+) on Vivado's route, (\d+) joined by a short search, (\d+) left", log)
if m:
    r.update(sinks=int(m.group(1)), sinks_on_route=int(m.group(2)), sinks_joined=int(m.group(3)),
             sinks_left=int(m.group(4)))
e = re.search(r"^ERROR: .*", log, re.M)
if e: r["error"] = e.group(0)[:300]
r["fasm"] = os.path.exists("top.fasm") and os.path.getsize("top.fasm") > 0
r["bitstream"] = os.path.exists("nextpnr.bit")
if os.path.exists("nextpnr.bits") and os.path.exists("vivado.bits"):
    a = set(open("vivado.bits").read().split()); b = set(open("nextpnr.bits").read().split())
    r.update(bits_vivado=len(a), bits_only_vivado=len(a - b), bits_only_nextpnr=len(b - a))
json.dump(r, open("result.json", "w"), indent=1)
print(json.dumps(r))
PY
[ $rc -eq 0 ]
