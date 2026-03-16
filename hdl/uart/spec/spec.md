# UART16550 Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 1.0 |
| Date | 2025-06-06 |
| Status | Draft |
| License | LGPL (based on OpenCores uart16550) |

---

## 1. Overview

### Purpose
A UART (Universal Asynchronous Receiver/Transmitter) controller compatible with
the industry-standard 16550 register interface. Facilitates serial communication
between a host processor and peripheral devices with configurable baud rates,
data formats, and FIFO buffering.

### Use Cases
- Debug console interface
- Modem communication
- Peripheral device communication (GPS, Bluetooth modules)
- Legacy serial port emulation

### Key Features
- 16550-compatible register interface
- Configurable baud rate via 16-bit divisor
- 5, 6, 7, or 8 data bits
- 1, 1.5, or 2 stop bits
- None, odd, even, mark, or space parity
- 16-byte transmit and receive FIFOs
- Interrupt generation (RX data available, TX empty, line status, modem status)
- Wishbone B3 bus interface

### Block Diagram

```
                    +---------------------------+
                    |                           |
     Wishbone Bus ←→|                           |←→ stx_o (serial TX)
                    |       UART16550           |
         clk, rst →|                           |←  srx_i (serial RX)
                    |                           |
        int_o     ←|                           |←→ rts_o, cts_i
                    |                           |←→ dtr_o, dsr_i, dcd_i, ri_i
                    +---------------------------+
```

---

## 2. Interfaces

### 2.1 Port Table

| Port Name | Direction | Width | Description | Clock Domain | Reset Value |
|-----------|-----------|-------|-------------|--------------|-------------|
| wb_clk_i | input | 1 | System clock | — | — |
| wb_rst_i | input | 1 | Active-high synchronous reset | wb_clk_i | — |
| wb_adr_i | input | 3 | Wishbone address (register select) | wb_clk_i | — |
| wb_dat_i | input | 8 | Wishbone write data | wb_clk_i | — |
| wb_dat_o | output | 8 | Wishbone read data | wb_clk_i | 8'h00 |
| wb_we_i | input | 1 | Wishbone write enable | wb_clk_i | — |
| wb_stb_i | input | 1 | Wishbone strobe | wb_clk_i | — |
| wb_cyc_i | input | 1 | Wishbone cycle | wb_clk_i | — |
| wb_ack_o | output | 1 | Wishbone acknowledge | wb_clk_i | 1'b0 |
| int_o | output | 1 | Interrupt output (active high) | wb_clk_i | 1'b0 |
| stx_o | output | 1 | Serial transmit data | wb_clk_i | 1'b1 |
| srx_i | input | 1 | Serial receive data | wb_clk_i | — |
| rts_o | output | 1 | Request To Send (active low) | wb_clk_i | 1'b1 |
| cts_i | input | 1 | Clear To Send (active low) | wb_clk_i | — |
| dtr_o | output | 1 | Data Terminal Ready (active low) | wb_clk_i | 1'b1 |
| dsr_i | input | 1 | Data Set Ready (active low) | wb_clk_i | — |
| dcd_i | input | 1 | Data Carrier Detect (active low) | wb_clk_i | — |
| ri_i | input | 1 | Ring Indicator (active low) | wb_clk_i | — |

### 2.2 Protocol Description

#### Wishbone Bus Protocol
- Single-cycle read/write (no wait states)
- `wb_ack_o` asserts 1 cycle after `wb_stb_i && wb_cyc_i`
- Address selects register (see Section 4)

#### Serial Line Protocol
- Idle state: `stx_o` = 1 (mark)
- Start bit: 1 bit, logic 0 (space)
- Data bits: 5-8 bits, LSB first
- Parity bit: optional, as configured
- Stop bits: 1, 1.5, or 2 bits, logic 1 (mark)

#### Timing Diagram (TX, 8N1 format)
```
stx_o: ‾‾‾‾\_____/D0\/D1\/D2\/D3\/D4\/D5\/D6\/D7\____/‾‾‾‾‾
            START  <-------- 8 DATA BITS -------> STOP IDLE
```

#### Baud Rate Calculation
```
Baud Rate = wb_clk_i frequency / (16 × Divisor)
Divisor = {DLM, DLL} (16-bit value)
```

---

## 3. Functional Description

### 3.1 Operating Modes

| Mode | Description | Configuration |
|------|-------------|---------------|
| Normal | Standard UART operation | LCR[7]=0 (DLAB=0) |
| Divisor Latch Access | Access DLL/DLM registers | LCR[7]=1 (DLAB=1) |
| Loopback | Internal TX→RX loopback for testing | MCR[4]=1 |

