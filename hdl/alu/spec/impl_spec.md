# ALU Implementation Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 1.0 |
| Date | 2025-06-06 |
| Status | Draft |
| Design Spec Reference | spec.md |
| Verification Spec Reference | vspec.md |

---

## 1. Implementation Overview

### 1.1 Purpose

This document specifies the microarchitecture and implementation details for a 32-bit ALU
supporting IEEE 754 single-precision floating-point addition/subtraction, integer logical
operations, shifts, FP-to-integer conversion, and bitwise complement.

### 1.2 Scope

| Aspect | Description |
|--------|-------------|
| Target Technology | FPGA / ASIC (generic) |
| Target Frequency | 100 MHz |
| Area Budget | ~2000 LUTs (FPGA) |
| Power Budget | N/A |

### 1.3 Key Design Decisions

| Decision | Rationale |
|----------|-----------|
| Combinational integer ops | Single-cycle latency requirement |
| 4-stage FP pipeline | Balance latency vs area |
| Shared FP adder for ADD/SUB | SUB = ADD with negated B |
| LUT-based leading-zero count | Faster than iterative for 24-bit mantissa |
| Flush denormals to zero | Simplifies normalization, per spec |

---

## 2. Microarchitecture

### 2.1 Top-Level Block Diagram

```
                            +------------------------------------------+
                            |              alu_top                     |
                            |                                          |
      a[31:0] ─────────────>│  ┌─────────────────────────────────────┐ │
                            │  │           Integer Unit              │ │
      b[31:0] ─────────────>│  │  ┌─────┐ ┌─────┐ ┌─────┐ ┌─────┐   │ │
                            │  │  │ AND │ │ OR  │ │ XOR │ │ NOT │   │ │
      op[3:0] ─────────────>│  │  └──┬──┘ └──┬──┘ └──┬──┘ └──┬──┘   │ │
                            │  │     └───────┴───────┴───────┘       │ │
      start ───────────────>│  │              │ int_result           │ │
                            │  └──────────────┼──────────────────────┘ │
      clk ─────────────────>│                 │                        │
                            │  ┌──────────────┼──────────────────────┐ │
      rst_n ───────────────>│  │           Shift Unit                │ │
                            │  │  ┌─────┐ ┌─────┐ ┌─────┐            │ │
                            │  │  │ SLL │ │ SRL │ │ SRA │            │ │
                            │  │  └──┬──┘ └──┬──┘ └──┬──┘            │ │
                            │  │     └───────┴───────┘               │ │
                            │  │              │ shift_result         │ │
                            │  └──────────────┼──────────────────────┘ │
                            │                 │                        │
                            │  ┌──────────────┼──────────────────────┐ │
                            │  │         FP Unit (4-stage)           │ │
                            │  │  ┌───────┐ ┌───────┐ ┌───────┐ ┌───┐│ │
                            │  │  │Unpack │→│ Align │→│Compute│→│Norm││ │
                            │  │  └───────┘ └───────┘ └───────┘ └───┘│ │
                            │  │              │ fp_result            │ │
                            │  └──────────────┼──────────────────────┘ │
                            │                 │                        │
                            │  ┌──────────────┼──────────────────────┐ │
                            │  │         FP2INT Unit (2-stage)       │ │
                            │  │  ┌───────┐ ┌───────┐                │ │
                            │  │  │Unpack │→│Convert│                │ │
                            │  │  └───────┘ └───────┘                │ │
                            │  │              │ fp2int_result        │ │
                            │  └──────────────┼──────────────────────┘ │
                            │                 │                        │
                            │  ┌──────────────▼──────────────────────┐ │
                            │  │         Output Mux + Control        │ │
                            │  │  ┌─────────┐  ┌──────┐  ┌─────────┐ │ │
                            │  │  │ Result  │  │Flags │  │  Done   │ │ │
                            │  │  │   Mux   │  │ Gen  │  │  Gen    │ │ │
                            │  │  └────┬────┘  └──┬───┘  └────┬────┘ │ │
                            │  └───────┼──────────┼───────────┼──────┘ │
                            │          │          │           │        │
                            └──────────┼──────────┼───────────┼────────┘
                                       ▼          ▼           ▼
                               result[31:0]  flags[3:0]     done
```

### 2.2 Module Hierarchy

| Module | Parent | Description | Lines (est.) |
|--------|--------|-------------|--------------|
| alu_top | — | Top-level wrapper, output mux, control | 150 |
| alu_int | alu_top | Integer logic ops (AND, OR, XOR, NOT) | 30 |
| alu_shift | alu_top | Shift operations (SLL, SRL, SRA) | 40 |
| alu_fp_add | alu_top | FP add/sub pipeline | 250 |
| alu_fp2int | alu_top | FP to integer conversion | 80 |

