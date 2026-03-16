# I2C Master Controller Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 0.9 |
| Date | 2003-07-03 |
| Author | Richard Herveille |
| License | BSD-like (free use with attribution) |
| Source | OpenCores (`communication_controller_i2c_controller_core`) |

---

## 1. Overview

### Purpose
A WISHBONE Rev.B2 compliant I2C master controller that provides a register-based
interface for software-driven I2C bus communication. Supports multi-master operation
with arbitration and clock synchronization.

### Use Cases
- EEPROM/sensor access in SoCs
- Multi-master I2C bus communication
- FPGA-based I2C host interfaces

### Key Features
- Philips I2C standard compatible
- Multi-master operation with arbitration lost detection
- Software programmable clock frequency via 16-bit prescaler
- Clock stretching and wait state generation
- Software programmable acknowledge bit
- Interrupt or bit-polling driven byte-by-byte transfers
- Start/Stop/Repeated Start/Acknowledge generation and detection
- Bus busy detection
- 7-bit and 10-bit addressing modes
- 100 KHz (normal) and 400 KHz (fast) modes
- WISHBONE Rev.B2 Classic interface (2-cycle access)

### Block Diagram

```
                 +-----------------------------------------------+
                 |             i2c_master_top                     |
                 |                                                |
   wb_clk_i ───>|  ┌──────────┐  ┌────────────┐  ┌───────────┐  |
   wb_rst_i ───>|  │ Prescale │  │   Byte     │  │   Bit     │  |
   arst_i ─────>|  │ Register │─>│  Command   │─>│  Command  │──>── scl_pad_o
                 |  └──────────┘  │ Controller │  │ Controller│──>── scl_padoen_o
   wb_adr_i[2:0]>|               │            │  │           │──>── sda_pad_o
   wb_dat_i[7:0]>|  ┌──────────┐ │            │  │           │──>── sda_padoen_o
   wb_dat_o[7:0]<|  │ Control  │ │            │  │           │<─── scl_pad_i
   wb_we_i ────>|  │ Register │ │  ┌───────┐  │  │           │<─── sda_pad_i
   wb_stb_i ───>|  └──────────┘ │  │DataIO │  │  └───────────┘  |
   wb_cyc_i ───>|               │  │Shift  │  │                 |
   wb_ack_o <───|  ┌──────────┐ │  │Reg    │  │                 |
   wb_inta_o <──|  │ Status   │<┘  └───────┘  │                 |
                 |  │ Register │               │                 |
                 |  └──────────┘               │                 |
                 +-----------------------------------------------+
```

---

## 2. Interfaces

### 2.1 Parameters

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| ARST_LVL | Bit | 1'b0 | Asynchronous reset active level |

### 2.2 WISHBONE Interface

| Port Name | Direction | Width | Description |
|-----------|-----------|-------|-------------|
| wb_clk_i | input | 1 | Master clock |
| wb_rst_i | input | 1 | Synchronous reset, active high |
| arst_i | input | 1 | Asynchronous reset (active level set by ARST_LVL) |
| wb_adr_i | input | 3 | Register address |
| wb_dat_i | input | 8 | Write data |
| wb_dat_o | output | 8 | Read data (registered) |
| wb_we_i | input | 1 | Write enable |
| wb_stb_i | input | 1 | Strobe / core select |
| wb_cyc_i | input | 1 | Valid bus cycle |
| wb_ack_o | output | 1 | Bus cycle acknowledge (registered) |
| wb_inta_o | output | 1 | Interrupt request (active high) |

All output signals are registered. Each WISHBONE access takes 2 clock cycles.

### 2.3 I2C Interface

