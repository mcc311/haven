# AES Verification Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 1.0 |
| Date | 2025-06-06 |
| Status | Draft |
| Design Spec Reference | spec_aes_en.md |
| Design Spec Version | 1.0 |

---

## 1. Verification Scope

### 1.1 Verification Objectives

| Objective | Description |
|-----------|-------------|
| Functional correctness | All key sizes (128/192/256) encrypt/decrypt correctly |
| NIST compliance | Pass all NIST FIPS 197 test vectors |
| Round-trip integrity | Encrypt then decrypt = original plaintext |
| Protocol compliance | Handshake (init/next/ready/result_valid) correct |
| Timing compliance | Latency within specified ranges |
| Reset behavior | Outputs cleared, ready=1 after reset |

### 1.2 Features to Verify

| Feature ID | Feature Description | Design Spec Section |
|------------|---------------------|---------------------|
| F-001 | AES-128 encryption | 3.1 (keylen=2'b00, encdec=1) |
| F-002 | AES-192 encryption | 3.1 (keylen=2'b01, encdec=1) |
| F-003 | AES-256 encryption | 3.1 (keylen=2'b10, encdec=1) |
| F-004 | AES-128 decryption | 3.1 (keylen=2'b00, encdec=0) |
| F-005 | AES-192 decryption | 3.1 (keylen=2'b01, encdec=0) |
| F-006 | AES-256 decryption | 3.1 (keylen=2'b10, encdec=0) |
| F-007 | Key expansion | 3.3 |
| F-008 | init/ready handshake | 2.2 |
| F-009 | next/result_valid handshake | 2.2 |
| F-010 | Reserved keylen handling | 3.4 |
| F-011 | Reset behavior | 3.2 |
| F-012 | Back-to-back operations | 2.2 |

### 1.3 Features NOT Verified (Exclusions)

| Exclusion | Rationale |
|-----------|-----------|
| Block cipher modes (CBC, CTR, GCM) | Only ECB per spec Section 8.2 |
| Side-channel resistance | Not implemented per spec Section 8.2 |
| Key storage/management | External per spec Section 8.2 |
| Synthesis timing | Verification focuses on functional correctness |

---

## 2. Verification Architecture

### 2.1 Testbench Block Diagram

```
+-------------------------------------------------------------------------+
|                              tb_aes                                     |
|  +------------------+    +-------+    +-----------------+    +--------+ |
|  | Stimulus Gen     |--->|  AES  |--->| Output Sample   |--->| Checker| |
|  | - NIST vectors   |    | (DUT) |    | @(posedge clk   |    | vs Ref | |
|  | - random         |    |       |    |  iff result_vld)|    |        | |
|  +------------------+    +-------+    +-----------------+    +--------+ |
|         |                                    |                   |      |
|         v                                    v                   v      |
|  +------------------+              +-----------------+     +----------+ |
|  | Reference Model  |              | Coverage        |     | Result   | |
|  | OpenSSL/tiny-AES |              | cg_aes          |     | Logger   | |
|  +------------------+              +-----------------+     +----------+ |
+-------------------------------------------------------------------------+
```

### 2.2 Testbench Components

| Component | Responsibility | Implementation |
|-----------|----------------|----------------|
| Stimulus Generator | Generate key, block, init, next | Tasks: NIST vectors + constrained random |
| Reference Model | Compute expected ciphertext/plaintext | DPI-C: OpenSSL or tiny-AES-c |
| Output Sampler | Capture result when result_valid=1 | Always block |
| Checker | Compare DUT vs reference | Immediate assertion + $error |
| Coverage Collector | Track functional coverage | covergroup cg_aes |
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
| NIST Vectors | Known-answer tests from FIPS 197 | TC-001 to TC-006 |
| Round-trip | Encrypt then decrypt | TC-007 to TC-009 |
| Boundary | All-zero/all-one key/plaintext | TC-010 to TC-016 |
| Sequence | Key/mode changes, back-to-back | TC-017 to TC-020 |
| Random | Constrained random | TC-021, TC-022 (2000 vectors) |
| Stress | Continuous operation | TC-030 |

### 3.2 Stimulus Generation Method

| Signal | Width | Range/Constraints | Generation Method |
|--------|-------|-------------------|-------------------|
| key | 256 | Full range; aligned per keylen | NIST + random |
| keylen | 2 | 0-2 valid, 3 reserved | All values tested |
| block | 128 | Full range | NIST + random |
| encdec | 1 | 0=decrypt, 1=encrypt | Both modes |
| init | 1 | Pulse when ready=1 | Protocol sequence |
| next | 1 | Pulse when ready=1 | Protocol sequence |

### 3.3 Randomization Constraints

```systemverilog
class aes_stimulus;
  rand bit [255:0] key;
  rand bit [127:0] block;
  rand bit [1:0] keylen;
  rand bit encdec;

  // Valid key lengths (exclude reserved for normal tests)
  constraint c_valid_keylen {
    keylen inside {2'b00, 2'b01, 2'b10};
  }

  // Corner case distribution for block
  constraint c_block_corners {
    block dist {
      128'h0 := 5,
      128'hFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF := 5,
      [128'h1:128'hFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFE] := 90
    };
  }

  // Corner case distribution for key
  constraint c_key_corners {
    key dist {
      256'h0 := 5,
      {256{1'b1}} := 5,
      [256'h1:{256{1'b1}}-1] := 90
    };
  }

  // Mode distribution
  constraint c_mode_distribution {
    encdec dist {1'b1 := 50, 1'b0 := 50};
  }
endclass
```

### 3.4 Stimulus Sequences

| Sequence ID | Description | Steps |
|-------------|-------------|-------|
| SEQ-001 | Init + Encrypt | 1. Wait ready → 2. init pulse → 3. Wait ready → 4. next pulse → 5. Wait result_valid |
| SEQ-002 | Init + Decrypt | Same as SEQ-001 with encdec=0 |
| SEQ-003 | Key change | 1. SEQ-001 → 2. New key, init → 3. SEQ-001 |
| SEQ-004 | Mode change | 1. Encrypt → 2. Same key, encdec=0, init → 3. Decrypt |
| SEQ-005 | Back-to-back | 1. SEQ-001 → 2. Immediately next pulse (same key) |
| SEQ-006 | Reset during op | 1. Start encrypt → 2. Assert reset mid-operation |

---

## 4. Checking Strategy

### 4.1 Checking Methods

| Method | Application |
|--------|-------------|
| Reference Model Comparison | All encrypt/decrypt operations |
| NIST Known-Answer Tests | FIPS 197 test vectors |
| Round-trip Verification | Encrypt(Decrypt(x)) = x |
| Protocol Assertions | Handshake timing |

### 4.2 Reference Model Specification

| Output Signal | Reference Model Function | Tolerance |
|---------------|--------------------------|-----------|
| result (encrypt) | aes_encrypt_ref(key, keylen, block) | Exact 128-bit match |
| result (decrypt) | aes_decrypt_ref(key, keylen, block) | Exact 128-bit match |

```systemverilog
// DPI-C reference model interface
import "DPI-C" function void aes_encrypt_ref(
  input bit [255:0] key,
  input bit [1:0] keylen,
  input bit [127:0] plaintext,
  output bit [127:0] ciphertext
);

import "DPI-C" function void aes_decrypt_ref(
  input bit [255:0] key,
  input bit [1:0] keylen,
  input bit [127:0] ciphertext,
  output bit [127:0] plaintext
);

// Checker task
task automatic check_result(
  input bit [127:0] expected,
  input bit [127:0] actual,
  input string test_name
);
  if (actual !== expected) begin
    $error("%s FAIL: exp=%h act=%h", test_name, expected, actual);
    error_count++;
  end else begin
    $display("%s PASS", test_name);
  end
endtask
```

### 4.3 Assertion Specification

| Assert ID | Property | Type | Severity |
|-----------|----------|------|----------|
| A-001 | ready deasserts 1 cycle after init | SVA | Error |
| A-002 | ready deasserts 1 cycle after next | SVA | Error |
| A-003 | result_valid pulse width = 1 cycle | SVA | Error |
| A-004 | result stable when result_valid=1 | SVA | Error |
| A-005 | After reset: ready=1, result_valid=0 | Immediate | Error |
| A-006 | No result_valid without prior next | SVA | Error |
| A-007 | init ignored when ready=0 | SVA | Warning |
| A-008 | next ignored when ready=0 | SVA | Warning |

```systemverilog
// A-001: ready deasserts after init
property p_init_ready;
  @(posedge clk) disable iff (!rst_n)
    (init && ready) |=> !ready;
endproperty
assert property (p_init_ready) else $error("A-001 FAIL: ready not deasserted after init");

// A-002: ready deasserts after next
property p_next_ready;
  @(posedge clk) disable iff (!rst_n)
    (next && ready) |=> !ready;
endproperty
assert property (p_next_ready) else $error("A-002 FAIL: ready not deasserted after next");

// A-003: result_valid is single-cycle pulse
property p_result_valid_pulse;
  @(posedge clk) result_valid |=> !result_valid;
endproperty
assert property (p_result_valid_pulse) else $error("A-003 FAIL: result_valid not single cycle");

// A-004: result stable during result_valid
property p_result_stable;
  @(posedge clk) result_valid |-> $stable(result);
endproperty
assert property (p_result_stable) else $error("A-004 FAIL: result not stable");

// A-005: Reset clears outputs
always @(posedge clk) begin
  if (!rst_n) begin
    #1; // Allow reset to propagate
    assert (ready == 1'b1) else $error("A-005 FAIL: ready not 1 after reset");
    assert (result_valid == 1'b0) else $error("A-005 FAIL: result_valid not 0 after reset");
  end
end

// A-006: No result_valid without prior next
sequence s_next_issued;
  next && ready;
endsequence
property p_valid_after_next;
  @(posedge clk) disable iff (!rst_n)
    result_valid |-> s_next_issued.triggered;
endproperty
assert property (p_valid_after_next) else $error("A-006 FAIL: result_valid without next");
```

### 4.4 Error Detection and Reporting

| Error Type | Detection Method | Report Format |
|------------|------------------|---------------|
| Result mismatch | Checker comparison | `$error("MISMATCH: keylen=%b encdec=%b exp=%h act=%h")` |
| Protocol violation | Assertion failure | `$error("PROTOCOL: %s")` |
| Timeout | Watchdog counter | `$error("TIMEOUT: operation did not complete in %d cycles")` |

---

## 5. Coverage Requirements

### 5.1 Coverage Goals

| Coverage Type | Target | Notes |
|---------------|--------|-------|
| Line Coverage | ≥95% | |
| Branch Coverage | ≥90% | |
| Toggle Coverage | ≥85% | |
| FSM State Coverage | 100% | IDLE, KEY_EXPAND, READY, ROUNDS |
| Functional Coverage | 100% | All bins hit |

### 5.2 Functional Coverage Specification

#### 5.2.1 Coverpoint Specification

| Coverpoint ID | Signal/Expression | Bins | Rationale |
|---------------|-------------------|------|-----------|
| CP-001 | keylen | {00, 01, 10, 11} | All key sizes |
| CP-002 | encdec | {0, 1} | Both modes |
| CP-003 | block corners | {all-0, all-1, other} | Boundary values |
| CP-004 | key corners | {all-0, all-1, other} | Boundary values |
| CP-005 | state transitions | All FSM edges | State machine coverage |
| CP-006 | back-to-back ops | {consecutive next} | Stress scenario |

#### 5.2.2 Cross Coverage Specification

| Cross ID | Coverpoints | Purpose |
|----------|-------------|---------|
| CX-001 | keylen × encdec | All key sizes with both modes |
| CX-002 | keylen × block_corner | All key sizes with boundary blocks |
| CX-003 | keylen × key_corner | All key sizes with boundary keys |
| CX-004 | encdec × block_corner | Both modes with boundary blocks |

#### 5.2.3 Covergroup Implementation

```systemverilog
covergroup cg_aes @(posedge clk);
  // CP-001: Key length coverage (sample on init)
  cp_keylen: coverpoint keylen iff (init && ready) {
    bins aes128 = {2'b00};
    bins aes192 = {2'b01};
    bins aes256 = {2'b10};
    bins reserved = {2'b11};
  }

  // CP-002: Mode coverage (sample on init)
  cp_encdec: coverpoint encdec iff (init && ready) {
    bins encrypt = {1'b1};
    bins decrypt = {1'b0};
  }

  // CP-003: Block corners (sample on next)
  cp_block_corner: coverpoint block iff (next && ready) {
    bins all_zero = {128'h0};
    bins all_one = {128'hFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF};
    bins other = default;
  }

  // CP-004: Key corners (sample on init, AES-128 portion)
  cp_key_corner_128: coverpoint key[255:128] iff (init && ready && keylen == 2'b00) {
    bins all_zero = {128'h0};
    bins all_one = {128'hFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF};
    bins other = default;
  }

  // CP-005: FSM state coverage
  cp_state: coverpoint dut.state {
    bins idle = {IDLE};
    bins key_expand = {KEY_EXPAND};
    bins ready_state = {READY};
    bins rounds = {ROUNDS};
  }

  // CP-006: Back-to-back operations
  cp_back_to_back: coverpoint {$past(result_valid), next && ready} {
    bins consecutive = {2'b11};
  }

  // CX-001: keylen × encdec
  cx_keylen_mode: cross cp_keylen, cp_encdec {
    ignore_bins reserved_enc = binsof(cp_keylen.reserved);
  }

  // CX-002: keylen × block_corner
  cx_keylen_block: cross cp_keylen, cp_block_corner {
    ignore_bins reserved = binsof(cp_keylen.reserved);
  }

  // CX-003: encdec × block_corner
  cx_mode_block: cross cp_encdec, cp_block_corner;
endgroup

// Transition coverage for FSM
covergroup cg_aes_fsm @(posedge clk);
  cp_state_trans: coverpoint dut.state {
    bins idle_to_keyexp = (IDLE => KEY_EXPAND);
    bins keyexp_to_ready = (KEY_EXPAND => READY);
    bins ready_to_rounds = (READY => ROUNDS);
    bins rounds_to_ready = (ROUNDS => READY);
    bins any_to_idle = (KEY_EXPAND => IDLE), (READY => IDLE), (ROUNDS => IDLE);
  }
endgroup
```

### 5.3 Coverage Exclusions

| Exclusion | Location | Rationale |
|-----------|----------|-----------|
| Reserved keylen cross with specific key values | CX-003 | Reserved treated as AES-256 |
| Illegal state transitions | FSM | Cannot occur in correct design |

---

## 6. Test Case Specification

### 6.1 Test Case Categories

| Category | Purpose | Count |
|----------|---------|-------|
| NIST Vectors | Known-answer compliance | 6 |
| Round-trip | Encrypt/decrypt integrity | 3 |
| Boundary | Corner values | 7 |
| Sequence | Protocol scenarios | 4 |
| Random | Coverage closure | 2 (2000 vectors) |
| Reset | Initialization | 2 |
| Stress | Continuous operation | 1 |

### 6.2 Test Case Table

| TC-ID | Category | Description | Stimulus | Expected Result | FP Coverage |
|-------|----------|-------------|----------|-----------------|-------------|
| TC-001 | NIST | AES-128 encrypt NIST vector | key=2b7e..., pt=3243... | ct=3925... | FP-001 |
| TC-002 | NIST | AES-192 encrypt NIST vector | key=8e73..., pt=6bc1... | ct=bd33... | FP-002 |
| TC-003 | NIST | AES-256 encrypt NIST vector | key=603d..., pt=6bc1... | ct=f3ee... | FP-003 |
| TC-004 | NIST | AES-128 decrypt NIST vector | key=2b7e..., ct=3925... | pt=3243... | FP-004 |
| TC-005 | NIST | AES-192 decrypt NIST vector | key=8e73..., ct=bd33... | pt=6bc1... | FP-005 |
| TC-006 | NIST | AES-256 decrypt NIST vector | key=603d..., ct=f3ee... | pt=6bc1... | FP-006 |
| TC-007 | Round-trip | AES-128 enc→dec | Random pt | pt_out = pt_in | FP-007 |
| TC-008 | Round-trip | AES-192 enc→dec | Random pt | pt_out = pt_in | FP-008 |
| TC-009 | Round-trip | AES-256 enc→dec | Random pt | pt_out = pt_in | FP-009 |
| TC-010 | Boundary | All-zero plaintext | pt=0, key=random | Match ref | FP-010 |
| TC-011 | Boundary | All-one plaintext | pt=FF..., key=random | Match ref | FP-011 |
| TC-012 | Boundary | All-zero key (AES-128) | key[255:128]=0 | Match ref | FP-012 |
| TC-013 | Boundary | All-one key (AES-128) | key[255:128]=FF... | Match ref | FP-013 |
| TC-014 | Sequence | Key change between blocks | key1→key2 | Both match ref | FP-014 |
| TC-015 | Sequence | Mode change (enc→dec) | Same key, toggle encdec | Both match ref | FP-015 |
| TC-016 | Sequence | Keylen change | 128→256 | Both match ref | FP-016 |
| TC-017 | Sequence | Multiple blocks same key | 10 blocks, same key | All match ref | FP-017 |
| TC-018 | Sequence | Back-to-back next | next immediately after result_valid | All match ref | FP-018 |
| TC-019 | Sequence | init during encryption | init while busy | Ignored, enc completes | FP-019 |
| TC-020 | Sequence | next during key expansion | next while busy | Ignored, key exp completes | FP-020 |
| TC-021 | Random | 1000 random AES-128 | Random key, pt | All match ref | FP-021 |
| TC-022 | Random | 1000 random AES-256 | Random key, pt | All match ref | FP-022 |
| TC-023 | Timing | ready deasserts after init | init pulse | ready=0 next cycle | FP-023 |
| TC-024 | Timing | ready deasserts after next | next pulse | ready=0 next cycle | FP-024 |
| TC-025 | Timing | result_valid pulse width | Any operation | 1 cycle pulse | FP-025 |
| TC-026 | Timing | result stable | Any operation | result stable when valid | FP-026 |
| TC-027 | Reset | Reset clears outputs | Assert reset | ready=1, result_valid=0 | FP-027 |
| TC-028 | Reset | Reset during encryption | Reset mid-op | Operation aborted | FP-028 |
| TC-029 | Error | Reserved keylen | keylen=2'b11 | Treated as AES-256 | FP-029 |
| TC-030 | Stress | 100 back-to-back encryptions | Continuous ops | No errors | FP-030 |

### 6.3 NIST Test Vectors

```systemverilog
// FIPS 197 Appendix C Test Vectors
localparam bit [127:0] NIST_AES128_KEY = 128'h2b7e151628aed2a6abf7158809cf4f3c;
localparam bit [127:0] NIST_AES128_PT  = 128'h3243f6a8885a308d313198a2e0370734;
localparam bit [127:0] NIST_AES128_CT  = 128'h3925841d02dc09fbdc118597196a0b32;

localparam bit [191:0] NIST_AES192_KEY = 192'h8e73b0f7da0e6452c810f32b809079e562f8ead2522c6b7b;
localparam bit [127:0] NIST_AES192_PT  = 128'h6bc1bee22e409f96e93d7e117393172a;
localparam bit [127:0] NIST_AES192_CT  = 128'hbd334f1d6e45f25ff712a214571fa5cc;

localparam bit [255:0] NIST_AES256_KEY = 256'h603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4;
localparam bit [127:0] NIST_AES256_PT  = 128'h6bc1bee22e409f96e93d7e117393172a;
localparam bit [127:0] NIST_AES256_CT  = 128'hf3eed1bdb5d2a03c064b5a7e3db181f8;
```

### 6.4 Test Case Implementation Template

```systemverilog
task automatic test_aes_operation(
  input bit [255:0] test_key,
  input bit [1:0] test_keylen,
  input bit [127:0] test_block,
  input bit test_encdec,
  input bit [127:0] expected,
  input string tc_name
);
  bit [127:0] actual;
  int timeout_cnt;

  $display("%s - START", tc_name);

  // Wait for ready
  wait (ready == 1'b1);

  // Initialize key
  @(posedge clk);
  key <= test_key;
  keylen <= test_keylen;
  encdec <= test_encdec;
  init <= 1'b1;
  @(posedge clk);
  init <= 1'b0;

  // Wait for key expansion complete
  timeout_cnt = 0;
  while (!ready && timeout_cnt < 100) begin
    @(posedge clk);
    timeout_cnt++;
  end
  if (timeout_cnt >= 100) begin
    $error("%s TIMEOUT: key expansion", tc_name);
    return;
  end

  // Process block
  @(posedge clk);
  block <= test_block;
  next <= 1'b1;
  @(posedge clk);
  next <= 1'b0;

  // Wait for result
  timeout_cnt = 0;
  while (!result_valid && timeout_cnt < 100) begin
    @(posedge clk);
    timeout_cnt++;
  end
  if (timeout_cnt >= 100) begin
    $error("%s TIMEOUT: encryption/decryption", tc_name);
    return;
  end

  // Check result
  actual = result;
  if (actual !== expected) begin
    $error("%s FAIL: exp=%h act=%h", tc_name, expected, actual);
    error_count++;
  end else begin
    $display("%s - PASS", tc_name);
  end
endtask
```

---

## 7. Pass/Fail Criteria

### 7.1 Test Execution Criteria

| Criterion | Requirement |
|-----------|-------------|
| All test cases pass | 0 errors in TC-001 to TC-030 |
| No assertion failures | A-001 to A-008 never fire |
| No X/Z on outputs | result, ready, result_valid always defined |
| Simulation completes | No timeout (limit: 10M cycles) |

### 7.2 Coverage Closure Criteria

| Metric | Minimum | Target |
|--------|---------|--------|
| Line coverage | 95% | 100% |
| Branch coverage | 90% | 95% |
| Toggle coverage | 85% | 90% |
| FSM state coverage | 100% | 100% |
| FSM transition coverage | 100% | 100% |
| Functional coverage | 100% | 100% |

### 7.3 Exit Criteria

Verification complete when:

1. ✅ All 30 test cases pass
2. ✅ All 8 assertions pass
3. ✅ Functional coverage = 100%
4. ✅ Code coverage meets minimums
5. ✅ All 30 design spec FPs traced to passing tests
6. ✅ All NIST test vectors pass

### 7.4 Simulation Exit Code

```systemverilog
final begin
  real func_cov = cg_aes.get_coverage();
  if (error_count == 0 && func_cov >= 100.0) begin
    $display("=== AES VERIFICATION PASSED ===");
    $display("Errors: 0, Functional Coverage: %0.2f%%", func_cov);
    $finish(0);
  end else begin
    $display("=== AES VERIFICATION FAILED ===");
    $display("Errors: %0d, Functional Coverage: %0.2f%%", error_count, func_cov);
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
| Reference Model | OpenSSL or tiny-AES-c (DPI-C) | NIST compliance |

### 8.2 Simulation Parameters

| Parameter | Value |
|-----------|-------|
| Timeout | 10,000,000 cycles |
| Random seed | Configurable via +seed= |
| Max key expansion cycles | 100 |
| Max encrypt/decrypt cycles | 100 |

### 8.3 Known Limitations

| Limitation | Impact | Mitigation |
|------------|--------|------------|
| Reference model dependency | Requires OpenSSL or tiny-AES-c | Provide DPI-C wrapper |
| Latency variation | Actual cycles may differ from spec | Use timeout, not exact count |

---

## Appendix A: Traceability Matrix

| Design FP-ID | Description | Test Cases | Coverpoints | Assertions |
|--------------|-------------|------------|-------------|------------|
| FP-001 | AES-128 encrypt NIST | TC-001 | CP-001(aes128), CP-002(encrypt) | — |
| FP-002 | AES-192 encrypt NIST | TC-002 | CP-001(aes192), CP-002(encrypt) | — |
| FP-003 | AES-256 encrypt NIST | TC-003 | CP-001(aes256), CP-002(encrypt) | — |
| FP-004 | AES-128 decrypt NIST | TC-004 | CP-001(aes128), CP-002(decrypt) | — |
| FP-005 | AES-192 decrypt NIST | TC-005 | CP-001(aes192), CP-002(decrypt) | — |
| FP-006 | AES-256 decrypt NIST | TC-006 | CP-001(aes256), CP-002(decrypt) | — |
| FP-007 | AES-128 round-trip | TC-007 | CX-001 | — |
| FP-008 | AES-192 round-trip | TC-008 | CX-001 | — |
| FP-009 | AES-256 round-trip | TC-009 | CX-001 | — |
| FP-010 | All-zero plaintext | TC-010 | CP-003(all_zero) | — |
| FP-011 | All-one plaintext | TC-011 | CP-003(all_one) | — |
| FP-012 | All-zero key | TC-012 | CP-004(all_zero) | — |
| FP-013 | All-one key | TC-013 | CP-004(all_one) | — |
| FP-014 | Key change | TC-014 | — | — |
| FP-015 | Mode change | TC-015 | CX-001 | — |
| FP-016 | Keylen change | TC-016 | CP-001 | — |
| FP-017 | Multiple blocks | TC-017 | — | — |
| FP-018 | Back-to-back next | TC-018 | CP-006 | — |
| FP-019 | init during enc | TC-019 | — | A-007 |
| FP-020 | next during key exp | TC-020 | — | A-008 |
| FP-021 | Random AES-128 | TC-021 | CX-001, CX-002 | — |
| FP-022 | Random AES-256 | TC-022 | CX-001, CX-002 | — |
| FP-023 | ready after init | TC-023 | — | A-001 |
| FP-024 | ready after next | TC-024 | — | A-002 |
| FP-025 | result_valid pulse | TC-025 | — | A-003 |
| FP-026 | result stable | TC-026 | — | A-004 |
| FP-027 | Reset outputs | TC-027 | — | A-005 |
| FP-028 | Reset during enc | TC-028 | CP-005(any_to_idle) | — |
| FP-029 | Reserved keylen | TC-029 | CP-001(reserved) | — |
| FP-030 | Stress test | TC-030 | CP-006 | — |

---

## Appendix B: Reference Model Integration

### B.1 DPI-C Wrapper (tiny-AES-c)

```c
// aes_ref.c - DPI-C wrapper for tiny-AES-c
#include "svdpi.h"
#include "aes.h"

void aes_encrypt_ref(
    const svBitVecVal* key,
    const svBitVecVal* keylen,
    const svBitVecVal* plaintext,
    svBitVecVal* ciphertext
) {
    struct AES_ctx ctx;
    uint8_t key_bytes[32];
    uint8_t pt_bytes[16];
    uint8_t ct_bytes[16];
    int key_size;

    // Convert keylen to key size
    switch (*keylen) {
        case 0: key_size = 128; break;
        case 1: key_size = 192; break;
        default: key_size = 256; break;
    }

    // Convert bit vectors to byte arrays (big-endian)
    // ... conversion code ...

    // Initialize and encrypt
    AES_init_ctx(&ctx, key_bytes);
    memcpy(ct_bytes, pt_bytes, 16);
    AES_ECB_encrypt(&ctx, ct_bytes);

    // Convert back to bit vector
    // ... conversion code ...
}
```

### B.2 Compilation

```makefile
# Compile DPI-C reference model
CFLAGS = -I$(TINY_AES_DIR) -fPIC
aes_ref.so: aes_ref.c $(TINY_AES_DIR)/aes.c
	gcc $(CFLAGS) -shared -o $@ $^

# Simulation with DPI
sim: aes_ref.so
	vcs -sverilog -LDFLAGS "-L. -laes_ref" tb_aes.sv aes.sv
```

---

## Appendix C: Latency Measurement

```systemverilog
// Latency measurement for characterization
int key_exp_start, key_exp_end;
int enc_start, enc_end;

always @(posedge clk) begin
  if (init && ready) key_exp_start <= $time;
  if (ready && !$past(ready) && $past(init,2)) begin
    key_exp_end <= $time;
    $display("Key expansion latency: %0d cycles", (key_exp_end - key_exp_start) / CLK_PERIOD);
  end

  if (next && ready) enc_start <= $time;
  if (result_valid) begin
    enc_end <= $time;
    $display("Encrypt/Decrypt latency: %0d cycles", (enc_end - enc_start) / CLK_PERIOD);
  end
end
```
