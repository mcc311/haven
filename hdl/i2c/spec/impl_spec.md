# I2C Master Controller Implementation Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 1.12 |
| Date | 2009-01-20 |
| Design Spec Reference | spec.md |
| Verification Spec Reference | vspec.md |

---

## 1. Implementation Overview

### 1.1 Purpose

This document specifies the microarchitecture for the WISHBONE Rev.B2 compliant
I2C master controller. The design uses a three-layer hierarchy: register interface,
byte-level protocol sequencing, and bit-level bus control.

### 1.2 Scope

| Aspect | Description |
|--------|-------------|
| Target Technology | FPGA (Xilinx Spartan 2, Virtex-E, Altera FLEX10K) |
| Target Frequency | 82-118 MHz depending on FPGA |
| Area | 229-294 LUTs/LCs |
| I2C Modes | 100 KHz (normal), 400 KHz (fast) |

### 1.3 Key Design Decisions

| Decision | Rationale |
|----------|-----------|
| 3-layer hierarchy | Separates register interface, byte sequencing, and bus timing |
| One-hot state machines | Efficient for FPGA synthesis, fast decode |
| Open-drain bus model | scl_o/sda_o always 0; output enable controls tristate |
| 2-stage + 3-sample input filter | Metastability protection and glitch rejection on SCL/SDA |
| 16-bit prescaler | Supports wide frequency range (prescale = wb_clk / (5 * SCL) - 1) |
| Registered WISHBONE outputs | 2-cycle access: `wb_ack_o <= wb_cyc_i & wb_stb_i & ~wb_ack_o` |

---

## 2. Microarchitecture

### 2.1 Module Hierarchy

| Module | Parent | Description | Type |
|--------|--------|-------------|------|
| i2c_master_top | -- | WISHBONE register interface, command/status management | Sequential |
| i2c_master_byte_ctrl | i2c_master_top | Byte-level protocol: 8-bit shift register, state machine | Sequential |
| i2c_master_bit_ctrl | i2c_master_byte_ctrl | Bus control: SCL/SDA generation, filtering, arbitration | Sequential |
| i2c_master_defines | (header) | Command constants (`I2C_CMD_*`) | Defines |
| timescale | (header) | Simulation timescale (1ns/10ps) | Defines |

### 2.2 Top-Level (i2c_master_top)

```
  WISHBONE Bus                     i2c_master_top
  ┌─────────┐    ┌──────────────────────────────────────────────┐
  │ wb_clk  │───>│  ┌────────┐   ┌──────────────────────────┐  │
  │ wb_rst  │───>│  │ PRER   │   │  i2c_master_byte_ctrl    │  │
  │ arst    │───>│  │ CTR    │   │  ┌────────────────────┐  │  │
  │ wb_adr  │───>│  │ TXR    │──>│  │i2c_master_bit_ctrl │  │──>── scl_pad_o
  │ wb_dat_i│───>│  │ CR     │   │  │                    │  │──>── scl_padoen_o
  │ wb_dat_o│<──│  │ SR     │<──│  │ 18-state FSM       │  │──>── sda_pad_o
  │ wb_we   │───>│  │ RXR    │   │  │ filter + arb       │  │──>── sda_padoen_o
  │ wb_stb  │───>│  └────────┘   │  └────────────────────┘  │<─── scl_pad_i
  │ wb_cyc  │───>│               └──────────────────────────┘  │<─── sda_pad_i
  │ wb_ack  │<──│                                              │
  │ wb_inta │<──│                                              │
  └─────────┘    └──────────────────────────────────────────────┘
```

Responsibilities:
- Register decode and read/write multiplexing
- Command register auto-clear on `done` or arbitration lost
- Status register assembly: `sr = {rxack, i2c_busy, al, 3'b0, tip, irq_flag}`
- Interrupt generation: `wb_inta_o = irq_flag & ien`
- Internal reset: `rst_i = arst_i ^ ARST_LVL` (configurable async reset polarity)

### 2.3 Byte Controller (i2c_master_byte_ctrl)

```
  from top:                        byte controller
  start,stop,read,write ──>┌──────────────────────────────┐
  ack_in, din[7:0]     ──>│  5-state FSM (one-hot)       │
                            │  IDLE → START → READ/WRITE  │
  cmd_ack, ack_out     <──│       → ACK → STOP → IDLE   │
  dout[7:0]            <──│                              │
                            │  8-bit shift register        │
                            │  3-bit down counter          │
                            │                              │──> core_cmd[3:0]
                            │                              │──> core_txd
                            │                              │<── core_ack
                            │                              │<── core_rxd
                            └──────────────────────────────┘
```

- **Shift register**: Loads `din[7:0]` when `ld`=1; shifts in `core_rxd` from bit controller when `shift`=1
- **Bit counter**: Loads 7 on `ld`; decrements on `shift`; `cnt_done` when counter reaches 0
- **FSM states** (5-bit one-hot):
  - `ST_IDLE` (00000): Wait for go signal (`read | write | stop`)
  - `ST_START` (00001): Issue START command to bit controller
  - `ST_WRITE` (00100): Transmit 8 bits MSB-first via bit controller
  - `ST_READ` (00010): Receive 8 bits via bit controller
  - `ST_ACK` (01000): Send/receive ACK bit; then STOP or return to IDLE
  - `ST_STOP` (10000): Issue STOP command; return to IDLE

