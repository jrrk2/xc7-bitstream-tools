# Vivado import CI

These scripts test nextpnr's import of a Vivado placement and routing (`himbaechel/uarch/xilinx/vivado_import` in
nextpnr) from files captured once from Vivado and RapidWright. Neither tool runs here. Each design goes from its
captured EDIF and XML dumps to a bitstream, and the result is checked against the figures in `designs.json`.

```
run.sh <capture dir> <work dir>   one design, writes <work dir>/result.json
check.py <design> <result.json>   compare it with designs.json
run_all.sh [design ...]           both, for every design (or those named), into $WORK/<design>
```

## What a capture holds

| File | Written by | What it is |
|---|---|---|
| `route.edf` | Vivado `write_edif` | the netlist of the routed checkpoint |
| `route.xml` | RapidWright `dcp2xml` | sites, cells, bels and pins of the checkpoint |
| `route.routes` | RapidWright `dcp2routes` | the pips of each net |
| `pins.xdc` | Vivado (`capture/export.tcl`) | package pins, I/O standards and pad settings of the ports |
| `vivado.bit` | Vivado `write_bitstream` | optional: Vivado's bitstream, for the bit comparison |

Any of the first four may be stored compressed, as `<name>.xz`. `capture/README.md` describes how they are made.

## The flow

`run.sh` runs these steps, each logged to `<step>.log` in the work directory:

1. **`edif2json`** (System-Verilog-suite) turns the EDIF into yosys JSON. **`constbits.py`** gives its constants
   the form nextpnr's packer expects.
2. **`match.py`** pairs Vivado's cells with the netlist's. **`mkpre.py`** writes the placement list.
   **`vivroutes2nx.py`** writes the routes as nextpnr wire names. **`ffroutethru.py`** lists the flip-flops that
   Vivado uses as route-throughs. The port names in the XDC are changed to match the netlist's.
3. **nextpnr** runs with Vivado's placement and routes locked. It records refused placements in `why.txt` and
   routes it could not import in `vr_why.txt`, then writes FASM.
4. **prjxray's `fasm2frames`** and **`xc7frames2bit`** assemble the bitstream. If the capture has `vivado.bit`,
   **`bitread`** decodes both bitstreams, and the bits set by only one of the two are counted.

`result.json` records:
- `refused`: placements nextpnr would not accept;
- `sinks`, `sinks_on_route`, `sinks_joined`, `sinks_left`: how the routes were imported, and how many sinks were
  left to the router;
- `bits_only_vivado`, `bits_only_nextpnr`: the bit comparison;
- the run time.

## Designs

`designs.json` lists each design, where its capture is, and the most each figure may be. Each limit is what the
import gave when the design was added, so a run that does worse fails and names the figure.

- **hdmitest:** its capture is in `captures/hdmitest`, 0.3 MB compressed. GitHub's runners run it on every change.
- **The six large designs** (Lumiere, two z86 PC builds, sigil, two Sargantana builds) need 1–3 GB each, so their captures are not in this repository. They are looked up
  under `$CAPTURES/<design>`. `run_all.sh` skips a design whose capture isn't there, rather than failing it.

Two designs were tested on the board:
- the HDMI test card shows its picture;
- the 90 MHz Lumiere SoC boots Linux and runs X and the GL demos.

## Tools

`run.sh` uses this repository's builds unless the environment names others:
- **`NEXTPNR_SRC`, `NEXTPNR`, `CHIPDB`:** the nextpnr tree and its build.
- **`PRJXRAY_DB`:** the prjxray-db checkout. It is required.
- **`EDIF2JSON`:** defaults to `System-Verilog-suite/_build/default/edif2json/edif2json.exe`.
- **`PYTHON`:** a Python with prjxray's requirements installed (`make setup`).
- **`XRAY_TOOLS`:** where `xc7frames2bit` and `bitread` are (`make tools`).
- **`FASM2FRAMES`:** an assembler to use in place of prjxray's Python one, given as a command run with
  `<fasm> <frames>`.

The nextpnr this repository pins is openXC7/nextpnr#352's branch, which has the import. `PRJXRAY_DB_REV` in the
Makefile is openXC7/prjxray-db master with #65's virtex7 additions, which the import needs. Move both pins once
those PRs are merged.

The bit limits come from prjxray's Python `fasm2frames`. On the HDMI test card it sets 8 bits that synthgui's C++
assembler leaves clear; none of the 8 are in Vivado's bitstream.

```sh
PRJXRAY_DB=/path/to/prjxray-db NEXTPNR_SRC=/path/to/nextpnr NEXTPNR=/path/to/build/nextpnr-himbaechel \
CAPTURES=/path/to/captures vivado-import-ci/run_all.sh
```
