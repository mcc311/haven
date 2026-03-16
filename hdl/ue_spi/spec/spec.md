# SPI Lite Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 1.0 |
| Date | 2026-03-12 |
| Status | Draft |
| License | Apache 2.0 (based on ultraembedded/core_soc) |

---

## 1. Overview

### Purpose
A Xilinx SPI IP-compatible SPI master controller with AXI4-Lite slave interface.
The module emulates the register interface and behavior of the Xilinx AXI Quad SPI
IP (in legacy/standard SPI mode), providing 8-bit SPI transfers with configurable
clock polarity (CPOL), clock phase (CPHA), bit order (MSB/LSB first), and up to
8 slave select outputs. TX and RX data pass through 4-entry FIFOs. The design
supports loopback mode for self-test and manual slave select control.

### Use Cases
- SPI flash programming and readback
- ADC/DAC communication
- Sensor interfacing (accelerometers, temperature sensors)
- Display controller SPI bus
- SD card SPI-mode access

### Key Features
- Xilinx SPI IP register-compatible (legacy SPI mode)
- 8-bit SPI master transfers
- 4 SPI timing modes (CPOL/CPHA)
- MSB-first or LSB-first bit order
- 4-entry TX FIFO and 4-entry RX FIFO
- 8 slave select outputs (directly active-low controlled)
- Manual slave select assertion/deassertion
- Loopback mode (MOSI internally connected to MISO)
- Global interrupt enable with TX-empty interrupt
- Software reset via magic value write
- Configurable SCK ratio via parameter

### Parameters

| Parameter | Default | Description |
|-----------|---------|-------------|
| C_SCK_RATIO | 32 | SCK clock divider: f_sck = f_clk / C_SCK_RATIO |

### Block Diagram

```
                  +---------------------------------------+
                  |                                       |
   AXI4-Lite  ←→ |            spi_lite                   |→ spi_clk_o
   cfg_* bus     |                                       |→ spi_mosi_o
                  |   +------+  +------+  +-----------+  |← spi_miso_i
   clk_i      → |   |TX    |  |RX    |  | SPI Shift |  |→ spi_cs_o[7:0]
   rst_i      → |   |FIFO  |  |FIFO  |  | Engine    |  |
                  |   |(4)   |  |(4)   |  +-----------+  |→ intr_o
                  |   +------+  +------+                 |
                  +---------------------------------------+
```

---

## 2. Interfaces

### 2.1 Port Table

| Port Name | Direction | Width | Description | Clock Domain | Reset Value |
|-----------|-----------|-------|-------------|--------------|-------------|
| clk_i | input | 1 | System clock | -- | -- |
| rst_i | input | 1 | Active-high asynchronous reset | -- | -- |
| cfg_awvalid_i | input | 1 | AXI4-Lite write address valid | clk_i | -- |
| cfg_awaddr_i | input | 32 | AXI4-Lite write address | clk_i | -- |
| cfg_awready_o | output | 1 | AXI4-Lite write address ready | clk_i | 1'b0 |
| cfg_wvalid_i | input | 1 | AXI4-Lite write data valid | clk_i | -- |
| cfg_wdata_i | input | 32 | AXI4-Lite write data | clk_i | -- |
| cfg_wstrb_i | input | 4 | AXI4-Lite write strobes | clk_i | -- |
| cfg_wready_o | output | 1 | AXI4-Lite write data ready | clk_i | 1'b0 |
| cfg_bvalid_o | output | 1 | AXI4-Lite write response valid | clk_i | 1'b0 |
| cfg_bresp_o | output | 2 | AXI4-Lite write response (OKAY=00) | clk_i | 2'b00 |
| cfg_bready_i | input | 1 | AXI4-Lite write response ready | clk_i | -- |
| cfg_arvalid_i | input | 1 | AXI4-Lite read address valid | clk_i | -- |
| cfg_araddr_i | input | 32 | AXI4-Lite read address | clk_i | -- |
| cfg_arready_o | output | 1 | AXI4-Lite read address ready | clk_i | 1'b0 |
| cfg_rvalid_o | output | 1 | AXI4-Lite read data valid | clk_i | 1'b0 |
| cfg_rdata_o | output | 32 | AXI4-Lite read data | clk_i | 32'h0 |
| cfg_rresp_o | output | 2 | AXI4-Lite read response (OKAY=00) | clk_i | 2'b00 |
| cfg_rready_i | input | 1 | AXI4-Lite read response ready | clk_i | -- |
| spi_clk_o | output | 1 | SPI clock output (SCK) | clk_i | CPOL |
| spi_mosi_o | output | 1 | SPI Master-Out Slave-In | clk_i | 1'b0 |
| spi_miso_i | input | 1 | SPI Master-In Slave-Out | clk_i | -- |
| spi_cs_o | output | 8 | SPI chip select outputs (active low) | clk_i | 8'hFF |
| intr_o | output | 1 | Interrupt output (active high) | clk_i | 1'b0 |

