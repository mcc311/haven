# ALU Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 1.0 |
| Date | 2025-06-06 |
| Status | Draft |
| License | MIT |

---

## 1. Overview

### Purpose
A 32-bit Arithmetic Logic Unit (ALU) that performs floating-point arithmetic,
integer logical operations, shift operations, floating-point to integer conversion,
and bitwise complement.

### Use Cases
- Embedded processor execution unit
- DSP datapath component
- Hardware accelerator arithmetic core

### Key Features
- 32-bit IEEE 754 single-precision floating-point addition and subtraction
- 32-bit integer logical operations (AND, OR, XOR)
- 32-bit shift operations (logical left, logical right, arithmetic right)
- FP32 to INT32 conversion (truncation toward zero)
- 32-bit bitwise complement (NOT)
- Single-cycle combinational output for integer operations
- Multi-cycle pipelined output for FP operations

### Block Diagram

```
            +------------------+
   a[31:0] →|                  |
            |                  |→ result[31:0]
   b[31:0] →|       ALU        |
            |                  |→ flags[3:0]
  op[3:0]  →|                  |
            +------------------+
                    ↑
               clk, rst_n
```

---

## 2. Interfaces

### 2.1 Port Table

| Port Name | Direction | Width | Description | Clock Domain | Reset Value |
|-----------|-----------|-------|-------------|--------------|-------------|
| clk | input | 1 | System clock | — | — |
| rst_n | input | 1 | Active-low synchronous reset | clk | — |
| a | input | 32 | Operand A | clk | — |
| b | input | 32 | Operand B | clk | — |
| op | input | 4 | Operation select (see 3.1) | clk | — |
| start | input | 1 | Start operation (for multi-cycle ops) | clk | — |
| result | output | 32 | Operation result | clk | 32'h0 |
| flags | output | 4 | Status flags {overflow, underflow, zero, invalid} | clk | 4'h0 |
| done | output | 1 | Result valid (high for 1 cycle) | clk | 1'b0 |

### 2.2 Protocol Description

#### Handshake
- **Single-cycle ops** (integer): `done` asserts 1 cycle after inputs are stable
- **Multi-cycle ops** (FP): Assert `start` for 1 cycle; `done` asserts when `result` is valid

#### Timing Diagram (Multi-cycle FP operation)
```
clk     : _/‾\_/‾\_/‾\_/‾\_/‾\_/‾\_/‾\_
start   : ___/‾‾‾\___________________
a, b, op: ===X VALID X=================
done    : _________________/‾‾‾\______
result  : =================X VALID X===
                           ↑
                     (latency cycles)
```

---

## 3. Functional Description

### 3.1 Operating Modes

| op[3:0] | Mnemonic | Operation | Type | Latency |
|---------|----------|-----------|------|---------|
| 4'h0 | FP_ADD | a + b (FP32) | Floating-point | 4 cycles |
| 4'h1 | FP_SUB | a - b (FP32) | Floating-point | 4 cycles |
| 4'h2 | AND | a & b | Integer | 1 cycle |
| 4'h3 | OR | a \| b | Integer | 1 cycle |
| 4'h4 | XOR | a ^ b | Integer | 1 cycle |
| 4'h5 | SLL | a << b[4:0] | Shift | 1 cycle |
| 4'h6 | SRL | a >> b[4:0] (logical) | Shift | 1 cycle |
| 4'h7 | SRA | a >>> b[4:0] (arithmetic) | Shift | 1 cycle |
| 4'h8 | FP2INT | float32_to_int32(a) | Conversion | 2 cycles |
| 4'h9 | NOT | ~a | Integer | 1 cycle |
| 4'hA–F | — | Reserved (result = 0) | — | 1 cycle |

### 3.2 State Machine

N/A — Combinational for integer ops; simple counter-based pipeline for FP ops.

#### Reset Behavior
- `result` → 32'h0
- `flags` → 4'h0
- `done` → 1'b0
- Internal pipeline registers cleared

### 3.3 Data Path

#### Integer Operations (AND, OR, XOR, NOT)
- Pure combinational logic
- `result = a OP b` (or `~a` for NOT)

#### Shift Operations
- Shift amount: `b[4:0]` (0–31 bits)
- SLL: Zero-fill from right
- SRL: Zero-fill from left
- SRA: Sign-extend from left (a[31] replicated)

#### Floating-Point Operations (FP_ADD, FP_SUB)
IEEE 754 single-precision format:
```
[31]    [30:23]     [22:0]
sign    exponent    mantissa
```