### 2.4 Bit Controller (i2c_master_bit_ctrl)

The lowest layer translates byte-controller commands into physical SCL/SDA transitions.

```
  core_cmd[3:0] ──> ┌──────────────────────────────────────────┐
  core_txd      ──> │  18-state one-hot FSM                    │
  core_ack      <── │                                          │
  core_rxd      <── │  ┌──────────┐  ┌──────────┐  ┌────────┐│
                     │  │ prescaler│  │ filter   │  │ arb    ││──> scl_oen
                     │  │ 16-bit   │  │ 2-stage  │  │ detect ││──> sda_oen
                     │  │ counter  │  │ + 3-vote │  │        ││<── scl_i
                     │  └──────────┘  └──────────┘  └────────┘│<── sda_i
                     └──────────────────────────────────────────┘
```

**FSM states** (18-bit one-hot): Each I2C operation uses 4-5 phases:

| Operation | States | SCL/SDA Sequence |
|-----------|--------|------------------|
| START | start_a → start_e (5 states) | SDA↑, SCL↑, SDA↓, hold, SCL↓ |
| STOP | stop_a → stop_d (4 states) | SCL↓ SDA↓, SCL↑, hold, SDA↑ |
| WRITE | wr_a → wr_d (4 states) | SCL↓ SDA=data, SCL↑, check SDA, SCL↓ |
| READ | rd_a → rd_d (4 states) | SCL↓ SDA=z, SCL↑, sample SDA, SCL↓ |

Each state transition occurs on `clk_en` (one prescale period apart), giving 5 prescale
periods per I2C bit time.

**Input filtering**:
1. Two-stage synchronizer (`cSCL`/`cSDA`) for metastability protection
2. Three-sample majority vote (`fSCL`/`fSDA`): updates every `clk_cnt >> 2` cycles
3. Filtered signals (`sSCL`/`sSDA`): `majority(f[2], f[1], f[0])`

**Bus condition detection**:
- START: falling edge of `sSDA` while `sSCL` high
- STOP: rising edge of `sSDA` while `sSCL` high
- Busy: set on START, cleared on STOP
- Data sampling: `dout` captured on rising edge of filtered `sSCL`

**Arbitration**:
- Lost when: (a) SDA driven high but bus reads low (`sda_chk & ~sSDA & sda_oen`), or
  (b) unexpected STOP detected during active transfer

**Clock stretching**:
- `slave_wait`: asserted when master releases SCL but slave holds it low
- Counter freezes during `slave_wait`

**Clock synchronization**:
- `scl_sync`: another master pulls SCL low → master reloads its counter

---

## 3. Data Path Design

### 3.1 Register Write Path

```
wb_dat_i[7:0] ──> case(wb_adr_i)
                    0x00 → prer[7:0]
                    0x01 → prer[15:8]
                    0x02 → ctr[7:0]
                    0x03 → txr[7:0]
                    0x04 → cr[7:0]  (only if core_en)
```

### 3.2 Register Read Path

```
case(wb_adr_i)
  0x00 → prer[7:0]
  0x01 → prer[15:8]
  0x02 → ctr
  0x03 → rxr          (last received byte)
  0x04 → sr            (status register)
  0x05 → txr          (undocumented readback)
  0x06 → cr           (undocumented readback)
  0x07 → 0x00         (reserved)
```

### 3.3 Command Register Auto-Clear

The command register has special behavior:
- `cr[7:4]` (STA, STO, RD, WR) cleared when `done` or `i2c_al`
- `cr[2:1]` (reserved) always cleared
- `cr[0]` (IACK) always cleared after one cycle
- Write only accepted when `core_en` is set and address is 0x04

### 3.4 Status Assembly

```
sr[7]   = rxack      (latched irxack from byte controller)
sr[6]   = i2c_busy   (direct from bit controller)
sr[5]   = al         (latched: i2c_al | (al & ~sta))
sr[4:2] = 3'b000
sr[1]   = tip        (reflects rd | wr command bits)
sr[0]   = irq_flag   ((done | i2c_al | irq_flag) & ~iack)
```

---

## 4. Timing

### 4.1 I2C Bit Timing

Each I2C bit operation takes 5 prescale periods (states A/B/C/D + idle):

```
 prescale periods:  |  1  |  2  |  3  |  4  |  5  |
 SCL (write):        _____/^^^^^^^^^^^^^^\______
 SDA (write):       =X===========================X=
                     A     B            C     D    idle
```

### 4.2 WISHBONE Access Timing

```
             ___   ___   ___
 wb_clk    _|   |_|   |_|   |_
                ___
 wb_stb    ___|   |___________
                ___
 wb_cyc    ___|   |___________
                      ___
 wb_ack    __________|   |____     (registered, appears 1 cycle after stb+cyc)
```

Each access takes exactly 2 clock cycles.

---

## 5. Synthesis Results

### Synplify Pro

| FPGA | Speed | Fmax | Resources |
|------|-------|------|-----------|
| Xilinx Spartan 2 (2s15) | -5 | 82 MHz | 229 LUTs |
| Xilinx Virtex-E (XCV50E) | -8 | 118 MHz | 230 LUTs |
| Altera FLEX10K (EP10K50E) | -3 | 82 MHz | 294 LCs |