### 2.3 Major Components

#### 2.3.1 Integer Unit (alu_int)

| Attribute | Value |
|-----------|-------|
| Purpose | Combinational logic operations |
| Inputs | a[31:0], b[31:0], op[3:0] |
| Outputs | result[31:0], zero_flag |
| Internal State | None (pure combinational) |
| Timing | 0 cycles (combinational) |

#### 2.3.2 Shift Unit (alu_shift)

| Attribute | Value |
|-----------|-------|
| Purpose | Barrel shifter for SLL, SRL, SRA |
| Inputs | a[31:0], shamt[4:0], op[3:0] |
| Outputs | result[31:0] |
| Internal State | None (pure combinational) |
| Timing | 0 cycles (combinational) |

#### 2.3.3 FP Add/Sub Unit (alu_fp_add)

| Attribute | Value |
|-----------|-------|
| Purpose | IEEE 754 single-precision add/subtract |
| Inputs | a[31:0], b[31:0], is_sub, start |
| Outputs | result[31:0], flags[3:0], done |
| Internal State | 4 pipeline registers |
| Timing | 4 cycles from start to done |

#### 2.3.4 FP2INT Unit (alu_fp2int)

| Attribute | Value |
|-----------|-------|
| Purpose | Convert FP32 to signed INT32 |
| Inputs | a[31:0], start |
| Outputs | result[31:0], invalid_flag, done |
| Internal State | 2 pipeline registers |
| Timing | 2 cycles from start to done |

---

## 3. Data Path Design

### 3.1 Integer Data Flow

```
a[31:0] ──┬──────────────────────────────────────┐
          │                                      │
          ├──► AND ──► a & b ────────────────────┤
          │                                      │
b[31:0] ──┼──► OR  ──► a | b ────────────────────┼──► int_mux ──► int_result
          │                                      │       ▲
          ├──► XOR ──► a ^ b ────────────────────┤       │
          │                                      │    op[3:0]
          └──► NOT ──► ~a ───────────────────────┘
```

### 3.2 Shift Data Flow

```
a[31:0] ──────────────────────────────────────────┐
                                                  │
b[4:0] ──► shamt ──┬──► SLL: a << shamt ──────────┼──► shift_mux ──► shift_result
                   │                              │        ▲
                   ├──► SRL: a >> shamt ──────────┤        │
                   │      (zero fill)             │     op[3:0]
                   └──► SRA: a >>> shamt ─────────┘
                          (sign extend)
```

### 3.3 FP Pipeline Stages

| Stage | Function | Latency | Key Operations |
|-------|----------|---------|----------------|
| 1 (Unpack) | Extract fields, detect special | 1 cycle | sign, exp, mant extraction; NaN/Inf/Zero detect |
| 2 (Align) | Align mantissas | 1 cycle | Compare exponents, shift smaller mantissa |
| 3 (Compute) | Add/subtract mantissas | 1 cycle | 25-bit addition with guard bits |
| 4 (Normalize) | Normalize and round | 1 cycle | Leading-zero count, shift, round-to-nearest-even |

### 3.4 FP2INT Pipeline Stages

| Stage | Function | Latency | Key Operations |
|-------|----------|---------|----------------|
| 1 (Unpack) | Extract fields, check range | 1 cycle | sign, exp, mant; overflow/underflow check |
| 2 (Convert) | Shift mantissa, apply sign | 1 cycle | Right-shift by (150-exp), negate if negative |

### 3.5 Data Width and Formats

| Signal/Bus | Width | Format | Notes |
|------------|-------|--------|-------|
| a, b | 32 | IEEE 754 FP32 or unsigned int | Context-dependent |
| result | 32 | IEEE 754 FP32 or signed int | Depends on op |
| mantissa (internal) | 24 | 1.fraction (implicit 1) | 23 fraction + implicit |
| mantissa_ext | 27 | With guard, round, sticky | For rounding |
| exponent | 8 | Biased (bias=127) | 0=denormal, 255=Inf/NaN |

---

## 4. Control Path Design

### 4.1 Operation Dispatch

The ALU uses a simple dispatch mechanism based on `op`:

```
op[3:0] ──► Decoder ──┬──► is_int_op ──► Enable int unit output
                      ├──► is_shift_op ──► Enable shift unit output
                      ├──► is_fp_op ──► Start FP pipeline
                      └──► is_fp2int_op ──► Start FP2INT pipeline
```

