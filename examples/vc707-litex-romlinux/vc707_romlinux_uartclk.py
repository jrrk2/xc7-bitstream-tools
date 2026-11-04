#!/usr/bin/env python3
"""vc707_romlinux.py with the UART on its own clock, the system MMCM
reprogrammable from the BIOS, and a frequency counter to check it.

The RS232 PHY runs from the board's 200 MHz input clock through its own BUFG,
never through the MMCM, and LiteX's async FIFOs carry the bytes into the
system domain.  So the system-clock MMCM can be retimed with the console
still at 115200: a board bisection of a timing fault by frequency, with
every MMCM output scaled together so the DDR 1:4 ratio is kept.

`clkctl` is the MMCM's dynamic reconfiguration port (DRP) driven by a state
machine in the same independent clock domain, from a table of up to 12
(address, mask, data) entries the CPU fills through CSRs (the BIOS command
`mmcm N [D]`).  Sequence as XAPP888: hold the MMCM in reset, read-modify-write
each register, release, wait for lock.  LiteX derives the system reset from
LOCKED, so the SoC resets itself and comes back up at the new frequency with
a fresh banner and a normal DDR initialisation; the DRP settings persist.
The state machine's domain has no reset, so the system reset it causes
cannot cut the sequence short.

The frequency counter counts system clocks over 2^20 cycles of the 200 MHz
input (5.24 ms): freq = count * 200e6 / 2^20, 190 Hz per count (BIOS `freq`).

Same arguments as vc707_romlinux.py.
"""
import sys

from migen import *
from migen.genlib.cdc import PulseSynchronizer, MultiReg
from migen.genlib.resetsync import AsyncResetSynchronizer

from litex.gen import LiteXModule
from litex.soc.interconnect.csr import CSR, CSRStorage, CSRStatus, CSRField

import vc707_romlinux as rl
base = rl.base   # vc707_litex, on the path vc707_romlinux sets up

UART_CLK_FREQ = 200e6   # the clk200 input, as the MMCM sees it
DRP_SLOTS = 12


class _CRGDDRDrp(base._CRGDDR):
    """The DDR clock generator with the MMCM's reset also under DRP control."""
    def __init__(self, platform, sys_clk_freq, *args, **kwargs):
        super().__init__(platform, sys_clk_freq, *args, **kwargs)
        self.drp_rst = Signal()
        # pll.reset is driven by a comb statement in the base class; add ours
        # through the Signal the base ORs in (self.rst is otherwise unused here).
        self.comb += self.rst.eq(self.drp_rst)


