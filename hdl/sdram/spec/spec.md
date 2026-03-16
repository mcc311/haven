# SDRAM Controller Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 1.0 |
| Date | 2026-02-27 |
| Status | Draft |
| License | LGPL (based on OpenCores sdr_ctrl) |

---

## 1. Overview

### Purpose
A configurable SDRAM controller with a Wishbone-compatible application interface supporting 8-bit, 16-bit, and 32-bit SDRAM data widths. The controller handles all standard SDRAM operations including initialization, read/write transactions, auto-refresh, and bank management. An asynchronous FIFO bridge decouples the Wishbone clock domain from the SDRAM clock domain, enabling independent clock frequencies for the application and memory layers.

### Use Cases
- Embedded SoC main memory controller
- FPGA-based systems requiring external SDRAM
- Multi-bank SDRAM access with latency-minimizing bank management
- Configurable bus-width bridging (32-bit CPU to 8/16/32-bit SDRAM)

### Key Features
- 8/16/32-bit configurable SDRAM data width
- Wishbone B3 32-bit application interface with burst support (CTI)
- Asynchronous clock domain crossing between application and SDRAM layers
- Programmable column address width (8 to 11 bits)
- 4-bank support with bank management (minimizes row-miss latency)
- Programmable SDRAM timing parameters (tRAS, tRP, tRCD, tRC, tWR, CAS latency)
- Automatic initialization sequence
- Automatic periodic refresh with configurable period and row count
- Data mask support for partial (byte-granular) writes
- Single chip-select
- Fully synchronous design (all signals on positive clock edge)
- Fully synthesizable (FPGA and ASIC targets)

### Block Diagram

```
                   +-----------+         +-----------+
                   |           |         |           |
  Wishbone Bus <-->| wb2sdrc   |<------->| sdrc_core |<-----> SDRAM Signals
  (wb_clk_i)      | (clock    |  async   | (sdram_   |        (sdr_cs_n,
                   |  domain   |  FIFOs   |  clk)     |         sdr_ras_n,
  wb_rst_i ------->|  bridge)  |         |           |         sdr_cas_n,
                   |           |         |           |         sdr_we_n,
                   +-----------+         +-----------+         sdr_addr,
                                                               sdr_dq, ...)
  Configuration -----------------------------------------------+
  (cfg_sdr_*)
```

### Internal Sub-modules
- **wb2sdrc** -- Wishbone-to-SDRAM bus protocol translator with async FIFOs (command FIFO depth=4, write data FIFO depth=8, read data FIFO depth=4)
- **sdrc_core** -- SDRAM controller core containing bank controller, bank FSMs, request generator, transfer controller, and bus-width converter
- **sdrc_bank_ctl** -- Arbitrates between 4 bank FSMs
- **sdrc_bank_fsm** -- Per-bank state machine handling activate/precharge/page-hit detection
- **sdrc_xfr_ctl** -- Transfer controller; runs read/write bursts, refresh, and SDRAM initialization
- **sdrc_req_gen** -- Request generator; breaks application requests into SDRAM-sized chunks
- **sdrc_bs_convert** -- Bus-width converter for 8/16-bit SDRAM on a 32-bit datapath
- **async_fifo** -- Parameterized asynchronous FIFO for clock domain crossing
- **sync_fifo** -- Parameterized synchronous FIFO

---

## 2. Interfaces

### 2.1 Port Table

#### Wishbone Interface (wb_clk_i domain)

