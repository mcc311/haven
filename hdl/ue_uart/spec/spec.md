# UART Lite Specification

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
A Xilinx UARTLite-compatible UART controller with AXI4-Lite slave interface. The
module implements a standard asynchronous serial transceiver with 8-bit data, no
parity, 1 stop bit (8N1). It provides a simple register interface compatible with
the Xilinx AXI UARTLite IP, making it suitable as a drop-in replacement in SoC
designs. The design includes a 2-register CDC synchronizer on the RX input to
safely cross from the asynchronous serial domain into the system clock domain.

### Use Cases
- Debug console / printf output in embedded SoC
- Bootloader serial communication
- Host-to-FPGA command interface
- Lightweight serial peripheral for microcontroller subsystems

### Key Features
- Xilinx AXI UARTLite register-compatible
- Configurable baud rate via parameters (default: 115200 baud at 1.843200 MHz clock)
- 8 data bits, no parity, 1 stop bit (8N1 fixed format)
- TX and RX with status flags (full, empty, valid)
- Interrupt output for RX data available
- 2-stage CDC synchronizer on `rx_i` input
- AXI4-Lite 32-bit slave interface (no `awprot`/`arprot`)

### Parameters

| Parameter | Default | Description |
|-----------|---------|-------------|
| CLK_FREQ | 1843200 | System clock frequency in Hz |
| BAUDRATE | 115200 | Target baud rate in bps |

The baud rate divisor is computed as: `DIVISOR = CLK_FREQ / BAUDRATE`. For the
default values: `1843200 / 115200 = 16`. The TX and RX state machines sample/drive
at this derived rate.

### Block Diagram

```
                  +----------------------------------+
                  |                                  |
   AXI4-Lite  ←→ |         uart_lite                |→ tx_o
   cfg_* bus     |                                  |← rx_i
                  |   +------+   +------+           |
   clk_i      → |   |  TX  |   |  RX  |           |→ intr_o
   rst_i      → |   | shift|   | shift|           |
                  |   +------+   +------+           |
                  |      ↕          ↕               |
                  |   [STATUS]  [CONTROL]           |
                  +----------------------------------+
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
| tx_o | output | 1 | UART transmit data output | clk_i | 1'b1 |
| rx_i | input | 1 | UART receive data input (async) | async | -- |
| intr_o | output | 1 | Interrupt output (active high) | clk_i | 1'b0 |

### 2.2 Protocol Description

#### AXI4-Lite Bus Protocol
Standard AXI4-Lite slave interface identical to the timer peripheral:
- 32-bit data bus, 32-bit address bus
- No `awprot` or `arprot` signals
- Write and read transactions complete in 1-2 clock cycles
- Response is always OKAY (2'b00)
- Accesses to undefined register offsets return 0 on reads and are ignored on writes

#### UART Serial Protocol
- **Idle**: TX line held high (mark state)
- **Start bit**: TX driven low for 1 bit period
- **Data bits**: 8 bits transmitted LSB first
- **Stop bit**: TX driven high for 1 bit period
- **No parity bit**

#### UART Frame Format
```
Idle  Start  D0  D1  D2  D3  D4  D5  D6  D7  Stop  Idle
 1     0    LSB .......................... MSB   1     1
      |<------------- 10 bit periods ----------->|
```

#### Baud Rate
```
Bit period = CLK_FREQ / BAUDRATE clock cycles
Default: 1843200 / 115200 = 16 clocks per bit
```

#### RX CDC Synchronization
The `rx_i` input passes through a 2-register synchronizer before being used by the
RX state machine. This prevents metastability when the asynchronous serial signal
transitions near the system clock edge. The synchronizer adds 2 clock cycles of
latency to the RX path, which is negligible compared to the bit period.

---

## 3. Functional Description

### 3.1 Operating Modes

| Mode | Description | Configuration |
|------|-------------|---------------|
| Normal | TX and RX active | Default after reset (no explicit enable needed) |
| TX Reset | Flush TX state, abort in-progress TX | Write CONTROL[0] = 1 |
| RX Reset | Flush RX state, abort in-progress RX | Write CONTROL[1] = 1 |
| Interrupt Enabled | Assert `intr_o` when RX data valid | Write CONTROL[4] = 1 |

### 3.2 Transmit Operation

#### TX State Machine
```
      +--------+
      |  IDLE  |←─────────────────┐
      +--------+                  │
          │ Write to TX reg       │
          ▼                       │
      +--------+                  │
      | START  | (drive 0, 1 bit) │
      +--------+                  │
          │                       │
          ▼                       │
      +--------+                  │
      |  DATA  | (8 bits, LSB 1st)│
      +--------+                  │
          │ 8 bits done           │
          ▼                       │
      +--------+                  │
      |  STOP  | (drive 1, 1 bit)─┘
      +--------+