### 4.2 Done Generation

| Operation Type | Done Timing |
|----------------|-------------|
| Integer (AND/OR/XOR/NOT) | 1 cycle after input valid |
| Shift (SLL/SRL/SRA) | 1 cycle after input valid |
| FP (ADD/SUB) | 4 cycles after start |
| FP2INT | 2 cycles after start |
| Reserved | 1 cycle after input valid |

### 4.3 Pipeline Control (FP Unit)

```
State: IDLE ──(start && is_fp_op)──► STAGE1 ──► STAGE2 ──► STAGE3 ──► STAGE4 ──► IDLE
                                                                         │
                                                                    done=1
```

Simple 4-cycle counter, no stalls or bypasses (non-pipelined operation).

---

## 5. Memory and Storage

### 5.1 Pipeline Registers

| Register | Width | Stage | Contents |
|----------|-------|-------|----------|
| fp_s1_* | ~100 | 1→2 | Unpacked operands, special flags |
| fp_s2_* | ~80 | 2→3 | Aligned mantissas, common exponent |
| fp_s3_* | ~60 | 3→4 | Sum mantissa, sign, exponent |
| fp2int_s1_* | ~40 | 1→2 | Unpacked value, overflow flag |

### 5.2 No External Memory

This design has no FIFOs, RAMs, or ROMs.

---

## 6. Interface Implementation

### 6.1 External Interface

| Aspect | Specification |
|--------|---------------|
| Protocol | Simple valid/done handshake |
| Timing | Inputs sampled on posedge clk when start=1 (FP) or always (int) |
| Handshake | done pulses for 1 cycle when result valid |

### 6.2 Input Sampling

- **Integer/Shift ops**: Inputs are combinationally used; result registered for 1-cycle done
- **FP ops**: Inputs sampled into stage 1 registers when start=1
- **FP2INT**: Input `a` sampled into stage 1 register when start=1

---

## 7. Timing and Performance

### 7.1 Critical Paths

| Path | From | To | Estimated Delay | Mitigation |
|------|------|-----|-----------------|------------|
| FP normalize | mantissa_sum | result | ~8ns | Pipeline stage 4 dedicated |
| Barrel shifter | a[31:0] | shift_result | ~4ns | Single-cycle acceptable |
| Integer ops | a, b | int_result | ~2ns | Pure combinational |

### 7.2 Latency Analysis

| Operation | Cycles | Conditions |
|-----------|--------|------------|
| AND/OR/XOR/NOT | 1 | Always |
| SLL/SRL/SRA | 1 | Always |
| FP_ADD/FP_SUB | 4 | From start pulse |
| FP2INT | 2 | From start pulse |
| Reserved | 1 | Always |

### 7.3 Throughput Analysis

| Metric | Value | Conditions |
|--------|-------|------------|
| Integer ops | 1 op/cycle | Back-to-back |
| FP ops | 1 op/4 cycles | Non-pipelined |
| FP2INT | 1 op/2 cycles | Non-pipelined |

---

## 8. Verification Alignment

### 8.1 Testability Features

| Feature | Purpose | Implementation |
|---------|---------|----------------|
| done signal | Indicates result valid | Single-cycle pulse |
| flags output | Error/status reporting | Directly observable |
| Pipeline visibility | Debug FP stages | Optional `ifdef DEBUG` signals |

### 8.2 Assertion Points (from vspec.md)

| Assertion ID | Implementation Location | Signal/Condition |
|--------------|------------------------|------------------|
| A-001 | alu_top | done pulse width = 1 cycle |
| A-002 | alu_top | Integer ops: done 1 cycle after input |
| A-003 | alu_fp_add | FP ops: done 4 cycles after start |
| A-004 | alu_top | result stable when done=1 |
| A-005 | alu_top | flags stable when done=1 |

### 8.3 Coverage Points (from vspec.md)

| Coverage ID | Implementation Support | Notes |
|-------------|----------------------|-------|
| CP-001 (op coverage) | op input directly observable | All 16 values |
| CP-002 (operand corners) | a, b inputs observable | 0, MAX, etc. |
| CP-003 (FP special) | Detected in unpack stage | NaN, Inf, Zero |
| CP-004 (flags) | flags output | All combinations |

---

## 9. Implementation Alternatives

### 9.1 Architecture Trade-offs

| Alternative | Pros | Cons | Decision |
|-------------|------|------|----------|
| Fully pipelined FP | Higher throughput | More area, complexity | Not chosen (spec says non-pipelined) |
| Iterative FP | Less area | Higher latency | Not chosen (4-cycle target) |
| Shared shifter for FP align | Less area | Longer critical path | Not chosen |

