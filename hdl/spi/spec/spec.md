# SPI Master Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 1.0 |
| Date | 2025-06-06 |
| Status | Draft |
| License | BSD (based on OpenCores simple_spi) |

---

## 1. Overview

### Purpose
A lightweight SPI (Serial Peripheral Interface) master controller compatible with
Motorola's M68HC11 SPI specifications. Provides synchronous serial communication
with configurable clock polarity, phase, and frequency divider, featuring 4-entry
deep transmit and receive FIFOs.

### Use Cases
- Communication with SPI flash memory
- ADC/DAC interfacing
- Sensor data acquisition
- Display controller communication
- SD card interface

### Key Features
- M68HC11 SPI compatible
- Master mode operation
- 4 SPI modes (CPOL/CPHA combinations)
- 4-entry deep transmit FIFO (Write Buffer)
- 4-entry deep receive FIFO (Read Buffer)
- Programmable clock divider (2 to 4096)
- Configurable interrupt generation (after 1, 2, 3, or 4 transfers)
- Wishbone B3 Classic 8-bit interface

### Block Diagram

```
                  +---------------------------+
                  |                           |
   Wishbone Bus ←→|                           |→ sck_o  (SPI clock)
                  |      SPI Master           |
       clk, rst →|       (simple_spi)        |→ mosi_o (Master Out)
                  |                           |
      inta_o    ←|                           |← miso_i (Master In)
                  |                           |
                  +---------------------------+

Note: Directly drives SPI signals.
      Directly drives SPI signals.
      Directly drives SPI signals.
      Directly drives SPI signals.
      Slave Select (directly drives SPI signals.
      Slave Select (SS directly drives SPI signals.
      Slave Select (SS_n) managed externally via GPIO.
```

---

## 2. Interfaces

### 2.1 Port Table

| Port Name | Direction | Width | Description | Clock Domain | Reset Value |
|-----------|-----------|-------|-------------|--------------|-------------|
| clk_i | input | 1 | System clock | — | — |
| rst_i | input | 1 | Active-high asynchronous reset | — | — |
| cyc_i | input | 1 | Wishbone cycle | clk_i | — |
| stb_i | input | 1 | Wishbone strobe / core select | clk_i | — |
| adr_i | input | 2 | Wishbone address (register select) | clk_i | — |
| we_i | input | 1 | Wishbone write enable | clk_i | — |
| dat_i | input | 8 | Wishbone write data | clk_i | — |
| dat_o | output | 8 | Wishbone read data | clk_i | 8'h00 |
| ack_o | output | 1 | Wishbone acknowledge | clk_i | 1'b0 |
| inta_o | output | 1 | Interrupt request (active high) | clk_i | 1'b0 |
| sck_o | output | 1 | SPI clock output | clk_i | CPOL |
| mosi_o | output | 1 | Master Out Slave In | clk_i | 1'b0 |
| miso_i | input | 1 | Master In Slave Out | clk_i | — |

### 2.2 Protocol Description

#### Wishbone Bus Protocol
- Single-cycle read/write (no wait states)
- `ack_o` asserts same cycle as `stb_i && cyc_i`
- 2-bit address selects register (4 registers)

#### SPI Protocol
- Full-duplex synchronous serial
- MSB transmitted first
- 8 bits per transfer
- 4 timing modes via CPOL/CPHA

#### SPI Timing Modes

| Mode | CPOL | CPHA | SCK Idle | Data Capture | Data Shift |
|------|------|------|----------|--------------|------------|
| 0 | 0 | 0 | Low | Rising edge | Falling edge |
| 1 | 0 | 1 | Low | Falling edge | Rising edge |
| 2 | 1 | 0 | High | Falling edge | Rising edge |
| 3 | 1 | 1 | High | Rising edge | Falling edge |

#### Timing Diagram (Mode 0: CPOL=0, CPHA=0)
```
sck_o  : ____/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\____
mosi_o : ====X D7 X D6 X D5 X D4 X D3 X D2 X D1 X D0 X========
miso_i : ====X D7 X D6 X D5 X D4 X D3 X D2 X D1 X D0 X========
              ↑    ↑    ↑    ↑    ↑    ↑    ↑    ↑
           capture on rising edge
```

