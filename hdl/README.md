# HDL Benchmark

Multi-module Verilog designs for spec-to-RTL and RTL-to-SC evaluation.

## Designs

| Design | Modules | Top Module | Bus | Source |
|--------|---------|------------|-----|--------|
| alu | 1 | alu_top | Direct | Custom |
| aes | 5 | aes_core | Direct | Custom |
| spi | 2 | spi_top | Direct | Custom |
| uart | 5 | uart_top | Direct | Custom |
| sha3 | 6 | keccak | Direct | OpenCores (Homer Hsing, Apache 2.0) |
| i2c | 3 | i2c_master_top | Wishbone | OpenCores (Richard Herveille, BSD-like) |
| ethmac | 25 | ethmac | Wishbone | OpenCores (Igor Mohor, LGPL v2.1) |
| sdram | 10 | sdrc_top | Wishbone | OpenCores (Dinesh Annayya, LGPL v2.1) |
| can | 12 | can_top | Wishbone | OpenCores (Igor Mohor, LGPL v2.1) |
| gpio | 1 | gpio_top | Wishbone | OpenCores (Lampret, LGPL v2.1) |
| simple_spi | 2 | simple_spi_top | Wishbone | OpenCores (Richard Herveille, BSD-like) |
| axil_ram | 1 | axil_ram | AXI4-Lite | alexforencich/verilog-axi (Alex Forencich, MIT) |
| ue_timer | 1 | timer | AXI4-Lite | ultraembedded/core_soc (GPL) |
| ue_uart | 1 | uart_lite | AXI4-Lite | ultraembedded/core_soc (GPL) |
| ue_spi | 2 | spi_lite | AXI4-Lite | ultraembedded/core_soc (GPL) |
| ue_gpio | 1 | gpio | AXI4-Lite | ultraembedded/core_soc (GPL) |

## OpenCores Designs

Source repository: https://github.com/fabriziotappero/ip-cores
Each design lives on its own branch.

### SHA3 Keccak (`sha3/`)

- **Branch**: `crypto_core_sha3_keccak` (low_throughput_core variant)
- **Spec PDF**: `document/sha3.pdf`
- **Author**: Homer Hsing
- **License**: Apache 2.0
- **Hierarchy**: keccak -> {padder -> padder1, f_permutation -> {round, rconst}}
- **RTL modifications**: None
- **Testbench modifications**: Changed `$display("Good!")` to `$display("ALL TESTS PASSED")` and `$display("E")` to `$display("TEST FAILED")` for pass/fail checker compatibility.
- **Notes**: Self-checking testbench with 7 SHA3-512 test vectors.

### I2C Master Controller (`i2c/`)

- **Branch**: `communication_controller_i2c_controller_core`
- **Spec PDF**: `doc/i2c_specs.pdf`
- **Author**: Richard Herveille
- **License**: BSD-like (free use with attribution)
- **Hierarchy**: i2c_master_top -> i2c_master_byte_ctrl -> i2c_master_bit_ctrl
- **RTL modifications**: None
- **Testbench modifications** (for iverilog compatibility):
  1. `tst_bench_top.v`: Fixed multi-driver conflict on `ack` and `inta` wires — the
     original testbench instantiates two I2C masters both driving the same `ack` wire,
     which resolves to `x` under standard Verilog wire semantics. Split into `ack0`/`ack1`
     combined with OR.
  2. `tst_bench_top.v`: Replaced `specify` block in `delay` module with `assign #600`.
  3. `tst_bench_top.v`: Fixed non-standard replication syntax `{{8'd8}{stb0}}` to `{8{stb0}}`.
  4. `tst_bench_top.v`: Added `error_count` tracking and PASS/FAIL reporting at end.
  5. `tst_bench_top.v`: Reduced final wait from 250000 to 25000 time units.
  6. `tst_bench_top.v`: Changed `$display("TEST PASSED")` to `$display("ALL TESTS PASSED")` for pass/fail checker compatibility.
  7. `i2c_slave_model.v`: Removed `specify` timing check block (not synthesizable,
     causes warnings in iverilog).
  8. `wb_master_model.v`: Moved data capture (`d = din`) before bus deassertion in
     `wb_read` task to avoid race condition with continuous assignment propagation.