#### Data Format Options

| LCR[1:0] | Data Bits |
|----------|-----------|
| 2'b00 | 5 bits |
| 2'b01 | 6 bits |
| 2'b10 | 7 bits |
| 2'b11 | 8 bits |

| LCR[2] | Stop Bits |
|--------|-----------|
| 0 | 1 stop bit |
| 1 | 2 stop bits (1.5 if 5 data bits) |

| LCR[5:3] | Parity |
|----------|--------|
| 3'bxx0 | None |
| 3'b001 | Odd |
| 3'b011 | Even |
| 3'b101 | Mark (stick=1) |
| 3'b111 | Space (stick=0) |

### 3.2 State Machine

#### Transmitter FSM
```
      +------+
      | IDLE |←─────────────────┐
      +------+                  │
          │ TX FIFO not empty   │
          ▼                     │
     +---------+                │
     | START   | (send start bit)
     +---------+                │
          │                     │
          ▼                     │
     +---------+                │
     | DATA    | (send data bits, LSB first)
     +---------+                │
          │                     │
          ▼                     │
     +---------+                │
     | PARITY  | (if enabled)   │
     +---------+                │
          │                     │
          ▼                     │
     +---------+                │
     | STOP    |────────────────┘
     +---------+
```

#### Receiver FSM
Similar structure: IDLE → START (detect) → DATA → PARITY → STOP → IDLE

#### Reset Behavior
- All registers to default values (see Section 4)
- FIFOs cleared
- `stx_o` → 1 (idle/mark)
- `int_o` → 0
- Modem outputs (`rts_o`, `dtr_o`) → 1 (inactive)

### 3.3 Data Path

#### Transmit Path
1. CPU writes data to THR (Transmit Holding Register)
2. Data moves to TX FIFO (16 bytes deep)
3. TX shift register loads from FIFO when idle
4. Serializer shifts out: start → data → parity → stop

#### Receive Path
1. RX samples `srx_i` at 16× baud rate
2. Start bit detection (falling edge + mid-bit confirmation)
3. Data bits sampled at mid-bit
4. Parity checked (if enabled)
5. Stop bit(s) verified
6. Data written to RX FIFO
7. CPU reads from RBR (Receive Buffer Register)

#### FIFO Operation
- 16-byte depth for both TX and RX
- Trigger levels for RX FIFO interrupt: 1, 4, 8, or 14 bytes
- FIFO can be disabled (FCR[0]=0) for 16450 compatibility

### 3.4 Error Handling

| Error | Detection | LSR Bit | Behavior |
|-------|-----------|---------|----------|
| Overrun | RX FIFO full, new byte received | LSR[1] | New byte discarded |
| Parity | Received parity ≠ expected | LSR[2] | Byte stored with error flag |
| Framing | Stop bit = 0 | LSR[3] | Byte stored with error flag |
| Break | RX held low for > 1 character time | LSR[4] | Break interrupt if enabled |

---

## 4. Register Map

### 4.1 Register Summary

| Offset | DLAB | Name | Access | Reset | Description |
|--------|------|------|--------|-------|-------------|
| 0 | 0 | RBR | RO | — | Receive Buffer Register |
| 0 | 0 | THR | WO | — | Transmit Holding Register |
| 0 | 1 | DLL | R/W | 8'h00 | Divisor Latch LSB |
| 1 | 0 | IER | R/W | 8'h00 | Interrupt Enable Register |
| 1 | 1 | DLM | R/W | 8'h00 | Divisor Latch MSB |
| 2 | x | IIR | RO | 8'hC1 | Interrupt Identification Register |
| 2 | x | FCR | WO | 8'h00 | FIFO Control Register |
| 3 | x | LCR | R/W | 8'h00 | Line Control Register |
| 4 | x | MCR | R/W | 8'h00 | Modem Control Register |
| 5 | x | LSR | RO | 8'h60 | Line Status Register |
| 6 | x | MSR | RO | 8'h00 | Modem Status Register |
| 7 | x | SCR | R/W | 8'h00 | Scratch Register |

### 4.2 Register Details

#### RBR — Receive Buffer Register (Offset 0, DLAB=0, Read)
| Bits | Name | Description |
|------|------|-------------|
| [7:0] | DATA | Received data byte (oldest in FIFO) |