| Port Name | Direction | Width | Description | Clock Domain | Reset Value |
|-----------|-----------|-------|-------------|--------------|-------------|
| wb_clk_i | input | 1 | Wishbone master clock | -- | -- |
| wb_rst_i | input | 1 | Synchronous active-high reset | -- | -- |
| wb_stb_i | input | 1 | Wishbone strobe / core select | wb_clk_i | -- |
| wb_cyc_i | input | 1 | Wishbone valid bus cycle | wb_clk_i | -- |
| wb_we_i | input | 1 | Write enable (1=write, 0=read) | wb_clk_i | -- |
| wb_addr_i | input | 26 | Application address | wb_clk_i | -- |
| wb_dat_i | input | 32 | Write data from master | wb_clk_i | -- |
| wb_sel_i | input | 4 | Byte-lane select (active high) | wb_clk_i | -- |
| wb_dat_o | output | 32 | Read data to master | wb_clk_i | 32'h0 |
| wb_ack_o | output | 1 | Transfer acknowledge | wb_clk_i | 1'b0 |
| wb_cti_i | input | 3 | Cycle type identifier (burst) | wb_clk_i | -- |

#### SDRAM Interface (sdram_clk domain)

| Port Name | Direction | Width | Description | Clock Domain | Reset Value |
|-----------|-----------|-------|-------------|--------------|-------------|
| sdram_clk | input | 1 | SDRAM clock | -- | -- |
| sdram_resetn | input | 1 | SDRAM-domain reset (active low) | -- | -- |
| sdr_cs_n | output | 1 | SDRAM chip select (active low) | sdram_clk | 1'b1 |
| sdr_cke | output | 1 | SDRAM clock enable | sdram_clk | 1'b0 |
| sdr_ras_n | output | 1 | Row address strobe (active low) | sdram_clk | 1'b1 |
| sdr_cas_n | output | 1 | Column address strobe (active low) | sdram_clk | 1'b1 |
| sdr_we_n | output | 1 | Write enable (active low) | sdram_clk | 1'b1 |
| sdr_dqm | output | SDR_BW (2) | Data mask (per byte) | sdram_clk | 0 |
| sdr_ba | output | 2 | Bank address | sdram_clk | 2'b00 |
| sdr_addr | output | 13 | SDRAM address bus | sdram_clk | 13'h0 |
| sdr_dq | inout | SDR_DW (16) | SDRAM data bus (active-low tri-state) | sdram_clk | Hi-Z |

#### Configuration Ports (active during operation, active at reset)

| Port Name | Direction | Width | Description |
|-----------|-----------|-------|-------------|
| cfg_sdr_en | input | 1 | SDRAM controller enable (1=enabled) |
| cfg_sdr_width | input | 2 | SDRAM data width: 2'b00=32-bit, 2'b01=16-bit, 2'b1x=8-bit |
| cfg_colbits | input | 2 | Column address bits: 2'b00=8, 2'b01=9, 2'b10=10, 2'b11=11 |
| cfg_sdr_mode_reg | input | 13 | SDRAM mode register value (loaded during init) |
| cfg_sdr_tras_d | input | 4 | Active-to-precharge delay, tRAS (in SDRAM clocks) |
| cfg_sdr_trp_d | input | 4 | Precharge period, tRP (in SDRAM clocks) |
| cfg_sdr_trcd_d | input | 4 | Active-to-read/write delay, tRCD (in SDRAM clocks) |
| cfg_sdr_cas | input | 3 | CAS latency (in SDRAM clocks) |
| cfg_sdr_trcar_d | input | 4 | Auto-refresh period, tRC (in SDRAM clocks) |
| cfg_sdr_twr_d | input | 4 | Write recovery time, tWR (in SDRAM clocks) |
| cfg_sdr_rfsh | input | 12 | Refresh period (SDRAM clocks between refresh groups) |
| cfg_sdr_rfmax | input | 3 | Maximum number of rows refreshed per refresh cycle |
| cfg_req_depth | input | 2 | Request buffer depth (max outstanding requests) |
| sdr_init_done | output | 1 | SDRAM initialization complete flag |

### 2.2 Parameters

| Parameter | Default | Description |
|-----------|---------|-------------|
| APP_AW | 26 | Application address width |
| APP_DW | 32 | Application data width |
| APP_BW | 4 | Application byte width (APP_DW/8) |
| APP_RW | 9 | Application request width |
| SDR_DW | 16 | SDRAM data width |
| SDR_BW | 2 | SDRAM byte width (SDR_DW/8) |