```

1. Software writes a byte to the TX register (offset 0x04).
2. The TX state machine begins transmission: start bit (0), 8 data bits (LSB first), stop bit (1).
3. During transmission, `STATUS.tx_full` is set and `STATUS.tx_empty` is cleared.
4. After the stop bit completes, `STATUS.tx_empty` is set and `STATUS.tx_full` is cleared.
5. Writing to TX while a transmission is in progress overwrites the pending byte (single-buffer, not FIFO).

### 3.3 Receive Operation

#### RX State Machine
```
      +--------+
      |  IDLE  |←─────────────────┐
      +--------+                  │
          │ Falling edge on rx    │
          ▼                       │
      +--------+                  │
      | START  | (wait half-bit)  │
      +--------+                  │
          │ Confirm start=0       │
          ▼                       │
      +--------+                  │
      |  DATA  | (sample 8 bits)  │
      +--------+                  │
          │ 8 bits sampled        │
          ▼                       │
      +--------+                  │
      |  STOP  | (check stop=1)──┘
      +--------+
```

1. The RX state machine monitors the synchronized `rx_i` line for a falling edge (start bit).
2. It waits half a bit period to sample at the center of the start bit and confirms it is 0.
3. It then samples 8 data bits at the center of each bit period, LSB first.
4. After the stop bit, the received byte is placed in the RX register and `STATUS.rx_valid` is set.
5. If `CONTROL.IE` is set and valid data is available, `intr_o` is asserted.
6. Reading the RX register clears `STATUS.rx_valid` and deasserts `intr_o`.
7. If a new byte arrives before the previous one is read, `STATUS.rx_full` is set (overrun indicator).

### 3.4 Reset Behavior
On assertion of `rst_i` (active-high, asynchronous):
- TX line driven to idle (high)
- RX state machine returns to IDLE
- All status flags cleared (`STATUS = 5'b00100`, tx_empty = 1)
- `intr_o` deasserts
- CDC synchronizer registers cleared
- All AXI4-Lite outputs return to reset values

Software reset via CONTROL register:
- Writing `CONTROL[0] = 1` (rst_tx): resets the TX state machine and clears tx_full
- Writing `CONTROL[1] = 1` (rst_rx): resets the RX state machine and clears rx_valid/rx_full
- These bits are self-clearing (auto-reset to 0 after one cycle)

### 3.5 Error Handling

| Condition | Behavior |
|-----------|----------|
| RX overrun (new byte before read) | rx_full flag set; old data overwritten |
| TX write while busy | Previous data overwritten; current transmission continues with old data |
| Framing error (stop bit not high) | Received byte still stored; no explicit error flag |
| Access to undefined address | Read returns 0; write ignored |

---

## 4. Register Map

### 4.1 Register Summary

| Offset | Name | Access | Reset | Description |
|--------|------|--------|-------|-------------|
| 0x00 | RX | R | 32'h0 | Receive Data Register |
| 0x04 | TX | W | -- | Transmit Data Register |
| 0x08 | STATUS | R | 32'h04 | Status Register (tx_empty=1 at reset) |
| 0x0C | CONTROL | R/W | 32'h0 | Control Register |

### 4.2 Register Details

#### RX -- Receive Data Register (Offset 0x00)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:8] | -- | R | 0 | Reserved, read as zero |
| [7:0] | RX_DATA | R | 8'h0 | Last received byte |

Reading this register returns the most recently received byte and clears `STATUS.rx_valid`. If no data has been received, reads return 0.

#### TX -- Transmit Data Register (Offset 0x04)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:8] | -- | -- | -- | Ignored on write |
| [7:0] | TX_DATA | W | -- | Byte to transmit |

Writing to this register initiates a UART transmission. If a transmission is already in progress, the write is buffered and will be sent after the current frame completes. Only the lower 8 bits are used.

#### STATUS -- Status Register (Offset 0x08)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:5] | -- | R | 0 | Reserved, read as zero |
| [4] | IE | R | 0 | Interrupt enabled (mirrors CONTROL.IE) |
| [3] | TX_FULL | R | 0 | TX buffer full (transmission in progress) |
| [2] | TX_EMPTY | R | 1 | TX buffer empty (ready to accept data) |
| [1] | RX_FULL | R | 0 | RX overrun (new byte arrived before previous was read) |
| [0] | RX_VALID | R | 0 | RX data available (cleared on RX register read) |

The STATUS register is read-only. Flags are updated by hardware automatically.