### Ethernet MAC 10/100 Mbps (`ethmac/`)

- **Branch**: `communication_controller_ethernet_mac_10-100_mbps`
- **Spec PDFs**: `spec/eth_speci.pdf`, `spec/eth_design_document.pdf`, `spec/ethernet_datasheet_OC_head.pdf`, `spec/ethernet_product_brief_OC_head.pdf`
- **Author**: Igor Mohor
- **License**: LGPL v2.1
- **Hierarchy**: ethmac -> {eth_wishbone, eth_maccontrol -> {eth_txethmac -> {eth_txstatem, eth_txcounters, eth_random, eth_crc}, eth_rxethmac -> {eth_rxstatem, eth_rxcounters, eth_rxaddrcheck, eth_crc}, eth_transmitcontrol, eth_receivecontrol}, eth_registers, eth_miim -> {eth_clockgen, eth_shiftreg, eth_outputcontrol}, eth_macstatus}
- **Top module**: `ethmac` (in `ethmac.v`)
- **Clocks**: `wb_clk_i` (Wishbone), `mtx_clk_pad_i` (TX MII), `mrx_clk_pad_i` (RX MII)
- **Reset**: `wb_rst_i` (active high)
- **RTL modifications**: Excluded deprecated `eth_top.v` (older top-level wrapper).
- **Testbench**: Original OpenCores testbench files copied to `tb/`.
- **Notes**: Wishbone B3 slave interface, MII PHY interface, full/half duplex, flow control (pause frames), multicast hash filtering, TX/RX buffer descriptors via DMA.

### SDRAM Controller 8/16/32-bit (`sdram/`)

- **Branch**: `memory_core_8-16-32_bit_sdram_controller`
- **Spec PDF**: `spec/sdram_controller_specs.pdf`
- **Author**: Dinesh Annayya
- **License**: LGPL v2.1
- **Hierarchy**: sdrc_top -> {wb2sdrc -> {async_fifo}, sdrc_core -> {sdrc_bs_convert, sdrc_req_gen, sdrc_bank_ctl -> {sdrc_bank_fsm (x4)}, sdrc_xfr_ctl}}
- **Top module**: `sdrc_top` (in `sdrc_top.v`); for UVM verification, use `sdrc_core` (no bidirectional pads)
- **Clocks**: `wb_clk_i` (Wishbone), `sdram_clk` (SDRAM)
- **Reset**: `wb_rst_i` (active high)
- **RTL modifications**: None. RTL collected from `rtl/core/`, `rtl/top/`, `rtl/wb2sdrc/`, `rtl/lib/` into flat `rtl/`.
- **Testbench**: SystemVerilog testbenches (`tb_core.sv`, `tb_top.sv`) from `verif/tb/`.
- **Notes**: Configurable 8/16/32-bit SDRAM bus width, adaptive bank management, 4-bank interleaving, burst support.

### CAN 2.0B Protocol Controller (`can/`)

