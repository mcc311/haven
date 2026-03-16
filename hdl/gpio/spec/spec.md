# GPIO IP Core Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 1.1 |
| Date | 2003-12-17 |
| Status | Stable |
| License | LGPL (OpenCores) |
| Author | Damjan Lampret, Goran Djakovic |

---

## 1. Overview

### Purpose
The GPIO IP core is a user-programmable general-purpose I/O controller. It provides toggling of general-purpose outputs and sampling of general-purpose inputs under software control via a WISHBONE bus interface.

### Use Cases
- Simple input and output software-controlled signals
- Interrupt generation on input edge changes
- Bi-directional I/O with output enable control
- Auxiliary input multiplexing for on-chip peripherals
- External clock referenced input sampling

### Key Features
- Configurable number of I/O signals (1 to 32, default 31)
- Bi-directional I/O support (requires external tri-state cells)
- Interrupt generation on input changes (positive or negative edge triggered)
- Auxiliary input multiplexing (bypass RGPIO_OUT)
- External clock reference for input sampling
- WISHBONE SoC Interconnection Rev. B compliant, 32-bit bus
- Registered or combinational WB and I/O outputs (compile-time option)

### Block Diagram

```
                    +---------------------------+
                    |                           |
     Wishbone Bus <->|                           |<-> ext_pad_i[30:0] (GPIO inputs)
                    |       gpio_top            |
      wb_clk_i   ->|                           |--> ext_pad_o[30:0] (GPIO outputs)
      wb_rst_i   ->|                           |--> ext_padoe_o[30:0] (output enables)
                    |                           |
      wb_inta_o  <-|                           |<-  aux_i[30:0] (auxiliary inputs)
                    |                           |<-  clk_pad_i (external clock)
                    +---------------------------+
```

---

## 2. Interface

### 2.1 WISHBONE Host Interface

| Port | Width | Direction | Description |
|------|-------|-----------|-------------|
| wb_clk_i | 1 | Input | System clock |
| wb_rst_i | 1 | Input | Asynchronous active-high reset |
| wb_cyc_i | 1 | Input | Valid bus cycle |
| wb_adr_i | 8 | Input | Address bus |
| wb_dat_i | 32 | Input | Write data bus |
| wb_sel_i | 4 | Input | Byte select |
| wb_we_i | 1 | Input | Write enable |
| wb_stb_i | 1 | Input | Strobe (core select) |
| wb_dat_o | 32 | Output | Read data bus |
| wb_ack_o | 1 | Output | Bus cycle acknowledge |
| wb_err_o | 1 | Output | Bus cycle error |
| wb_inta_o | 1 | Output | Interrupt request |

### 2.2 External GPIO Interface

| Port | Width | Direction | Description |
|------|-------|-----------|-------------|
| ext_pad_i | 31 | Input | GPIO input signals |
| ext_pad_o | 31 | Output | GPIO output signals |
| ext_padoe_o | 31 | Output | GPIO output driver enables (active high) |

### 2.3 Auxiliary Interface

| Port | Width | Direction | Description |
|------|-------|-----------|-------------|
| aux_i | 31 | Input | Auxiliary inputs (bypass RGPIO_OUT) |
| clk_pad_i | 1 | Input | External clock reference |

---

## 3. Registers

All registers are 32 bits wide. GPIO-specific fields use bits [30:0] (matching GPIO_IOS=31).

| Address | Name | Access | Description |
|---------|------|--------|-------------|
| 0x00 | RGPIO_IN | R | Input register (current state of ext_pad_i) |
| 0x04 | RGPIO_OUT | R/W | Output register (drives ext_pad_o) |
| 0x08 | RGPIO_OE | R/W | Output enable register (drives ext_padoe_o) |
| 0x0C | RGPIO_INTE | R/W | Interrupt enable per I/O line |
| 0x10 | RGPIO_PTRIG | R/W | Positive-edge trigger select (1=rising, 0=falling) |
| 0x14 | RGPIO_AUX | R/W | Auxiliary input select (1=use aux_i, 0=use RGPIO_OUT) |
| 0x18 | RGPIO_CTRL | R/W | Control register [1:0]: bit0=INTE, bit1=INTS |
| 0x1C | RGPIO_INTS | R/W | Interrupt status (set on edge, cleared by write) |
| 0x20 | RGPIO_ECLK | R/W | External clock enable per I/O line |
| 0x24 | RGPIO_NEC | R/W | Negative edge clock select per I/O line |

### 3.1 RGPIO_CTRL Details
- Bit 0 (INTE): Interrupt enable. When set, interrupt output is generated on matching edges.
- Bit 1 (INTS): Interrupt status. Set when any enabled interrupt fires. Can be read to check interrupt pending status.

---

## 4. Operation

### 4.1 Hardware Reset
All registers are cleared to 0. All I/O lines are configured as inputs (RGPIO_OE=0).

### 4.2 Polled Input
1. Read RGPIO_IN to get current state of ext_pad_i signals.

### 4.3 Interrupt Mode
1. Write RGPIO_INTE to enable interrupt for desired I/O lines.
2. Write RGPIO_PTRIG: bit=1 for rising edge trigger, bit=0 for falling edge trigger.
3. Set RGPIO_CTRL[INTE]=1 to enable interrupt output.
4. On matching edge: RGPIO_INTS bits are set, wb_inta_o asserts.
5. Software reads RGPIO_INTS to identify source, writes RGPIO_INTS to clear.

### 4.4 Output Mode
1. Write RGPIO_OE to set desired lines as outputs (bit=1 = output enabled).
2. Write RGPIO_OUT to set output values.

### 4.5 Bi-Directional I/O
Output enable register RGPIO_OE controls direction per I/O line. External tri-state I/O cells required.

### 4.6 Auxiliary Input
When RGPIO_AUX bit is set for an I/O line, the output comes from aux_i instead of RGPIO_OUT. Used to multiplex other on-chip peripheral outputs onto GPIO pins.

---

## 5. Timing

- All WISHBONE registers in wb_clk_i domain.
- WB acknowledge is registered (1-cycle latency for reads and writes).
- Input synchronization: 2-stage synchronizer on ext_pad_i to wb_clk_i domain.
- External clock sampling: RGPIO_ECLK enables clk_pad_i edge sampling for selected lines.

---

## 6. Configuration Parameters

Compile-time defines in `gpio_defines.v`:
- `GPIO_IOS` (default 31): Number of I/O lines
- `GPIO_IMPLEMENTED`: Include GPIO logic (if undefined, all outputs driven to defaults)
- `GPIO_REGISTERED_WB_OUTPUTS`: Register WB ack/err/data/interrupt outputs
- `GPIO_REGISTERED_IO_OUTPUTS`: Register ext_pad_o outputs
- `GPIO_AUX_IMPLEMENT`: Include auxiliary input feature
- `GPIO_CLKPAD`: Include external clock pad feature
- `GPIO_SYNC_IN_WB`: Synchronize inputs to system clock
- `GPIO_FULL_DECODE`: Full address decoding