### 2.2 Protocol Description

#### AXI4-Lite Bus Protocol
Standard AXI4-Lite slave interface:
- 32-bit data bus, 32-bit address bus
- No `awprot` or `arprot` signals
- Write and read transactions complete in 1-2 clock cycles
- Response is always OKAY (2'b00)

#### SPI Protocol
- Full-duplex synchronous serial: MOSI and MISO shift simultaneously
- 8 bits per transfer
- SCK frequency = `clk_i` frequency / `C_SCK_RATIO`
- 4 timing modes via CPOL/CPHA (see table below)
- Slave select (`spi_cs_o`) directly driven by SSR register (active-low)

#### SPI Timing Modes

| Mode | CPOL | CPHA | SCK Idle | Data Capture Edge | Data Shift Edge |
|------|------|------|----------|-------------------|-----------------|
| 0 | 0 | 0 | Low | Rising | Falling |
| 1 | 0 | 1 | Low | Falling | Rising |
| 2 | 1 | 0 | High | Falling | Rising |
| 3 | 1 | 1 | High | Rising | Falling |

#### SPI Timing Diagram (Mode 0: CPOL=0, CPHA=0)
```
spi_cs_o[n] : ‾‾‾\_______________________________________________/‾‾‾
spi_clk_o   : ________/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\____
spi_mosi_o  : ========X D7 X D6 X D5 X D4 X D3 X D2 X D1 X D0 X========
spi_miso_i  : ========X D7 X D6 X D5 X D4 X D3 X D2 X D1 X D0 X========
                       ↑    ↑    ↑    ↑    ↑    ↑    ↑    ↑
                    capture on rising edge (Mode 0 default = MSB first)
```

---

## 3. Functional Description

### 3.1 Operating Modes

| Mode | Configuration | Description |
|------|---------------|-------------|
| Disabled | CR[1] SPE = 0 | SPI engine idle, FIFOs accessible |
| Enabled | CR[1] SPE = 1 | SPI transfers when TX FIFO not empty and trans_inhibit=0 |
| Loopback | CR[0] LOOP = 1 | MOSI internally connected to MISO (self-test) |
| Master | CR[2] MASTER = 1 | Master mode (only supported mode) |
| Manual SS | CR[7] MANUAL_SS = 1 | SSR register directly drives spi_cs_o |
| LSB First | CR[9] LSB_FIRST = 1 | Transmit LSB first instead of MSB first |
| Trans Inhibit | CR[8] TRANS_INHIBIT = 1 | Prevent new transfers from starting |

### 3.2 Transfer Operation

#### SPI Transfer State Machine
```
      +--------+
      | IDLE   |←──────────────────────────┐
      +--------+                           │
          │ SPE=1 && TX FIFO !empty        │
          │ && !trans_inhibit              │
          ▼                                │
      +--------+                           │
      | LOAD   | Pop TX FIFO → shift reg   │
      +--------+                           │
          │                                │
          ▼                                │
      +--------+                           │
      | SHIFT  | 8 SCK cycles              │
      +--------+ (full-duplex TX/RX)       │
          │ 8 bits done                    │
          ▼                                │
      +--------+                           │
      | STORE  | Push shift reg → RX FIFO ─┘
      +--------+
```

1. Software writes one or more bytes to the DTR (TX Data Register), which pushes them into the TX FIFO.
2. Software configures slave select via SSR (e.g., `SSR = 8'hFE` to select slave 0).
3. Software ensures SPE=1, MASTER=1, and TRANS_INHIBIT=0.
4. The SPI engine pops the oldest byte from the TX FIFO, loads it into the shift register, and generates 8 SCK cycles.
5. Simultaneously, 8 bits are shifted in from `spi_miso_i` (or from MOSI in loopback mode).
6. After 8 SCK cycles, the received byte is pushed into the RX FIFO.
7. If the TX FIFO still has data, the next transfer begins immediately (back-to-back).
8. Software reads received data from DRR (RX Data Register), which pops the RX FIFO.

#### Loopback Mode
When `CR[0]` (LOOP) = 1, the MOSI output is internally fed back as MISO input. The external `spi_miso_i` pin is ignored. This allows software self-test without external connections.

#### Transfer Inhibit
When `CR[8]` (TRANS_INHIBIT) = 1, no new SPI transfers will start, even if the TX FIFO has data. A transfer already in progress will complete. This allows software to fill the TX FIFO before releasing transfers in a burst.

### 3.3 Software Reset
Writing the value `32'h0000_000A` to the SRR register (offset 0x40) triggers a full software reset of the SPI core. All registers return to their default values, FIFOs are flushed, and any in-progress transfer is aborted. Writing any other value to SRR has no effect.

### 3.4 Interrupt System
The SPI core has a simple interrupt architecture:
- **DGIER[31]** (GIE): Global Interrupt Enable. Must be 1 for `intr_o` to assert.
- **IPISR[2]** (TX_EMPTY): Set by hardware when the TX FIFO becomes empty. Cleared by writing 1 (toggle-on-write / W1C).
- **IPIER[2]** (TX_EMPTY_IE): Per-interrupt enable for TX_EMPTY.
- Interrupt equation: `intr_o = GIE & (IPISR[2] & IPIER[2])`

When the TX FIFO transitions from non-empty to empty (all bytes transmitted), `IPISR[2]` is set. If `IPIER[2]` and `DGIER[31]` are both set, `intr_o` asserts. Software clears the interrupt by writing 1 to `IPISR[2]`.

### 3.5 FIFO Details
- **TX FIFO**: 4 entries deep, 8 bits wide
  - Write via DTR register
  - Overflow: writes to a full TX FIFO are silently dropped
  - Status: SR[3] (TX_FULL), SR[2] (TX_EMPTY)
- **RX FIFO**: 4 entries deep, 8 bits wide
  - Read via DRR register
  - Overflow: new data overwrites oldest entry
  - Status: SR[1] (RX_FULL), SR[0] (RX_EMPTY)
- FIFO reset: Writing 1 to CR[5] (RXFIFO_RST) or CR[4] (TXFIFO_RST) flushes the respective FIFO. These bits are self-clearing.

### 3.6 Reset Behavior
On assertion of `rst_i` (active-high, asynchronous):
- CR → 10'h180 (MASTER=1, MANUAL_SS=1, others default)
- SR → 4'h5 (TX_EMPTY=1, RX_EMPTY=1)
- SSR → 8'hFF (all slaves deselected)
- TX and RX FIFOs flushed
- DGIER → 0, IPISR → 0, IPIER → 0
- `spi_clk_o` → CPOL value, `spi_cs_o` → 8'hFF
- `intr_o` → 0
- All AXI4-Lite outputs return to reset values

### 3.7 Error Handling

| Condition | Behavior |
|-----------|----------|
| TX FIFO overflow (write when full) | Write silently dropped |
| RX FIFO overflow (receive when full) | Oldest entry overwritten |
| SRR write with wrong value | No reset; write ignored |
| Read from empty RX FIFO | Returns 0 |
| Access to undefined register | Read returns 0; write ignored |

---

## 4. Register Map

### 4.1 Register Summary

| Offset | Name | Access | Reset | Description |
|--------|------|--------|-------|-------------|
| 0x1C | DGIER | R/W | 32'h0 | Device Global Interrupt Enable Register |
| 0x20 | IPISR | R/W1C | 32'h0 | IP Interrupt Status Register |
| 0x28 | IPIER | R/W | 32'h0 | IP Interrupt Enable Register |
| 0x40 | SRR | W | -- | Software Reset Register |
| 0x60 | CR | R/W | 32'h180 | SPI Control Register |
| 0x64 | SR | R | 32'h05 | SPI Status Register |
| 0x68 | DTR | W | -- | Data Transmit Register (TX FIFO push) |
| 0x6C | DRR | R | 32'h0 | Data Receive Register (RX FIFO pop) |
| 0x70 | SSR | R/W | 32'hFF | Slave Select Register |

### 4.2 Register Details

#### DGIER -- Device Global Interrupt Enable Register (Offset 0x1C)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31] | GIE | R/W | 0 | Global Interrupt Enable (1=enabled) |
| [30:0] | -- | R | 0 | Reserved |

#### IPISR -- IP Interrupt Status Register (Offset 0x20)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:3] | -- | R | 0 | Reserved |
| [2] | TX_EMPTY | R/W1C | 0 | TX FIFO empty event (write 1 to clear) |
| [1:0] | -- | R | 0 | Reserved |

This bit is set by hardware when the TX FIFO transitions from non-empty to empty. It remains set until software writes 1 to clear it (toggle-on-write).

#### IPIER -- IP Interrupt Enable Register (Offset 0x28)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:3] | -- | R | 0 | Reserved |
| [2] | TX_EMPTY_IE | R/W | 0 | TX FIFO empty interrupt enable |
| [1:0] | -- | R | 0 | Reserved |

#### SRR -- Software Reset Register (Offset 0x40)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | RESET | W | -- | Write 32'h0000_000A to trigger software reset |

Writing the exact value `0x0000000A` triggers a full core reset equivalent to hardware reset. Writing any other value has no effect. This register always reads as 0.

#### CR -- SPI Control Register (Offset 0x60)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:10] | -- | R | 0 | Reserved |
| [9] | LSB_FIRST | R/W | 0 | Bit order: 0=MSB first, 1=LSB first |
| [8] | TRANS_INHIBIT | R/W | 1 | Transfer inhibit: 1=block new transfers |
| [7] | MANUAL_SS | R/W | 1 | Manual slave select: 1=SSR drives spi_cs_o directly |
| [6] | RXFIFO_RST | W1S | 0 | RX FIFO reset (self-clearing, reads as 0) |
| [5] | TXFIFO_RST | W1S | 0 | TX FIFO reset (self-clearing, reads as 0) |
| [4] | CPHA | R/W | 0 | Clock phase |
| [3] | CPOL | R/W | 0 | Clock polarity |
| [2] | MASTER | R/W | 1 | Master mode (should always be 1) |
| [1] | SPE | R/W | 0 | SPI system enable |
| [0] | LOOP | R/W | 0 | Loopback mode (MOSI → MISO internally) |

Note: Reset value is `10'h180` = bits [8:7] set = TRANS_INHIBIT + MANUAL_SS.

#### SR -- SPI Status Register (Offset 0x64)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:4] | -- | R | 0 | Reserved |
| [3] | TX_FULL | R | 0 | TX FIFO full |
| [2] | TX_EMPTY | R | 1 | TX FIFO empty |
| [1] | RX_FULL | R | 0 | RX FIFO full |
| [0] | RX_EMPTY | R | 1 | RX FIFO empty |

#### DTR -- Data Transmit Register (Offset 0x68)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:8] | -- | -- | -- | Ignored on write |
| [7:0] | TX_DATA | W | -- | Push byte to TX FIFO |

Writing pushes a byte into the TX FIFO. If the FIFO is full, the write is silently dropped.

#### DRR -- Data Receive Register (Offset 0x6C)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:8] | -- | R | 0 | Reserved, read as zero |
| [7:0] | RX_DATA | R | 8'h0 | Pop byte from RX FIFO |

Reading pops a byte from the RX FIFO. If the FIFO is empty, reads return 0.

#### SSR -- Slave Select Register (Offset 0x70)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:8] | -- | R | 0 | Reserved |
| [7:0] | SS | R/W | 8'hFF | Slave select outputs (active-low) |

Each bit corresponds to one `spi_cs_o` output. A bit value of 0 asserts (selects) the corresponding slave. Reset value `8'hFF` means all slaves deselected.

---

## 5. Timing and Latency

| Operation | Latency | Conditions |
|-----------|---------|------------|
| AXI4-Lite register write | 1-2 cycles | Standard AXI4-Lite handshake |
| AXI4-Lite register read | 1-2 cycles | Standard AXI4-Lite handshake |
| SPI transfer (8 bits) | 8 x C_SCK_RATIO cycles | Per byte |
| TX FIFO write to transfer start | 1-2 cycles | If SPE=1, not inhibited, FIFO was empty |
| Interrupt assertion | 1 cycle | After TX FIFO becomes empty |
| Software reset | 1 cycle | Immediate on SRR write |

#### Example: 1 MHz SPI at 50 MHz system clock
```
C_SCK_RATIO = 32 (closest to 50, giving f_sck = 50/32 = 1.5625 MHz)
8-bit transfer = 8 * 32 = 256 system clock cycles = 5.12 us
4-byte burst = 4 * 256 = 1024 cycles = 20.48 us
```

---

## 6. Functional Points

### 6.1 Functional Point Table

| FP-ID | Category | Description | Verification Method |
|-------|----------|-------------|---------------------|
| FP-001 | Basic | Single byte TX/RX (Mode 0: CPOL=0, CPHA=0) | Directed |
| FP-002 | Basic | Single byte TX/RX (Mode 1: CPOL=0, CPHA=1) | Directed |
| FP-003 | Basic | Single byte TX/RX (Mode 2: CPOL=1, CPHA=0) | Directed |
| FP-004 | Basic | Single byte TX/RX (Mode 3: CPOL=1, CPHA=1) | Directed |
| FP-005 | Basic | Loopback mode: TX data appears in RX FIFO | Directed |
| FP-006 | Basic | Register read/write: all registers | Directed |
| FP-007 | Config | MSB-first bit order (default) | Directed |
| FP-008 | Config | LSB-first bit order | Directed |
| FP-009 | Config | Manual slave select: assert/deassert each CS line | Directed |
| FP-010 | Config | Transfer inhibit: fill FIFO then release | Directed |
| FP-011 | Config | SPE enable/disable | Directed |
| FP-012 | FIFO | TX FIFO fill to 4 bytes | Directed |
| FP-013 | FIFO | RX FIFO fill to 4 bytes | Directed |
| FP-014 | FIFO | TX_EMPTY flag transitions | Directed |
| FP-015 | FIFO | TX_FULL flag on 5th write | Directed |
| FP-016 | FIFO | RX_EMPTY flag transitions | Directed |
| FP-017 | FIFO | RX_FULL flag on 5th receive | Directed |
| FP-018 | FIFO | TX FIFO overflow: write silently dropped | Directed |
| FP-019 | FIFO | RX FIFO overflow: oldest overwritten | Directed |
| FP-020 | FIFO | TX FIFO reset via CR[5] | Directed |
| FP-021 | FIFO | RX FIFO reset via CR[6] | Directed |
| FP-022 | Interrupt | GIE enable/disable | Directed |
| FP-023 | Interrupt | TX_EMPTY interrupt fires when FIFO empties | Directed |
| FP-024 | Interrupt | TX_EMPTY_IE disable suppresses interrupt | Directed |
| FP-025 | Interrupt | IPISR[2] clear by writing 1 | Directed |
| FP-026 | Reset | Software reset via SRR = 0x0A | Directed |
| FP-027 | Reset | SRR with wrong value: no reset | Directed |
| FP-028 | Reset | Hardware reset: all registers to defaults | Directed |
| FP-029 | Sequence | Back-to-back 4-byte burst TX | Directed |
| FP-030 | Sequence | Continuous streaming: 16 bytes | Directed |
| FP-031 | Sequence | Change SPI mode between transfers | Directed |
| FP-032 | Sequence | Change slave select between transfers | Directed |
| FP-033 | Boundary | TX data = 0x00 | Directed |
| FP-034 | Boundary | TX data = 0xFF | Directed |
| FP-035 | Boundary | All 8 slave select lines individually | Directed |
| FP-036 | Random | Random data, random mode (500 transfers) | Constrained random |
| FP-037 | Stress | 5000 continuous transfers | Stress |
| FP-038 | Timing | SCK frequency matches C_SCK_RATIO | Assertion |
| FP-039 | Timing | SCK idle state matches CPOL | Assertion |

### 6.2 Coverage Mapping

```systemverilog
covergroup cg_spi_lite @(posedge clk_i);
  // SPI mode coverage
  cp_cpol: coverpoint cr_reg[3] {
    bins pol_0 = {1'b0};
    bins pol_1 = {1'b1};
  }

  cp_cpha: coverpoint cr_reg[4] {
    bins pha_0 = {1'b0};
    bins pha_1 = {1'b1};
  }

  cx_spi_mode: cross cp_cpol, cp_cpha;

  // Bit order
  cp_lsb_first: coverpoint cr_reg[9] {
    bins msb_first = {1'b0};
    bins lsb_first = {1'b1};
  }

  // Loopback
  cp_loop: coverpoint cr_reg[0] {
    bins normal   = {1'b0};
    bins loopback = {1'b1};
  }

  // TX FIFO status
  cp_tx_status: coverpoint {sr_reg[3], sr_reg[2]} {
    bins empty   = {2'b01};
    bins partial = {2'b00};
    bins full    = {2'b10};
  }

  // RX FIFO status
  cp_rx_status: coverpoint {sr_reg[1], sr_reg[0]} {
    bins empty   = {2'b01};
    bins partial = {2'b00};
    bins full    = {2'b10};
  }

  // Slave select coverage
  cp_cs: coverpoint ssr_reg {
    bins none_selected = {8'hFF};
    bins slave_0 = {8'hFE};
    bins slave_1 = {8'hFD};
    bins slave_7 = {8'h7F};
    bins multi   = default;
  }

  // TX data corners
  cp_tx_data: coverpoint tx_data iff (tx_wr) {
    bins zero = {8'h00};
    bins ones = {8'hFF};
    bins alt  = {8'h55, 8'hAA};
    bins other = default;
  }

  // Interrupt
  cp_intr: coverpoint intr_o {
    bins low  = {1'b0};
    bins high = {1'b1};
  }

  // Transfer inhibit
  cp_trans_inhibit: coverpoint cr_reg[8] {
    bins active   = {1'b0};
    bins inhibited = {1'b1};
  }
endgroup
```

---

## 7. Verification Hooks

### 7.1 Test Layers

| Layer | Description | Pass Criteria |
|-------|-------------|---------------|
| Smoke | Loopback TX 0xA5, verify RX = 0xA5 | Data matches |
| Functional | All FP-001 to FP-039 | 100% functional point pass |
| Random | 1,000 random transfers in random modes | All data matches |
| Stress | 5,000 continuous transfers | No errors, no FIFO corruption |

### 7.2 Reference Model

```systemverilog
class spi_lite_ref_model;
  bit cpol, cpha, lsb_first, loop;
  bit [7:0] tx_fifo[$];
  bit [7:0] rx_fifo[$];

  function bit [7:0] transfer(input bit [7:0] mosi_data, input bit [7:0] miso_data);
    bit [7:0] rx;
    if (loop)
      rx = mosi_data;  // Loopback
    else
      rx = miso_data;
    return rx;
  endfunction

  function bit sck_idle();
    return cpol;
  endfunction
endclass
```

### 7.3 Assertions

```systemverilog
// SCK idle state matches CPOL
property p_sck_idle;
  @(posedge clk_i) disable iff (rst_i)
    spi_idle |-> (spi_clk_o == cr_reg[3]);
endproperty
assert property (p_sck_idle);

// CS all high when no slave selected (SSR = FF)
property p_cs_default;
  @(posedge clk_i) disable iff (rst_i)
    (ssr_reg == 8'hFF) |-> (spi_cs_o == 8'hFF);
endproperty
assert property (p_cs_default);

// TX_EMPTY and TX_FULL mutually exclusive
property p_tx_flags;
  @(posedge clk_i) !(sr_reg[3] && sr_reg[2]);
endproperty
assert property (p_tx_flags);

// RX_EMPTY and RX_FULL mutually exclusive
property p_rx_flags;
  @(posedge clk_i) !(sr_reg[1] && sr_reg[0]);
endproperty
assert property (p_rx_flags);

// Interrupt gated by GIE
property p_intr_gated;
  @(posedge clk_i) disable iff (rst_i)
    intr_o |-> dgier_reg[31];
endproperty
assert property (p_intr_gated);

// AXI write response always OKAY
property p_bresp_okay;
  @(posedge clk_i) cfg_bvalid_o |-> (cfg_bresp_o == 2'b00);
endproperty
assert property (p_bresp_okay);

// AXI read response always OKAY
property p_rresp_okay;
  @(posedge clk_i) cfg_rvalid_o |-> (cfg_rresp_o == 2'b00);
endproperty
assert property (p_rresp_okay);
```

---

## 8. Constraints and Non-Goals

### 8.1 Design Constraints
- Single clock domain
- Master mode only
- AXI4-Lite slave (no `awprot`/`arprot`)
- 4-entry FIFO depth (fixed)
- 8-bit transfers only
- SCK ratio fixed at synthesis via parameter

### 8.2 Non-Goals / Out of Scope
- **Slave mode**: Only master mode supported
- **Quad SPI / Dual SPI**: Standard single-bit MOSI/MISO only
- **Variable word length**: Fixed at 8 bits
- **DMA interface**: Not implemented
- **Automatic slave select**: Manual SS only (software drives SSR)
- **Multi-master**: Not supported
- **Runtime SCK ratio change**: Fixed at synthesis time via C_SCK_RATIO parameter
- **RX-only or TX-only modes**: Always full-duplex (8 bits TX and 8 bits RX per transfer)

---

## 9. References

| ID | Description | URL/Citation |
|----|-------------|--------------|
| [1] | ultraembedded/core_soc | https://github.com/ultraembedded/core_soc |
| [2] | Xilinx AXI Quad SPI v3.2 | PG153 — LogiCORE IP AXI Quad SPI (legacy SPI mode subset) |
| [3] | AMBA AXI4-Lite Specification | ARM IHI 0022E (AXI4-Lite subset) |
| [4] | SPI Specification | https://en.wikipedia.org/wiki/Serial_Peripheral_Interface |