class ClkCtl(LiteXModule):
    """DRP control of one MMCM (`pll`, an S7MMCM) and a frequency counter.

    `drp_clk` clocks the state machine (a reset-less domain named `drp_cd`,
    unique per instance); `mmcm_rst` is the Signal the MMCM's RST follows;
    `count_cd` is the clock domain the frequency counter counts.  The CSR
    module name is whatever attribute the instance is assigned to.
    """
    def __init__(self, pll, drp_clk, mmcm_rst, drp_cd="drp", count_cd="sys"):
        # CSRs, system domain
        self.slots = []
        for i in range(DRP_SLOTS):
            am = CSRStorage(32, name="slot%d_am" % i, description="bits [22:16] DRP address, [15:0] mask of bits kept")
            da = CSRStorage(16, name="slot%d_data" % i, description="bits set after masking")
            setattr(self, "slot%d_am" % i, am)
            setattr(self, "slot%d_data" % i, da)
            self.slots.append((am, da))
        self.count  = CSRStorage(4, description="entries to apply")
        self.go     = CSR()
        self.status = CSRStatus(fields=[CSRField("busy", 1), CSRField("locked", 1), CSRField("done", 1)])
        self.freq   = CSRStatus(32, description="%s clocks counted in the last 2^20 cycles of the 200 MHz input" % count_cd)

        # # #

        # The DRP state machine's domain: the 200 MHz input, no reset
        self.cd_drp = ClockDomain(drp_cd, reset_less=True)
        self.comb += self.cd_drp.clk.eq(drp_clk)
        sync_drp   = getattr(self.sync, drp_cd)
        sync_count = getattr(self.sync, count_cd)

        # MMCM DRP port
        den, dwe, drdy = Signal(), Signal(), Signal()
        daddr, di, do = Signal(7), Signal(16), Signal(16)
        locked = Signal()
        pll.params.update(i_DCLK=self.cd_drp.clk, i_DEN=den, i_DWE=dwe, i_DADDR=daddr,
                          i_DI=di, o_DO=do, o_DRDY=drdy)
        self.specials += MultiReg(pll.locked, locked, drp_cd)

        # go: a pulse into the drp domain
        go = PulseSynchronizer("sys", drp_cd)
        self.submodules += go
        self.comb += go.i.eq(self.go.re)

        # the table, copied into the drp domain before the system clock stops
        t_addr = Array(Signal(7) for _ in range(DRP_SLOTS))
        t_mask = Array(Signal(16) for _ in range(DRP_SLOTS))
        t_data = Array(Signal(16) for _ in range(DRP_SLOTS))
        s_addr = Array(am.storage[16:23] for am, _ in self.slots)
        s_mask = Array(am.storage[0:16] for am, _ in self.slots)
        s_data = Array(da.storage for _, da in self.slots)
        count  = Signal(4)
        idx    = Signal(4)
        wait   = Signal(8)
        busy, done = Signal(), Signal()
        rst = Signal()
        copying = Signal()
        self.comb += mmcm_rst.eq(rst)
        sync_drp += If(copying,
            t_addr[idx].eq(s_addr[idx]), t_mask[idx].eq(s_mask[idx]), t_data[idx].eq(s_data[idx]))

        fsm = FSM(reset_state="IDLE")
        self.submodules.fsm = ClockDomainsRenamer(drp_cd)(fsm)
        fsm.act("IDLE",
            If(go.o, NextValue(busy, 1), NextValue(done, 0), NextValue(idx, 0),
               NextValue(count, self.count.storage), NextState("COPY")))
        fsm.act("COPY",
            copying.eq(1),
            NextValue(idx, idx + 1),
            If(idx == DRP_SLOTS - 1, NextValue(idx, 0), NextValue(wait, 0), NextState("RESET")))
        fsm.act("RESET",
            NextValue(rst, 1), NextValue(wait, wait + 1),
            If(wait == 255, NextState("READ")))
        fsm.act("READ",
            den.eq(1), daddr.eq(t_addr[idx]),
            NextState("READ_WAIT"))
        fsm.act("READ_WAIT",
            daddr.eq(t_addr[idx]),
            If(drdy, NextValue(di, (do & t_mask[idx]) | t_data[idx]), NextState("WRITE")))
        fsm.act("WRITE",
            den.eq(1), dwe.eq(1), daddr.eq(t_addr[idx]),
            NextState("WRITE_WAIT"))
        fsm.act("WRITE_WAIT",
            daddr.eq(t_addr[idx]),
            If(drdy,
               NextValue(idx, idx + 1),
               If(idx + 1 == count, NextValue(wait, 0), NextState("RELEASE")).Else(NextState("READ"))))
        fsm.act("RELEASE",
            NextValue(rst, 0), NextValue(wait, wait + 1),
            If(wait == 255, NextState("LOCK")))
        fsm.act("LOCK",
            If(locked, NextValue(busy, 0), NextValue(done, 1), NextState("IDLE")))

        self.specials += MultiReg(busy, self.status.fields.busy, "sys")
        self.specials += MultiReg(done, self.status.fields.done, "sys")
        self.comb += self.status.fields.locked.eq(pll.locked)

        # Frequency counter: the drp domain toggles a gate every 2^20 cycles;
        # the counted domain counts its own clocks between toggles.  The
        # result is handed to the CSR (system domain) with a toggle, so a
        # counter in another domain is read cleanly.
        gate_cnt = Signal(20)
        gate = Signal()
        sync_drp += [gate_cnt.eq(gate_cnt + 1), If(gate_cnt == 0, gate.eq(~gate))]
        gate_x, gate_prev = Signal(), Signal()
        self.specials += MultiReg(gate, gate_x, count_cd)
        cnt, last, result = Signal(32), Signal(32), Signal(32)
        result_tog = Signal()
        sync_count += [
            cnt.eq(cnt + 1), gate_prev.eq(gate_x),
            If(gate_x != gate_prev, result.eq(cnt - last), last.eq(cnt), result_tog.eq(~result_tog)),
        ]
        tog_sys, tog_prev = Signal(), Signal()
        self.specials += MultiReg(result_tog, tog_sys, "sys")
        self.sync += [tog_prev.eq(tog_sys), If(tog_sys != tog_prev, self.freq.status.eq(result))]


class UartClkSoC(rl.RomLinuxSoC):
    def __init__(self, *args, **kwargs):
        base._CRGDDR = _CRGDDRDrp
        super().__init__(*args, **kwargs)
        # The MMCM control and the frequency counter, on the UART's clock
        self.clkctl = ClkCtl(self.crg.pll, self.cd_uart.clk, self.crg.drp_rst)

    def add_uart(self, name="uart", uart_name="serial", uart_pads=None, baudrate=115200,
                 fifo_depth=16, with_dynamic_baudrate=False, rx_fifo_rx_we=False):
        if uart_name != "serial":
            return super().add_uart(name, uart_name, uart_pads, baudrate, fifo_depth,
                                    with_dynamic_baudrate, rx_fifo_rx_we)
        from litex.soc.cores.uart import RS232PHY, UART

        self.check_if_exists(name)
        pads = self.platform.request("serial") if uart_pads is None else uart_pads

        # The input clock after its IBUFDS (the CRG's pll.clkin), buffered
        # for the fabric; reset follows the system domain's.
        self.cd_uart = ClockDomain()
        self.specials += Instance("BUFG", i_I=self.crg.pll.clkin, o_O=self.cd_uart.clk)
        self.specials += AsyncResetSynchronizer(self.cd_uart, ResetSignal("sys"))
        self.platform.add_period_constraint(self.cd_uart.clk, 1e9 / UART_CLK_FREQ)
        self.platform.add_false_path_constraints(self.crg.cd_sys.clk, self.cd_uart.clk)

        phy = ClockDomainsRenamer("uart")(RS232PHY(pads, UART_CLK_FREQ, baudrate,
                                                   with_dynamic_baudrate=with_dynamic_baudrate))
        uart = UART(phy, tx_fifo_depth=fifo_depth, rx_fifo_depth=fifo_depth,
                    rx_fifo_rx_we=rx_fifo_rx_we, phy_cd="uart")
        self.add_module(name=name, module=uart)
        if rx_fifo_rx_we:
            self.add_config(f"{name}_RX_FIFO_RX_WE", 1)
        if self.irq.enabled:
            self.irq.add(name, use_loc_if_exists=True)
        else:
            self.add_constant("UART_POLLING", check_duplicate=False)


if __name__ == "__main__":
    rl.RomLinuxSoC = UartClkSoC
    rl.main()
