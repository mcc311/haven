# ALU Verification Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 1.0 |
| Date | 2025-06-06 |
| Status | Draft |
| Design Spec Reference | spec_alu_en.md |
| Design Spec Version | 1.0 |

---

## 1. Verification Scope

### 1.1 Verification Objectives

| Objective | Description |
|-----------|-------------|
| Functional correctness | All 10 operations produce correct results |
| Boundary conditions | Zero, max, sign boundaries handled correctly |
| FP special values | NaN, Inf, denormal handled per IEEE 754 |
| Timing compliance | Latency matches spec (1 cycle for int, 4 for FP) |
| Flag generation | Overflow, underflow, zero, invalid flags correct |
| Reset behavior | Outputs cleared after reset |

### 1.2 Features to Verify

| Feature ID | Feature Description | Design Spec Section |
|------------|---------------------|---------------------|
| F-001 | Integer AND operation | 3.1 (op=4'h2) |
| F-002 | Integer OR operation | 3.1 (op=4'h3) |
| F-003 | Integer XOR operation | 3.1 (op=4'h4) |
| F-004 | Integer NOT operation | 3.1 (op=4'h9) |
| F-005 | Shift Left Logical (SLL) | 3.1 (op=4'h5) |
| F-006 | Shift Right Logical (SRL) | 3.1 (op=4'h6) |
| F-007 | Shift Right Arithmetic (SRA) | 3.1 (op=4'h7) |
| F-008 | FP Addition (FP_ADD) | 3.1 (op=4'h0) |
| F-009 | FP Subtraction (FP_SUB) | 3.1 (op=4'h1) |
| F-010 | FP to INT conversion (FP2INT) | 3.1 (op=4'h8) |
| F-011 | Reserved opcode handling | 3.1 (op=4'hA-F) |
| F-012 | Flag generation | 3.4 |
| F-013 | Handshake protocol (start/done) | 2.2 |
| F-014 | Reset behavior | 3.2 |

### 1.3 Features NOT Verified (Exclusions)

| Exclusion | Rationale |
|-----------|-----------|
| FP multiply/divide | Not implemented per spec Section 8.2 |
| Denormal FP results | Flushed to zero per spec Section 8.2 |
| Rounding modes other than RNE | Only round-to-nearest-even per spec |
| Synthesis timing | Verification focuses on functional correctness |

---

## 2. Verification Architecture

### 2.1 Testbench Block Diagram

```
+------------------------------------------------------------------------+
|                            tb_alu                                      |
|  +----------------+    +-------+    +---------------+    +-----------+ |
|  | Stimulus Gen   |--->|  ALU  |--->| Output Sample |--->| Checker   | |
|  | - directed     |    | (DUT) |    | @(posedge clk |    | vs RefMod | |
|  | - random       |    |       |    |  iff done)    |    |           | |
|  +----------------+    +-------+    +---------------+    +-----------+ |
|         |                                  |                   |       |
|         v                                  v                   v       |
|  +----------------+              +---------------+      +-----------+  |
|  | Reference Model|              | Coverage      |      | Result    |  |
|  | alu_ref()      |              | cg_alu        |      | Logger    |  |
|  | fp_add_ref()   |              |               |      |           |  |
|  +----------------+              +---------------+      +-----------+  |
+------------------------------------------------------------------------+
```

### 2.2 Testbench Components

| Component | Responsibility | Implementation |
|-----------|----------------|----------------|
| Stimulus Generator | Generate a, b, op, start | Tasks: directed tests + constrained random |
| Reference Model | Compute expected result, flags | Functions: alu_ref(), fp_ref() |
| Output Sampler | Capture result, flags when done=1 | Always block |
| Checker | Compare DUT vs reference | Immediate assertion + $error |
| Coverage Collector | Track functional coverage | covergroup cg_alu |
| Result Logger | Report pass/fail, coverage | $display + $finish exit code |

### 2.3 Clock and Reset Strategy

| Signal | Specification |
|--------|---------------|
| Clock period | 10ns (100 MHz) |
| Reset duration | 5 clock cycles |
| Reset type | Synchronous, active-low (rst_n) |

---

## 3. Stimulus Strategy

### 3.1 Stimulus Categories

| Category | Description | Test Cases |
|----------|-------------|------------|
| Directed | Known-answer vectors | TC-001 to TC-010 (basic ops) |
| Boundary | 0, MAX, sign bit | TC-011 to TC-020 |
| FP Special | NaN, Inf, zero, denormal | TC-021 to TC-030 |
| Random | Constrained random | TC-031 (10000 vectors) |
| Stress | Back-to-back operations | TC-032 |

### 3.2 Stimulus Generation Method

| Signal | Width | Range/Constraints | Generation Method |
|--------|-------|-------------------|-------------------|
| a | 32 | Full range | Directed corners + random |
| b | 32 | Full range; b[4:0] for shifts | Directed corners + random |
| op | 4 | 0-9 valid, A-F reserved | All valid + reserved test |
| start | 1 | Pulse for FP ops | Protocol sequence |

### 3.3 Randomization Constraints

```systemverilog
class alu_stimulus;
  rand bit [31:0] a, b;
  rand bit [3:0] op;

  // Valid opcodes only (exclude reserved for normal tests)
  constraint c_valid_op {
    op inside {[4'h0:4'h9]};
  }

  // Corner case distribution
  constraint c_corner_distribution {
    a dist {
      32'h0 := 5,
      32'h7FFFFFFF := 5,
      32'h80000000 := 5,
      32'hFFFFFFFF := 5,
      [32'h1:32'hFFFFFFFE] := 80
    };
  }

  // Shift amount corners
  constraint c_shift_corners {
    if (op inside {4'h5, 4'h6, 4'h7}) {
      b[4:0] dist {
        5'd0 := 10,
        5'd31 := 10,
        [5'd1:5'd30] := 80
      };
    }
  }

  // FP special values (when FP op)
  constraint c_fp_special {
    if (op inside {4'h0, 4'h1, 4'h8}) {
      a dist {
        32'h00000000 := 5,  // +0
        32'h80000000 := 5,  // -0
        32'h7F800000 := 5,  // +Inf
        32'hFF800000 := 5,  // -Inf
        32'h7FC00000 := 5,  // NaN
        [32'h00800000:32'h7F7FFFFF] := 75  // Normal positive
      };
    }
  }
endclass
```

### 3.4 Stimulus Sequences

| Sequence ID | Description | Steps |
|-------------|-------------|-------|
| SEQ-001 | Integer op | 1. Apply a,b,op → 2. Wait 1 cycle → 3. Check done & result |
| SEQ-002 | FP op | 1. Apply a,b,op,start=1 → 2. start=0 → 3. Wait for done → 4. Check |
| SEQ-003 | Back-to-back int | 1. Op1 → 2. Op2 (next cycle) → 3. Check both |
| SEQ-004 | Reset during FP | 1. Start FP op → 2. Assert reset → 3. Check outputs cleared |

---

## 4. Checking Strategy

### 4.1 Checking Methods

| Method | Application |
|--------|-------------|
| Reference Model Comparison | All operations - primary method |
| Known-Answer Tests | FP operations with IEEE 754 test vectors |
| Protocol Assertions | done timing, handshake |
| Flag Verification | Compare flags to expected |

### 4.2 Reference Model Specification

| Output Signal | Reference Model Function | Tolerance |
|---------------|--------------------------|-----------|
| result | alu_ref(a, b, op) | Exact match |
| flags | flags_ref(a, b, op, result) | Exact match |
| done | Timing check | 1 cycle (int), 4 cycles (FP) |

```systemverilog
// Integer reference model
function automatic logic [31:0] alu_int_ref(
  input logic [31:0] a, b,
  input logic [3:0] op
);
  case (op)
    4'h2: return a & b;
    4'h3: return a | b;
    4'h4: return a ^ b;
    4'h5: return a << b[4:0];
    4'h6: return a >> b[4:0];
    4'h7: return $signed(a) >>> b[4:0];
    4'h9: return ~a;
    default: return 32'h0;
  endcase
endfunction

// FP reference model (implementation-dependent)
// Option 1: DPI-C call to softfloat library
// Option 2: Behavioral SV with IEEE 754 logic
import "DPI-C" function int fp_add_ref(int a, int b);
import "DPI-C" function int fp_sub_ref(int a, int b);
import "DPI-C" function int fp_to_int_ref(int a);

// Flag reference model
function automatic logic [3:0] flags_ref(
  input logic [31:0] a, b, result,
  input logic [3:0] op
);
  logic [3:0] f = 4'h0;
  // Zero flag for integer ops
  if (op inside {[4'h2:4'h7], 4'h9}) begin
    f[1] = (result == 32'h0);  // zero flag
  end
  // FP flags computed by FP reference model
  return f;
endfunction
```

### 4.3 Assertion Specification

| Assert ID | Property | Type | Severity |
|-----------|----------|------|----------|
| A-001 | done pulse width = 1 cycle | SVA | Error |
| A-002 | Integer ops: done after 1 cycle | SVA | Error |
| A-003 | FP ops: done after 4 cycles from start | SVA | Error |
| A-004 | result stable when done=1 | SVA | Error |
| A-005 | After reset: result=0, flags=0, done=0 | Immediate | Error |
| A-006 | No done without valid op | SVA | Error |

```systemverilog
// A-001: done pulse width = 1 cycle
property p_done_pulse;
  @(posedge clk) done |=> !done;
endproperty
assert property (p_done_pulse) else $error("A-001 FAIL: done not single cycle");

// A-002: Integer ops complete in 1 cycle
property p_int_latency;
  @(posedge clk) disable iff (!rst_n)
    (op inside {[4'h2:4'h7], 4'h9}) |-> ##1 done;
endproperty
assert property (p_int_latency) else $error("A-002 FAIL: int op latency");

// A-003: FP ops complete in 4 cycles
property p_fp_latency;
  @(posedge clk) disable iff (!rst_n)
    (start && op inside {4'h0, 4'h1}) |-> ##4 done;
endproperty
assert property (p_fp_latency) else $error("A-003 FAIL: FP op latency");

// A-005: Reset clears outputs
always @(posedge clk) begin
  if (!rst_n) begin
    assert (result == 32'h0) else $error("A-005 FAIL: result not cleared");
    assert (flags == 4'h0) else $error("A-005 FAIL: flags not cleared");
    assert (done == 1'b0) else $error("A-005 FAIL: done not cleared");
  end
end
```

### 4.4 Error Detection and Reporting

| Error Type | Detection Method | Report Format |
|------------|------------------|---------------|
| Result mismatch | Checker comparison | `$error("RESULT MISMATCH: op=%h a=%h b=%h exp=%h act=%h")` |
| Flag mismatch | Checker comparison | `$error("FLAG MISMATCH: exp=%b act=%b")` |
| Timing violation | Assertion failure | `$error("TIMING: %s")` |

---

## 5. Coverage Requirements

### 5.1 Coverage Goals

| Coverage Type | Target | Notes |
|---------------|--------|-------|
| Line Coverage | ≥95% | |
| Branch Coverage | ≥90% | |
| Toggle Coverage | ≥85% | |
| FSM State Coverage | 100% | FP pipeline states |
| Functional Coverage | 100% | All bins hit |

### 5.2 Functional Coverage Specification

#### 5.2.1 Coverpoint Specification

| Coverpoint ID | Signal/Expression | Bins | Rationale |
|---------------|-------------------|------|-----------|
| CP-001 | op | 10 valid + 6 reserved | All operations |
| CP-002 | a (integer) | {0, MAX_POS, MAX_NEG, -1} | Integer corners |
| CP-003 | b[4:0] (shift) | {0, 31, 1-30} | Shift amount |
| CP-004 | a (FP class) | {+0, -0, +Inf, -Inf, NaN, normal, denormal} | FP special |
| CP-005 | flags | {none, ovf, udf, zero, invalid} | All flag combos |
| CP-006 | result | {0, non-zero} | Zero detection |

#### 5.2.2 Cross Coverage Specification

| Cross ID | Coverpoints | Purpose |
|----------|-------------|---------|
| CX-001 | op × a_corner | All ops with corner inputs |
| CX-002 | shift_op × shift_amount | All shifts with 0/31/mid |
| CX-003 | fp_op × fp_class_a × fp_class_b | FP special value combinations |
| CX-004 | op × flags | Which ops produce which flags |

#### 5.2.3 Covergroup Implementation

```systemverilog
covergroup cg_alu @(posedge clk iff done);
  // CP-001: Operation coverage
  cp_op: coverpoint op {
    bins fp_add = {4'h0};
    bins fp_sub = {4'h1};
    bins int_and = {4'h2};
    bins int_or = {4'h3};
    bins int_xor = {4'h4};
    bins sll = {4'h5};
    bins srl = {4'h6};
    bins sra = {4'h7};
    bins fp2int = {4'h8};
    bins int_not = {4'h9};
    bins reserved[] = {[4'hA:4'hF]};
  }

  // CP-002: Integer operand corners
  cp_a_int_corner: coverpoint a iff (op inside {[4'h2:4'h7], 4'h9}) {
    bins zero = {32'h0};
    bins max_pos = {32'h7FFFFFFF};
    bins max_neg = {32'h80000000};
    bins all_ones = {32'hFFFFFFFF};
    bins other = default;
  }

  // CP-003: Shift amount
  cp_shift_amt: coverpoint b[4:0] iff (op inside {4'h5, 4'h6, 4'h7}) {
    bins zero = {5'd0};
    bins max = {5'd31};
    bins mid = {[5'd1:5'd30]};
  }

  // CP-004: FP operand class
  cp_fp_class_a: coverpoint fp_classify(a) iff (op inside {4'h0, 4'h1, 4'h8}) {
    bins pos_zero = {FP_POS_ZERO};
    bins neg_zero = {FP_NEG_ZERO};
    bins pos_inf = {FP_POS_INF};
    bins neg_inf = {FP_NEG_INF};
    bins nan = {FP_NAN};
    bins pos_normal = {FP_POS_NORMAL};
    bins neg_normal = {FP_NEG_NORMAL};
    bins pos_denormal = {FP_POS_DENORMAL};
    bins neg_denormal = {FP_NEG_DENORMAL};
  }

  // CP-005: Flags
  cp_flags: coverpoint flags {
    bins none = {4'b0000};
    bins overflow = {4'b1000};
    bins underflow = {4'b0100};
    bins zero_flag = {4'b0010};
    bins invalid = {4'b0001};
  }

  // CX-001: Op × corner
  cx_op_corner: cross cp_op, cp_a_int_corner {
    ignore_bins fp_ops = binsof(cp_op) intersect {4'h0, 4'h1, 4'h8};
  }

  // CX-002: Shift × amount
  cx_shift_amt: cross cp_op, cp_shift_amt {
    ignore_bins non_shift = binsof(cp_op) intersect {[4'h0:4'h4], [4'h8:4'hF]};
  }

  // CX-003: FP op × FP class
  cx_fp_class: cross cp_op, cp_fp_class_a {
    ignore_bins non_fp = binsof(cp_op) intersect {[4'h2:4'h7], 4'h9, [4'hA:4'hF]};
  }

  // CX-004: Op × flags
  cx_op_flags: cross cp_op, cp_flags;
endgroup
```

### 5.3 Coverage Exclusions

| Exclusion | Location | Rationale |
|-----------|----------|-----------|
| Denormal result handling | FP datapath | Flushed to zero per spec |
| Reserved op × non-zero flags | CX-004 | Reserved ops don't set flags |

---

## 6. Test Case Specification

### 6.1 Test Case Categories

| Category | Purpose | Count |
|----------|---------|-------|
| Smoke | Basic sanity | 1 |
| Directed - Integer | Each integer op | 7 |
| Directed - FP | Each FP op | 3 |
| Boundary - Integer | Corner values | 8 |
| Boundary - FP | Special values | 12 |
| Random | Coverage closure | 1 (10000 vectors) |
| Stress | Back-to-back | 1 |
| Reset | Initialization | 2 |

### 6.2 Test Case Table

| TC-ID | Category | Description | Stimulus | Expected Result | FP Coverage |
|-------|----------|-------------|----------|-----------------|-------------|
| TC-001 | Smoke | Basic AND | a=0xAAAA, b=0x5555, op=2 | result=0x0000 | FP-001 |
| TC-002 | Directed | AND operation | Random a,b, op=2 | a & b | FP-001 |
| TC-003 | Directed | OR operation | Random a,b, op=3 | a \| b | FP-002 |
| TC-004 | Directed | XOR operation | Random a,b, op=4 | a ^ b | FP-003 |
| TC-005 | Directed | NOT operation | Random a, op=9 | ~a | FP-004 |
| TC-006 | Directed | SLL operation | a=1, b=16, op=5 | 0x10000 | FP-005 |
| TC-007 | Directed | SRL operation | a=0x80000000, b=16, op=6 | 0x8000 | FP-006 |
| TC-008 | Directed | SRA operation | a=0x80000000, b=16, op=7 | 0xFFFF8000 | FP-007 |
| TC-009 | Directed | FP_ADD normal | a=1.0, b=2.0, op=0 | 3.0 | FP-008 |
| TC-010 | Directed | FP_SUB normal | a=3.0, b=1.0, op=1 | 2.0 | FP-009 |
| TC-011 | Directed | FP2INT normal | a=42.7, op=8 | 42 | FP-010 |
| TC-012 | Boundary | Shift by 0 | a=0xDEADBEEF, b=0, op=5 | 0xDEADBEEF | FP-011 |
| TC-013 | Boundary | Shift by 31 | a=1, b=31, op=5 | 0x80000000 | FP-012 |
| TC-014 | Boundary | SRA negative | a=0x80000000, b=4, op=7 | 0xF8000000 | FP-013 |
| TC-015 | Boundary | FP_ADD +0 | a=+0, b=1.0, op=0 | 1.0 | FP-014 |
| TC-016 | Boundary | FP_ADD -0 | a=-0, b=1.0, op=0 | 1.0 | FP-015 |
| TC-017 | Boundary | FP_ADD +Inf | a=+Inf, b=1.0, op=0 | +Inf | FP-016 |
| TC-018 | Boundary | FP_ADD -Inf | a=-Inf, b=1.0, op=0 | -Inf | FP-017 |
| TC-019 | Boundary | FP overflow | a=MAX, b=MAX, op=0 | +Inf, ovf flag | FP-018 |
| TC-020 | Boundary | Inf - Inf | a=+Inf, b=+Inf, op=1 | NaN, invalid | FP-019 |
| TC-021 | Boundary | FP2INT overflow+ | a=1e20, op=8 | 0x7FFFFFFF | FP-020 |
| TC-022 | Boundary | FP2INT overflow- | a=-1e20, op=8 | 0x80000000 | FP-021 |
| TC-023 | Boundary | FP2INT denormal | a=denormal, op=8 | 0 | FP-022 |
| TC-024 | Error | FP_ADD NaN | a=NaN, b=1.0, op=0 | NaN, invalid | FP-023 |
| TC-025 | Error | FP2INT NaN | a=NaN, op=8 | 0, invalid | FP-024 |
| TC-026 | Error | Reserved opcode | op=0xA | result=0 | FP-025 |
| TC-027 | Boundary | Int a=0, b=0 | a=0, b=0, op=2 | 0, zero flag | FP-026 |
| TC-028 | Boundary | Int all-ones | a=0xFFFFFFFF, b=0xFFFFFFFF, op=2 | 0xFFFFFFFF | FP-027 |
| TC-029 | Timing | Int done=1 cycle | Any int op | done after 1 cycle | FP-028 |
| TC-030 | Timing | FP done=4 cycles | FP_ADD | done after 4 cycles | FP-029 |
| TC-031 | Reset | Reset clears | Assert reset | result=0, flags=0, done=0 | FP-030 |
| TC-032 | Random | 10000 random | Random a,b,op | Match reference | FP-001-030 |
| TC-033 | Stress | Back-to-back | 1000 consecutive ops | No errors | FP-028,029 |

### 6.3 Test Case Implementation Template

```systemverilog
task automatic test_integer_op(
  input [31:0] test_a, test_b,
  input [3:0] test_op,
  input [31:0] expected,
  input string tc_name
);
  int errors = 0;

  $display("%s - START", tc_name);

  // Apply stimulus
  @(posedge clk);
  a <= test_a;
  b <= test_b;
  op <= test_op;

  // Wait for done
  @(posedge clk iff done);

  // Check result
  if (result !== expected) begin
    $error("%s FAIL: a=%h b=%h op=%h exp=%h act=%h",
           tc_name, test_a, test_b, test_op, expected, result);
    errors++;
  end

  if (errors == 0)
    $display("%s - PASS", tc_name);

  return errors;
endtask
```

---

## 7. Pass/Fail Criteria

### 7.1 Test Execution Criteria

| Criterion | Requirement |
|-----------|-------------|
| All test cases pass | 0 errors in TC-001 to TC-033 |
| No assertion failures | A-001 to A-006 never fire |
| No X/Z on outputs | result, flags, done always defined |
| Simulation completes | No timeout (limit: 1M cycles) |

### 7.2 Coverage Closure Criteria

| Metric | Minimum | Target |
|--------|---------|--------|
| Line coverage | 95% | 100% |
| Branch coverage | 90% | 95% |
| Toggle coverage | 85% | 90% |
| FSM state coverage | 100% | 100% |
| Functional coverage | 100% | 100% |

### 7.3 Exit Criteria

Verification complete when:

1. ✅ All 33 test cases pass
2. ✅ All 6 assertions pass
3. ✅ Functional coverage = 100%
4. ✅ Code coverage meets minimums
5. ✅ All 30 design spec FPs traced to passing tests

### 7.4 Simulation Exit Code

```systemverilog
final begin
  if (total_errors == 0 && cg_alu.get_coverage() >= 100.0) begin
    $display("=== ALU VERIFICATION PASSED ===");
    $finish(0);
  end else begin
    $display("=== ALU VERIFICATION FAILED ===");
    $display("Errors: %0d, Functional Coverage: %0.2f%%",
             total_errors, cg_alu.get_coverage());
    $finish(1);
  end
end
```

---

## 8. Verification Constraints

### 8.1 Tool Requirements

| Tool | Purpose | Notes |
|------|---------|-------|
| Simulator | VCS / Questa / Xcelium | SystemVerilog + coverage |
| FP Reference | softfloat library (DPI-C) | IEEE 754 compliance |

### 8.2 Simulation Parameters

| Parameter | Value |
|-----------|-------|
| Timeout | 1,000,000 cycles |
| Random seed | Configurable via +seed= |
| FP tolerance | Exact bit match |

### 8.3 Known Limitations

| Limitation | Impact | Mitigation |
|------------|--------|------------|
| FP reference model dependency | Requires softfloat or equivalent | Provide DPI-C wrapper |

---

## Appendix A: Traceability Matrix

| Design FP-ID | Description | Test Cases | Coverpoints | Assertions |
|--------------|-------------|------------|-------------|------------|
| FP-001 | AND operation | TC-001,002,032 | CP-001(int_and) | — |
| FP-002 | OR operation | TC-003,032 | CP-001(int_or) | — |
| FP-003 | XOR operation | TC-004,032 | CP-001(int_xor) | — |
| FP-004 | NOT operation | TC-005,032 | CP-001(int_not) | — |
| FP-005 | SLL operation | TC-006,032 | CP-001(sll), CX-002 | — |
| FP-006 | SRL operation | TC-007,032 | CP-001(srl), CX-002 | — |
| FP-007 | SRA operation | TC-008,014,032 | CP-001(sra), CX-002 | — |
| FP-008 | FP_ADD | TC-009,015-019,024,032 | CP-001(fp_add), CX-003 | A-003 |
| FP-009 | FP_SUB | TC-010,020,032 | CP-001(fp_sub), CX-003 | A-003 |
| FP-010 | FP2INT | TC-011,021-023,025,032 | CP-001(fp2int) | — |
| FP-011 | Shift by 0 | TC-012 | CP-003(zero) | — |
| FP-012 | Shift by 31 | TC-013 | CP-003(max) | — |
| FP-013 | SRA sign extend | TC-014 | CP-002, CX-002 | — |
| FP-014 | FP_ADD +0 | TC-015 | CP-004(pos_zero) | — |
| FP-015 | FP_ADD -0 | TC-016 | CP-004(neg_zero) | — |
| FP-016 | FP_ADD +Inf | TC-017 | CP-004(pos_inf) | — |
| FP-017 | FP_ADD -Inf | TC-018 | CP-004(neg_inf) | — |
| FP-018 | FP overflow | TC-019 | CP-005(overflow) | — |
| FP-019 | Inf - Inf = NaN | TC-020 | CP-004, CP-005(invalid) | — |
| FP-020 | FP2INT overflow+ | TC-021 | CP-004 | — |
| FP-021 | FP2INT overflow- | TC-022 | CP-004 | — |
| FP-022 | FP2INT denormal | TC-023 | CP-004(denormal) | — |
| FP-023 | FP_ADD NaN | TC-024 | CP-004(nan), CP-005 | — |
| FP-024 | FP2INT NaN | TC-025 | CP-004(nan), CP-005 | — |
| FP-025 | Reserved opcode | TC-026 | CP-001(reserved) | — |
| FP-026 | Int zero inputs | TC-027 | CP-002(zero) | — |
| FP-027 | Int all-ones | TC-028 | CP-002(all_ones) | — |
| FP-028 | Int 1-cycle done | TC-029,033 | — | A-001, A-002 |
| FP-029 | FP 4-cycle done | TC-030,033 | — | A-001, A-003 |
| FP-030 | Reset behavior | TC-031 | — | A-005 |

---

## Appendix B: Implementation-Dependent Items

The following items require decisions during RTL/TB implementation:

| Item | Options | Recommendation |
|------|---------|----------------|
| **FP Reference Model** | (1) DPI-C + softfloat, (2) Behavioral SV, (3) Pre-computed vectors | DPI-C + softfloat for accuracy |
| **FP Pipeline Depth** | Spec says 4 cycles; actual may vary | Parameterize in TB |
| **FP2INT Latency** | Spec says 2 cycles | Parameterize in TB |
| **Denormal Detection** | Need to classify FP inputs | Implement fp_classify() function |
| **NaN Encoding** | Quiet vs Signaling NaN | Use quiet NaN (0x7FC00000) |
| **Flag Timing** | Same cycle as done, or 1 cycle earlier | Assume same cycle as done |
