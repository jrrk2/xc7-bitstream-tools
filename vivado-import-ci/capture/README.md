# Making a capture

A capture is made once, from a routed Vivado checkpoint (`route.dcp`), on a machine with Vivado and RapidWright. The
CI never runs either of them.

1. With Vivado, in the checkpoint's directory:

   ```
   vivado -mode batch -nojournal -nolog -source export.tcl
   write_bitstream -force vivado.bit      # if the flow did not write one; optional
   ```

   `export.tcl` opens `route.dcp` and writes:
   - `route.edf`, the netlist;
   - `chip_top_pins.xdc`, each port's package pin, I/O standard and pad settings. Rename it to `pins.xdc`;
   - `clocks.txt`, the clocks (not used here).

2. With RapidWright, dump the checkpoint:

   ```
   java -cp <rapidwright jars> dev.fpga.rapidwright.dcp2xml    route.dcp route.xml
   java -cp <rapidwright jars> dev.fpga.rapidwright.dcp2routes route.dcp route.routes
   ```

   A design of 2 M sinks needs about 20 GB of Java heap (`-Xmx20g`).

3. Keep `route.edf`, `route.xml`, `route.routes`, `pins.xdc` and, if you have it, `vivado.bit`. For a capture
   committed to this repository, compress the large files with `xz -9`. A capture kept under `$CAPTURES` can stay
   uncompressed.

The checkpoint must come from encrypted-IP-free sources: Vivado will not write an EDIF of protected IP. Designs with
Xilinx's DDR3 memory interface (MIG) are not supported yet, because prjxray has no bits for its hard PHY.
