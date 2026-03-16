# GPIO Specification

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
A 32-bit general-purpose I/O (GPIO) controller with AXI4-Lite slave interface. The
module provides software-controlled digital I/O with per-pin direction control,
atomic set/clear operations on output pins, and a flexible interrupt system supporting
both level-sensitive and edge-triggered modes with per-pin configuration. A 2-register
CDC synchronizer on the input pins ensures safe sampling of asynchronous external
signals.

### Use Cases
- LED and switch control
- Button input with interrupt-on-press
- Bit-banged protocol implementation (I2C, SPI, JTAG)
- External device reset/enable control
- Interrupt-driven event detection from external sources

### Key Features
- 32-bit bidirectional GPIO with per-pin direction control
- Atomic output set (OR) and clear (AND-NOT) operations
- Direct output write for full-port updates
- Per-pin interrupt with configurable mode (level or edge)
- Per-pin interrupt level/polarity configuration (active-high or active-low / rising or falling)
- Interrupt mask register for per-pin enable/disable
- Software interrupt set/clear for testing
- 2-stage CDC synchronizer on `gpio_input_i`
- Separate output enable for tri-state pad control
- AXI4-Lite 32-bit slave interface (no `awprot`/`arprot`)

### Block Diagram

```
                  +---------------------------------------+
                  |                                       |
   AXI4-Lite  ←→ |             gpio                      |
   cfg_* bus     |                                       |
                  |   +--------+   +---------+           |→ gpio_output_o[31:0]
   clk_i      → |   | Output |   | Input   |           |→ gpio_output_enable_o[31:0]
   rst_i      → |   | Logic  |   | Sync +  |           |← gpio_input_i[31:0]
                  |   | (set/  |   | Intr    |           |
                  |   |  clr)  |   | Detect  |           |→ intr_o
                  |   +--------+   +---------+           |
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
| gpio_input_i | input | 32 | GPIO input pins (active in any direction) | async | -- |
| gpio_output_o | output | 32 | GPIO output pin values | clk_i | 32'h0 |
| gpio_output_enable_o | output | 32 | GPIO output enable (1=output, 0=input/hi-Z) | clk_i | 32'h0 |
| intr_o | output | 1 | Interrupt output (active high) | clk_i | 1'b0 |

### 2.2 Protocol Description

#### AXI4-Lite Bus Protocol
Standard AXI4-Lite slave interface:
- 32-bit data bus, 32-bit address bus
- No `awprot` or `arprot` signals
- Write and read transactions complete in 1-2 clock cycles
- Response is always OKAY (2'b00)
- Accesses to undefined register offsets return 0 on reads and are ignored on writes

#### GPIO Pin Model
Each of the 32 GPIO pins has:
- **Direction**: Controlled by DIRECTION register. When bit N = 1, pin N is configured as output and `gpio_output_enable_o[N]` = 1. When bit N = 0, pin N is input (high-impedance).
- **Output value**: Driven from the OUTPUT register via `gpio_output_o[N]`.
- **Input value**: Always readable via INPUT register, regardless of direction setting. The input passes through a 2-stage CDC synchronizer.

#### GPIO Input CDC Synchronization
The `gpio_input_i[31:0]` bus passes through a 2-register synchronizer chain clocked by `clk_i`. This prevents metastability when sampling asynchronous external signals. The synchronized value is used for:
1. The INPUT register readback
2. The interrupt detection logic

The synchronizer adds 2 clock cycles of latency to input sampling.

---

## 3. Functional Description

### 3.1 Output Operations

The GPIO output register can be modified in three ways:

| Operation | Register | Effect on OUTPUT |
|-----------|----------|-----------------|
| Direct write | OUTPUT (0x08) | OUTPUT = write_data |
| Atomic set | OUTPUT_SET (0x0C) | OUTPUT = OUTPUT \| write_data |
| Atomic clear | OUTPUT_CLR (0x10) | OUTPUT = OUTPUT & ~write_data |

The atomic set and clear operations are write-only registers that modify the OUTPUT register without requiring a read-modify-write sequence. This is critical for concurrent access scenarios where multiple software threads control different GPIO pins.

#### Example: Toggle pin 5
```
Write OUTPUT_SET = 32'h0000_0020   // Set bit 5 (pin 5 high)
Write OUTPUT_CLR = 32'h0000_0020   // Clear bit 5 (pin 5 low)
```

#### Output Enable
The `gpio_output_enable_o` signal directly mirrors the DIRECTION register. External pad logic should use this signal to control tri-state buffers:
```
// In pad ring:
assign pad[N] = gpio_output_enable_o[N] ? gpio_output_o[N] : 1'bz;
assign gpio_input_i[N] = pad[N];
```

### 3.2 Input Operations

Reading the INPUT register (offset 0x04) returns the synchronized value of `gpio_input_i[31:0]`. The input is always readable regardless of the DIRECTION setting. When a pin is configured as output, reading INPUT returns the external pin state (which should match the driven output value in normal operation).

### 3.3 Interrupt System

The GPIO interrupt system provides per-pin interrupt detection with configurable trigger modes.

#### Interrupt Detection Modes

Each pin can be configured for one of two detection modes via the INT_MODE register:

| INT_MODE[N] | INT_LEVEL[N] | Trigger Condition |
|-------------|--------------|-------------------|
| 0 (Level) | 0 | Input pin N is low (active-low level) |
| 0 (Level) | 1 | Input pin N is high (active-high level) |
| 1 (Edge) | 0 | Falling edge on input pin N |
| 1 (Edge) | 1 | Rising edge on input pin N |

#### Interrupt Flow
1. The synchronized input is compared against the configured trigger condition.
2. When a trigger condition is detected, the corresponding bit in INT_STATUS is set.
3. The INT_MASK register gates which pins can contribute to the interrupt output.
4. The interrupt output is: `intr_o = |(INT_STATUS & INT_MASK)`
5. Software clears interrupt status bits by writing 1 to INT_CLR.
6. Software can manually set interrupt status bits by writing 1 to INT_SET (useful for testing).

#### Edge Detection
For edge-triggered interrupts (INT_MODE[N] = 1), the hardware compares the current synchronized input value with the value from the previous clock cycle:
- Rising edge: `current[N] == 1 && previous[N] == 0` (when INT_LEVEL[N] = 1)
- Falling edge: `current[N] == 0 && previous[N] == 1` (when INT_LEVEL[N] = 0)

Once an edge is detected, the INT_STATUS bit latches and remains set until cleared by software via INT_CLR.

#### Level Detection
For level-triggered interrupts (INT_MODE[N] = 0), the INT_STATUS bit directly reflects the pin level (after XOR with INT_LEVEL polarity). It does not latch -- it deasserts automatically when the pin returns to its inactive state.

### 3.4 Reset Behavior
On assertion of `rst_i` (active-high, asynchronous):
- DIRECTION → 32'h0 (all pins configured as input)
- OUTPUT → 32'h0
- INT_MASK → 32'h0 (all interrupts masked)
- INT_STATUS → 32'h0
- INT_LEVEL → 32'h0 (default: active-low / falling edge)
- INT_MODE → 32'h0 (default: level-sensitive)
- `gpio_output_o` → 32'h0
- `gpio_output_enable_o` → 32'h0
- `intr_o` → 1'b0
- CDC synchronizer registers cleared
- All AXI4-Lite outputs return to reset values

### 3.5 Error Handling

| Condition | Behavior |
|-----------|----------|
| Write to read-only register (INPUT, INT_STATUS) | Silently ignored |
| Read from write-only register (OUTPUT_SET, OUTPUT_CLR, INT_SET, INT_CLR) | Returns 0 |
| Access to undefined address | Read returns 0; write ignored |
| Write to DIRECTION while output active | Output enable updates immediately |

---

## 4. Register Map

### 4.1 Register Summary

| Offset | Name | Access | Reset | Description |
|--------|------|--------|-------|-------------|
| 0x00 | DIRECTION | R/W | 32'h0 | Pin direction (1=output, 0=input) |
| 0x04 | INPUT | R | -- | Synchronized input pin values |
| 0x08 | OUTPUT | R/W | 32'h0 | Output pin values |
| 0x0C | OUTPUT_SET | W | -- | Atomic output set (OR) |
| 0x10 | OUTPUT_CLR | W | -- | Atomic output clear (AND-NOT) |
| 0x14 | INT_MASK | R/W | 32'h0 | Interrupt mask (1=enabled) |
| 0x18 | INT_SET | W | -- | Software interrupt set |
| 0x1C | INT_CLR | W | -- | Interrupt status clear (W1C) |
| 0x20 | INT_STATUS | R | 32'h0 | Interrupt status (per-pin) |
| 0x24 | INT_LEVEL | R/W | 32'h0 | Interrupt level/polarity |
| 0x28 | INT_MODE | R/W | 32'h0 | Interrupt mode (0=level, 1=edge) |

### 4.2 Register Details

#### DIRECTION -- Pin Direction Register (Offset 0x00)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | DIR | R/W | 32'h0 | Per-pin direction: 1=output, 0=input |

This register directly drives `gpio_output_enable_o[31:0]`. Setting bit N to 1 enables the output driver for pin N. Setting it to 0 makes pin N an input (high-impedance).

#### INPUT -- Input Value Register (Offset 0x04)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | IN_VAL | R | -- | Synchronized input pin values |

Returns the CDC-synchronized value of `gpio_input_i[31:0]`. Always readable regardless of DIRECTION setting. This is a live register (not latched) -- each read returns the current synchronized value.

#### OUTPUT -- Output Value Register (Offset 0x08)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | OUT_VAL | R/W | 32'h0 | Output pin values |

Writing sets all 32 output bits simultaneously. Reading returns the current output register value (not the external pin state -- use INPUT for that). This register drives `gpio_output_o[31:0]`.

#### OUTPUT_SET -- Atomic Output Set Register (Offset 0x0C)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | SET_MASK | W | -- | Bits written as 1 set the corresponding OUTPUT bits |

`OUTPUT = OUTPUT | write_data`. Bits written as 0 have no effect. This is a write-only register; reads return 0.

#### OUTPUT_CLR -- Atomic Output Clear Register (Offset 0x10)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | CLR_MASK | W | -- | Bits written as 1 clear the corresponding OUTPUT bits |

`OUTPUT = OUTPUT & ~write_data`. Bits written as 0 have no effect. This is a write-only register; reads return 0.

#### INT_MASK -- Interrupt Mask Register (Offset 0x14)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | MASK | R/W | 32'h0 | Per-pin interrupt enable (1=enabled, 0=masked) |

Only pins with their mask bit set can contribute to the `intr_o` output. Masked interrupts still set INT_STATUS bits but do not propagate to `intr_o`.

#### INT_SET -- Software Interrupt Set Register (Offset 0x18)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | SW_SET | W | -- | Bits written as 1 set corresponding INT_STATUS bits |

Allows software to manually trigger interrupt status bits for testing purposes. Write-only; reads return 0.

#### INT_CLR -- Interrupt Clear Register (Offset 0x1C)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | CLR | W | -- | Bits written as 1 clear corresponding INT_STATUS bits |

Used to acknowledge/clear pending interrupts. Write-only; reads return 0. For edge-triggered interrupts, this clears the latched status. For level-triggered interrupts, the status will re-assert immediately if the pin level still matches the trigger condition.

#### INT_STATUS -- Interrupt Status Register (Offset 0x20)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | STATUS | R | 32'h0 | Per-pin interrupt status |

Read-only. Each bit indicates whether the corresponding pin has a pending interrupt condition. For edge-triggered pins, this latches until cleared via INT_CLR. For level-triggered pins, this reflects the current pin state vs. INT_LEVEL.

#### INT_LEVEL -- Interrupt Level/Polarity Register (Offset 0x24)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | LEVEL | R/W | 32'h0 | Per-pin interrupt polarity |

Interpretation depends on INT_MODE:
- Level mode (INT_MODE[N]=0): 0=active-low, 1=active-high
- Edge mode (INT_MODE[N]=1): 0=falling edge, 1=rising edge

#### INT_MODE -- Interrupt Mode Register (Offset 0x28)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | MODE | R/W | 32'h0 | Per-pin interrupt mode: 0=level, 1=edge |

---

## 5. Timing and Latency

| Operation | Latency | Conditions |
|-----------|---------|------------|
| AXI4-Lite register write | 1-2 cycles | Standard AXI4-Lite handshake |
| AXI4-Lite register read | 1-2 cycles | Standard AXI4-Lite handshake |
| Output change after write | 1 cycle | OUTPUT/OUTPUT_SET/OUTPUT_CLR |
| Direction change | 1 cycle | DIRECTION register write |
| Input CDC latency | 2 cycles | 2-stage synchronizer |
| Edge detection latency | 3 cycles | 2 CDC + 1 edge detect |
| Interrupt assertion | 3-4 cycles | CDC + detect + status + OR |
| Interrupt clear | 1 cycle | After INT_CLR write |

---

## 6. Functional Points

### 6.1 Functional Point Table

| FP-ID | Category | Description | Verification Method |
|-------|----------|-------------|---------------------|
| FP-001 | Basic | Set pin as output, verify gpio_output_enable_o | Directed |
| FP-002 | Basic | Write OUTPUT, verify gpio_output_o | Directed |
| FP-003 | Basic | Read INPUT, verify synchronized gpio_input_i | Directed |
| FP-004 | Basic | Atomic set: OUTPUT_SET sets specific pins | Directed |
| FP-005 | Basic | Atomic clear: OUTPUT_CLR clears specific pins | Directed |
| FP-006 | Basic | Register read/write: all R/W registers | Directed |
| FP-007 | Config | Direction: mix of input and output pins | Directed |
| FP-008 | Config | Change direction while output active | Directed |
| FP-009 | Interrupt | Level-triggered, active-high interrupt | Directed |
| FP-010 | Interrupt | Level-triggered, active-low interrupt | Directed |
| FP-011 | Interrupt | Edge-triggered, rising edge interrupt | Directed |
| FP-012 | Interrupt | Edge-triggered, falling edge interrupt | Directed |
| FP-013 | Interrupt | INT_MASK: masked pin does not trigger intr_o | Directed |
| FP-014 | Interrupt | INT_MASK: unmasked pin triggers intr_o | Directed |
| FP-015 | Interrupt | INT_CLR: clear pending interrupt | Directed |
| FP-016 | Interrupt | INT_SET: software-triggered interrupt | Directed |
| FP-017 | Interrupt | Multiple pins interrupt simultaneously | Directed |
| FP-018 | Interrupt | Level interrupt re-asserts after clear if pin still active | Directed |
| FP-019 | Interrupt | Edge interrupt stays cleared after clear | Directed |
| FP-020 | Interrupt | Change INT_MODE between level and edge | Directed |
| FP-021 | Interrupt | Change INT_LEVEL polarity | Directed |
| FP-022 | Atomic | OUTPUT_SET does not affect already-set bits | Directed |
| FP-023 | Atomic | OUTPUT_CLR does not affect already-clear bits | Directed |
| FP-024 | Atomic | Sequential SET then CLR on same pin | Directed |
| FP-025 | Atomic | SET and CLR on different pins in same port | Directed |
| FP-026 | Boundary | All 32 pins as output, drive 32'hFFFF_FFFF | Directed |
| FP-027 | Boundary | All 32 pins as output, drive 32'h0000_0000 | Directed |
| FP-028 | Boundary | All 32 pins as input, read external pattern | Directed |
| FP-029 | Boundary | Alternating input/output pattern (0x55555555) | Directed |
| FP-030 | Sequence | Toggle output pin 1000 times | Directed |
| FP-031 | Sequence | Rapid input changes with edge interrupts | Directed |
| FP-032 | Sequence | Configure all 32 pins for edge interrupt, trigger all | Directed |
| FP-033 | AXI | Back-to-back writes to different registers | Directed |
| FP-034 | AXI | Read from write-only register returns 0 | Directed |
| FP-035 | AXI | Access undefined register offset | Directed |
| FP-036 | Random | Random direction, output, input patterns (500 trials) | Constrained random |
| FP-037 | Random | Random interrupt config with random input transitions | Constrained random |
| FP-038 | Reset | All registers to defaults after reset | Directed |
| FP-039 | Reset | Interrupt deasserts after reset | Directed |
| FP-040 | Reset | Reset during active interrupt | Directed |
| FP-041 | CDC | Input synchronizer settles within 2 cycles | Assertion |
| FP-042 | Stress | 10000 random operations | Stress |

### 6.2 Coverage Mapping

```systemverilog
covergroup cg_gpio @(posedge clk_i);
  // Direction coverage (sample a few representative pins)
  cp_dir_pin0: coverpoint direction_reg[0] {
    bins input_mode  = {1'b0};
    bins output_mode = {1'b1};
  }

  cp_dir_pin31: coverpoint direction_reg[31] {
    bins input_mode  = {1'b0};
    bins output_mode = {1'b1};
  }

  // Output value corners
  cp_output: coverpoint output_reg {
    bins all_zero = {32'h0};
    bins all_one  = {32'hFFFF_FFFF};
    bins alt_lo   = {32'h5555_5555};
    bins alt_hi   = {32'hAAAA_AAAA};
    bins other    = default;
  }

  // Input value corners
  cp_input: coverpoint input_sync {
    bins all_zero = {32'h0};
    bins all_one  = {32'hFFFF_FFFF};
    bins other    = default;
  }

  // Interrupt mode coverage (per-pin representative)
  cp_int_mode_p0: coverpoint int_mode_reg[0] {
    bins level = {1'b0};
    bins edge  = {1'b1};
  }

  cp_int_level_p0: coverpoint int_level_reg[0] {
    bins active_low  = {1'b0};
    bins active_high = {1'b1};
  }

  cx_int_config_p0: cross cp_int_mode_p0, cp_int_level_p0;

  // Interrupt mask coverage
  cp_int_mask: coverpoint |int_mask_reg {
    bins all_masked   = {1'b0};
    bins some_enabled = {1'b1};
  }

  // Interrupt status
  cp_int_status: coverpoint |int_status_reg {
    bins no_pending = {1'b0};
    bins pending    = {1'b1};
  }

  // Interrupt output
  cp_intr: coverpoint intr_o {
    bins low  = {1'b0};
    bins high = {1'b1};
  }

  // Output operation type
  cp_output_op: coverpoint output_op {
    bins direct_write = {2'b00};
    bins atomic_set   = {2'b01};
    bins atomic_clear = {2'b10};
  }
endgroup
```

---

## 7. Verification Hooks

### 7.1 Test Layers

| Layer | Description | Pass Criteria |
|-------|-------------|---------------|
| Smoke | Set pin 0 output, write 1, verify gpio_output_o[0] | Output matches |
| Functional | All FP-001 to FP-042 | 100% functional point pass |
| Random | 1,000 random I/O + interrupt configurations | All match reference model |
| Stress | 10,000 random operations | No hangs, no missed interrupts |

### 7.2 Reference Model

```systemverilog
class gpio_ref_model;
  bit [31:0] direction;
  bit [31:0] output_val;
  bit [31:0] int_mask;
  bit [31:0] int_status;
  bit [31:0] int_level;
  bit [31:0] int_mode;
  bit [31:0] prev_input;

  function void write_output(bit [31:0] data);
    output_val = data;
  endfunction

  function void set_output(bit [31:0] mask);
    output_val = output_val | mask;
  endfunction

  function void clear_output(bit [31:0] mask);
    output_val = output_val & ~mask;
  endfunction

  function void update_interrupts(bit [31:0] current_input);
    for (int i = 0; i < 32; i++) begin
      if (int_mode[i]) begin
        // Edge mode
        if (int_level[i]) begin
          // Rising edge
          if (current_input[i] && !prev_input[i])
            int_status[i] = 1'b1;
        end else begin
          // Falling edge
          if (!current_input[i] && prev_input[i])
            int_status[i] = 1'b1;
        end
      end else begin
        // Level mode
        int_status[i] = current_input[i] ^ ~int_level[i];
      end
    end
    prev_input = current_input;
  endfunction

  function bit predict_intr();
    return |(int_status & int_mask);
  endfunction
endclass
```

### 7.3 Assertions

```systemverilog
// Output enable mirrors direction register
property p_oe_mirrors_dir;
  @(posedge clk_i) disable iff (rst_i)
    gpio_output_enable_o == direction_reg;
endproperty
assert property (p_oe_mirrors_dir);

// Output value mirrors output register
property p_out_mirrors_reg;
  @(posedge clk_i) disable iff (rst_i)
    gpio_output_o == output_reg;
endproperty
assert property (p_out_mirrors_reg);

// Interrupt only when unmasked status pending
property p_intr_gated;
  @(posedge clk_i) disable iff (rst_i)
    intr_o |-> |(int_status_reg & int_mask_reg);
endproperty
assert property (p_intr_gated);

// No interrupt when all masked
property p_no_intr_masked;
  @(posedge clk_i) disable iff (rst_i)
    (int_mask_reg == 32'h0) |-> !intr_o;
endproperty
assert property (p_no_intr_masked);

// Atomic set only sets bits, never clears
property p_set_only_sets;
  @(posedge clk_i) disable iff (rst_i)
    output_set_wr |=> ((output_reg & $past(output_reg)) == $past(output_reg));
endproperty

// Atomic clear only clears bits, never sets
property p_clr_only_clears;
  @(posedge clk_i) disable iff (rst_i)
    output_clr_wr |=> ((output_reg | $past(output_reg)) == $past(output_reg));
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
```

---

## 8. Constraints and Non-Goals

### 8.1 Design Constraints
- Single clock domain (except async `gpio_input_i` with 2-stage CDC)
- AXI4-Lite slave only (no `awprot`/`arprot`)
- 32-bit fixed GPIO width
- 32-bit aligned accesses only

### 8.2 Non-Goals / Out of Scope
- **Configurable GPIO width**: Fixed at 32 bits
- **Open-drain output mode**: Not supported; external logic needed
- **Pull-up/pull-down control**: Not implemented (pad-level feature)
- **Schmitt trigger control**: Not implemented (pad-level feature)
- **Debounce filtering**: Not implemented; software debounce recommended
- **DMA interface**: Not implemented
- **Pin mux / alternate function**: Not implemented
- **Both-edge interrupt mode**: Only single-edge (rising or falling) per pin
- **Wake-from-sleep**: No power management features
- **Per-pin drive strength**: Not implemented (pad-level feature)

---

## 9. References

| ID | Description | URL/Citation |
|----|-------------|--------------|
| [1] | ultraembedded/core_soc | https://github.com/ultraembedded/core_soc |
| [2] | AMBA AXI4-Lite Specification | ARM IHI 0022E (AXI4-Lite subset) |
| [3] | ARM PrimeCell GPIO (PL061) | ARM DDI 0190B — reference for GPIO register architecture |
