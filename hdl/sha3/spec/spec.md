# SHA3-512 (Keccak) Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 0.1 |
| Date | 2013-01-29 |
| Author | Homer Hsing |
| License | Apache 2.0 |
| Source | OpenCores (`crypto_core_sha3_keccak`, low_throughput_core) |

---

## 1. Overview

### Purpose
A hardware implementation of the SHA-3 512 cryptographic hash function based on the
Keccak sponge construction. Accepts arbitrary-length messages via a 32-bit streaming
interface and produces a 512-bit hash digest.

### Use Cases
- Cryptographic hashing
- Message authentication
- Digital signatures
- Hardware security modules

### Key Features
- SHA3-512 (highest security level among SHA-3 variants)
- Streaming 32-bit input interface with flow control
- Internal message padding (multi-rate padding per Keccak spec)
- 24-round Keccak-f[1600] permutation (1 round per clock cycle)
- Designed for low-cost FPGAs (Spartan 3 class)

### Block Diagram

```
            +----------------------------------+
            |             keccak               |
            |                                  |
  clk ─────>|  ┌──────────┐  ┌──────────────┐  |
  reset ───>|  │  padder   │  │ f_permutation│  |
            |  │           │  │              │  |
  in[31:0] >|  │  ┌──────┐ │  │  ┌─────┐    │  |──> out[511:0]
  in_ready >|  │  │padder│ │  │  │round│    │  |──> out_ready
  is_last ─>|  │  │  1   │ │  │  │     │    │  |
  byte_num >|  │  └──────┘ │  │  ├─────┤    │  |
            |  │           │  │  │rconst│    │  |
            |  └──────────┘  │  └─────┘    │  |
            |      │          │              │  |
            |      └──────────>              │  |
            |                 └──────────────┘  |
            |                                  |
            |<── buffer_full                   |
            +----------------------------------+
```

---

## 2. Interfaces

### 2.1 Port Table

| Port Name | Direction | Width | Description |
|-----------|-----------|-------|-------------|
| clk | input | 1 | Clock |
| reset | input | 1 | Synchronous reset (active high) |
| in | input | 32 | Input data (MSB-aligned) |
| in_ready | input | 1 | Input data is valid |
| is_last | input | 1 | Current input is the last block of the message |
| byte_num | input | 2 | Number of valid bytes in `in` (only meaningful when `is_last`=1) |
| buffer_full | output | 1 | Internal buffer is full; do not send new data |
| out | output | 512 | Hash result (SHA3-512 digest) |
| out_ready | output | 1 | Hash result is ready |

### 2.2 Protocol Description

#### Input Protocol
1. Assert `reset` for 1 cycle before each new hash computation
2. Present data on `in` with `in_ready`=1
3. If `buffer_full`=1, hold current `in` value unchanged until `buffer_full`=0
4. Data is absorbed only when `in_ready`=1 AND `buffer_full`=0
5. For the last block of the message, set `is_last`=1 and `byte_num` to the number of valid bytes

#### Input Alignment
- Input is MSB-aligned: for a single byte "A", set `in[31:24]`="A" (not `in[7:0]`)
- If the message length is a multiple of 4 bytes (input port width), provide an additional zero-length block with `is_last`=1, `byte_num`=0

#### Output Protocol
- When `out_ready`=1, the 512-bit hash result is valid on `out`
- The result remains stable until the next `reset`

#### Timing Diagram

```
       ___   ___   ___   ___   ___   ___   ___   ___   ___
clk   |   |_|   |_|   |_|   |_|   |_|   |_|   |_|   |_|   |_
      ___
reset    |___________________________________________________________
       XX | A | B | C | D | E | F | G | H | I | J | J | K | ...
in    ────┴───┴───┴───┴───┴───┴───┴───┴───┴───┴───┴───┴───┴───
          ___________________________________________
in_ready |                                           |___________
                                              ___________
buffer_full _____________________________|             |_____
                                         (hold J until
                                          buffer drains)
```

---

## 3. Functional Description

### 3.1 Algorithm

SHA3-512 uses the Keccak sponge construction:

1. **Padding**: Message M is padded to a multiple of 576 bits using multi-rate padding (append `1`, minimum `0`s, then `1`)
2. **Absorb**: For each 576-bit padded block P_i:
   - XOR P_i into the first 576 bits of the 1600-bit state
   - Apply the Keccak-f[1600] permutation
3. **Squeeze**: Output the first 512 bits of the final state

```
P = M || pad[576](|M|)
s = 0^1600
for i = 0 to |P|_576 - 1 do
    s = f(s + (P_i || 0^1024))
end for
return |s|_512
```

### 3.2 Keccak-f[1600] Permutation

The permutation operates on a 1600-bit state organized as a[5][5][64]. It consists of 24 rounds, each applying five steps:

R = iota . chi . pi . rho . theta

- **theta**: Column parity mixing
- **rho**: Lane rotation by fixed offsets
- **pi**: Lane permutation
- **chi**: Non-linear row mixing
- **iota**: Round constant addition

### 3.3 Reset Behavior
- `out_ready` → 0
- Internal state cleared
- Buffer emptied
- Ready to accept new input on the next cycle

### 3.4 Error Handling

| Condition | Behavior |
|-----------|----------|
| Data sent when buffer_full=1 | Data ignored; user must hold value |
| Reset during computation | Computation aborted, state cleared |
| No is_last ever asserted | Permutation never outputs; no out_ready |

---

## 4. Timing and Latency

| Parameter | Value |
|-----------|-------|
| Permutation latency | 24 clock cycles (1 round/cycle) |
| Buffer fill time | 18 clock cycles (576 bits / 32 bits per cycle) |
| Throughput | 2.4 Gbit/s @ 100 MHz |
| Target frequency | 100 MHz (Spartan 3) |

---

## 5. Functional Points

| FP-ID | Category | Description |
|-------|----------|-------------|
| FP-001 | Basic | Empty string hash (zero-length message) |
| FP-002 | Basic | Single-block message (< 576 bits) |
| FP-003 | Basic | Multi-block message (> 576 bits) |
| FP-004 | Basic | Message exactly 576 bits (block boundary) |
| FP-005 | Boundary | Single byte message |
| FP-006 | Boundary | Message length = multiple of 4 bytes (extra zero-length block) |
| FP-007 | Protocol | buffer_full backpressure: input held until buffer drains |
| FP-008 | Protocol | Reset between consecutive hashes |
| FP-009 | Protocol | out_ready stays high until next reset |
| FP-010 | Sequence | Multiple consecutive hash operations with reset between each |

---

## 6. References

| ID | Description |
|----|-------------|
| [1] | Keccak specifications summary: http://keccak.noekeon.org/specs_summary.html |
| [2] | NIST SHA-3 competition: http://www.nist.gov/itl/csd/sha-100212.cfm |
| [3] | The Keccak reference, version 3.0: http://keccak.noekeon.org/Keccak-reference-3.0.pdf |
| [4] | Keccak implementation overview, version 3.2: http://keccak.noekeon.org/Keccak-implementation-3.2.pdf |
