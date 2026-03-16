# AES Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 1.0 |
| Date | 2025-06-06 |
| Status | Draft |
| License | BSD (based on secworks/aes) |

---

## 1. Overview

### Purpose
A hardware implementation of the Advanced Encryption Standard (AES) block cipher
that encrypts 128-bit plaintext using configurable key sizes (128, 192, or 256 bits)
and outputs 128-bit ciphertext. Supports both encryption and decryption modes.

### Use Cases
- Secure communication encryption/decryption
- Storage encryption
- Hardware security modules (HSM)
- Cryptographic accelerator in SoCs

### Key Features
- AES-128, AES-192, and AES-256 key sizes
- ECB mode encryption and decryption
- On-the-fly key expansion (no pre-computed key schedule storage required)
- Iterative round-based architecture (area-optimized)
- Single 128-bit block processing

### Block Diagram

```
                +-------------------------+
                |                         |
   clk, rst_n →|                         |
                |                         |
      key[255:0]→|                         |→ result[127:0]
   keylen[1:0] →|          AES            |
                |        CORE             |→ result_valid
  block[127:0] →|                         |
                |                         |→ ready
       encdec →|                         |
        init  →|                         |
        next  →|                         |
                +-------------------------+
```

---

## 2. Interfaces

### 2.1 Port Table

| Port Name | Direction | Width | Description | Clock Domain | Reset Value |
|-----------|-----------|-------|-------------|--------------|-------------|
| clk | input | 1 | System clock | — | — |
| rst_n | input | 1 | Active-low synchronous reset | clk | — |
| encdec | input | 1 | Mode select: 1=encrypt, 0=decrypt | clk | — |
| init | input | 1 | Initialize key expansion (pulse) | clk | — |
| next | input | 1 | Process next block (pulse) | clk | — |
| key | input | 256 | Cipher key (left-aligned for shorter keys) | clk | — |
| keylen | input | 2 | Key length: 2'b00=128, 2'b01=192, 2'b10=256 | clk | — |
| block | input | 128 | Input plaintext (encrypt) or ciphertext (decrypt) | clk | — |
| ready | output | 1 | Core ready to accept new command | clk | 1'b1 |
| result | output | 128 | Output ciphertext (encrypt) or plaintext (decrypt) | clk | 128'h0 |
| result_valid | output | 1 | Result is valid (pulse) | clk | 1'b0 |

### 2.2 Protocol Description

#### Handshake
1. Wait for `ready` = 1
2. Assert `init` for 1 cycle with `key`, `keylen`, `encdec` valid → key expansion begins
3. Wait for `ready` = 1 (key expansion complete)
4. Assert `next` for 1 cycle with `block` valid → encryption/decryption begins
5. Wait for `result_valid` = 1 → `result` contains output

#### Timing Diagram (Encryption)
```
clk          : _/‾\_/‾\_/‾\_/‾\_/‾\_ ... _/‾\_/‾\_/‾\_
ready        : ‾‾‾‾\_______ ... _______/‾‾‾‾‾‾‾‾‾‾‾‾‾‾
init         : ___/‾‾‾\________________________________
key/keylen   : ===X VLD X==============================
              (key expansion: ~30-50 cycles)
ready        : _______________ ... ____/‾‾‾‾‾‾‾‾‾‾‾‾‾‾
next         : ____________________/‾‾‾\_______________
block        : ====================X VLD X=============
              (encryption: 10-14 rounds)
result_valid : ________________________________/‾‾‾\___
result       : ================================X VLD X=
```

#### Key Alignment
- AES-128: key[255:128] used, key[127:0] ignored
- AES-192: key[255:64] used, key[63:0] ignored
- AES-256: key[255:0] all used

---

## 3. Functional Description

### 3.1 Operating Modes

| Mode | encdec | Description |
|------|--------|-------------|
| Encrypt | 1 | Plaintext → Ciphertext |
| Decrypt | 0 | Ciphertext → Plaintext |

| keylen | Key Size | Rounds |
|--------|----------|--------|
| 2'b00 | 128 bits | 10 |
| 2'b01 | 192 bits | 12 |
| 2'b10 | 256 bits | 14 |
| 2'b11 | Reserved (treated as 256) | 14 |

### 3.2 State Machine

```
        +-------+
        | IDLE  |←──────────────────┐
        +-------+                   │
            │ init=1                │
            ▼                       │
     +------------+                 │
     | KEY_EXPAND |                 │
     +------------+                 │
            │ done                  │
            ▼                       │
        +-------+                   │
        | READY |←──────────┐       │
        +-------+           │       │
            │ next=1        │       │
            ▼               │       │
     +------------+         │       │
     | ROUNDS     |─────────┘       │
     +------------+  done           │
            │ rst_n=0               │
            └───────────────────────┘
```

