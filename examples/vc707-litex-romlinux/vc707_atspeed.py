#!/usr/bin/env python3
"""vc707_romlinux_uartclk.py plus an at-speed path-delay test harness.

Everything the uartclk SoC has (UART on the 200 MHz input, system MMCM
reprogrammable from the BIOS, `clkctl`), plus:

- a second "test" MMCM fed from the UART's 200 MHz BUFG, with two nominally
  100 MHz outputs, launch `tl` and capture `tc`, each through a BUFG; its
  own `ClkCtl` (`tclkctl`, BIOS `tmmcm`/`tfreq`) drives its reset and DRP, so
  the capture clock's phase can be stepped in VCO/8 units without touching
  the system clock.  Its LOCKED does not feed the system reset.
- LiteX's ICAPBitstream (`icap`, BIOS `icap <addr> <nwords>`): streams a
  partial bitstream from memory into the configuration logic, which is how
  later versions of the test block get in.
- the test block `at_block` (at_block.v): an LFSR launch bit, per path a
  launch FF in tl and a reference and a capture FF in tc, an error counter
  per path, and a results shift chain.  Seven single-bit ports, nothing else
  crosses its boundary.
- the harness `atest` (BIOS `at <cycles>`, `atread <npaths>`): CSR pulses
  turned into clean tl-domain flip-flop outputs rst/run/ld/sh_en, the run
  length counted in tl, busy and sh_out brought back into the system domain.

Same arguments as vc707_romlinux.py.
"""
import os

from migen import *
from migen.genlib.cdc import PulseSynchronizer, MultiReg

from litex.gen import LiteXModule
from litex.soc.interconnect import stream
from litex.soc.interconnect.csr import CSR, CSRStorage, CSRStatus, CSRField
from litex.soc.cores.clock import S7MMCM
from litex.soc.cores.icap import ICAPBitstream

import vc707_romlinux as rl
import vc707_romlinux_uartclk as uc

here = os.path.dirname(os.path.abspath(__file__))

TEST_CLK_FREQ = 100e6   # nominal launch/capture clock
RST_CYCLES    = 8       # tl cycles of the block's rst per `rst` pulse


class ICAPBitstreamBufg(ICAPBitstream):
    """LiteX's ICAPBitstream with its sys/4 clock through a BUFG.

    The open flow inserts no clock buffers (Vivado would), and a fabric
    flip-flop driving ICAPE2.CLK and the FIFO's read side is otherwise a
    clock on general routing.  Same CSRs, same FIFO, same ICAPE2 use.
    """
    def __init__(self, fifo_depth=16, icap_clk_div=4):
        self.sink_data  = CSRStorage(32, reset_less=True, description="Bitstream FIFO write data.")
        self.sink_ready = CSRStatus(1,                    description="Bitstream FIFO ready.")

        # # #

        icap_clk_counter = Signal(log2_int(icap_clk_div))
        icap_clk = Signal()
        self.cd_icap = ClockDomain()
        self.sync += icap_clk_counter.eq(icap_clk_counter + 1)
        self.sync += icap_clk.eq(icap_clk_counter[-1])
        self.specials += Instance("BUFG", i_I=icap_clk, o_O=self.cd_icap.clk)

        fifo = stream.AsyncFIFO([("data", 32)], fifo_depth)
        fifo = ClockDomainsRenamer({"write": "sys", "read": "icap"})(fifo)
        self.submodules += fifo
        self.comb += [
            fifo.sink.valid.eq(self.sink_data.wr_stb),
            fifo.sink.data.eq(self.sink_data.storage),
            self.sink_ready.status.eq(fifo.sink.ready),
        ]

        # The whole image is buffered first and streamed without a gap once
        # `start` is set: the configuration logic does not take a stream
        # whose CSIB drops between words (a 16-word FIFO fed by CSR writes
        # drains faster than the CPU fills it).
        self.start = CSRStorage(1, description="release the buffered stream to the ICAP")
        start_icap = Signal()
        self.specials += MultiReg(self.start.storage, start_icap, "icap")
        self._csib = _csib = Signal(reset=1)
        self._i    =    _i = Signal(32, reset=0xffffffff)
        self.comb += [
            fifo.source.ready.eq(start_icap),
            If(fifo.source.valid & start_icap,
                _csib.eq(0),
                _i.eq(fifo.source.data)
            )
        ]
        # ICAPE2 wants each byte's bits reversed: the CPU writes the natural
        # big-endian word of the .bit file and this does the reordering.
        self.specials += Instance("ICAPE2",
            p_ICAP_WIDTH = "X32",
            i_CLK   = ClockSignal("icap"),
            i_CSIB  = _csib,
            i_RDWRB = 0,
            i_I     = Cat(*[_i[8*i:8*(i+1)][::-1] for i in range(4)])
        )