#### THR — Transmit Holding Register (Offset 0, DLAB=0, Write)
| Bits | Name | Description |
|------|------|-------------|
| [7:0] | DATA | Data byte to transmit (written to TX FIFO) |

#### DLL/DLM — Divisor Latch (Offset 0/1, DLAB=1)
| Register | Bits | Description |
|----------|------|-------------|
| DLL | [7:0] | Divisor bits [7:0] |
| DLM | [7:0] | Divisor bits [15:8] |

#### IER — Interrupt Enable Register (Offset 1, DLAB=0)
| Bit | Name | Description |
|-----|------|-------------|
| [0] | ERBFI | Enable Received Data Available Interrupt |
| [1] | ETBEI | Enable Transmitter Holding Register Empty Interrupt |
| [2] | ELSI | Enable Receiver Line Status Interrupt |
| [3] | EDSSI | Enable Modem Status Interrupt |
| [7:4] | — | Reserved (0) |

#### IIR — Interrupt Identification Register (Offset 2, Read)
| Bits | Name | Description |
|------|------|-------------|
| [0] | IPEND | Interrupt pending (0=pending, 1=no interrupt) |
| [3:1] | IID | Interrupt ID (see table below) |
| [5:4] | — | Reserved (0) |
| [7:6] | FIFOEN | FIFO enabled (11=enabled, 00=disabled) |

| IID[3:1] | Priority | Interrupt Source | Clear Method |
|----------|----------|------------------|--------------|
| 3'b011 | 1 (highest) | Receiver Line Status | Read LSR |
| 3'b010 | 2 | Received Data Available | Read RBR |
| 3'b110 | 2 | Character Timeout | Read RBR |
| 3'b001 | 3 | THR Empty | Read IIR or Write THR |
| 3'b000 | 4 (lowest) | Modem Status | Read MSR |

#### FCR — FIFO Control Register (Offset 2, Write)
| Bit | Name | Description |
|-----|------|-------------|
| [0] | FIFOE | FIFO Enable (1=enable FIFOs) |
| [1] | RFIFOR | RX FIFO Reset (1=clear, self-clearing) |
| [2] | XFIFOR | TX FIFO Reset (1=clear, self-clearing) |
| [3] | DMAM | DMA Mode Select (not implemented) |
| [5:4] | — | Reserved |
| [7:6] | RTRIG | RX FIFO Trigger Level: 00=1, 01=4, 10=8, 11=14 |

#### LCR — Line Control Register (Offset 3)
| Bits | Name | Description |
|------|------|-------------|
| [1:0] | WLS | Word Length Select (00=5, 01=6, 10=7, 11=8) |
| [2] | STB | Stop Bits (0=1, 1=2 or 1.5) |
| [3] | PEN | Parity Enable |
| [4] | EPS | Even Parity Select (1=even, 0=odd) |
| [5] | SP | Stick Parity |
| [6] | BC | Break Control (1=force TX low) |
| [7] | DLAB | Divisor Latch Access Bit |

#### MCR — Modem Control Register (Offset 4)
| Bit | Name | Description |
|-----|------|-------------|
| [0] | DTR | Data Terminal Ready (directly drives dtr_o) |
| [1] | RTS | Request To Send (directly drives rts_o) |
| [2] | OUT1 | User output 1 (directly drives out1_o) |
| [3] | OUT2 | User output 2 / Interrupt enable (directly drives out2_o) |
| [4] | LOOP | Loopback mode enable |
| [7:5] | — | Reserved (0) |

#### LSR — Line Status Register (Offset 5, Read)
| Bit | Name | Description |
|-----|------|-------------|
| [0] | DR | Data Ready (RX FIFO not empty) |
| [1] | OE | Overrun Error |
| [2] | PE | Parity Error |
| [3] | FE | Framing Error |
| [4] | BI | Break Interrupt |
| [5] | THRE | Transmitter Holding Register Empty |
| [6] | TEMT | Transmitter Empty (shift register empty) |
| [7] | ERRF | Error in RX FIFO (any byte has error) |

#### MSR — Modem Status Register (Offset 6, Read)
| Bit | Name | Description |
|-----|------|-------------|
| [0] | DCTS | Delta CTS |
| [1] | DDSR | Delta DSR |
| [2] | TERI | Trailing Edge RI |
| [3] | DDCD | Delta DCD |
| [4] | CTS | Clear To Send (current state) |
| [5] | DSR | Data Set Ready (current state) |
| [6] | RI | Ring Indicator (current state) |
| [7] | DCD | Data Carrier Detect (current state) |