Pipeline stages:
1. **Unpack**: Extract sign, exponent, mantissa; detect special cases (NaN, Inf, zero)
2. **Align**: Shift smaller mantissa to align exponents
3. **Compute**: Add/subtract mantissas
4. **Normalize**: Normalize result, adjust exponent, round (round-to-nearest-even)

#### FP to INT Conversion (FP2INT)
- Truncation toward zero
- Overflow: result = `32'h7FFF_FFFF` (positive) or `32'h8000_0000` (negative)
- NaN input: result = `32'h0`, `invalid` flag set
- Denormal input: treated as zero

### 3.4 Error Handling

| Condition | flags[3] overflow | flags[2] underflow | flags[1] zero | flags[0] invalid |
|-----------|-------------------|--------------------| --------------|------------------|
| FP result > max | 1 | 0 | 0 | 0 |
| FP result denormal | 0 | 1 | 0 | 0 |
| Result is zero | 0 | 0 | 1 | 0 |
| NaN input or 0/0 | 0 | 0 | 0 | 1 |
| Integer ops | 0 | 0 | (result==0) | 0 |

---

## 4. Register Map

N/A — This is a pure-function block with no configuration registers.

---

## 5. Timing and Latency

| Operation | Latency (cycles) | Throughput | Conditions |
|-----------|------------------|------------|------------|
| Integer (AND/OR/XOR/NOT) | 1 | 1 op/cycle | — |
| Shift (SLL/SRL/SRA) | 1 | 1 op/cycle | — |
| FP_ADD / FP_SUB | 4 | 1 op/4 cycles | Non-pipelined |
| FP2INT | 2 | 1 op/2 cycles | — |

- **Clock frequency assumption**: Design targets 100 MHz+
- **Pipeline**: FP operations are not fully pipelined (no new op until `done`)

---

## 6. Functional Points

### 6.1 Functional Point Table

| FP-ID | Category | Description | Verification Method |
|-------|----------|-------------|---------------------|
| FP-001 | Basic | AND: result = a & b for random inputs | Constrained random |
| FP-002 | Basic | OR: result = a \| b for random inputs | Constrained random |
| FP-003 | Basic | XOR: result = a ^ b for random inputs | Constrained random |
| FP-004 | Basic | NOT: result = ~a for random inputs | Constrained random |
| FP-005 | Basic | SLL: result = a << b[4:0] | Directed + random |
| FP-006 | Basic | SRL: result = a >> b[4:0] (zero-fill) | Directed + random |
| FP-007 | Basic | SRA: result = a >>> b[4:0] (sign-extend) | Directed + random |
| FP-008 | Basic | FP_ADD: normal + normal | Directed |
| FP-009 | Basic | FP_SUB: normal - normal | Directed |
| FP-010 | Basic | FP2INT: normal float to int | Directed |
| FP-011 | Boundary | Shift by 0 bits (no change) | Directed |
| FP-012 | Boundary | Shift by 31 bits (max shift) | Directed |
| FP-013 | Boundary | SRA with negative number (sign extension) | Directed |
| FP-014 | Boundary | FP_ADD: operand is +0.0 | Directed |
| FP-015 | Boundary | FP_ADD: operand is -0.0 | Directed |
| FP-016 | Boundary | FP_ADD: operand is +Inf | Directed |
| FP-017 | Boundary | FP_ADD: operand is -Inf | Directed |
| FP-018 | Boundary | FP_ADD: result overflow → +Inf | Directed |
| FP-019 | Boundary | FP_SUB: Inf - Inf → NaN | Directed |
| FP-020 | Boundary | FP2INT: overflow (large positive) | Directed |
| FP-021 | Boundary | FP2INT: overflow (large negative) | Directed |
| FP-022 | Boundary | FP2INT: input is denormal → 0 | Directed |
| FP-023 | Error | FP_ADD: NaN input → NaN output, invalid flag | Directed |
| FP-024 | Error | FP2INT: NaN input → 0, invalid flag | Directed |
| FP-025 | Error | Reserved opcode → result = 0 | Directed |
| FP-026 | Boundary | Integer ops: a = 0, b = 0 | Directed |
| FP-027 | Boundary | Integer ops: a = 32'hFFFF_FFFF, b = 32'hFFFF_FFFF | Directed |
| FP-028 | Timing | done asserts exactly 1 cycle for single-cycle ops | Assertion |
| FP-029 | Timing | done asserts exactly 1 cycle after 4-cycle latency for FP ops | Assertion |
| FP-030 | Reset | After reset, result=0, flags=0, done=0 | Directed |