- **Branch**: `communication_controller_can_protocol_controller`
- **Author**: Igor Mohor
- **License**: LGPL v2.1
- **Hierarchy**: can_top -> {can_registers -> {can_register, can_register_asyn, can_register_syn, can_register_asyn_syn}, can_btl -> {can_ibo}, can_bsp -> {can_crc, can_acf, can_fifo}}
- **Top module**: `can_top` (in `can_top.v`)
- **Clocks**: `wb_clk_i` (Wishbone), `clk_i` (CAN bit timing)
- **Reset**: `wb_rst_i` (active high)
- **RTL modifications**: In `can_defines.v`, uncommented `` `define CAN_WISHBONE_IF`` to enable the Wishbone bus interface (default is 8051 interface).
- **Testbench**: Original OpenCores testbench files copied to `tb/`.
- **Notes**: CAN 2.0B (active/passive), SJA1000-compatible register set, acceptance filtering (single/dual), bit timing logic, error handling with counters, 64-byte RX FIFO, TX buffer, interrupt support.

## OpenCores Wishbone Peripherals

### GPIO (`gpio/`)

- **Source**: OpenCores GPIO project (https://github.com/fabriziotappero/ip-cores, branch `gpio`)
- **Author**: Lampret
- **License**: LGPL v2.1
- **Top module**: `gpio_top`
- **Clock**: `wb_clk_i`; **Reset**: `wb_rst_i` (active high)
- **Bus**: Wishbone B3 slave
- **RTL modifications**: None
- **Notes**: 32-bit bidirectional GPIO with interrupt support, auxiliary input, RGPIO_IN/OUT/OE/INTE/PTRIG/AUX/CTRL/INTS registers.

### Simple SPI (`simple_spi/`)

- **Source**: OpenCores MC68HC11E SPI (https://github.com/fabriziotappero/ip-cores, branch `communication_controller_simple_spi`)
- **Author**: Richard Herveille
- **License**: BSD-like (free use with attribution)
- **Top module**: `simple_spi_top`
- **Clock**: `clk_i`; **Reset**: `rst_i` (active high)
- **Bus**: Wishbone B3 slave
- **RTL modifications**: None
- **Notes**: MC68HC11E-compatible SPI master, 4-entry FIFO, 8-bit data, programmable clock divider.

## AXI4-Lite Designs

### AXI4-Lite RAM (`axil_ram/`)

- **Source**: https://github.com/alexforencich/verilog-axi
- **Author**: Alex Forencich
- **License**: MIT
- **Top module**: `axil_ram`
- **Clock**: `clk`; **Reset**: `rst` (active high)
- **Bus**: AXI4-Lite slave (separate read/write address channels)
- **RTL modifications**: None
- **Notes**: Parameterized AXI4-Lite SRAM (default 16-bit addr, 32-bit data). Write strobe (wstrb) support for byte-level writes.

## ultraembedded/core_soc Peripherals

Source repository: https://github.com/ultraembedded/core_soc

All 4 peripherals share a common AXI4-Lite (`cfg_*` prefix) bus interface with `clk_i`/`rst_i` (active-high async reset). RTL copied from `src_v/` directory.

### Timer (`ue_timer/`)

- **Top module**: `timer`
- **RTL files**: `timer.v`, `timer_defs.v` (444 + 98 LOC)
- **Registers**: CTRL0 (0x08), CMP0 (0x0C), VAL0 (0x10, read-only counter), CTRL1 (0x14), CMP1 (0x18), VAL1 (0x1C, read-only counter)
- **Ref model**: DPI-C (`timer_ref.c`), tracks CTRL/CMP; VAL0/VAL1 auto-pass (timing-dependent counters)
- **Notes**: Dual 32-bit timer/counter with compare-match interrupts.

### UART Lite (`ue_uart/`)

- **Top module**: `uart_lite`
- **RTL files**: `uart_lite.v`, `uart_lite_defs.v` (642 + 110 LOC)
- **Registers**: RX (0x00, read-only FIFO), TX (0x04, write-only FIFO), STATUS (0x08, read-only), CONTROL (0x0C)
- **Ref model**: DPI-C (`uart_lite_ref.c`), tracks CONTROL IE bit; RX/STATUS auto-pass (runtime state)
- **Notes**: Simple UART with TX/RX FIFOs, configurable baud rate.

### SPI Lite (`ue_spi/`)

- **Top module**: `spi_lite`
- **RTL files**: `spi_lite.v`, `spi_lite_defs.v` (961 + 195 LOC, includes `spi_lite_fifo` submodule)
- **Registers**: DGIER (0x1C), IPISR (0x20), IPIER (0x28), SRR (0x40), CR (0x60), SR (0x64), DTR (0x68), DRR (0x6C), SSR (0x70)
- **Ref model**: DPI-C (`spi_lite_ref.c`), tracks DGIER/IPIER/CR/SSR; IPISR/SR/DRR auto-pass (runtime state). CR stored with mask 0x39F (bits [6:5] are auto-clear, not in read mux). SRR write of 0x0A triggers full reset.
- **Notes**: SPI master with TX/RX FIFOs, slave select, interrupt support.

### GPIO (`ue_gpio/`)

- **Top module**: `gpio`
- **RTL files**: `gpio.v`, `gpio_defs.v` (564 + 122 LOC)
- **Registers**: DIRECTION (0x00), INPUT (0x04), OUTPUT (0x08), OUTPUT_SET (0x0C), OUTPUT_CLR (0x10), INT_MASK (0x14), INT_STATUS (0x20), INT_LEVEL (0x24), INT_MODE (0x28)
- **Ref model**: DPI-C (`gpio_ref.c`), tracks direction/output/int_mask/int_level/int_mode; INPUT/INT_STATUS auto-pass (external pin state). OUTPUT_SET/CLR are read-modify-write on output register.
- **Notes**: 32-bit GPIO with configurable interrupt (level/edge, high/low).

### Planned: RS Decoder (`rs_decoder/`)

- **Branch**: `ecc_core_reed-solomon_decoder_31_19_6`
- **Spec PDF**: look in branch `doc/` directory
- **Modules**: 5
- **Status**: Not yet added

## Spec Files

Each design needs three spec files in `{design}/spec/`:

| File | Purpose |
|------|---------|
| `spec.md` | Functional specification (algorithm, I/O, behavior) |
| `impl_spec.md` | Implementation specification (microarchitecture, module hierarchy) |
| `vspec.md` | Verification specification (test strategy, expected behavior) |

For OpenCores designs, convert the PDF from the repo to markdown.

## RTL-to-SC Pipeline Notes

The `rtl2sc` backend has two automatic fixups applied at task load time
(`prism/datasets/hdl.py`):

1. **C++ name collision avoidance** — Module names that clash with C/C++
   standard library symbols (e.g. `round` from `<cmath>`) are automatically
   renamed to `mod_{name}` before syscan compilation. The set of known
   colliding names is `_CPP_COLLIDING_NAMES` in `hdl.py`.

2. **Verilog `define preamble extraction** — Non-module text (`` `define ``
   macros, `` `timescale `` etc.) is extracted from the combined RTL and
   prepended to each module's golden RTL. This ensures the spec generator
   LLM sees macro values (e.g. `` `I2C_CMD_START = 4'b0001 ``) that would
   otherwise be lost by the module-only extraction.

3. **`` `include `` directive stripping** — Since all `.v` files are
   concatenated into a single string, `` `include `` directives are redundant
   and cause VCS `SFCOR` (Source File Cannot Be Opened) errors because the
   included files aren't copied to the `/tmp` build directory.

## Testbench Output Format

The pass/fail checker (`_check_functionality`) recognizes specific output strings.
When adding a new benchmark, the testbench **must** print one of the recognized
pass/fail indicators — otherwise correctly-passing designs will be reported as
failures.

**Recognized pass strings** (case-insensitive):
- `ALL TESTS PASSED`
- `Your Design Passed`
- `Mismatches: 0` / `Hint: Total mismatched samples is 0`

**Recognized fail strings**:
- `fail` or `error` anywhere in output (case-insensitive, heuristic fallback)
- `Failed: N` where N > 0
- `TESTS FAILED: N error` where N > 0

If none of these are found, the checker defaults to **failure**.

## Directory Structure

```
{design}/
  rtl/    - Reference Verilog modules
  tb/     - Testbench files
  spec/   - Specification markdown (spec.md, impl_spec.md, vspec.md)
```
