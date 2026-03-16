# SHA3-512 (Keccak) Implementation Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 0.1 |
| Date | 2013-01-29 |
| Design Spec Reference | spec.md |
| Verification Spec Reference | vspec.md |

---

## 1. Implementation Overview

### 1.1 Purpose

This document specifies the microarchitecture for the low-throughput SHA3-512 core,
which processes one Keccak-f[1600] round per clock cycle using combinational round logic.

### 1.2 Scope

| Aspect | Description |
|--------|-------------|
| Target Technology | FPGA (Xilinx Spartan 3) |
| Target Frequency | 100 MHz |
| Area | ~2321 slices, 4499 LUTs |
| Throughput | 2.4 Gbit/s @ 100 MHz |

### 1.3 Key Design Decisions

| Decision | Rationale |
|----------|-----------|
| 1 round per clock cycle | Balanced area/throughput for cheap FPGAs |
| 32-bit input width | Matches 24-cycle permutation: 576 bits / 24 cycles = 24 words |
| Combinational round logic | Single-cycle round; no pipeline registers between steps |
| Combinational round constants | Saves block RAM; most bits of round constant are zero |
| Byte reordering via generate | Converts internal bit ordering to standard output format |

---

## 2. Microarchitecture

### 2.1 Module Hierarchy

| Module | Parent | Description | Type |
|--------|--------|-------------|------|
| keccak | — | Top-level: connects padder to f_permutation, byte reorder output | Structural |
| padder | keccak | Assembles 32-bit inputs into 576-bit blocks, applies padding | Sequential + Combinational |
| padder1 | padder | Computes padding for a single 32-bit word | Pure Combinational |
| f_permutation | keccak | 24-round Keccak-f[1600] controller with state register | Sequential |
| round | f_permutation | One complete Keccak round (theta/rho/pi/chi/iota) | Pure Combinational |
| rconst | f_permutation | Round constant lookup | Pure Combinational |

### 2.2 Top-Level Architecture

```
                        keccak
  ┌──────────────────────────────────────────────────┐
  │                                                  │
  │  ┌──────────────┐        ┌────────────────────┐  │
  │  │   padder      │        │   f_permutation    │  │
  │  │               │        │                    │  │
  │  │  ┌─────────┐  │  576b  │  ┌──────┐ ┌──────┐│  │
──>│  │  │padder1  │  │──────>│  │round │ │rconst││  │──> out[511:0]
  │  │  └─────────┘  │        │  └──────┘ └──────┘│  │
  │  │               │        │                    │  │
  │  │ 576-bit buffer│        │ 1600-bit register  │  │
  │  └──────────────┘        └────────────────────┘  │
  │                                                  │
  └──────────────────────────────────────────────────┘
```

### 2.3 Padding Module (padder)

The padding module assembles 32-bit input words into 576-bit blocks:

```
  in[31:0] ──> padder1 ──> shifter ──> 576-bit buffer ──> out[575:0]
                              ^              │
                              │              │
                           byte_num     buffer_full
```

- Buffer fills one 32-bit word per cycle
- When buffer is full (576 bits assembled), signals `buffer_full` and outputs the block
- `padder1` handles the last-word padding logic (adding 1-bit and padding zeros)

### 2.4 Permutation Module (f_permutation)

```
  in[575:0] ──> XOR ──> MUX ──> round ──> 1600-bit register
                 ^        ^        ^              │
                 │        │        │              │
                 │    first_round  │              │
                 │              rconst            │
                 │     (24-round counter)         │
                 └────────────────────────────────┘
                                                  │
                                           out[1599:0]
```

- Uses a 23-bit one-hot shift register as round counter (not a binary counter)
- On `first_round`: MUX selects the XOR of input with initial state
- On subsequent rounds: MUX selects the round output fed back
- After 24 rounds, output is valid

### 2.5 Round Module (round)

Implements the five Keccak steps as pure combinational logic:

```
in[1599:0] ──> theta ──> rho ──> pi ──> chi ──> iota ──> out[1599:0]
                                                  ^
                                                  │
                                            rc[63:0]
```

All five steps are combinational, executed in a single clock cycle.

### 2.6 Round Constant Module (rconst)

- Input: round number (encoded as 24 one-hot states)
- Output: 64-bit round constant
- Pure combinational (OR of one-hot input bits), no block RAM
- Only non-zero bits of the round constants are encoded (bit positions 0, 1, 3, 7, 15, 31, 63)

---

## 3. Data Path Design

### 3.1 State Representation

The 1600-bit state is organized as a[5][5][64]:
- 5 sheets x 5 lanes x 64 bits per lane
- Bit mapping: bit i of state s → a[x][y][z] where x, y in Z_5, z in Z_64

### 3.2 Theta Step
- Compute column parities: C[x][z] = XOR over y of a[x][y][z]
- Compute D[x][z] = C[x-1][z] XOR C[x+1][z-1]
- Update: a[x][y][z] ^= D[x][z]

### 3.3 Rho Step
- Rotate each lane by a fixed offset
- Offsets determined by the (x,y) position per Keccak spec

### 3.4 Pi Step
- Permute lane positions: a[y][2x+3y] = a[x][y]

### 3.5 Chi Step
- Non-linear: a[x] ^= (~a[x+1]) & a[x+2]

### 3.6 Iota Step
- XOR round constant into lane a[0][0]

---

## 4. Timing and Latency

### 4.1 Cycle Budget

| Phase | Cycles | Description |
|-------|--------|-------------|
| Buffer fill | 18 | 576 bits / 32 bits per word |
| Permutation | 24 | 24 Keccak rounds, 1 round/cycle |
| Total per block | 24 | Permutation overlaps with next buffer fill |

### 4.2 Byte Reordering

The top-level `keccak` module performs byte-reversal within each 64-bit word to convert
between internal Keccak bit ordering and standard SHA3-512 byte ordering. This reordering
is applied both to the 512-bit output (8 words) and the 576-bit padder output (9 words)
before it enters `f_permutation`:

```verilog
genvar w, b;
generate
  for(w=0; w<8; w=w+1) begin : L0       // 8 x 64-bit words (512 bits)
    for(b=0; b<8; b=b+1) begin : L1     // 8 bytes per word
      assign out[w*64+b*8+7 : w*64+b*8] = out1[w*64+(7-b)*8+7 : w*64+(7-b)*8];
    end
  end
endgenerate
```

The same pattern applies to `padder_out` (9 words for 576 bits) before it is passed to
`f_permutation`.

---

## 5. Synthesis Results

### Xilinx Spartan 3 (xc3s5000-4fg900)

| Resource | Usage |
|----------|-------|
| Slices | 2,321 |
| Slice Flip Flops | 2,346 |
| 4-input LUTs | 4,499 |
| Bonded IOBs | 552 |
| GCLKs | 1 |
| Max Frequency | 117.3 MHz |