#### SPI Clock Frequency
```
f_sck = f_clk_i / divider

divider = f({ESPR, SPR}) — see Section 4.2 SPER register
```

---

## 3. Functional Description

### 3.1 Operating Modes

| Mode | Description | Configuration |
|------|-------------|---------------|
| Disabled | Core idle, FIFOs reset | SPCR[6] SPE = 0 |
| Enabled | Transfers when Write FIFO not empty | SPCR[6] SPE = 1 |
| Master | Only supported mode | SPCR[4] MSTR = 1 (fixed) |

### 3.2 State Machine

#### Transfer FSM
```
      +----------+
      | IDLE     |←────────────────────┐
      +----------+                     │
           │ SPE=1 && WF not empty     │
           ▼                           │
      +----------+                     │
      | LOAD     | (load shift reg)    │
      +----------+                     │
           │                           │
           ▼                           │
      +----------+                     │
      | SHIFT    | (8 bits, MSB first) │
      +----------+                     │
           │ 8 bits done               │
           ▼                           │
      +----------+                     │
      | STORE    | (store to RX FIFO)──┘
      +----------+
```

#### Reset Behavior
- SPCR → 8'h10 (MSTR=1, others=0)
- SPSR → 8'h05 (WFEMPTY=1, RFEMPTY=1)
- SPER → 8'h00
- FIFOs cleared
- `sck_o` → CPOL value
- `inta_o` → 0

### 3.3 Data Path

#### Transmit Path
1. CPU writes data to SPDR (Write Buffer FIFO)
2. When SPE=1 and Write Buffer not empty:
   - Oldest byte loaded into shift register
   - 8 SCK cycles generated
   - Data shifted out MSB first on MOSI
3. Transfer count incremented

#### Receive Path
1. During each SCK cycle, MISO sampled into shift register
2. After 8 bits, received byte pushed to Read Buffer FIFO
3. CPU reads from SPDR (Read Buffer)

#### FIFO Architecture
- **Write Buffer**: 4-entry circular FIFO
  - Write via SPDR register
  - Overflow sets WCOL flag (data still written, overwrites oldest)
- **Read Buffer**: 4-entry circular FIFO
  - Read via SPDR register
  - Overflow silently overwrites oldest (no flag)
  - Designed for TX-only use cases (e.g., DAC)

#### Interrupt Generation
- SPIF flag set after ICNT+1 completed transfers
- If SPIE=1 and SPIF=1, `inta_o` asserted
- Clear by writing '1' to SPIF bit in SPSR

### 3.4 Error Handling

| Condition | Detection | Flag | Behavior |
|-----------|-----------|------|----------|
| Write FIFO overflow | Write to SPDR when WFFULL=1 | WCOL | Data overwrites oldest entry |
| Read FIFO overflow | RX complete when RFFULL=1 | None | Data overwrites oldest entry |
| Reserved clock divider | ESPR=11 | None | Unpredictable behavior |

---

## 4. Register Map

### 4.1 Register Summary

| Offset | Name | Access | Reset | Description |
|--------|------|--------|-------|-------------|
| 0x00 | SPCR | R/W | 8'h10 | Control Register |
| 0x01 | SPSR | R/W | 8'h05 | Status Register |
| 0x02 | SPDR | R/W | — | Data Register (FIFO access) |
| 0x03 | SPER | R/W | 8'h00 | Extensions Register |

### 4.2 Register Details

#### SPCR — Serial Peripheral Control Register (Offset 0x00)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [7] | SPIE | R/W | 0 | Interrupt Enable (1=enabled) |
| [6] | SPE | R/W | 0 | SPI Enable (1=enabled, 0=FIFOs reset) |
| [5] | — | R/W | 0 | Reserved |
| [4] | MSTR | R/W | 1 | Master Mode (fixed at 1, cannot clear) |
| [3] | CPOL | R/W | 0 | Clock Polarity |
| [2] | CPHA | R/W | 0 | Clock Phase |
| [1:0] | SPR | R/W | 00 | Clock Rate Select (see SPER.ESPR) |