class ATest(LiteXModule):
    """The harness side of at_block: CSRs in sys, control flip-flops in tl.

    Each of blk_rst/blk_run/blk_ld/blk_sh_en is a tl-domain flip-flop whose
    only load is the block's input; blk_sh_out is the block's output.
    """
    def __init__(self):
        self.cycles = CSRStorage(32, description="tl cycles to assert run")
        self.rst    = CSR()
        self.start  = CSR()
        self.ld     = CSR()
        self.step   = CSR()
        self.status = CSRStatus(fields=[
            CSRField("busy",   1, description="run in progress"),
            CSRField("sh_out", 1, description="the block's sh_out"),
        ])

        self.blk_rst    = Signal()
        self.blk_run    = Signal()
        self.blk_ld     = Signal()
        self.blk_sh_en  = Signal()
        self.blk_sh_out = Signal()

        # # #

        # CSR pulses into the tl domain
        pulses = {}
        for n in ("rst", "start", "ld", "step"):
            ps = PulseSynchronizer("sys", "tl")
            self.submodules += ps
            self.comb += ps.i.eq(getattr(self, n).re)
            pulses[n] = ps.o

        rst_cnt = Signal(max=RST_CYCLES + 1)
        run_cnt = Signal(32)
        busy    = Signal()
        self.sync.tl += [
            # rst: RST_CYCLES cycles
            If(pulses["rst"], rst_cnt.eq(RST_CYCLES)).Elif(rst_cnt != 0, rst_cnt.eq(rst_cnt - 1)),
            self.blk_rst.eq(rst_cnt != 0),
            # run: `cycles` cycles
            If(pulses["start"], run_cnt.eq(self.cycles.storage)).Elif(run_cnt != 0, run_cnt.eq(run_cnt - 1)),
            self.blk_run.eq(run_cnt != 0),
            # ld, sh_en: one cycle each
            self.blk_ld.eq(pulses["ld"]),
            self.blk_sh_en.eq(pulses["step"]),
        ]
        self.comb += busy.eq(run_cnt != 0)
        self.specials += MultiReg(busy, self.status.fields.busy, "sys")
        self.specials += MultiReg(self.blk_sh_out, self.status.fields.sh_out, "sys")


class AtSpeedSoC(uc.UartClkSoC):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        platform = self.platform

        # The test MMCM: 200 MHz from the UART's BUFG, launch and capture
        # outputs each through a BUFG.  Reset is the test ClkCtl's; the
        # tl/tc resets follow its own lock (create_clkout's synchronisers).
        self.cd_tl = ClockDomain()
        self.cd_tc = ClockDomain()
        self.tpll = tpll = S7MMCM(speedgrade=-2, fractional=False, name="tmmcm")
        # An even feedback multiplier (VCO 1200 MHz): tmmcm reprograms it with
        # 12 DRP entries only when CLKFBOUT's parity register can stay as it is
        tpll.clkfbout_mult_frange = (6, 6 + 1)
        tpll.register_clkin(self.cd_uart.clk, uc.UART_CLK_FREQ)
        tpll.create_clkout(self.cd_tl, TEST_CLK_FREQ)
        tpll.create_clkout(self.cd_tc, TEST_CLK_FREQ)
        for cd in (self.cd_tl, self.cd_tc):
            platform.add_period_constraint(cd.clk, 1e9 / TEST_CLK_FREQ)
            platform.add_false_path_constraints(self.crg.cd_sys.clk, cd.clk)
            platform.add_false_path_constraints(self.cd_uart.clk, cd.clk)
        self.tclkctl = uc.ClkCtl(tpll, self.cd_uart.clk, tpll.reset, drp_cd="tdrp", count_cd="tl")

        # ICAP: partial bitstreams from the CPU
        # v6: LiteX's register-access ICAP core (reads IDCODE/STAT back through
        # the ICAPE2 O port, writes one register per sequence) in place of the
        # streamer, to see the configuration logic's side at all.
        self.icap = ICAPBitstreamBufg(fifo_depth=65536)   # 256 KB: a whole window image, streamed gaplessly
        self.icap.add_timing_constraints(platform, self.sys_clk_freq, self.crg.cd_sys.clk)

        # The harness and the block under test
        self.atest = ATest()
        platform.add_source(os.path.join(here, "at_block.v"))
        self.specials += Instance("at_block", name="at_block",
            i_clk_l  = ClockSignal("tl"),
            i_clk_c  = ClockSignal("tc"),
            i_rst    = self.atest.blk_rst,
            i_run    = self.atest.blk_run,
            i_ld     = self.atest.blk_ld,
            i_sh_en  = self.atest.blk_sh_en,
            o_sh_out = self.atest.blk_sh_out,
        )


if __name__ == "__main__":
    rl.RomLinuxSoC = AtSpeedSoC
    rl.main()
