# AES Implementation Specification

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

This document specifies the microarchitecture for an AES-128/192/256 encryption/decryption
core using an iterative round-based architecture optimized for area.

### 1.2 Scope

| Aspect | Description |
|--------|-------------|
| Target Technology | FPGA / ASIC (generic) |
| Target Frequency | 100 MHz |
| Area Budget | ~3000 LUTs (FPGA) |
| Power Budget | N/A |

### 1.3 Key Design Decisions

| Decision | Rationale |
|----------|-----------|
| Iterative architecture | Area-optimized per spec |
| LUT-based S-box | Simple, portable |
| On-the-fly key expansion | Reduces storage |
| Single block processing | Per spec (no pipeline) |

---

## 2. Microarchitecture

### 2.1 Top-Level Block Diagram

```
                    +--------------------------------------------------+
                    |                    aes_core                      |
                    |                                                  |
   clk, rst_n ─────>│                                                  |
                    |  ┌────────────────────────────────────────────┐  |
   key[255:0] ─────>│  │              Key Expansion                 │  |
   keylen[1:0] ────>│  │  ┌─────────┐  ┌─────────┐  ┌──────────┐   │  |
                    |  │  │ Rcon    │  │ S-box   │  │ Key Reg  │   │  |
                    |  │  │ Gen     │  │ (shared)│  │ [255:0]  │   │  |
                    |  │  └────┬────┘  └────┬────┘  └────┬─────┘   │  |
                    |  │       └────────────┴───────────┘          │  |
                    |  │                    │ round_key[127:0]     │  |
                    |  └────────────────────┼──────────────────────┘  |
                    |                       │                         |
   block[127:0] ───>│  ┌────────────────────┼──────────────────────┐  |
                    |  │              Round Logic                   │  |
   encdec ─────────>│  │  ┌─────────┐  ┌─────────┐  ┌──────────┐   │  |
                    |  │  │SubBytes │  │ShiftRows│  │MixColumns│   │  |
   init ───────────>│  │  │/InvSub  │  │/InvShift│  │/InvMix   │   │  |
                    |  │  └────┬────┘  └────┬────┘  └────┬─────┘   │  |
   next ───────────>│  │       └────────────┴───────────┘          │  |
                    |  │                    │                       │  |
                    |  │  ┌─────────────────▼───────────────────┐   │  |
                    |  │  │           State Register            │   │  |
                    |  │  │           [127:0]                   │   │  |
                    |  │  └─────────────────────────────────────┘   │  |
                    |  └───────────────────────────────────────────┘  |
                    |                       │                         |
                    |  ┌───────────────────▼───────────────────────┐  |
                    |  │              Control FSM                   │  |
                    |  │  IDLE → KEY_EXP → READY → ROUNDS → READY   │  |
                    |  └───────────────────────────────────────────┘  |
                    |                       │                         |
                    └───────────────────────┼─────────────────────────┘
                                            │
                              result[127:0] │  ready, result_valid
```

### 2.2 Module Hierarchy

| Module | Parent | Description | Lines (est.) |
|--------|--------|-------------|--------------|
| aes_core | — | Top-level wrapper, FSM, output mux | 300 |
| aes_sbox | aes_core | S-box lookup (256-entry LUT) | 80 |
| aes_inv_sbox | aes_core | Inverse S-box for decryption | 80 |
| aes_mix_columns | aes_core | MixColumns transformation | 60 |
| aes_inv_mix_columns | aes_core | InvMixColumns for decryption | 60 |
| aes_key_expand | aes_core | Key expansion logic | 150 |

### 2.3 State Machine

```
        ┌───────────────────────────────────────────────┐
        │                                               │
        ▼                                               │
    +-------+                                           │
    | IDLE  |──(init)──► KEY_EXP ──(done)──► READY ────┤
    +-------+               │                   │       │
        ▲                   │                   │       │
        │                   │              (next)       │
        │                   │                   │       │
        │                   │                   ▼       │
        │                   │               ROUNDS ─────┘
        │                   │                   │
        │                   │              (done)
        │                   │                   │
        └───────────────────┴───────────────────┘
                        (rst_n=0)
```

| State | Description | Duration |
|-------|-------------|----------|
| IDLE | Waiting for init | 1 cycle |
| KEY_EXP | Expanding cipher key | 44-60 cycles |
| READY | Ready for next block | Until next |
| ROUNDS | Processing rounds | 44-60 cycles |

---

## 3. Data Path Design

### 3.1 AES Round Operations

#### Encryption Round (not final):
```
state ──► SubBytes ──► ShiftRows ──► MixColumns ──► AddRoundKey ──► state'
```

#### Encryption Final Round:
```
state ──► SubBytes ──► ShiftRows ──► AddRoundKey ──► result
```

#### Decryption Round (not final):
```
state ──► InvShiftRows ──► InvSubBytes ──► AddRoundKey ──► InvMixColumns ──► state'
```

#### Decryption Final Round:
```
state ──► InvShiftRows ──► InvSubBytes ──► AddRoundKey ──► result
```

### 3.2 S-Box Implementation

256-entry lookup table for SubBytes transformation:
- Input: 8-bit byte
- Output: 8-bit substituted byte
- 16 parallel S-boxes for full state (128 bits / 8 = 16 bytes)

### 3.3 ShiftRows

| Row | Shift (Encrypt) | Shift (Decrypt) |
|-----|-----------------|-----------------|
| 0 | No shift | No shift |
| 1 | Left 1 | Right 1 |
| 2 | Left 2 | Right 2 |
| 3 | Left 3 | Right 3 |

### 3.4 MixColumns

Matrix multiplication in GF(2^8):
```
[02 03 01 01]   [s0]   [s0']
[01 02 03 01] × [s1] = [s1']
[01 01 02 03]   [s2]   [s2']
[03 01 01 02]   [s3]   [s3']
```

### 3.5 Key Expansion

| Key Size | Rounds | Round Keys | Expansion Iterations |
|----------|--------|------------|---------------------|
| 128-bit | 10 | 11 | 10 |
| 192-bit | 12 | 13 | 8 |
| 256-bit | 14 | 15 | 7 |

---

## 4. Timing and Latency

### 4.1 Cycle Budget

| Operation | AES-128 | AES-192 | AES-256 |
|-----------|---------|---------|---------|
| Key Expansion | 44 | 52 | 60 |
| Encryption/Decryption | 44 | 52 | 60 |
| Total (first block) | 88 | 104 | 120 |
| Subsequent blocks | 44 | 52 | 60 |

### 4.2 Round Timing

Each round takes 4 cycles:
1. SubBytes/InvSubBytes
2. ShiftRows/InvShiftRows
3. MixColumns/InvMixColumns (skip on final)
4. AddRoundKey

---

## 5. Implementation Checklist

### 5.1 Pre-Implementation

- [x] Design spec reviewed
- [x] Verification spec reviewed
- [x] Architecture decisions documented

### 5.2 Implementation

- [ ] Module hierarchy created
- [ ] S-box implemented
- [ ] Key expansion implemented
- [ ] Round logic implemented
- [ ] FSM implemented
- [ ] Lint clean

### 5.3 Post-Implementation

- [ ] NIST vectors pass
- [ ] All assertions pass
- [ ] Synthesis clean

---

## Revision History

| Date | Version | Change |
|------|---------|--------|
| 2025-06-06 | 1.0 | Initial version |
