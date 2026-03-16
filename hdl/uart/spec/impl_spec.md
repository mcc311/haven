# UART Implementation Specification

## 1. Architecture Overview

### 1.1 Module Hierarchy
```
uart_top
├── uart_regs       - Wishbone register interface
├── uart_baud_gen   - Baud rate generator (16x oversampling)
├── uart_tx         - Transmitter with shift register
├── uart_rx         - Receiver with shift register
└── uart_fifo (x2)  - 16-entry FIFOs for TX and RX
```

### 1.2 Design Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Baud generator | 16x oversampling | Standard UART practice for reliable sampling |
| FIFO depth | 16 entries | 16550 compatibility |
| FSM encoding | Binary | Simpler for sequential TX/RX states |
| Wishbone ack | 1-cycle delay | Per spec requirement |
| Simplified scope | 8N1 only initially | Core functionality first |

### 1.3 Block Diagram
```
                    +------------------------------------------+
                    |              uart_top                    |
                    |                                          |
  Wishbone    ┌─────┴─────┐                                    |
  Interface ──┤uart_regs  ├──┬── LCR, IER, FCR, etc.           |
              └─────┬─────┘  │                                 |
                    │        │                                 |
              ┌─────┴─────┐  │   ┌───────────┐                 |
              │ uart_fifo │◄─┼───┤  uart_tx  │──► stx_o        |
              │   (TX)    │  │   └─────┬─────┘                 |
              └───────────┘  │         │                       |
                             │   ┌─────┴─────┐                 |
              ┌───────────┐  │   │uart_baud  │                 |
              │ uart_fifo │◄─┼───┤   _gen    │                 |
              │   (RX)    │  │   └───────────┘                 |
              └───────────┘  │                                 |
                             │   ┌───────────┐                 |
                             └───┤  uart_rx  │◄── srx_i        |
                                 └───────────┘                 |
                    +------------------------------------------+
```

## 2. Module Specifications

### 2.1 uart_baud_gen - Baud Rate Generator

**Purpose**: Generate 16x baud rate tick for TX/RX sampling.

**Interface**:
```verilog
module uart_baud_gen (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [15:0] divisor,    // {DLM, DLL}
    output reg         baud_tick   // 16x baud rate pulse
);
```

**Operation**:
- Counter counts from 0 to (divisor - 1)
- `baud_tick` pulses high for 1 cycle at rollover
- Baud rate = clk / (16 × divisor)

### 2.2 uart_tx - Transmitter

**Purpose**: Serialize data with start, data, parity, and stop bits.

**Interface**:
```verilog
module uart_tx (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       baud_tick,
    input  wire       tx_start,
    input  wire [7:0] tx_data,
    input  wire [1:0] data_bits,   // 00=5, 01=6, 10=7, 11=8
    input  wire       parity_en,
    input  wire       even_parity,
    input  wire       two_stop,
    input  wire       break_ctrl,
    output reg        tx_out,
    output reg        tx_busy,
    output reg        tx_done
);
```

**State Machine**:
```
IDLE → START → DATA[0..7] → PARITY → STOP1 → STOP2 → IDLE
```

### 2.3 uart_rx - Receiver

**Purpose**: Deserialize incoming data with error detection.

**Interface**:
```verilog
module uart_rx (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       baud_tick,
    input  wire       rx_in,
    input  wire [1:0] data_bits,
    input  wire       parity_en,
    input  wire       even_parity,
    output reg  [7:0] rx_data,
    output reg        rx_valid,
    output reg        parity_err,
    output reg        frame_err,
    output reg        break_det
);
```

**Sampling**: Sample at mid-bit (count 7-8 of 16x oversampling)

### 2.4 uart_fifo - 16-Entry FIFO

**Purpose**: Buffer TX and RX data.

**Interface**:
```verilog
module uart_fifo #(
    parameter DEPTH = 16,
    parameter WIDTH = 8
)(
    input  wire             clk,
    input  wire             rst_n,
    input  wire             clear,
    input  wire             push,
    input  wire             pop,
    input  wire [WIDTH-1:0] data_in,
    output wire [WIDTH-1:0] data_out,
    output wire             empty,
    output wire             full,
    output wire [4:0]       count
);
```

### 2.5 uart_regs - Register Interface

**Purpose**: Wishbone interface and 16550 register management.

**Registers** (simplified for initial implementation):
| Offset | DLAB | Name | Reset |
|--------|------|------|-------|
| 0 | 0 | RBR/THR | - |
| 0 | 1 | DLL | 0x00 |
| 1 | 0 | IER | 0x00 |
| 1 | 1 | DLM | 0x00 |
| 2 | - | IIR/FCR | 0xC1/0x00 |
| 3 | - | LCR | 0x00 |
| 4 | - | MCR | 0x00 |
| 5 | - | LSR | 0x60 |
| 6 | - | MSR | 0x00 |
| 7 | - | SCR | 0x00 |

## 3. Modem Signal Implementation

### 3.1 MCR Output Control

MCR bits directly drive modem output signals (active-low):
- MCR[0] (DTR) → `dtr_o` (inverted: MCR.DTR=1 asserts dtr_o=0)
- MCR[1] (RTS) → `rts_o` (inverted: MCR.RTS=1 asserts rts_o=0)

### 3.2 MSR Input Sampling

Modem inputs are synchronized with 2-stage synchronizers for metastability protection:
```
cts_i, dsr_i, dcd_i, ri_i → sync1 → sync2 → modem_status
```

MSR register composition:
- MSR[7:4] = Current status {DCD, RI, DSR, CTS}
- MSR[3:0] = Delta bits {DDCD, TERI, DDSR, DCTS}

### 3.3 Delta Detection

Delta bits are sticky (set on change, cleared only by MSR read):
- DCTS (MSR[0]): Set on any CTS change
- DDSR (MSR[1]): Set on any DSR change
- TERI (MSR[2]): Set only on RI trailing edge (asserted→deasserted)
- DDCD (MSR[3]): Set on any DCD change

### 3.4 Loopback Mode

When MCR[4]=1, MCR outputs loop to MSR inputs:
- MCR[1] (RTS) → MSR[4] (CTS)
- MCR[0] (DTR) → MSR[5] (DSR)
- MCR[2] (OUT1) → MSR[6] (RI)
- MCR[3] (OUT2) → MSR[7] (DCD)

### 3.5 Modem Status Interrupt

When IER[3]=1 and any MSR delta bit is set, int_o asserts with IIR=0xC0.
Interrupt is cleared by reading MSR (which clears delta bits).

## 4. Timing

### 4.1 TX Timing (8N1)
```
        ___     ___ ___ ___ ___ ___ ___ ___ ___ ___
stx_o: ‾   \___/D0 |D1 |D2 |D3 |D4 |D5 |D6 |D7 |   ‾‾‾
           START <-------- 8 DATA BITS ------> STOP
           
Each bit = 16 baud_ticks
Total frame = 10 bits × 16 ticks = 160 baud_ticks
```

### 4.2 RX Sampling
```
Sample point at tick 7-8 (mid-bit) for reliable data capture
Start bit detection: falling edge + confirmation at mid-bit
```

## 5. File Structure
```
hdl_dataset.v1/uart/
├── doc/
│   ├── spec.md
│   ├── vspec.md
│   └── impl_spec.md
├── rtl/
│   ├── uart_top.v
│   ├── uart_baud_gen.v
│   ├── uart_tx.v
│   ├── uart_rx.v
│   └── uart_fifo.v
├── tb/
│   └── tb_uart.sv
└── sim/
    └── iverilog/
```