| Port Name | Direction | Width | Description |
|-----------|-----------|-------|-------------|
| scl_pad_i | input | 1 | SCL line input |
| scl_pad_o | output | 1 | SCL line output (active low drive, always 1'b0) |
| scl_padoen_o | output | 1 | SCL output enable (active low: 0=drive, 1=tristate) |
| sda_pad_i | input | 1 | SDA line input |
| sda_pad_o | output | 1 | SDA line output (active low drive, always 1'b0) |
| sda_padoen_o | output | 1 | SDA output enable (active low: 0=drive, 1=tristate) |

Tri-state buffers must be added externally:
```verilog
assign scl = scl_padoen_o ? 1'bz : scl_pad_o;
assign sda = sda_padoen_o ? 1'bz : sda_pad_o;
assign scl_pad_i = scl;
assign sda_pad_i = sda;
```

---

## 3. Register Map

### 3.1 Register List

| Name | Address | Width | Access | Reset Value | Description |
|------|---------|-------|--------|-------------|-------------|
| PRERlo | 0x00 | 8 | RW | 0xFF | Clock prescale register, low byte |
| PRERhi | 0x01 | 8 | RW | 0xFF | Clock prescale register, high byte |
| CTR | 0x02 | 8 | RW | 0x00 | Control register |
| TXR | 0x03 | 8 | W | 0x00 | Transmit register |
| RXR | 0x03 | 8 | R | 0x00 | Receive register |
| CR | 0x04 | 8 | W | 0x00 | Command register |
| SR | 0x04 | 8 | R | 0x00 | Status register |

Note: TXR/RXR share address 0x03 (write=TXR, read=RXR). CR/SR share address 0x04 (write=CR, read=SR).

### 3.2 Prescale Register (PRERlo + PRERhi)

16-bit prescale value. Formula:

    prescale = (wb_clk_freq / (5 * desired_SCL_freq)) - 1

Example: wb_clk_i = 32 MHz, desired SCL = 100 KHz → prescale = 63 (0x003F)

Only modify when EN bit is cleared.

### 3.3 Control Register (CTR, addr 0x02)

| Bit | Access | Name | Description |
|-----|--------|------|-------------|
| 7 | RW | EN | Core enable. 1=enabled, 0=disabled |
| 6 | RW | IEN | Interrupt enable. 1=enabled, 0=disabled |
| 5:0 | RW | — | Reserved (write as 0) |

### 3.4 Transmit Register (TXR, addr 0x03 write)

| Bit | Access | Description |
|-----|--------|-------------|
| 7:1 | W | Next byte to transmit (or slave address bits [6:0]) |
| 0 | W | LSB of data byte, or R/W bit for address (1=read, 0=write) |

### 3.5 Receive Register (RXR, addr 0x03 read)

| Bit | Access | Description |
|-----|--------|-------------|
| 7:0 | R | Last byte received via I2C |

### 3.6 Command Register (CR, addr 0x04 write)

| Bit | Access | Name | Description |
|-----|--------|------|-------------|
| 7 | W | STA | Generate (repeated) start condition |
| 6 | W | STO | Generate stop condition |
| 5 | W | RD | Read from slave |
| 4 | W | WR | Write to slave |
| 3 | W | ACK | ACK value sent when receiver: 0=ACK, 1=NACK |
| 2:1 | W | — | Reserved |
| 0 | W | IACK | Interrupt acknowledge (clears pending interrupt) |

STA, STO, RD, WR, IACK are cleared automatically after the operation completes. They always read as 0.

### 3.7 Status Register (SR, addr 0x04 read)

| Bit | Access | Name | Description |
|-----|--------|------|-------------|
| 7 | R | RxACK | Received acknowledge from slave. 0=ACK, 1=NACK |
| 6 | R | Busy | I2C bus busy (1=after START, 0=after STOP) |
| 5 | R | AL | Arbitration lost |
| 4:2 | R | — | Reserved (read as 0) |
| 1 | R | TIP | Transfer in progress. 1=transferring, 0=complete |
| 0 | R | IF | Interrupt flag. Set when transfer complete or arbitration lost |

---

## 4. Functional Description

### 4.1 I2C Communication Sequence

A standard I2C transfer consists of:
1. **START**: SDA high-to-low while SCL high
2. **Slave address**: 7-bit address + R/W bit
3. **Data transfer**: Byte-by-byte with ACK/NACK after each byte
4. **STOP**: SDA low-to-high while SCL high

### 4.2 Writing to a Slave

1. Write slave address + W bit (0) to TXR
2. Set STA + WR bits in CR → generates START + sends address
3. Wait for TIP=0 (poll SR) or interrupt
4. Check RxACK in SR (should be 0 for ACK)
5. Write data byte to TXR, set WR bit (+ STO if last byte)
6. Wait for TIP=0, check RxACK

### 4.3 Reading from a Slave

1. Write slave address + R bit (1) to TXR
2. Set STA + WR bits in CR → generates START + sends address
3. Wait for TIP=0, check RxACK
4. Set RD bit in CR (+ ACK=0 for more bytes, or ACK=1 + STO for last byte)
5. Wait for TIP=0, read data from RXR

### 4.4 Multi-Master Arbitration

The core supports multi-master operation:
- Clock synchronization via wired-AND on SCL
- Arbitration: if SDA doesn't match driven value, arbitration is lost (AL bit set)
- On arbitration loss: command bits cleared, transfer cancelled

### 4.5 Clock Stretching

Slave devices can hold SCL low to insert wait states. The core's clock generator
detects this and waits until SCL is released.

---

## 5. Timing and Latency

| Parameter | Value |
|-----------|-------|
| WISHBONE access | 2 clock cycles per read/write |
| Prescale formula | prescale = wb_clk / (5 * SCL_freq) - 1 |
| I2C bit time | 5 prescale periods |
| Byte transfer | ~45 prescale periods (9 bits including ACK) |

### Synthesis Results (Synplify Pro)

| FPGA | Speed | Fmax | Resources |
|------|-------|------|-----------|
| Xilinx Spartan 2 (2s15) | -5 | 82 MHz | 229 LUTs |
| Xilinx Virtex-E (XCV50E) | -8 | 118 MHz | 230 LUTs |
| Altera FLEX10K (EP10K50E) | -3 | 82 MHz | 294 LCs |

---

## 6. Functional Points

| FP-ID | Category | Description |
|-------|----------|-------------|
| FP-001 | Basic | Write prescaler and read back correct value |
| FP-002 | Basic | Enable core (EN bit) and verify it responds to commands |
| FP-003 | Basic | Write single byte to slave with START+STOP |
| FP-004 | Basic | Read single byte from slave with START+STOP |
| FP-005 | Basic | Multi-byte write with auto-increment address |
| FP-006 | Basic | Multi-byte read with ACK/NACK control |
| FP-007 | Protocol | Repeated START (read after write without STOP) |
| FP-008 | Protocol | Slave NACK detection (RxACK=1) |
| FP-009 | Protocol | Invalid slave address → slave sends NACK |
| FP-010 | Timing | TIP flag: asserts during transfer, deasserts when done |
| FP-011 | Interrupt | IF flag set on transfer complete, cleared by IACK |
| FP-012 | Reset | Prescaler resets to 0xFFFF, all other registers to 0x00 |