#### SPSR — Serial Peripheral Status Register (Offset 0x01)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [7] | SPIF | R/W1C | 0 | Transfer Complete Flag (write '1' to clear) |
| [6] | WCOL | R/W1C | 0 | Write Collision (write '1' to clear) |
| [5:4] | — | R | 0 | Reserved |
| [3] | WFFULL | R | 0 | Write FIFO Full |
| [2] | WFEMPTY | R | 1 | Write FIFO Empty |
| [1] | RFFULL | R | 0 | Read FIFO Full |
| [0] | RFEMPTY | R | 1 | Read FIFO Empty |

#### SPDR — Serial Peripheral Data Register (Offset 0x02)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [7:0] | DATA | W | — | Write: Push to Write Buffer FIFO |
| [7:0] | DATA | R | — | Read: Pop from Read Buffer FIFO |

#### SPER — Serial Peripheral Extensions Register (Offset 0x03)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [7:6] | ICNT | R/W | 00 | Interrupt Count (transfers before SPIF) |
| [5:2] | — | R/W | 0 | Reserved |
| [1:0] | ESPR | R/W | 00 | Extended Clock Rate Select |

#### ICNT — Interrupt Count

| ICNT | SPIF Set After |
|------|----------------|
| 00 | Every 1 transfer |
| 01 | Every 2 transfers |
| 10 | Every 3 transfers |
| 11 | Every 4 transfers |

#### Clock Divider Table

| ESPR | SPR | Divider |
|------|-----|---------|
| 00 | 00 | 2 |
| 00 | 01 | 4 |
| 00 | 10 | 16 |
| 00 | 11 | 32 |
| 01 | 00 | 8 |
| 01 | 01 | 64 |
| 01 | 10 | 128 |
| 01 | 11 | 256 |
| 10 | 00 | 512 |
| 10 | 01 | 1024 |
| 10 | 10 | 2048 |
| 10 | 11 | 4096 |
| 11 | xx | Reserved |

---

## 5. Timing and Latency

| Operation | Latency | Conditions |
|-----------|---------|------------|
| Register read | 1 cycle | Wishbone single-cycle |
| Register write | 1 cycle | Wishbone single-cycle |
| SPI transfer (8 bits) | 8 × divider cycles | Per byte |
| FIFO write to transfer start | 1-2 cycles | If SPE=1 and idle |
| Interrupt assertion | 1 cycle | After ICNT+1 transfers |

#### Example: 1 MHz SPI @ 50 MHz system clock
```
Divider = 50 MHz / 1 MHz = 50
Closest: ESPR=01, SPR=01 → divider=64 → f_sck = 781.25 kHz
Or: ESPR=00, SPR=11 → divider=32 → f_sck = 1.5625 MHz
```

---

## 6. Functional Points

### 6.1 Functional Point Table