### 2.3 Protocol Description

#### Wishbone Bus Protocol
- Wishbone B3 compliant with cycle type identifier (CTI) support
- **Write acknowledge**: `wb_ack_o` asserts when `wb_stb_i && wb_cyc_i && wb_we_i` and both the command FIFO and write-data FIFO are not full
- **Read acknowledge**: `wb_ack_o` asserts when `wb_stb_i && wb_cyc_i && !wb_we_i` and the read-data FIFO is not empty (read data available)
- Write latency is variable (depends on command FIFO availability)
- Read latency is variable (depends on SDRAM access latency + FIFO crossing)
- Only one outstanding read request is accepted at a time (pending read tracking)

#### Wishbone Cycle Types (wb_cti_i)

| CTI | Description |
|-----|-------------|
| 3'b000 | Classic cycle (single transfer) |
| 3'b001 | Constant address burst |
| 3'b010 | Incrementing burst |
| 3'b111 | End-of-burst |

#### SDRAM Command Encoding (active low signals)

| Command | CS# | RAS# | CAS# | WE# |
|---------|-----|------|------|-----|
| Deselect | 1 | 1 | 1 | 1 |
| NOP | 0 | 1 | 1 | 1 |
| Active (row open) | 0 | 0 | 1 | 1 |
| Read | 0 | 1 | 0 | 1 |
| Write | 0 | 1 | 0 | 0 |
| Burst Terminate | 0 | 1 | 1 | 0 |
| Precharge | 0 | 0 | 1 | 0 |
| Auto Refresh | 0 | 0 | 0 | 1 |
| Load Mode Register | 0 | 0 | 0 | 0 |

---

## 3. Functional Description

### 3.1 Clock Domains

The design has two independent clock domains:

1. **Wishbone domain** (`wb_clk_i`): Application-side interface, reset by `wb_rst_i` (active high)
2. **SDRAM domain** (`sdram_clk`): Memory-side interface, reset by `sdram_resetn` (active low)

Clock domain crossing is handled by three asynchronous FIFOs in the `wb2sdrc` module:
- **Command FIFO** (depth 4): Carries address + burst length + read/write direction
- **Write Data FIFO** (depth 8): Carries write data + byte-enable mask
- **Read Data FIFO** (depth 4): Carries read data + end-of-burst marker

### 3.2 SDRAM Initialization

On power-up or reset, the controller performs the standard SDRAM initialization sequence:
1. Wait for SDRAM power-up delay (200 us typical)
2. Issue PRECHARGE ALL command
3. Issue two AUTO REFRESH commands
4. Issue LOAD MODE REGISTER command with `cfg_sdr_mode_reg` value
5. Assert `sdr_init_done` when initialization is complete

The controller will not accept application requests until `sdr_init_done` is asserted.

### 3.3 Address Mapping

The 26-bit application address is mapped differently depending on the configured SDRAM data width:

| Width Config | Mapping | Address Shift |
|--------------|---------|---------------|
| 32-bit (2'b00) | SDRAM[25:0] = App[27:2] | Right shift by 2 |
| 16-bit (2'b01) | SDRAM[25:0] = App[26:1] | Right shift by 1 |
| 8-bit (2'b1x) | SDRAM[25:0] = App[25:0] | No shift |

Address decomposition (after width adjustment):
```
[Row Address 11:0] [Bank Address 1:0] [Column Address (8-11 bits)]
```

Column address width is set by `cfg_colbits`:
| cfg_colbits | Column Bits | Max Column Addresses |
|-------------|-------------|---------------------|
| 2'b00 | 8 | 256 |
| 2'b01 | 9 | 512 |
| 2'b10 | 10 | 1024 |
| 2'b11 | 11 | 2048 |

### 3.4 Bank Management

The controller maintains 4 independent bank state machines. Each bank FSM tracks:
- Whether the bank is idle, activated (row open), or being precharged
- The currently active row address (for page-hit detection)
- Timing counters for tRAS, tRP, tRCD compliance

**Page hit**: If a new request targets the same row in the same bank as the currently active row, the controller issues a direct read/write command without precharge/activate overhead.

**Page miss**: If the requested row differs from the active row, the controller issues a precharge followed by an activate before the read/write.

### 3.5 Data Path

#### Write Path
1. Application asserts `wb_stb_i`, `wb_cyc_i`, `wb_we_i` with address and data
2. `wb2sdrc` pushes command into command FIFO and write data + byte mask into write data FIFO
3. `wb_ack_o` asserts immediately if both FIFOs have space
4. `sdrc_core` reads command FIFO, requests bank FSM to open the target row
5. Once the bank is ready, transfer controller issues SDRAM write command
6. Write data is read from the write data FIFO; byte mask (`wb_sel_i` inverted) controls `sdr_dqm`

#### Read Path
1. Application asserts `wb_stb_i`, `wb_cyc_i`, `!wb_we_i` with address
2. `wb2sdrc` pushes command into command FIFO (only if no pending read)
3. `sdrc_core` executes the SDRAM read
4. Read data crosses back via the read data FIFO
5. `wb_ack_o` asserts when read data FIFO is not empty, delivering `wb_dat_o`
6. Only one outstanding read request is allowed at a time

#### Bus-Width Conversion
When the SDRAM width is narrower than the 32-bit application bus:
- **16-bit SDRAM**: Each 32-bit word requires 2 SDRAM transfers
- **8-bit SDRAM**: Each 32-bit word requires 4 SDRAM transfers
- The `sdrc_bs_convert` module handles assembly/disassembly of words

### 3.6 Auto Refresh

The controller performs automatic refresh to maintain SDRAM data integrity:
- A refresh timer counts down from `cfg_sdr_rfsh` (in SDRAM clocks)
- When the timer expires, up to `cfg_sdr_rfmax` rows are refreshed
- Refresh requests preempt application requests (bank controller is held off)
- All banks are precharged before issuing AUTO REFRESH commands

### 3.7 Reset Behavior

**Wishbone domain** (`wb_rst_i` active high):
- `wb_ack_o` deasserted
- `pending_read` flag cleared
- All async FIFOs reset on the write side

**SDRAM domain** (`sdram_resetn` active low):
- SDRAM initialization sequence restarts
- `sdr_init_done` deasserted
- All bank FSMs return to idle
- SDRAM command outputs go to NOP/deselect state
- All async FIFOs reset on the read side

### 3.8 Timing Parameters

All timing parameters are specified in SDRAM clock cycles and are programmable via configuration ports.

| Parameter | Port | Typical Value (100 MHz) | Description |
|-----------|------|------------------------|-------------|
| tRAS | cfg_sdr_tras_d | 4-7 | Active to precharge delay |
| tRP | cfg_sdr_trp_d | 2-3 | Precharge to active delay |
| tRCD | cfg_sdr_trcd_d | 2-3 | Active to read/write delay |
| CAS Latency | cfg_sdr_cas | 2-3 | Read command to data valid |
| tRC | cfg_sdr_trcar_d | 7-10 | Auto-refresh period |
| tWR | cfg_sdr_twr_d | 2 | Write recovery time |
| Refresh Period | cfg_sdr_rfsh | ~780 | Clocks between refresh groups (64 ms / 8192 rows) |
| Refresh Count | cfg_sdr_rfmax | 4 | Max rows per refresh cycle |

---

## 4. Configuration

### 4.1 SDRAM Mode Register (cfg_sdr_mode_reg)

The 13-bit mode register value is loaded into the SDRAM during initialization. Standard format:

| Bits | Field | Typical |
|------|-------|---------|
| [12:10] | Reserved | 000 |
| [9] | Write Burst Mode | 0 (programmed burst) |
| [8:7] | Operating Mode | 00 (standard) |
| [6:4] | CAS Latency | 010 (CL=2) or 011 (CL=3) |
| [3] | Burst Type | 0 (sequential) |
| [2:0] | Burst Length | 000 (1), 001 (2), 010 (4), 011 (8), 111 (full page) |

### 4.2 Request Depth (cfg_req_depth)

Controls how many outstanding requests the SDRAM controller accepts:

| cfg_req_depth | Max Requests |
|---------------|-------------|
| 2'b00 | 1 |
| 2'b01 | 2 |
| 2'b10 | 3 |
| 2'b11 | 4 |

### 4.3 Recommended Configuration Example

For a 16-bit SDRAM (e.g., MT48LC16M16A2) at 100 MHz:
```
cfg_sdr_en      = 1'b1
cfg_sdr_width   = 2'b01       // 16-bit
cfg_colbits     = 2'b01       // 9-bit column
cfg_sdr_mode_reg = 13'h0033   // CAS=3, burst=full page
cfg_sdr_tras_d  = 4'd5        // tRAS = 50 ns @ 100 MHz
cfg_sdr_trp_d   = 4'd2        // tRP = 20 ns
cfg_sdr_trcd_d  = 4'd2        // tRCD = 20 ns
cfg_sdr_cas     = 3'd3        // CAS latency = 3
cfg_sdr_trcar_d = 4'd8        // tRC = 80 ns
cfg_sdr_twr_d   = 4'd2        // tWR = 20 ns
cfg_sdr_rfsh    = 12'd780     // 64 ms / 8192 rows = ~7.8 us = 780 clocks
cfg_sdr_rfmax   = 3'd4        // 4 refreshes per cycle
cfg_req_depth   = 2'd2        // 3 outstanding requests
```

---

## 5. Timing and Latency

| Operation | Latency | Conditions |
|-----------|---------|------------|
| Write acknowledge | 1+ cycles | Immediate if command + write FIFOs have space |
| Read acknowledge | Variable | SDRAM access latency + FIFO crossing + CAS latency |
| Page hit read | ~CAS + FIFO crossing | Row already active in target bank |
| Page miss read | ~tRP + tRCD + CAS + FIFO crossing | Precharge + activate required |
| SDRAM initialization | ~200 us + overhead | Power-up sequence |
| Auto refresh | ~tRC per row | Blocks application requests during refresh |

---

## 6. Functional Points

### 6.1 Functional Point Table

| FP-ID | Category | Description | Verification Method |
|-------|----------|-------------|---------------------|
| FP-001 | Basic | Single 32-bit write then read-back (data integrity) | Directed |
| FP-002 | Basic | Single 16-bit SDRAM write then read-back (bus-width conversion) | Directed |
| FP-003 | Basic | Single 8-bit SDRAM write then read-back (bus-width conversion) | Directed |
| FP-004 | Basic | Write with all byte lanes enabled (wb_sel_i = 4'b1111) | Directed |
| FP-005 | Basic | Write with partial byte lanes (wb_sel_i = 4'b0011, 4'b1100, etc.) | Directed |
| FP-006 | Init | SDRAM initialization completes and sdr_init_done asserts | Directed |
| FP-007 | Init | No transactions accepted before sdr_init_done | Directed |
| FP-008 | Init | Mode register loaded correctly during initialization | Directed |
| FP-009 | Config | cfg_colbits=00 (8-bit column) address mapping correct | Directed |
| FP-010 | Config | cfg_colbits=01 (9-bit column) address mapping correct | Directed |
| FP-011 | Config | cfg_colbits=10 (10-bit column) address mapping correct | Directed |
| FP-012 | Config | cfg_colbits=11 (11-bit column) address mapping correct | Directed |
| FP-013 | Config | cfg_sdr_width=00 (32-bit) data path correct | Directed |
| FP-014 | Config | cfg_sdr_width=01 (16-bit) data path and bus conversion correct | Directed |
| FP-015 | Config | cfg_sdr_width=1x (8-bit) data path and bus conversion correct | Directed |
| FP-016 | Config | All timing parameters (tRAS, tRP, tRCD, tWR, tRC) respected | Directed |
| FP-017 | Config | CAS latency configuration (cfg_sdr_cas) applied correctly | Directed |
| FP-018 | Bank | Page hit: consecutive accesses to same row in same bank (no precharge) | Directed |
| FP-019 | Bank | Page miss: access to different row in same bank (precharge then activate) | Directed |
| FP-020 | Bank | Access to all 4 banks (bank address coverage) | Directed |
| FP-021 | Bank | Interleaved access across all 4 banks (bank concurrency) | Directed |
| FP-022 | Refresh | Auto-refresh triggers at configured interval (cfg_sdr_rfsh) | Directed |
| FP-023 | Refresh | Refresh count (cfg_sdr_rfmax) rows refreshed per cycle | Directed |
| FP-024 | Refresh | Refresh preempts pending application request | Directed |
| FP-025 | Refresh | Application request resumes correctly after refresh completes | Directed |
| FP-026 | WB Protocol | Write ack deasserts when command FIFO is full (backpressure) | Directed |
| FP-027 | WB Protocol | Write ack deasserts when write-data FIFO is full (backpressure) | Directed |
| FP-028 | WB Protocol | Read ack only asserts when read data is available | Directed |
| FP-029 | WB Protocol | Only one outstanding read accepted (pending read blocking) | Directed |
| FP-030 | WB Protocol | Classic cycle (CTI=000) single transfer | Directed |
| FP-031 | WB Protocol | Incrementing burst cycle (CTI=010) | Directed |
| FP-032 | WB Protocol | End-of-burst (CTI=111) terminates burst correctly | Directed |
| FP-033 | Boundary | Address = 0x0 (minimum address) | Directed |
| FP-034 | Boundary | Address = maximum (all address bits high) | Directed |
| FP-035 | Boundary | Write data = 32'h0000_0000 | Directed |
| FP-036 | Boundary | Write data = 32'hFFFF_FFFF | Directed |
| FP-037 | Boundary | Walking-ones pattern on data bus | Directed |
| FP-038 | Sequence | Back-to-back writes (no idle cycles) | Directed |
| FP-039 | Sequence | Back-to-back reads (no idle cycles) | Directed |
| FP-040 | Sequence | Write immediately followed by read to same address | Directed |
| FP-041 | Sequence | Read immediately followed by write to same address | Directed |
| FP-042 | Sequence | Alternating read/write to different banks | Directed |
| FP-043 | Byte Enable | All 15 non-zero wb_sel_i combinations produce correct masking | Directed |
| FP-044 | Reset | wb_rst_i during idle deasserts wb_ack_o and clears state | Directed |
| FP-045 | Reset | wb_rst_i during active write aborts cleanly | Directed |
| FP-046 | Reset | wb_rst_i during pending read clears pending_read flag | Directed |
| FP-047 | Reset | SDRAM re-initialization after sdram_resetn assertion | Directed |
| FP-048 | Enable | cfg_sdr_en=0 disables controller (no SDRAM commands issued) | Directed |
| FP-049 | Enable | cfg_sdr_en transition from 0 to 1 triggers initialization | Directed |
| FP-050 | Random | Random address, data, byte-enable, and read/write mix (1000 transactions) | Constrained random |
| FP-051 | Stress | 10000 back-to-back writes across all banks | Stress |
| FP-052 | Stress | 10000 back-to-back reads across all banks | Stress |
| FP-053 | Stress | Mixed read/write traffic with refresh contention (10000 transactions) | Stress |

### 6.2 Coverage Mapping

```systemverilog
covergroup cg_sdram @(posedge wb_clk_i);
  // SDRAM width configuration
  cp_sdr_width: coverpoint cfg_sdr_width {
    bins width_32 = {2'b00};
    bins width_16 = {2'b01};
    bins width_8  = {2'b10};
  }

  // Column address bits configuration
  cp_colbits: coverpoint cfg_colbits {
    bins col_8  = {2'b00};
    bins col_9  = {2'b01};
    bins col_10 = {2'b10};
    bins col_11 = {2'b11};
  }

  // CAS latency configuration
  cp_cas: coverpoint cfg_sdr_cas {
    bins cas_2 = {3'd2};
    bins cas_3 = {3'd3};
  }

  // Request depth configuration
  cp_req_depth: coverpoint cfg_req_depth {
    bins depth[] = {[0:3]};
  }

  // Read/write operation
  cp_rw: coverpoint wb_we_i iff (wb_stb_i && wb_cyc_i && wb_ack_o) {
    bins write = {1'b1};
    bins read  = {1'b0};
  }

  // Byte-enable coverage
  cp_byte_sel: coverpoint wb_sel_i iff (wb_stb_i && wb_cyc_i && wb_we_i && wb_ack_o) {
    bins all_bytes    = {4'b1111};
    bins upper_half   = {4'b1100};
    bins lower_half   = {4'b0011};
    bins byte_0       = {4'b0001};
    bins byte_1       = {4'b0010};
    bins byte_2       = {4'b0100};
    bins byte_3       = {4'b1000};
    bins other        = default;
    illegal_bins none = {4'b0000};
  }

  // Bank address coverage
  cp_bank: coverpoint wb_addr_i[14:13] iff (wb_stb_i && wb_cyc_i && wb_ack_o) {
    bins bank[] = {[0:3]};
  }

  // Wishbone CTI coverage
  cp_cti: coverpoint wb_cti_i iff (wb_stb_i && wb_cyc_i) {
    bins classic      = {3'b000};
    bins const_burst  = {3'b001};
    bins incr_burst   = {3'b010};
    bins end_of_burst = {3'b111};
    illegal_bins reserved = {3'b011, 3'b100, 3'b101, 3'b110};
  }

  // Cross: width x read/write
  cx_width_rw: cross cp_sdr_width, cp_rw;

  // Cross: bank x read/write
  cx_bank_rw: cross cp_bank, cp_rw;

  // Data corners
  cp_wr_data: coverpoint wb_dat_i iff (wb_stb_i && wb_cyc_i && wb_we_i && wb_ack_o) {
    bins zero  = {32'h0000_0000};
    bins ones  = {32'hFFFF_FFFF};
    bins other = default;
  }

  // Init done
  cp_init_done: coverpoint sdr_init_done {
    bins not_done = {1'b0};
    bins done     = {1'b1};
  }
endgroup

covergroup cg_sdram_cmd @(posedge sdram_clk);
  // SDRAM command coverage
  cp_cmd: coverpoint {sdr_cs_n, sdr_ras_n, sdr_cas_n, sdr_we_n} {
    bins nop       = {4'b0111};
    bins active    = {4'b0011};
    bins read      = {4'b0101};
    bins write     = {4'b0100};
    bins burst_t   = {4'b0110};
    bins precharge = {4'b0010};
    bins refresh   = {4'b0001};
    bins mode_reg  = {4'b0000};
    bins deselect  = {4'b1111};
  }

  // Bank address during commands
  cp_cmd_bank: coverpoint sdr_ba {
    bins bank[] = {[0:3]};
  }

  cx_cmd_bank: cross cp_cmd, cp_cmd_bank;
endgroup
```

---

## 7. Verification Hooks

### 7.1 Test Layers

| Layer | Description | Pass Criteria |
|-------|-------------|---------------|
| Smoke | Single write + read-back after init | Data matches, ack asserted |
| Functional | All FP-001 to FP-053 | 100% functional point pass |
| Random | 10,000 random R/W transactions | All data read-back matches written values |
| Stress | 100,000 mixed R/W with refresh | No data corruption, no FIFO overflow, no hangs |

### 7.2 Reference Model

```systemverilog
class sdram_ref_model;
  // Memory model: associative array indexed by address
  bit [31:0] memory [bit [25:0]];

  // Write with byte-enable
  function void write(input bit [25:0] addr, input bit [31:0] data, input bit [3:0] sel);
    bit [31:0] existing = memory.exists(addr) ? memory[addr] : 32'h0;
    if (sel[0]) existing[ 7: 0] = data[ 7: 0];
    if (sel[1]) existing[15: 8] = data[15: 8];
    if (sel[2]) existing[23:16] = data[23:16];
    if (sel[3]) existing[31:24] = data[31:24];
    memory[addr] = existing;
  endfunction

  // Read
  function bit [31:0] read(input bit [25:0] addr);
    return memory.exists(addr) ? memory[addr] : 32'h0;
  endfunction
endclass
```

### 7.3 Assertions

```systemverilog
// wb_ack_o only when stb and cyc are asserted
property p_ack_requires_stb_cyc;
  @(posedge wb_clk_i) wb_ack_o |-> (wb_stb_i && wb_cyc_i);
endproperty
assert property (p_ack_requires_stb_cyc);

// Write ack only when FIFOs have space
property p_write_ack_fifo_space;
  @(posedge wb_clk_i) (wb_ack_o && wb_we_i) |-> (!cmdfifo_full && !wrdatafifo_full);
endproperty
assert property (p_write_ack_fifo_space);

// Read ack only when read data available
property p_read_ack_data_available;
  @(posedge wb_clk_i) (wb_ack_o && !wb_we_i) |-> !rddatafifo_empty;
endproperty
assert property (p_read_ack_data_available);

// sdr_init_done must eventually assert after reset
property p_init_completes;
  @(posedge sdram_clk) $rose(sdram_resetn) |-> ##[1:50000] sdr_init_done;
endproperty
assert property (p_init_completes);

// No SDRAM commands when controller disabled
property p_no_cmd_when_disabled;
  @(posedge sdram_clk) !cfg_sdr_en |-> (sdr_cs_n == 1'b1);
endproperty
assert property (p_no_cmd_when_disabled);

// wb_rst_i clears pending_read
property p_reset_clears_pending;
  @(posedge wb_clk_i) wb_rst_i |=> !pending_read;
endproperty
assert property (p_reset_clears_pending);
```

---

## 8. Constraints and Non-Goals

### 8.1 Design Constraints
- Two clock domains (Wishbone and SDRAM) -- asynchronous crossing via FIFOs
- Single chip-select (one SDRAM device)
- 4 banks only (2-bit bank address)
- Row address fixed at 13 bits (12-bit rows in original spec, extended to 13 in v0.3)
- Burst length from Wishbone is always 1 (single-cycle bursts from wb2sdrc)
- Command FIFO depth is 4, write data FIFO depth is 8, read data FIFO depth is 4

### 8.2 Non-Goals / Out of Scope
- **DDR SDRAM**: Only SDR SDRAM supported
- **Multiple chip selects**: Only one CS# output
- **ECC / Error correction**: No error detection or correction on data bus
- **Power management**: No self-refresh or power-down mode support
- **QoS / Priority**: No request priority or QoS mechanism
- **Burst mode from Wishbone**: wb2sdrc always issues single-transfer requests to the SDRAM core (burst length = 1)
- **DMA**: No DMA controller; bus master must drive all transfers
- **Write-back / caching**: No data caching or write buffering beyond the async FIFOs

---

## 9. References

| ID | Description | URL/Citation |
|----|-------------|--------------|
| [1] | OpenCores SDRAM Controller | https://opencores.org/projects/sdr_ctrl |
| [2] | SDRAM Controller Specification PDF | sdram_controller_specs.pdf |
| [3] | Wishbone B3 Specification | https://cdn.opencores.org/downloads/wbspec_b3.pdf |
| [4] | JEDEC SDRAM Standard (JESD79) | https://www.jedec.org |
| [5] | Micron MT48LC16M16A2 Datasheet | https://www.micron.com/products/dram/sdram |
