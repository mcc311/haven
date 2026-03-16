# Timer Specification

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
A dual-channel system tick timer peripheral with AXI4-Lite slave interface. Each
channel provides an independent 32-bit free-running counter with a programmable
compare value and interrupt generation. When a channel is enabled and its counter
matches the compare register, an interrupt is fired (if the channel interrupt bit
is also set). The timer is suitable for OS tick generation, watchdog-style polling,
or general-purpose time-base applications in SoC designs.

### Use Cases
- Operating system tick timer (e.g., FreeRTOS SysTick replacement)
- Periodic interrupt generation for task scheduling
- Dual-interval timing (different rates on each channel)
- Software delay calibration

### Key Features
- 2 independent timer channels (Channel 0 and Channel 1)
- 32-bit up-counter per channel with wrapping behavior
- 32-bit compare register per channel
- Per-channel enable and interrupt-enable bits
- Single active-high interrupt output (OR of both channels)
- AXI4-Lite 32-bit slave interface (no `awprot`/`arprot`)
- Counter value registers are read/write (software can load arbitrary start values)

### Block Diagram

```
                  +----------------------------------+
                  |                                  |
   AXI4-Lite  ←→ |          timer                   |→ intr_o
   cfg_* bus     |                                  |
                  |   +----------+  +----------+    |
   clk_i      → |   | Channel 0|  | Channel 1|    |
   rst_i      → |   | CTRL0    |  | CTRL1    |    |
                  |   | CMP0     |  | CMP1     |    |
                  |   | VAL0     |  | VAL1     |    |
                  |   +----------+  +----------+    |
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
| intr_o | output | 1 | Interrupt output (active high) | clk_i | 1'b0 |

### 2.2 Protocol Description

#### AXI4-Lite Bus Protocol
This peripheral implements a standard AXI4-Lite slave with the following characteristics:
- 32-bit data bus, 32-bit address bus
- No `awprot` or `arprot` signals (simplified subset)
- Write channel: The slave accepts write address and write data simultaneously or in either order. When both `cfg_awvalid_i` and `cfg_wvalid_i` are asserted (and their respective ready signals), the write is committed. The slave responds with `cfg_bvalid_o` and `cfg_bresp_o = OKAY (2'b00)`.
- Read channel: The slave accepts a read address via `cfg_arvalid_i`/`cfg_araddr_i`. When accepted (`cfg_arready_o`), the slave drives `cfg_rvalid_o` with `cfg_rdata_o` on the next cycle. Response is always `cfg_rresp_o = OKAY (2'b00)`.
- All accesses are 32-bit aligned; `cfg_wstrb_i` is supported but typically 4'hF for full-word writes.
- Accesses to undefined register offsets return 0 on reads and are silently ignored on writes.

#### Write Transaction Timing
```
clk_i      : _/~\_/~\_/~\_/~\_/~\_
awvalid    : ___/~~~~\____________
awaddr     : ===X ADDR X==========
awready    : _______/~~~~\________
wvalid     : ___/~~~~\____________
wdata      : ===X DATA X==========
wready     : _______/~~~~\________
bvalid     : ___________/~~~~\____
bresp      : ===========X 00 X====
bready     : ~~~~~~~~~~~~~~~~~~~~ (tied high typical)
```

#### Read Transaction Timing
```
clk_i      : _/~\_/~\_/~\_/~\_/~\_
arvalid    : ___/~~~~\____________
araddr     : ===X ADDR X==========
arready    : _______/~~~~\________
rvalid     : ___________/~~~~\____
rdata      : ===========X DATA X==
rresp      : ===========X 00 X====
rready     : ~~~~~~~~~~~~~~~~~~~~ (tied high typical)
```

---

## 3. Functional Description

### 3.1 Operating Modes

Each timer channel operates independently and has two modes:

| Mode | CTRL[1] (enable) | Description |
|------|-------------------|-------------|
| Disabled | 0 | Counter is halted; value register does not increment |
| Enabled | 1 | Counter increments by 1 every clock cycle |

When a channel is enabled and its value register (VAL) matches the compare register (CMP), the following occurs:
1. The counter wraps to 0 (or continues incrementing, depending on implementation -- in this design the counter **continues incrementing** past the compare value)
2. If the interrupt bit CTRL[2] is also set, the interrupt output is asserted

The interrupt output `intr_o` is the logical OR of both channel interrupts:
```
intr_o = (CTRL0[2] & CTRL0[1] & (VAL0 == CMP0)) |
         (CTRL1[2] & CTRL1[1] & (VAL1 == CMP1))
```

Note: The interrupt is level-sensitive. It remains asserted as long as VAL equals CMP with enable and interrupt bits set. Software should write a new value to VAL or CMP to deassert the interrupt.

### 3.2 Timer Operation

#### Counter Behavior
- When `CTRL[1]` (enable) = 1, the 32-bit counter `VAL` increments by 1 on every rising edge of `clk_i`.
- The counter wraps naturally from `32'hFFFF_FFFF` to `32'h0000_0000`.
- Writing to `VAL` via AXI4-Lite loads an arbitrary 32-bit value into the counter. The counter resumes incrementing from the written value on the next clock cycle.

#### Compare Match
- When `VAL == CMP` and the channel is enabled, a compare match event occurs.
- If `CTRL[2]` (interrupt enable) is set, the interrupt output is driven high.
- The compare match is a combinational check; it is true for exactly one clock cycle (since VAL increments past CMP on the next cycle), unless VAL is re-loaded to the same value as CMP.

#### Initialization Sequence
1. Write the desired compare value to `CMP` (e.g., for a 1ms tick at 50 MHz, write 50000 to CMP).
2. Write 0 to `VAL` to reset the counter starting point.
3. Write `3'b110` to `CTRL` to enable the timer with interrupt generation (CTRL[2]=1 interrupt enable, CTRL[1]=1 timer enable).
4. When `intr_o` asserts, the ISR should write 0 to `VAL` to restart the timer for the next period.

### 3.3 Reset Behavior
On assertion of `rst_i` (active-high, asynchronous):
- All CTRL registers reset to `32'h0` (both channels disabled, interrupts off)
- All CMP registers reset to `32'h0`
- All VAL registers reset to `32'h0`
- `intr_o` deasserts to `1'b0`
- All AXI4-Lite output signals return to their reset values

### 3.4 Error Handling

| Condition | Behavior |
|-----------|----------|
| Write to read-only bits | Silently ignored |
| Access to undefined address | Read returns 0; write ignored |
| Write to VAL while timer running | Counter loaded with new value; resumes incrementing next cycle |
| CMP set to 0 with VAL at 0 | Immediate interrupt if channel enabled with interrupt enable |

---

## 4. Register Map

### 4.1 Register Summary

| Offset | Name | Access | Reset | Description |
|--------|------|--------|-------|-------------|
| 0x08 | CTRL0 | R/W | 32'h0 | Channel 0 Control Register |
| 0x0C | CMP0 | R/W | 32'h0 | Channel 0 Compare Register |
| 0x10 | VAL0 | R/W | 32'h0 | Channel 0 Value (Counter) Register |
| 0x14 | CTRL1 | R/W | 32'h0 | Channel 1 Control Register |
| 0x18 | CMP1 | R/W | 32'h0 | Channel 1 Compare Register |
| 0x1C | VAL1 | R/W | 32'h0 | Channel 1 Value (Counter) Register |

Note: Offsets 0x00 and 0x04 are unused / reserved (read as 0).

### 4.2 Register Details

#### CTRL0 -- Channel 0 Control Register (Offset 0x08)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:3] | -- | R | 0 | Reserved, read as zero |
| [2] | INTR_EN | R/W | 0 | Channel 0 interrupt enable (1=enabled) |
| [1] | ENABLE | R/W | 0 | Channel 0 timer enable (1=counting) |
| [0] | -- | R | 0 | Reserved |

#### CMP0 -- Channel 0 Compare Register (Offset 0x0C)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | CMP_VAL | R/W | 32'h0 | Compare value for Channel 0 |

When the counter value (VAL0) matches this register and the channel is enabled with interrupt enabled, `intr_o` is asserted.

#### VAL0 -- Channel 0 Value Register (Offset 0x10)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | CNT_VAL | R/W | 32'h0 | Current counter value for Channel 0 |

Reading returns the current counter value. Writing loads a new counter value; the counter resumes incrementing from this value on the next clock cycle.

#### CTRL1 -- Channel 1 Control Register (Offset 0x14)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:3] | -- | R | 0 | Reserved, read as zero |
| [2] | INTR_EN | R/W | 0 | Channel 1 interrupt enable (1=enabled) |
| [1] | ENABLE | R/W | 0 | Channel 1 timer enable (1=counting) |
| [0] | -- | R | 0 | Reserved |

#### CMP1 -- Channel 1 Compare Register (Offset 0x18)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | CMP_VAL | R/W | 32'h0 | Compare value for Channel 1 |

#### VAL1 -- Channel 1 Value Register (Offset 0x1C)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | CNT_VAL | R/W | 32'h0 | Current counter value for Channel 1 |

---

## 5. Timing and Latency

| Operation | Latency | Conditions |
|-----------|---------|------------|
| AXI4-Lite register write | 1-2 cycles | Address + data accepted, response on B channel |
| AXI4-Lite register read | 1-2 cycles | Address accepted, data on R channel |
| Counter increment | 1 cycle | Per clock when enabled |
| Compare match to interrupt | 0 cycles (combinational) | VAL == CMP checked every cycle |
| Interrupt deassertion after VAL write | 1 cycle | New value loaded, VAL != CMP |

#### Example: 1 kHz tick at 100 MHz clock
```
CMP = 100_000_000 / 1_000 = 100_000 = 32'h0001_86A0
VAL = 0 (load in ISR)
Period = 100,000 cycles = 1 ms
```

---

## 6. Functional Points

### 6.1 Functional Point Table

| FP-ID | Category | Description | Verification Method |
|-------|----------|-------------|---------------------|
| FP-001 | Basic | Channel 0 enable: counter increments each cycle | Directed |
| FP-002 | Basic | Channel 1 enable: counter increments each cycle | Directed |
| FP-003 | Basic | Channel 0 disable: counter halts | Directed |
| FP-004 | Basic | Channel 1 disable: counter halts | Directed |
| FP-005 | Basic | Channel 0 compare match fires interrupt | Directed |
| FP-006 | Basic | Channel 1 compare match fires interrupt | Directed |
| FP-007 | Basic | Both channels fire interrupt simultaneously (OR) | Directed |
| FP-008 | Config | Write CMP0, read back same value | Directed |
| FP-009 | Config | Write CMP1, read back same value | Directed |
| FP-010 | Config | Write VAL0, counter starts from written value | Directed |
| FP-011 | Config | Write VAL1, counter starts from written value | Directed |
| FP-012 | Config | Enable without interrupt enable: no interrupt | Directed |
| FP-013 | Config | Interrupt enable without timer enable: no interrupt | Directed |
| FP-014 | Boundary | CMP = 0, VAL = 0: immediate interrupt when enabled | Directed |
| FP-015 | Boundary | CMP = 32'hFFFF_FFFF: counter wraps before match | Directed |
| FP-016 | Boundary | VAL wraps from 32'hFFFF_FFFF to 0 | Directed |
| FP-017 | Boundary | Write VAL while timer running | Directed |
| FP-018 | Boundary | Change CMP while timer running | Directed |
| FP-019 | Sequence | Enable Ch0, wait for interrupt, reload VAL, repeat 10x | Directed |
| FP-020 | Sequence | Both channels with different CMP values | Directed |
| FP-021 | Sequence | Disable channel mid-count, re-enable, verify resume | Directed |
| FP-022 | AXI | Write and readback all registers | Directed |
| FP-023 | AXI | Read from undefined offset returns 0 | Directed |
| FP-024 | AXI | Back-to-back AXI writes | Directed |
| FP-025 | AXI | Back-to-back AXI reads | Directed |
| FP-026 | AXI | Simultaneous write and read to different channels | Directed |
| FP-027 | Random | Random CMP/VAL with random enable/disable (500 trials) | Constrained random |
| FP-028 | Reset | All registers zero after reset | Directed |
| FP-029 | Reset | Interrupt deasserts after reset | Directed |
| FP-030 | Reset | Reset during active counting stops counter | Directed |
| FP-031 | Stress | Continuous operation for 1M cycles | Stress |
| FP-032 | Timing | Interrupt asserts for exactly 1 cycle on compare match | Assertion |

### 6.2 Coverage Mapping

```systemverilog
covergroup cg_timer @(posedge clk_i);
  // Channel enable coverage
  cp_ch0_en: coverpoint ctrl0_reg[1] {
    bins disabled = {1'b0};
    bins enabled  = {1'b1};
  }

  cp_ch1_en: coverpoint ctrl1_reg[1] {
    bins disabled = {1'b0};
    bins enabled  = {1'b1};
  }

  // Interrupt enable coverage
  cp_ch0_ie: coverpoint ctrl0_reg[2] {
    bins disabled = {1'b0};
    bins enabled  = {1'b1};
  }

  cp_ch1_ie: coverpoint ctrl1_reg[2] {
    bins disabled = {1'b0};
    bins enabled  = {1'b1};
  }

  // Cross: enable x interrupt enable per channel
  cx_ch0_ctrl: cross cp_ch0_en, cp_ch0_ie;
  cx_ch1_ctrl: cross cp_ch1_en, cp_ch1_ie;

  // Compare match event
  cp_ch0_match: coverpoint (val0_reg == cmp0_reg) iff (ctrl0_reg[1]) {
    bins no_match = {1'b0};
    bins match    = {1'b1};
  }

  cp_ch1_match: coverpoint (val1_reg == cmp1_reg) iff (ctrl1_reg[1]) {
    bins no_match = {1'b0};
    bins match    = {1'b1};
  }

  // CMP corner values
  cp_cmp0_corner: coverpoint cmp0_reg {
    bins zero     = {32'h0};
    bins max      = {32'hFFFF_FFFF};
    bins small    = {[32'h1:32'hFF]};
    bins other    = default;
  }

  // Interrupt output
  cp_intr: coverpoint intr_o {
    bins low  = {1'b0};
    bins high = {1'b1};
  }
endgroup
```

---

## 7. Verification Hooks

### 7.1 Test Layers

| Layer | Description | Pass Criteria |
|-------|-------------|---------------|
| Smoke | Enable Ch0 with CMP=10, verify interrupt at VAL=10 | Interrupt fires at correct cycle |
| Functional | All FP-001 to FP-032 | 100% functional point pass |
| Random | 1,000 random CMP/VAL configurations | All interrupts at correct time |
| Stress | Continuous 1M cycle run with periodic reloads | No missed interrupts |

### 7.2 Reference Model

```systemverilog
class timer_ref_model;
  bit [31:0] val [2];
  bit [31:0] cmp [2];
  bit        enable [2];
  bit        intr_en [2];

  function bit predict_intr();
    bit ch0_fire = enable[0] && intr_en[0] && (val[0] == cmp[0]);
    bit ch1_fire = enable[1] && intr_en[1] && (val[1] == cmp[1]);
    return ch0_fire | ch1_fire;
  endfunction

  function void tick();
    if (enable[0]) val[0] = val[0] + 1;
    if (enable[1]) val[1] = val[1] + 1;
  endfunction
endclass
```

### 7.3 Assertions

```systemverilog
// Interrupt only when enabled
property p_intr_gated;
  @(posedge clk_i) intr_o |->
    (ctrl0_reg[2] && ctrl0_reg[1] && (val0_reg == cmp0_reg)) ||
    (ctrl1_reg[2] && ctrl1_reg[1] && (val1_reg == cmp1_reg));
endproperty
assert property (p_intr_gated);

// Counter increments by 1 when enabled
property p_ch0_incr;
  @(posedge clk_i) disable iff (rst_i)
    ctrl0_reg[1] |=> (val0_reg == $past(val0_reg) + 1);
endproperty

// Counter halts when disabled
property p_ch0_halt;
  @(posedge clk_i) disable iff (rst_i)
    !ctrl0_reg[1] |=> $stable(val0_reg);
endproperty

// AXI write response is always OKAY
property p_bresp_okay;
  @(posedge clk_i) cfg_bvalid_o |-> (cfg_bresp_o == 2'b00);
endproperty
assert property (p_bresp_okay);

// AXI read response is always OKAY
property p_rresp_okay;
  @(posedge clk_i) cfg_rvalid_o |-> (cfg_rresp_o == 2'b00);
endproperty
assert property (p_rresp_okay);
```

---

## 8. Constraints and Non-Goals

### 8.1 Design Constraints
- Single clock domain
- AXI4-Lite slave only (no master capability)
- No `awprot`/`arprot` signals
- 32-bit aligned accesses only

### 8.2 Non-Goals / Out of Scope
- **Auto-reload mode**: Counter does not auto-reset on compare match; software must reload VAL
- **PWM output**: No pulse-width modulation output
- **Capture mode**: No external event capture
- **Prescaler**: No clock prescaler; counter increments at system clock rate
- **64-bit counter**: Counters are 32-bit only
- **Multiple interrupt outputs**: Single `intr_o` for both channels (OR'd)

---

## 9. References

| ID | Description | URL/Citation |
|----|-------------|--------------|
| [1] | ultraembedded/core_soc | https://github.com/ultraembedded/core_soc |
| [2] | AMBA AXI4-Lite Specification | ARM IHI 0022E (AXI4-Lite subset) |