| FP-ID | Category | Description | Verification Method |
|-------|----------|-------------|---------------------|
| FP-001 | Basic | Single byte TX/RX (Mode 0) | Directed |
| FP-002 | Basic | Single byte TX/RX (Mode 1) | Directed |
| FP-003 | Basic | Single byte TX/RX (Mode 2) | Directed |
| FP-004 | Basic | Single byte TX/RX (Mode 3) | Directed |
| FP-005 | Basic | Register read/write (all 4 registers) | Directed |
| FP-006 | Config | All clock dividers (2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, 2048, 4096) | Directed |
| FP-007 | Config | CPOL=0 idle state (SCK low) | Directed |
| FP-008 | Config | CPOL=1 idle state (SCK high) | Directed |
| FP-009 | FIFO | Write FIFO fill to 4 bytes | Directed |
| FP-010 | FIFO | Read FIFO fill to 4 bytes | Directed |
| FP-011 | FIFO | Write FIFO empty flag (WFEMPTY) | Directed |
| FP-012 | FIFO | Write FIFO full flag (WFFULL) | Directed |
| FP-013 | FIFO | Read FIFO empty flag (RFEMPTY) | Directed |
| FP-014 | FIFO | Read FIFO full flag (RFFULL) | Directed |
| FP-015 | FIFO | Write collision (WCOL) on overflow | Directed |
| FP-016 | FIFO | Read FIFO silent overflow | Directed |
| FP-017 | FIFO | FIFO reset when SPE cleared | Directed |
| FP-018 | Interrupt | SPIF after 1 transfer (ICNT=00) | Directed |
| FP-019 | Interrupt | SPIF after 2 transfers (ICNT=01) | Directed |
| FP-020 | Interrupt | SPIF after 3 transfers (ICNT=10) | Directed |
| FP-021 | Interrupt | SPIF after 4 transfers (ICNT=11) | Directed |
| FP-022 | Interrupt | Interrupt enable/disable (SPIE) | Directed |
| FP-023 | Interrupt | SPIF clear by writing '1' | Directed |
| FP-024 | Interrupt | WCOL clear by writing '1' | Directed |
| FP-025 | Sequence | Back-to-back transfers (4 bytes burst) | Directed |
| FP-026 | Sequence | Continuous streaming (16 bytes) | Directed |
| FP-027 | Boundary | Minimum divider (÷2, max speed) | Directed |
| FP-028 | Boundary | Maximum divider (÷4096, min speed) | Directed |
| FP-029 | Boundary | TX data = 0x00 | Directed |
| FP-030 | Boundary | TX data = 0xFF | Directed |
| FP-031 | Random | Random data, random mode (1000 transfers) | Constrained random |
| FP-032 | Reset | All registers to default after reset | Directed |
| FP-033 | Reset | Reset during transfer aborts cleanly | Directed |
| FP-034 | Timing | SCK frequency accuracy | Directed |
| FP-035 | Stress | 10000 continuous transfers | Stress |

### 6.2 Coverage Mapping

```systemverilog
covergroup cg_spi @(posedge clk_i);
  // SPI mode coverage
  cp_cpol: coverpoint spcr_reg[3] {
    bins pol_0 = {1'b0};
    bins pol_1 = {1'b1};
  }

  cp_cpha: coverpoint spcr_reg[2] {
    bins pha_0 = {1'b0};
    bins pha_1 = {1'b1};
  }

  cx_spi_mode: cross cp_cpol, cp_cpha;  // All 4 modes

  // Clock divider coverage
  cp_divider: coverpoint {sper_reg[1:0], spcr_reg[1:0]} {
    bins div_2 = {4'b0000};
    bins div_4 = {4'b0001};
    bins div_8 = {4'b0100};
    bins div_16 = {4'b0010};
    bins div_32 = {4'b0011};
    bins div_64 = {4'b0101};
    bins div_128 = {4'b0110};
    bins div_256 = {4'b0111};
    bins div_512 = {4'b1000};
    bins div_1024 = {4'b1001};
    bins div_2048 = {4'b1010};
    bins div_4096 = {4'b1011};
    illegal_bins reserved = {[4'b1100:4'b1111]};
  }

  // Interrupt count coverage
  cp_icnt: coverpoint sper_reg[7:6] {
    bins icnt_1 = {2'b00};
    bins icnt_2 = {2'b01};
    bins icnt_3 = {2'b10};
    bins icnt_4 = {2'b11};
  }

  // FIFO status coverage
  cp_wfifo_status: coverpoint {spsr_reg[3], spsr_reg[2]} {
    bins empty = {2'b01};
    bins partial = {2'b00};
    bins full = {2'b10};
  }

  cp_rfifo_status: coverpoint {spsr_reg[1], spsr_reg[0]} {
    bins empty = {2'b01};
    bins partial = {2'b00};
    bins full = {2'b10};
  }

  // Error flags
  cp_wcol: coverpoint spsr_reg[6] {
    bins no_collision = {1'b0};
    bins collision = {1'b1};
  }

  // Data corners
  cp_tx_data: coverpoint tx_data iff (tx_valid) {
    bins zero = {8'h00};
    bins ones = {8'hFF};
    bins other = default;
  }
endgroup
```

