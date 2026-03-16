# SHA3-512 (Keccak) Verification Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 0.1 |
| Date | 2013-01-29 |
| Design Spec Reference | spec.md |

---

## 1. Verification Scope

### 1.1 Verification Objectives

| Objective | Description |
|-----------|-------------|
| Functional correctness | SHA3-512 output matches known test vectors |
| Protocol compliance | buffer_full/in_ready handshake works correctly |
| Multi-block handling | Messages spanning multiple 576-bit blocks hash correctly |
| Padding correctness | All message lengths (including boundary cases) padded correctly |
| Reset behavior | Core resets cleanly between consecutive hash operations |

### 1.2 Features to Verify

| Feature ID | Feature Description | Design Spec Section |
|------------|---------------------|---------------------|
| F-001 | SHA3-512 empty string hash | 3.1 |
| F-002 | SHA3-512 single-block message | 3.1 |
| F-003 | SHA3-512 multi-block message | 3.1 |
| F-004 | Input backpressure (buffer_full) | 2.2 |
| F-005 | Byte alignment (MSB-aligned input) | 2.2 |
| F-006 | Reset between hashes | 3.3 |
| F-007 | Message length = multiple of input width | 2.2 |

### 1.3 Features NOT Verified

| Exclusion | Rationale |
|-----------|-----------|
| SHA3-224/256/384 | This core only implements SHA3-512 |
| High-throughput variant | Separate core with 64-bit interface |
| Synthesis timing | Verification focuses on functional correctness |

---

## 2. Verification Architecture

### 2.1 Testbench Block Diagram

```
+--------------------------------------------------------------+
|                      test_keccak                              |
|  ┌──────────────┐    ┌────────┐    ┌──────────────────────┐  |
|  | Test Vectors  |--->| keccak |--->| Output Checker       |  |
|  | (known-answer)|    | (DUT)  |    | compare out[511:0]   |  |
|  | 7 test cases  |    |        |    | with expected digest  |  |
|  └──────────────┘    └────────┘    └──────────────────────┘  |
+--------------------------------------------------------------+
```

### 2.2 Testbench Components

| Component | Responsibility |
|-----------|----------------|
| Stimulus Driver | Feeds message words with proper timing, handles buffer_full |
| Expected Values | Hardcoded SHA3-512 digests for each test vector |
| Output Checker | Compares 512-bit output when out_ready=1 |
| Result Logger | Prints "Good!" on pass, "E" on fail |

### 2.3 Clock and Reset

| Signal | Specification |
|--------|---------------|
| Clock period | 20 ns (`P=20`, `timescale 1ns/1ps`) |
| Reset duration | 1 clock cycle (synchronous, active high) |
| Reset method | Assert reset=1 before each new hash |

---

## 3. Test Vectors

The testbench includes 7 known-answer test vectors:

| TC-ID | Message | Length | Description |
|-------|---------|--------|-------------|
| TC-001 | "The quick brown fox jumps over the lazy dog" | 43 bytes | Single-block, non-multiple of 4 (byte_num=3) |
| TC-002 | "The quick brown fox jumps over the lazy dog." | 44 bytes | Single-block, length multiple of 4 (extra zero-length block) |
| TC-003 | `\xA1\xA2\xA3\xA4\xA5` | 5 bytes | Short binary message (2 input words) |
| TC-004 | "" (empty) | 0 bytes | Empty string hash |
| TC-005 | Repeated pattern | 71 bytes (576-8 bits) | Near-full single block |
| TC-006 | Repeated pattern | 64 bytes (576-64 bits) | Length multiple of 4, extra zero-length block |
| TC-007 | Repeated pattern | 142 bytes (576×2-16 bits) | Multi-block with buffer_full backpressure |

Each test vector includes the expected 512-bit SHA3-512 digest for comparison.

---

## 4. Checking Strategy

### 4.1 Checking Method

| Method | Application |
|--------|-------------|
| Known-answer comparison | All test vectors: compare 512-bit output with expected digest |
| Visual inspection | Debug messages for each test via $display |

### 4.2 Check Implementation

```verilog
task check;
  input [511:0] wish;
  begin
    if (out !== wish)
      begin
        $display("%h %h", out, wish);
        error;   // calls $finish — halts on first failure
      end
  end
endtask
```

The testbench waits for `out_ready`=1, then calls `check` with the expected hash value.
On mismatch, it prints both actual and expected values, then halts immediately.

---

## 5. Pass/Fail Criteria

### 5.1 Test Execution Criteria

| Criterion | Requirement |
|-----------|-------------|
| All 7 test vectors pass | out matches expected digest for each |
| No "E" messages | Simulation halts on first mismatch |
| "Good!" displayed | Final message indicates all 7 passed |
| Simulation completes | $finish reached without early halt |

### 5.2 Test Flow

For each test vector:
1. Assert `reset` for 1 cycle
2. Feed message words with `in_ready`=1, respecting `buffer_full`
3. On the last word: set `is_last`=1 with appropriate `byte_num`
4. Wait for `out_ready`=1
5. Compare `out` with expected 512-bit digest
6. Report pass/fail

After all vectors: print "Good!" and `$finish`.