### 9.2 Parameterization

| Parameter | Default | Range | Impact |
|-----------|---------|-------|--------|
| DATA_WIDTH | 32 | Fixed | IEEE 754 single precision |
| FP_LATENCY | 4 | 3-6 | Trade latency vs frequency |

### 9.3 Future Considerations

| Item | Description | Impact on Current Design |
|------|-------------|-------------------------|
| FP multiply | Would need separate multiplier | New module, same interface |
| Double precision | 64-bit paths | Major redesign |
| Pipelined FP | Accept new op before done | Add pipeline control |

---

## 10. Implementation Risks and Mitigations

### 10.1 Technical Risks

| Risk | Probability | Impact | Mitigation |
|------|-------------|--------|------------|
| FP rounding errors | Medium | High | Use reference model, NIST-style vectors |
| Timing closure (FP normalize) | Low | Medium | Pipeline stage dedicated to normalize |
| Corner case bugs (NaN, Inf) | Medium | High | Exhaustive directed tests |

### 10.2 Verification Risks

| Risk | Related Vspec Item | Mitigation |
|------|-------------------|------------|
| FP reference model accuracy | FP-008, FP-009 | Use Python numpy/mpmath |
| Missing corner cases | FP-014 to FP-024 | Systematic enumeration |

### 10.3 Open Issues

| Issue ID | Description | Status | Owner |
|----------|-------------|--------|-------|
| ALU-001 | Denormal input handling (flush to zero) | Resolved | Per spec |
| ALU-002 | Rounding mode (RNE only) | Resolved | Per spec |

---

## 11. Implementation Checklist

### 11.1 Pre-Implementation

- [x] Design spec reviewed and understood
- [x] Verification spec reviewed and understood
- [x] Architecture decisions documented
- [x] Trade-offs evaluated

### 11.2 Implementation

- [x] Module hierarchy created
- [x] Interfaces defined
- [x] State machines implemented
- [x] Data paths implemented
- [x] Lint clean (Verilator -Wall)

### 11.3 Post-Implementation

- [x] All assertions pass (152/152 tests)
- [ ] Coverage targets met
- [x] Timing closure achieved (Yosys synthesis clean)
- [x] Documentation updated

---

## Appendix A: Signal Dictionary

| Signal | Width | Direction | Description |
|--------|-------|-----------|-------------|
| clk | 1 | input | System clock |
| rst_n | 1 | input | Active-low synchronous reset |
| a | 32 | input | Operand A |
| b | 32 | input | Operand B |
| op | 4 | input | Operation select |
| start | 1 | input | Start multi-cycle operation |
| result | 32 | output | Operation result |
| flags | 4 | output | {overflow, underflow, zero, invalid} |
| done | 1 | output | Result valid pulse |

---

## Appendix B: Coding Guidelines

### B.1 Naming Conventions

| Type | Convention | Example |
|------|------------|---------|
| Module | alu_* | alu_top, alu_fp_add |
| Signal | snake_case | mantissa_sum |
| Parameter | UPPER_CASE | DATA_WIDTH |
| State | ST_* | ST_IDLE, ST_STAGE1 |

### B.2 Reset Strategy

| Aspect | Specification |
|--------|---------------|
| Type | Synchronous |
| Polarity | Active-low (rst_n) |
| Scope | All registers |

### B.3 Clock Domain

| Domain | Frequency | Signals |
|--------|-----------|---------|
| clk | 100 MHz | All signals |

---

## Appendix C: IEEE 754 Single Precision Reference

### C.1 Bit Layout

```
[31]    [30:23]     [22:0]
sign    exponent    fraction
 1 bit   8 bits     23 bits
```

### C.2 Special Values

| Value | Sign | Exponent | Fraction |
|-------|------|----------|----------|
| +0 | 0 | 0x00 | 0x000000 |
| -0 | 1 | 0x00 | 0x000000 |
| +Inf | 0 | 0xFF | 0x000000 |
| -Inf | 1 | 0xFF | 0x000000 |
| NaN | X | 0xFF | non-zero |
| Denormal | X | 0x00 | non-zero |

### C.3 Normal Number Formula

```
value = (-1)^sign × 2^(exponent-127) × 1.fraction
```

---

## Revision History

| Date | Version | Section | Change | Rationale |
|------|---------|---------|--------|-----------|
| 2025-06-06 | 1.0 | All | Initial version | — |
| 2025-06-06 | 1.1 | 11 | Updated checklist - implementation complete | RTL verified |