### 6.2 Coverage Mapping

```systemverilog
covergroup cg_alu @(posedge clk iff done);
  // Operation coverage
  cp_op: coverpoint op {
    bins int_ops[] = {[4'h2:4'h4], 4'h9};  // AND, OR, XOR, NOT
    bins shift_ops[] = {[4'h5:4'h7]};       // SLL, SRL, SRA
    bins fp_ops[] = {4'h0, 4'h1};           // FP_ADD, FP_SUB
    bins conv_ops = {4'h8};                 // FP2INT
    bins reserved = {[4'hA:4'hF]};
  }

  // Operand corners (integer)
  cp_a_corner: coverpoint a {
    bins zero = {32'h0};
    bins ones = {32'hFFFF_FFFF};
    bins msb_set = {32'h8000_0000};
    bins other = default;
  }

  // Shift amount corners
  cp_shift_amt: coverpoint b[4:0] iff (op inside {4'h5, 4'h6, 4'h7}) {
    bins zero = {5'd0};
    bins max = {5'd31};
    bins mid = {[5'd1:5'd30]};
  }

  // FP special values
  cp_fp_special_a: coverpoint {a[31], a[30:23], |a[22:0]} iff (op inside {4'h0, 4'h1, 4'h8}) {
    bins pos_zero = {3'b000};
    bins neg_zero = {3'b100};
    bins pos_inf = {3'b011};
    bins neg_inf = {3'b111};
    bins pos_nan = {3'b01?} with (item[0] == 1);
    bins normal = default;
  }

  // Flag coverage
  cp_flags: coverpoint flags {
    bins no_flags = {4'h0};
    bins overflow = {4'b1000};
    bins underflow = {4'b0100};
    bins zero_flag = {4'b0010};
    bins invalid = {4'b0001};
  }

  // Cross coverage
  cx_op_flags: cross cp_op, cp_flags;
endgroup
```

---

## 7. Verification Hooks

### 7.1 Test Layers

| Layer | Description | Pass Criteria |
|-------|-------------|---------------|
| Smoke | One test per opcode | All 10 opcodes produce expected result |
| Functional | All FP-001 to FP-030 | 100% functional point pass |
| Random | 10,000 random ops | No mismatches vs reference model |
| Stress | Back-to-back operations | No pipeline stalls or data corruption |

### 7.2 Reference Model

```systemverilog
function automatic logic [31:0] alu_ref(
  input logic [31:0] a, b,
  input logic [3:0] op
);
  case (op)
    4'h0: return fp_add(a, b);      // External FP model
    4'h1: return fp_sub(a, b);
    4'h2: return a & b;
    4'h3: return a | b;
    4'h4: return a ^ b;
    4'h5: return a << b[4:0];
    4'h6: return a >> b[4:0];
    4'h7: return $signed(a) >>> b[4:0];
    4'h8: return fp_to_int(a);
    4'h9: return ~a;
    default: return 32'h0;
  endcase
endfunction
```

### 7.3 Assertions

```systemverilog
// done pulse width = 1 cycle
property p_done_pulse;
  @(posedge clk) done |=> !done;
endproperty
assert property (p_done_pulse);

// Integer ops complete in 1 cycle
property p_int_latency;
  @(posedge clk) (op inside {[4'h2:4'h7], 4'h9}) |-> ##1 done;
endproperty
assert property (p_int_latency);

// FP ops complete in 4 cycles
property p_fp_latency;
  @(posedge clk) (start && op inside {4'h0, 4'h1}) |-> ##4 done;
endproperty
assert property (p_fp_latency);
```

---

## 8. Constraints and Non-Goals

### 8.1 Design Constraints
- Single clock domain
- No clock gating
- Combinational paths must meet 100 MHz timing

### 8.2 Non-Goals / Out of Scope
- **FP multiply/divide**: Not implemented
- **Fused multiply-add (FMA)**: Not implemented
- **Denormal FP results**: Flushed to zero (FTZ mode)
- **All IEEE 754 rounding modes**: Only round-to-nearest-even supported
- **Integer multiply/divide**: Not implemented
- **Comparison operations**: Not implemented (can be built from SUB + flags)

---

## 9. References

| ID | Description | URL/Citation |
|----|-------------|--------------|
| [1] | IEEE 754-2019 | https://ieeexplore.ieee.org/document/8766229 |
| [2] | UVM² Paper ALU description | Table I, "A 32-bit unit that performs FP arithmetic, logical operations (OR, AND, XOR), shifts, FP to INT conversion, and complement" |
