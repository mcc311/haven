# SPI Master Implementation Specification

## 1. Architecture Overview

### 1.1 Module Hierarchy
```
spi_top
├── spi_clkgen      - Clock divider and SCK generation
├── spi_shift       - 8-bit shift register with CPOL/CPHA support
├── spi_fifo (x2)   - 4-entry FIFOs for TX and RX
└── spi_regs        - Wishbone register interface
```

### 1.2 Design Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Clock generation | Counter-based divider | Simple, predictable timing |
| Shift register | Single 8-bit register | Minimal area, sufficient for 8-bit transfers |
| FIFO implementation | Circular buffer with pointers | Standard, efficient for 4-entry depth |
| FSM encoding | One-hot | Better timing, easier debug |
| Wishbone interface | Combinational ack | Single-cycle response per spec |

### 1.3 Block Diagram
```
                    +------------------------------------------+
                    |              spi_top                     |
                    |                                          |
  Wishbone    ┌─────┴─────┐                                    |
  Interface ──┤ spi_regs  ├──┬── SPCR, SPSR, SPER registers    |
              └─────┬─────┘  │                                 |
                    │        │                                 |
              ┌─────┴─────┐  │   ┌───────────┐                 |
              │ spi_fifo  │◄─┼───┤ spi_shift │──► mosi_o       |
              │   (TX)    │  │   │           │                 |
              └───────────┘  │   │  8-bit    │◄── miso_i       |
                             │   │  shifter  │                 |
              ┌───────────┐  │   └─────┬─────┘                 |
              │ spi_fifo  │◄─┘         │                       |
              │   (RX)    │            │                       |
              └───────────┘      ┌─────┴─────┐                 |
                                 │spi_clkgen │──► sck_o        |
                                 └───────────┘                 |
                    +------------------------------------------+
```

## 2. Module Specifications

### 2.1 spi_clkgen - Clock Generator

**Purpose**: Generate SPI clock (SCK) with programmable divider and polarity.

**Interface**:
```verilog
module spi_clkgen (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       enable,      // Start/stop clock generation
    input  wire [3:0] divider_sel, // {ESPR[1:0], SPR[1:0]}
    input  wire       cpol,        // Clock polarity
    output reg        sck,         // SPI clock output
    output wire       sample_tick, // Pulse when to sample MISO
    output wire       shift_tick   // Pulse when to shift MOSI
);
```

**Divider Logic**:
```verilog
// Divider lookup table
function [12:0] get_divider;
    input [3:0] sel;
    case (sel)
        4'b0000: get_divider = 13'd1;    // ÷2
        4'b0001: get_divider = 13'd2;    // ÷4
        4'b0010: get_divider = 13'd8;    // ÷16
        4'b0011: get_divider = 13'd16;   // ÷32
        4'b0100: get_divider = 13'd4;    // ÷8
        4'b0101: get_divider = 13'd32;   // ÷64
        4'b0110: get_divider = 13'd64;   // ÷128
        4'b0111: get_divider = 13'd128;  // ÷256
        4'b1000: get_divider = 13'd256;  // ÷512
        4'b1001: get_divider = 13'd512;  // ÷1024
        4'b1010: get_divider = 13'd1024; // ÷2048
        4'b1011: get_divider = 13'd2048; // ÷4096
        default: get_divider = 13'd1;    // Reserved → ÷2
    endcase
endfunction
```

**Timing Generation**:
- Counter counts from 0 to (divider-1)
- SCK toggles at counter rollover
- sample_tick and shift_tick generated based on CPOL/CPHA

### 2.2 spi_shift - Shift Register

**Purpose**: 8-bit bidirectional shift register for SPI data transfer.

**Interface**:
```verilog
module spi_shift (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       load,        // Load parallel data
    input  wire       shift,       // Shift one bit
    input  wire       cpol,        // Clock polarity
    input  wire       cpha,        // Clock phase
    input  wire [7:0] data_in,     // Parallel data input
    input  wire       miso,        // Serial data input
    output wire [7:0] data_out,    // Parallel data output
    output wire       mosi         // Serial data output (MSB)
);
```

**Operation**:
- MSB-first transmission
- `load`: Captures data_in into shift register
- `shift`: Shifts register left, captures MISO into LSB
- `mosi`: Always outputs MSB of shift register

### 2.3 spi_fifo - 4-Entry FIFO

**Purpose**: Circular buffer for TX and RX data.