#### SCR — Scratch Register (Offset 7)
| Bits | Name | Description |
|------|------|-------------|
| [7:0] | DATA | General-purpose storage (no hardware function) |

---

## 5. Timing and Latency

| Operation | Latency | Conditions |
|-----------|---------|------------|
| Register read | 1 cycle | Wishbone single-cycle |
| Register write | 1 cycle | Wishbone single-cycle |
| TX byte (start to stop) | (1 + data + parity + stop) × 16 × divisor | Depends on format |
| RX byte detection | ~1.5 bit times | Start bit to first data sample |
| Interrupt assertion | 1 cycle | After trigger condition |

#### Example: 115200 baud @ 50 MHz clock
```
Divisor = 50,000,000 / (16 × 115200) = 27.13 ≈ 27
Actual baud = 50,000,000 / (16 × 27) = 115,740 (0.47% error)
```

---

## 6. Functional Points

### 6.1 Functional Point Table

| FP-ID | Category | Description | Verification Method |
|-------|----------|-------------|---------------------|
| FP-001 | Basic | TX single byte (8N1 format) | Directed |
| FP-002 | Basic | RX single byte (8N1 format) | Directed |
| FP-003 | Basic | TX/RX loopback (internal) | Directed |
| FP-004 | Basic | Register read/write (all registers) | Directed |
| FP-005 | Config | Data bits: 5, 6, 7, 8 | Directed |
| FP-006 | Config | Stop bits: 1, 1.5, 2 | Directed |
| FP-007 | Config | Parity: none, odd, even, mark, space | Directed |
| FP-008 | Config | Baud rate: divisor = 1 (max rate) | Directed |
| FP-009 | Config | Baud rate: divisor = 65535 (min rate) | Directed |
| FP-010 | FIFO | TX FIFO fill to 16 bytes | Directed |
| FP-011 | FIFO | RX FIFO fill to 16 bytes | Directed |
| FP-012 | FIFO | RX FIFO trigger levels: 1, 4, 8, 14 | Directed |
| FP-013 | FIFO | TX FIFO reset (FCR[2]) | Directed |
| FP-014 | FIFO | RX FIFO reset (FCR[1]) | Directed |
| FP-015 | Interrupt | RX data available interrupt | Directed |
| FP-016 | Interrupt | TX holding register empty interrupt | Directed |
| FP-017 | Interrupt | Line status interrupt (error) | Directed |
| FP-018 | Interrupt | Modem status interrupt | Directed |
| FP-019 | Interrupt | Character timeout interrupt | Directed |
| FP-020 | Interrupt | Interrupt priority (LSR > RX > TX > MSR) | Directed |
| FP-021 | Error | Overrun error detection | Directed |
| FP-022 | Error | Parity error detection | Directed |
| FP-023 | Error | Framing error detection | Directed |
| FP-024 | Error | Break detection | Directed |
| FP-025 | Modem | RTS/CTS handshake | Directed |
| FP-026 | Modem | DTR/DSR signals | Directed |
| FP-027 | Modem | DCD/RI detection | Directed |
| FP-028 | Boundary | DLAB toggle (access DLL/DLM vs RBR/THR/IER) | Directed |
| FP-029 | Boundary | Break control (LCR[6]) forces TX low | Directed |
| FP-030 | Random | Random TX/RX with random config (1000 frames) | Constrained random |
| FP-031 | Timing | Baud rate accuracy within 2% | Directed |
| FP-032 | Reset | All registers to default after reset | Directed |
| FP-033 | Stress | Continuous TX/RX at max baud for 10000 bytes | Stress |

### 6.2 Coverage Mapping