---

## 7. Verification Hooks

### 7.1 Test Layers

| Layer | Description | Pass Criteria |
|-------|-------------|---------------|
| Smoke | Single TX/RX Mode 0 | Byte loopback matches |
| Functional | All FP-001 to FP-035 | 100% functional point pass |
| Random | 10,000 random transfers | All data matches |
| Stress | 100,000 continuous bytes | No errors, no FIFO corruption |

### 7.2 Reference Model

```systemverilog
class spi_ref_model;
  // Configuration
  bit cpol, cpha;
  int divider;

  // Shift register model
  function automatic bit [7:0] transfer(input bit [7:0] mosi_data, input bit [7:0] miso_data);
    // Full-duplex: simultaneously shift out mosi_data and shift in miso_data
    // MSB first
    return miso_data;  // In loopback, miso = mosi
  endfunction

  // Expected SCK idle state
  function automatic bit sck_idle();
    return cpol;
  endfunction

  // Expected sample edge
  function automatic string sample_edge();
    case ({cpol, cpha})
      2'b00: return "rising";
      2'b01: return "falling";
      2'b10: return "falling";
      2'b11: return "rising";
    endcase
  endfunction
endclass
```

### 7.3 Assertions

```systemverilog
// SCK idle state matches CPOL
property p_sck_idle;
  @(posedge clk_i) (spcr_reg[6] && spsr_reg[2]) |-> (sck_o == spcr_reg[3]);
endproperty
assert property (p_sck_idle);

// Wishbone acknowledge timing
property p_wb_ack;
  @(posedge clk_i) (stb_i && cyc_i) |-> ack_o;
endproperty
assert property (p_wb_ack);

// FIFO depth never exceeds 4
property p_fifo_depth;
  @(posedge clk_i) (wfifo_count <= 4) && (rfifo_count <= 4);
endproperty
assert property (p_fifo_depth);

// SPIF set after ICNT+1 transfers
property p_spif_timing;
  @(posedge clk_i) (transfer_count == (sper_reg[7:6] + 1)) |=> spsr_reg[7];
endproperty

// MSTR bit cannot be cleared
property p_mstr_fixed;
  @(posedge clk_i) spcr_reg[4] == 1'b1;
endproperty
assert property (p_mstr_fixed);

// No transfer when SPE=0
property p_no_transfer_disabled;
  @(posedge clk_i) !spcr_reg[6] |-> $stable(sck_o);
endproperty
assert property (p_no_transfer_disabled);
```

---

## 8. Constraints and Non-Goals

### 8.1 Design Constraints
- Single clock domain
- Wishbone B3 Classic interface (no pipelined mode)
- 4-entry FIFO depth (fixed)
- 8-bit transfers only

### 8.2 Non-Goals / Out of Scope
- **Slave mode**: Only master mode supported (MSTR fixed at 1)
- **Slave Select (SS)**: Not included; use external GPIO
- **Variable word length**: Fixed at 8 bits
- **DMA interface**: Not implemented
- **Multi-master**: Not supported
- **Read FIFO overflow detection**: Silent overflow by design (M68HC11 compatibility)
- **Quad SPI / Dual SPI**: Single MOSI/MISO only

---

## 9. References

| ID | Description | URL/Citation |
|----|-------------|--------------|
| [1] | OpenCores simple_spi | https://opencores.org/projects/simple_spi |
| [2] | Motorola M68HC11 Reference Manual | https://www.nxp.com/docs/en/reference-manual/M68HC11RM.pdf |
| [3] | Wishbone B3 Specification | https://cdn.opencores.org/downloads/wbspec_b3.pdf |
| [4] | SPI Specification (Wikipedia) | https://en.wikipedia.org/wiki/Serial_Peripheral_Interface |
| [5] | UVM² Paper SPI description | Table I, "A lightweight SPI controller supporting Master mode with FIFO-based data transfer and interrupt-driven operation" |