**Interface**:
```verilog
module spi_fifo (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       clear,       // Synchronous clear
    input  wire       push,        // Write enable
    input  wire       pop,         // Read enable
    input  wire [7:0] data_in,     // Write data
    output wire [7:0] data_out,    // Read data
    output wire       empty,       // FIFO empty flag
    output wire       full,        // FIFO full flag
    output wire [2:0] count        // Number of entries (0-4)
);
```

**Implementation**:
- 4-entry memory array
- 2-bit write pointer, 2-bit read pointer
- Overflow behavior: overwrites oldest entry (per spec)

### 2.4 spi_regs - Register Interface

**Purpose**: Wishbone interface and register management.

**Registers**:
| Offset | Name | Reset | Description |
|--------|------|-------|-------------|
| 0x00 | SPCR | 0x10 | Control (SPIE, SPE, MSTR, CPOL, CPHA, SPR) |
| 0x01 | SPSR | 0x05 | Status (SPIF, WCOL, WFFULL, WFEMPTY, RFFULL, RFEMPTY) |
| 0x02 | SPDR | - | Data (TX FIFO write, RX FIFO read) |
| 0x03 | SPER | 0x00 | Extensions (ICNT, ESPR) |

## 3. State Machine

### 3.1 Main Transfer FSM

```
         ┌──────────────────────────────────────┐
         │                                      │
         ▼                                      │
    ┌─────────┐                                 │
    │  IDLE   │◄────────────────────────┐       │
    └────┬────┘                         │       │
         │ SPE=1 && !tx_empty           │       │
         ▼                              │       │
    ┌─────────┐                         │       │
    │  LOAD   │ Load shift reg from TX  │       │
    └────┬────┘                         │       │
         │                              │       │
         ▼                              │       │
    ┌─────────┐                         │       │
    │ TRANSFER│ 8 bits, MSB first       │       │
    └────┬────┘                         │       │
         │ bit_cnt == 0                 │       │
         ▼                              │       │
    ┌─────────┐                         │       │
    │  STORE  │ Store to RX FIFO ───────┘       │
    └────┬────┘                                 │
         │ SPE=0                                │
         └──────────────────────────────────────┘
```

### 3.2 State Encoding
```verilog
localparam [2:0] ST_IDLE     = 3'b001,
                 ST_LOAD     = 3'b010,
                 ST_TRANSFER = 3'b100;
```

## 4. Timing Diagrams

### 4.1 Mode 0 (CPOL=0, CPHA=0)
```
         ___     ___     ___     ___     ___     ___     ___     ___
sck   __|   |___|   |___|   |___|   |___|   |___|   |___|   |___|   |__
         ↑       ↑       ↑       ↑       ↑       ↑       ↑       ↑
      sample  sample  sample  sample  sample  sample  sample  sample

mosi  ==<D7 >===<D6 >===<D5 >===<D4 >===<D3 >===<D2 >===<D1 >===<D0 >==
         ↑       ↑       ↑       ↑       ↑       ↑       ↑       ↑
       shift   shift   shift   shift   shift   shift   shift   shift
      (falling)(falling)...
```

### 4.2 Mode 3 (CPOL=1, CPHA=1)
```
      ___     ___     ___     ___     ___     ___     ___     ___
sck      |___|   |___|   |___|   |___|   |___|   |___|   |___|   |___
            ↑       ↑       ↑       ↑       ↑       ↑       ↑       ↑
         sample  sample  sample  sample  sample  sample  sample  sample

mosi  ===<D7 >===<D6 >===<D5 >===<D4 >===<D3 >===<D2 >===<D1 >===<D0 >==
```

## 5. Critical Paths

| Path | From | To | Mitigation |
|------|------|-----|------------|
| Clock divider | divider_sel | sck_o | Register divider value |
| FIFO read | pop | data_out | Registered output |
| Wishbone ack | stb_i | ack_o | Combinational (spec requirement) |

## 6. Verification Approach

### 6.1 Testbench Architecture
- SPI slave model for loopback testing
- Wishbone BFM for register access
- Self-checking with expected vs actual comparison

### 6.2 Key Test Cases
1. All 4 SPI modes (CPOL/CPHA combinations)
2. All clock dividers
3. FIFO full/empty conditions
4. Interrupt generation (ICNT values)
5. Write collision detection
6. Reset behavior

## 7. File Structure
```
hdl_dataset.v1/spi/
├── doc/
│   ├── spec.md
│   ├── vspec.md
│   └── impl_spec.md
├── rtl/
│   ├── spi_top.v
│   ├── spi_clkgen.v
│   ├── spi_shift.v
│   ├── spi_fifo.v
│   └── spi_regs.v
├── tb/
│   └── tb_spi.sv
└── sim/
    └── iverilog/
```