#### CONTROL -- Control Register (Offset 0x0C)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:5] | -- | R | 0 | Reserved |
| [4] | IE | R/W | 0 | Interrupt enable (1 = assert intr_o when rx_valid) |
| [3:2] | -- | R | 0 | Reserved |
| [1] | RST_RX | W1S | 0 | Reset RX logic (self-clearing) |
| [0] | RST_TX | W1S | 0 | Reset TX logic (self-clearing) |

Writing 1 to RST_RX or RST_TX triggers a soft reset of the respective logic. These bits auto-clear and always read as 0.

---

## 5. Timing and Latency

| Operation | Latency | Conditions |
|-----------|---------|------------|
| AXI4-Lite register write | 1-2 cycles | Standard AXI4-Lite handshake |
| AXI4-Lite register read | 1-2 cycles | Standard AXI4-Lite handshake |
| TX start after write | 1 cycle | If TX idle |
| TX frame duration | 10 x DIVISOR cycles | Start + 8 data + stop |
| RX CDC latency | 2 cycles | 2-stage synchronizer |
| RX frame detection | ~0.5 bit period | Start bit detection + center alignment |
| Interrupt assertion | 1 cycle | After RX byte stored |

#### Example: 115200 baud at 50 MHz clock
```
DIVISOR = 50_000_000 / 115200 = 434
TX frame time = 10 * 434 = 4340 cycles = 86.8 us
Throughput = 115200 / 10 = 11520 bytes/s
```

Note: With the default parameters (CLK_FREQ=1843200, BAUDRATE=115200), DIVISOR=16, so TX frame time = 160 cycles.

---

## 6. Functional Points

### 6.1 Functional Point Table

| FP-ID | Category | Description | Verification Method |
|-------|----------|-------------|---------------------|
| FP-001 | Basic | TX single byte: correct frame on tx_o | Directed |
| FP-002 | Basic | RX single byte: correct data in RX register | Directed |
| FP-003 | Basic | TX then RX loopback (connect tx_o to rx_i) | Directed |
| FP-004 | Basic | Register read/write: all 4 registers | Directed |
| FP-005 | Config | Interrupt enable: intr_o asserts on RX valid | Directed |
| FP-006 | Config | Interrupt disable: intr_o stays low on RX valid | Directed |
| FP-007 | Config | RST_TX: abort in-progress transmission | Directed |
| FP-008 | Config | RST_RX: clear RX state and flags | Directed |
| FP-009 | Status | TX_EMPTY asserted when idle | Directed |
| FP-010 | Status | TX_FULL asserted during transmission | Directed |
| FP-011 | Status | RX_VALID asserted after byte received | Directed |
| FP-012 | Status | RX_VALID cleared after RX register read | Directed |
| FP-013 | Status | RX_FULL (overrun) when second byte before read | Directed |
| FP-014 | Status | IE bit reflected in STATUS register | Directed |
| FP-015 | Boundary | TX data = 0x00 (all zeros frame) | Directed |
| FP-016 | Boundary | TX data = 0xFF (all ones frame) | Directed |
| FP-017 | Boundary | TX data = 0x55 (alternating bits) | Directed |
| FP-018 | Boundary | TX data = 0xAA (alternating bits inverted) | Directed |
| FP-019 | Sequence | Back-to-back TX: send 10 bytes consecutively | Directed |
| FP-020 | Sequence | Back-to-back RX: receive 10 bytes consecutively | Directed |
| FP-021 | Sequence | Full-duplex: TX and RX simultaneously | Directed |
| FP-022 | Sequence | TX write while busy: buffered data sent after | Directed |
| FP-023 | Timing | TX bit period matches DIVISOR | Assertion |
| FP-024 | Timing | RX samples at center of bit period | Assertion |
| FP-025 | Timing | Interrupt latency: 1 cycle after RX complete | Assertion |
| FP-026 | AXI | Back-to-back AXI writes to TX register | Directed |
| FP-027 | AXI | AXI read from undefined offset returns 0 | Directed |
| FP-028 | Random | Random TX data, random inter-frame gaps (500 frames) | Constrained random |
| FP-029 | Reset | Hardware reset: TX idle, flags cleared | Directed |
| FP-030 | Reset | Software RST_TX/RST_RX self-clears | Directed |
| FP-031 | Stress | 10000 loopback frames | Stress |
| FP-032 | CDC | RX metastability: verify 2-stage sync | Directed |

### 6.2 Coverage Mapping