#### Reset Behavior
- `ready` → 1'b1
- `result` → 128'h0
- `result_valid` → 1'b0
- Internal state machine → IDLE
- Round counter → 0

### 3.3 Data Path

#### AES Algorithm Overview
Each encryption round (except final):
1. **SubBytes**: Non-linear S-box substitution (16 parallel lookups)
2. **ShiftRows**: Cyclic row shifts
3. **MixColumns**: Column mixing (matrix multiplication in GF(2^8))
4. **AddRoundKey**: XOR with round key

Final round omits MixColumns.

Decryption uses inverse operations in reverse order.

#### Key Expansion
- Generates Nr+1 round keys from cipher key
- Uses S-box and Rcon (round constants)
- On-the-fly expansion: computes round keys as needed

#### S-Box Implementation
- Combinational lookup table (256 entries × 8 bits)
- Inverse S-box for decryption

### 3.4 Error Handling

| Condition | Behavior |
|-----------|----------|
| Invalid keylen (2'b11) | Treated as AES-256 |
| next without prior init | Undefined result (no error flag) |
| init during processing | Ignored until ready=1 |
| next during processing | Ignored until ready=1 |

---

## 4. Register Map

N/A — This is a pure-function block with direct signal interface (no bus/registers).

---

## 5. Timing and Latency

| Operation | Latency (cycles) | Conditions |
|-----------|------------------|------------|
| Key expansion (AES-128) | ~44 | After init pulse |
| Key expansion (AES-192) | ~52 | After init pulse |
| Key expansion (AES-256) | ~60 | After init pulse |
| Encryption/Decryption (AES-128) | ~54 | 10 rounds + overhead |
| Encryption/Decryption (AES-192) | ~66 | 12 rounds + overhead |
| Encryption/Decryption (AES-256) | ~78 | 14 rounds + overhead |

- **Throughput**: ~2.3 Mbps @ 100 MHz for AES-128 (128 bits / 54 cycles)
- **Clock frequency assumption**: Design targets 100 MHz+
- **Architecture**: Iterative (1 round per ~4-5 cycles), not fully unrolled

---

## 6. Functional Points

### 6.1 Functional Point Table

| FP-ID | Category | Description | Verification Method |
|-------|----------|-------------|---------------------|
| FP-001 | Basic | AES-128 encrypt: known-answer test (NIST vector) | Directed |
| FP-002 | Basic | AES-192 encrypt: known-answer test (NIST vector) | Directed |
| FP-003 | Basic | AES-256 encrypt: known-answer test (NIST vector) | Directed |
| FP-004 | Basic | AES-128 decrypt: known-answer test (NIST vector) | Directed |
| FP-005 | Basic | AES-192 decrypt: known-answer test (NIST vector) | Directed |
| FP-006 | Basic | AES-256 decrypt: known-answer test (NIST vector) | Directed |
| FP-007 | Basic | Encrypt then decrypt = original plaintext (AES-128) | Directed |
| FP-008 | Basic | Encrypt then decrypt = original plaintext (AES-192) | Directed |
| FP-009 | Basic | Encrypt then decrypt = original plaintext (AES-256) | Directed |
| FP-010 | Boundary | All-zero plaintext encryption | Directed |
| FP-011 | Boundary | All-one plaintext (128'hFFFF...) encryption | Directed |
| FP-012 | Boundary | All-zero key encryption | Directed |
| FP-013 | Boundary | All-one key encryption | Directed |
| FP-014 | Boundary | Key change between blocks (re-init) | Directed |
| FP-015 | Boundary | Mode change (encrypt→decrypt) between blocks | Directed |
| FP-016 | Boundary | Keylen change between blocks | Directed |
| FP-017 | Sequence | Multiple consecutive blocks with same key | Directed |
| FP-018 | Sequence | Back-to-back next pulses (wait for ready) | Directed |
| FP-019 | Sequence | init during encryption (should be ignored) | Directed |
| FP-020 | Sequence | next during key expansion (should be ignored) | Directed |
| FP-021 | Random | Random plaintext/key AES-128 (1000 vectors) | Constrained random |
| FP-022 | Random | Random plaintext/key AES-256 (1000 vectors) | Constrained random |
| FP-023 | Timing | ready deasserts 1 cycle after init | Assertion |
| FP-024 | Timing | ready deasserts 1 cycle after next | Assertion |
| FP-025 | Timing | result_valid pulse width = 1 cycle | Assertion |
| FP-026 | Timing | result stable while result_valid=1 | Assertion |
| FP-027 | Reset | After reset: ready=1, result_valid=0 | Directed |
| FP-028 | Reset | Reset during encryption aborts operation | Directed |
| FP-029 | Error | Reserved keylen (2'b11) treated as AES-256 | Directed |
| FP-030 | Stress | 100 back-to-back encryptions | Stress |

### 6.2 Coverage Mapping

```systemverilog
covergroup cg_aes @(posedge clk);
  // Key length coverage
  cp_keylen: coverpoint keylen iff (init) {
    bins aes128 = {2'b00};
    bins aes192 = {2'b01};
    bins aes256 = {2'b10};
    bins reserved = {2'b11};
  }

  // Mode coverage
  cp_encdec: coverpoint encdec iff (init) {
    bins encrypt = {1'b1};
    bins decrypt = {1'b0};
  }

  // Cross: all key sizes × both modes
  cx_keylen_mode: cross cp_keylen, cp_encdec;

  // Plaintext corners
  cp_block_corner: coverpoint block iff (next) {
    bins all_zero = {128'h0};
    bins all_one = {128'hFFFF_FFFF_FFFF_FFFF_FFFF_FFFF_FFFF_FFFF};
    bins other = default;
  }

  // Key corners (check MSB portion based on keylen)
  cp_key_corner: coverpoint key[255:128] iff (init && keylen == 2'b00) {
    bins all_zero = {128'h0};
    bins all_one = {128'hFFFF_FFFF_FFFF_FFFF_FFFF_FFFF_FFFF_FFFF};
    bins other = default;
  }

  // Sequence coverage
  cp_back_to_back: coverpoint {$past(result_valid), next} {
    bins consecutive = {2'b11};  // next immediately after result_valid
  }
endgroup
```

---

## 7. Verification Hooks

### 7.1 Test Layers

| Layer | Description | Pass Criteria |
|-------|-------------|---------------|
| Smoke | NIST test vectors (1 per key size) | All 6 vectors pass |
| Functional | All FP-001 to FP-030 | 100% functional point pass |
| Random | 10,000 random encrypt/decrypt pairs | All round-trip matches |
| Stress | Continuous operation for 1M cycles | No hangs, no mismatches |

### 7.2 Reference Model

```systemverilog
import "DPI-C" function void aes_encrypt_c(
  input bit [255:0] key,
  input bit [1:0] keylen,
  input bit [127:0] plaintext,
  output bit [127:0] ciphertext
);

import "DPI-C" function void aes_decrypt_c(
  input bit [255:0] key,
  input bit [1:0] keylen,
  input bit [127:0] ciphertext,
  output bit [127:0] plaintext
);

// Alternative: Use OpenSSL or tiny-AES-c as reference
```

### 7.3 Assertions

```systemverilog
// ready must deassert after init
property p_init_ready;
  @(posedge clk) init && ready |=> !ready;
endproperty
assert property (p_init_ready);

// ready must deassert after next
property p_next_ready;
  @(posedge clk) next && ready |=> !ready;
endproperty
assert property (p_next_ready);

// result_valid is single-cycle pulse
property p_result_valid_pulse;
  @(posedge clk) result_valid |=> !result_valid;
endproperty
assert property (p_result_valid_pulse);

// result stable during result_valid
property p_result_stable;
  @(posedge clk) result_valid |-> ##1 ($stable(result) || !$past(result_valid));
endproperty
assert property (p_result_stable);

// No result_valid without prior next
sequence s_next_issued;
  next && ready;
endsequence
property p_valid_after_next;
  @(posedge clk) result_valid |-> s_next_issued.triggered;
endproperty
```

---

## 8. Constraints and Non-Goals

### 8.1 Design Constraints
- Single clock domain
- Iterative architecture (area-optimized, not speed-optimized)
- No pipeline: one block at a time

### 8.2 Non-Goals / Out of Scope
- **Block cipher modes (CBC, CTR, GCM)**: Only ECB; modes implemented externally
- **DMA interface**: Direct signal interface only
- **Side-channel resistance**: No masking, no constant-time guarantees
- **Key storage/management**: Key provided externally each operation
- **AES-GCM authentication**: Not implemented
- **Parallel S-box**: Single iterative S-box (area vs speed tradeoff)

---

## 9. References

| ID | Description | URL/Citation |
|----|-------------|--------------|
| [1] | NIST FIPS 197 (AES) | https://csrc.nist.gov/publications/detail/fips/197/final |
| [2] | secworks/aes GitHub | https://github.com/secworks/aes |
| [3] | NIST AES Test Vectors | https://csrc.nist.gov/CSRC/media/Projects/Cryptographic-Algorithm-Validation-Program/documents/aes/AESAVS.pdf |
| [4] | UVM² Paper AES description | Table I, "Encrypts a 128-bit plaintext input using a configurable key (128, 192, or 256 bits) and outputs 128-bit ciphertext" |