```systemverilog
covergroup cg_uart @(posedge wb_clk_i);
  // Data format coverage
  cp_data_bits: coverpoint lcr_reg[1:0] {
    bins bits_5 = {2'b00};
    bins bits_6 = {2'b01};
    bins bits_7 = {2'b10};
    bins bits_8 = {2'b11};
  }

  cp_stop_bits: coverpoint lcr_reg[2] {
    bins stop_1 = {1'b0};
    bins stop_2 = {1'b1};
  }

  cp_parity: coverpoint lcr_reg[5:3] {
    bins none = {3'b?00};
    bins odd = {3'b001};
    bins even = {3'b011};
    bins mark = {3'b101};
    bins space = {3'b111};
  }

  // Cross: all format combinations
  cx_format: cross cp_data_bits, cp_stop_bits, cp_parity;

  // FIFO trigger levels
  cp_rx_trigger: coverpoint fcr_reg[7:6] iff (fcr_reg[0]) {
    bins trig_1 = {2'b00};
    bins trig_4 = {2'b01};
    bins trig_8 = {2'b10};
    bins trig_14 = {2'b11};
  }

  // Interrupt types
  cp_int_type: coverpoint iir_reg[3:1] iff (!iir_reg[0]) {
    bins line_status = {3'b011};
    bins rx_data = {3'b010};
    bins char_timeout = {3'b110};
    bins thr_empty = {3'b001};
    bins modem_status = {3'b000};
  }

  // Error conditions
  cp_errors: coverpoint lsr_reg[4:1] {
    bins no_error = {4'b0000};
    bins overrun = {4'b0010};
    bins parity = {4'b0100};
    bins framing = {4'b1000};
    bins break_int = {4'b10000};
  }

  // Loopback mode
  cp_loopback: coverpoint mcr_reg[4] {
    bins normal = {1'b0};
    bins loopback = {1'b1};
  }
endgroup
```

---

## 7. Verification Hooks

### 7.1 Test Layers

| Layer | Description | Pass Criteria |
|-------|-------------|---------------|
| Smoke | TX/RX single byte 8N1 | Byte received = byte sent |
| Functional | All FP-001 to FP-033 | 100% functional point pass |
| Random | 10,000 random frames, random config | All frames match |
| Stress | 100,000 bytes continuous | No errors, no FIFO overflow |

### 7.2 Reference Model

```systemverilog
class uart_ref_model;
  // Configuration
  int divisor;
  int data_bits;
  int stop_bits;
  bit parity_en;
  bit even_parity;

  // Calculate expected frame
  function automatic bit [10:0] encode_frame(input bit [7:0] data);
    bit [10:0] frame;
    int idx = 0;

    // Start bit
    frame[idx++] = 1'b0;

    // Data bits (LSB first)
    for (int i = 0; i < data_bits; i++)
      frame[idx++] = data[i];

    // Parity
    if (parity_en) begin
      bit p = ^data[data_bits-1:0];
      frame[idx++] = even_parity ? p : ~p;
    end

    // Stop bit(s)
    frame[idx++] = 1'b1;
    if (stop_bits == 2) frame[idx++] = 1'b1;

    return frame;
  endfunction
endclass
```

### 7.3 Assertions

```systemverilog
// Wishbone acknowledge timing
property p_wb_ack;
  @(posedge wb_clk_i) (wb_stb_i && wb_cyc_i && !wb_ack_o) |=> wb_ack_o;
endproperty
assert property (p_wb_ack);

// TX idle state is mark (high)
property p_tx_idle;
  @(posedge wb_clk_i) (lsr_reg[6] && lsr_reg[5]) |-> stx_o;
endproperty
assert property (p_tx_idle);

// FIFO depth never exceeds 16
property p_fifo_depth;
  @(posedge wb_clk_i) (rx_fifo_count <= 16) && (tx_fifo_count <= 16);
endproperty
assert property (p_fifo_depth);

// Interrupt cleared after appropriate read
property p_int_clear_rx;
  @(posedge wb_clk_i) (wb_stb_i && wb_cyc_i && !wb_we_i && wb_adr_i == 3'h0 && !lcr_reg[7])
    |=> (iir_reg[3:1] != 3'b010) || (rx_fifo_count >= rx_trigger);
endproperty
```

---

## 8. Constraints and Non-Goals

### 8.1 Design Constraints
- Single clock domain (no async clock for baud rate generator)
- Wishbone B3 compatible
- 16-byte FIFO depth (fixed)

### 8.2 Non-Goals / Out of Scope
- **DMA support**: FCR[3] has no effect
- **Auto-flow control (AFC)**: Hardware RTS/CTS flow control not automatic
- **IrDA mode**: Not implemented
- **9-bit mode**: Not supported
- **Async baud clock**: Baud derived from system clock only
- **FIFO depth configuration**: Fixed at 16 bytes

---

## 9. References

| ID | Description | URL/Citation |
|----|-------------|--------------|
| [1] | PC16550D Datasheet | https://www.ti.com/lit/ds/symlink/pc16550d.pdf |
| [2] | OpenCores UART16550 | https://opencores.org/projects/uart16550 |
| [3] | Wishbone B3 Specification | https://cdn.opencores.org/downloads/wbspec_b3.pdf |
| [4] | UVM² Paper UART description | Table I, "Facilitates serial communication between a host and peripherals, supporting configurable baud rates and stop bits" |