```systemverilog
covergroup cg_uart @(posedge clk_i);
  // TX data coverage
  cp_tx_data: coverpoint tx_data iff (tx_wr) {
    bins zero     = {8'h00};
    bins ones     = {8'hFF};
    bins alt_lo   = {8'h55};
    bins alt_hi   = {8'hAA};
    bins other    = default;
  }

  // RX data coverage
  cp_rx_data: coverpoint rx_data iff (rx_valid) {
    bins zero     = {8'h00};
    bins ones     = {8'hFF};
    bins alt_lo   = {8'h55};
    bins alt_hi   = {8'hAA};
    bins other    = default;
  }

  // Status flag coverage
  cp_tx_empty: coverpoint status_reg[2] {
    bins empty    = {1'b1};
    bins not_empty = {1'b0};
  }

  cp_tx_full: coverpoint status_reg[3] {
    bins not_full = {1'b0};
    bins full     = {1'b1};
  }

  cp_rx_valid: coverpoint status_reg[0] {
    bins no_data  = {1'b0};
    bins data_avail = {1'b1};
  }

  cp_rx_full: coverpoint status_reg[1] {
    bins no_overrun = {1'b0};
    bins overrun    = {1'b1};
  }

  // Interrupt coverage
  cp_intr: coverpoint intr_o {
    bins low  = {1'b0};
    bins high = {1'b1};
  }

  cp_ie: coverpoint control_reg[4] {
    bins disabled = {1'b0};
    bins enabled  = {1'b1};
  }

  cx_intr_ie: cross cp_intr, cp_ie;

  // TX/RX concurrent operation
  cp_duplex: coverpoint {tx_active, rx_active} {
    bins idle       = {2'b00};
    bins tx_only    = {2'b10};
    bins rx_only    = {2'b01};
    bins full_duplex = {2'b11};
  }
endgroup
```

---

## 7. Verification Hooks

### 7.1 Test Layers

| Layer | Description | Pass Criteria |
|-------|-------------|---------------|
| Smoke | Loopback TX 0x41 ('A'), verify RX = 0x41 | Data matches |
| Functional | All FP-001 to FP-032 | 100% functional point pass |
| Random | 1,000 random loopback frames | All data matches |
| Stress | 10,000 continuous loopback frames | No errors, no overruns |

### 7.2 Reference Model

```systemverilog
class uart_ref_model;
  int divisor;

  function new(int clk_freq = 1843200, int baudrate = 115200);
    divisor = clk_freq / baudrate;
  endfunction

  // Predict TX frame timing
  function int frame_cycles();
    return 10 * divisor;  // start + 8 data + stop
  endfunction

  // Verify received byte matches sent byte
  function bit check_loopback(input bit [7:0] tx_byte, input bit [7:0] rx_byte);
    return (tx_byte == rx_byte);
  endfunction
endclass
```

### 7.3 Assertions

```systemverilog
// TX idle state is high
property p_tx_idle;
  @(posedge clk_i) disable iff (rst_i)
    tx_idle |-> (tx_o == 1'b1);
endproperty
assert property (p_tx_idle);

// Interrupt only when IE and rx_valid
property p_intr_gated;
  @(posedge clk_i) disable iff (rst_i)
    intr_o |-> (control_reg[4] && status_reg[0]);
endproperty
assert property (p_intr_gated);

// RX_VALID cleared on register read
property p_rx_valid_clear;
  @(posedge clk_i) disable iff (rst_i)
    (rx_reg_read && status_reg[0]) |=> !status_reg[0];
endproperty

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

// RST_TX and RST_RX are self-clearing
property p_rst_tx_self_clear;
  @(posedge clk_i) control_reg[0] |=> !control_reg[0];
endproperty

property p_rst_rx_self_clear;
  @(posedge clk_i) control_reg[1] |=> !control_reg[1];
endproperty
```

---

## 8. Constraints and Non-Goals

### 8.1 Design Constraints
- Single clock domain (except async `rx_i` with 2-stage CDC)
- Fixed frame format: 8N1 (8 data bits, no parity, 1 stop bit)
- No hardware flow control (RTS/CTS)
- Single-byte TX buffer (not a FIFO)
- Baud rate fixed at synthesis time via parameters

### 8.2 Non-Goals / Out of Scope
- **FIFO buffering**: No TX or RX FIFO; single-byte buffer only
- **Parity**: Not supported (8N1 fixed)
- **Variable data width**: Fixed at 8 bits
- **Flow control (RTS/CTS)**: Not implemented
- **Baud rate detection**: No auto-baud
- **Break detection**: Not implemented
- **DMA interface**: Not implemented
- **9-bit addressing mode**: Not supported
- **Runtime baud rate change**: Parameters are compile-time only

---

## 9. References

| ID | Description | URL/Citation |
|----|-------------|--------------|
| [1] | ultraembedded/core_soc | https://github.com/ultraembedded/core_soc |
| [2] | Xilinx AXI UARTLite v2.0 | PG142 — LogiCORE IP AXI UART Lite |
| [3] | AMBA AXI4-Lite Specification | ARM IHI 0022E (AXI4-Lite subset) |
