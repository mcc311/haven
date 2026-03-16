# CAN 2.0B Protocol Controller Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 1.0 |
| Date | 2026-02-27 |
| Status | Draft |
| License | LGPL (based on OpenCores CAN controller) |

---

## 1. Overview

### Purpose
A full CAN 2.0B protocol controller with an SJA1000-compatible register set, implementing both standard (11-bit ID) and extended (29-bit ID) frame formats. The core handles all CAN protocol layers: bit timing, bit stuffing, CRC, arbitration, error confinement, and acceptance filtering. The host interface uses a Wishbone 8-bit bus operating in a separate clock domain from the CAN core.

### Use Cases
- Automotive in-vehicle networking (body, powertrain, chassis)
- Industrial fieldbus communication (CANopen, DeviceNet)
- Medical device interconnect
- Sensor network communication
- Real-time embedded control systems

### Key Features
- CAN 2.0B compliant (standard 11-bit and extended 29-bit identifiers)
- SJA1000-compatible register set (BasicCAN and PeliCAN modes)
- Wishbone 8-bit bus interface (dual clock domain)
- Configurable bit timing with programmable baud rate prescaler
- Triple sampling option for noisy environments
- Acceptance filtering: single filter and dual filter modes (extended mode)
- 64-byte RX FIFO with message length tracking
- 13-byte TX buffer (frame info + ID + up to 8 data bytes)
- Full error confinement: error-active, error-passive, bus-off states
- 7 interrupt sources with individual enable bits
- Configurable clock output divider
- Self-test mode (internal loopback, no ACK required)
- Listen-only mode (silent bus monitoring)

### Block Diagram

```
                +--------------------------------------------------+
                |                  can_top                          |
                |                                                  |
  wb_clk_i  -->|  +-------------+                                 |
  wb_rst_i  -->|  | Wishbone    |   +------------------+          |
  wb_dat_i  -->|  | Clock       |-->| can_registers    |          |
  wb_adr_i  -->|  | Domain      |   | (SJA1000 compat) |          |
  wb_cyc_i  -->|  | Sync        |   +------------------+          |
  wb_stb_i  -->|  +-------------+          |                      |
  wb_we_i   -->|        |                  v                      |
  wb_dat_o  <--|        |         +------------------+            |
  wb_ack_o  <--|        |         | can_bsp          |            |
                |        |         | (bit stream proc)|           |
   clk_i    -->|  CAN   |         | +------+ +-----+ |           |
   rx_i     -->|  core   |-------->| |can_  | |can_ | |           |
   tx_o     <--|  clock  |         | |acf   | |crc  | |           |
                |  domain |         | +------+ +-----+ |           |
  bus_off_on<--|        |         | +------+         |           |
  irq_on    <--|        |         | |can_  |         |           |
  clkout_o  <--|        |         | |fifo  | (64B)   |           |
                |        |         | +------+         |           |
                |        |         +------------------+           |
                |        |                  |                      |
                |        |         +------------------+           |
                |        |         | can_btl          |           |
                |        +-------->| (bit timing      |           |
                |                  |  logic)           |           |
                |                  +------------------+           |
                +--------------------------------------------------+
```

---

## 2. Interfaces

### 2.1 Port Table

| Port Name | Direction | Width | Description | Clock Domain | Reset Value |
|-----------|-----------|-------|-------------|--------------|-------------|
| wb_clk_i | input | 1 | Wishbone bus clock | -- | -- |
| wb_rst_i | input | 1 | Active-high synchronous reset | -- | -- |
| wb_dat_i | input | 8 | Wishbone write data | wb_clk_i | -- |
| wb_dat_o | output | 8 | Wishbone read data | wb_clk_i | 8'h00 |
| wb_adr_i | input | 8 | Wishbone address (register select) | wb_clk_i | -- |
| wb_cyc_i | input | 1 | Wishbone cycle | wb_clk_i | -- |
| wb_stb_i | input | 1 | Wishbone strobe | wb_clk_i | -- |
| wb_we_i | input | 1 | Wishbone write enable | wb_clk_i | -- |
| wb_ack_o | output | 1 | Wishbone acknowledge | wb_clk_i | 1'b0 |
| clk_i | input | 1 | CAN core clock | -- | -- |
| rx_i | input | 1 | CAN bus receive (dominant=0, recessive=1) | clk_i | -- |
| tx_o | output | 1 | CAN bus transmit (dominant=0, recessive=1) | clk_i | 1'b1 |
| bus_off_on | output | 1 | Bus-off indicator (1=bus-off) | clk_i | 1'b0 |
| irq_on | output | 1 | Interrupt output (active low) | clk_i | 1'b1 |
| clkout_o | output | 1 | Programmable clock output | clk_i | clk_i/2 |

### 2.2 Protocol Description

#### Wishbone Bus Protocol
- 8-bit data bus with 8-bit address (addresses 0-31 used)
- Dual clock domain: `wb_clk_i` for host access, `clk_i` for CAN core
- The Wishbone `cs` signal (`wb_cyc_i & wb_stb_i`) is synchronized from `wb_clk_i` to `clk_i` domain through a 3-stage synchronizer with handshake
- `wb_ack_o` is generated in `wb_clk_i` domain after the synchronizer round-trip completes
- Multi-cycle access: each register read/write takes several `wb_clk_i` cycles due to clock domain crossing
- Address is latched on the rising edge of `wb_clk_i`

#### Wishbone Timing Diagram
```
wb_clk_i : _/‾\_/‾\_/‾\_/‾\_/‾\_/‾\_/‾\_/‾\_/‾\_/‾\_/‾\_/‾\_
wb_cyc_i : ____/‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾\________
wb_stb_i : ____/‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾\________
wb_we_i  : ____/‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾\________
wb_ack_o : ________________________/‾‾‾\________________________
                                    ^
                    ACK after synchronizer round-trip
```

#### CAN Bus Protocol
- Differential serial bus: dominant (logic 0) wins over recessive (logic 1)
- Wired-AND behavior enables non-destructive bitwise arbitration
- NRZ encoding with bit stuffing (after 5 consecutive same-polarity bits, a complementary stuff bit is inserted)
- CRC-15 polynomial: x^15 + x^14 + x^10 + x^8 + x^7 + x^4 + x^3 + 1 (0x4599)

#### CAN Frame Format (Standard, 11-bit ID)
```
SOF | ID[10:0] | RTR | IDE=0 | r0 | DLC[3:0] | Data[0..8 bytes] | CRC[14:0] | CRC_del | ACK | ACK_del | EOF[7] | IFS[3]
 1     11        1      1      1      4         0-64                15           1         1      1         7        3
```

#### CAN Frame Format (Extended, 29-bit ID)
```
SOF | ID[28:18] | SRR | IDE=1 | ID[17:0] | RTR | r1 | r0 | DLC[3:0] | Data[0..8 bytes] | CRC[14:0] | CRC_del | ACK | ACK_del | EOF[7] | IFS[3]
 1      11        1      1       18         1     1    1      4         0-64                15           1         1      1         7        3
```

---

## 3. Functional Description

### 3.1 Operating Modes

| Mode | Description | Configuration |
|------|-------------|---------------|
| Reset Mode | Core idle, configuration registers writable, no bus activity | Mode[0] = 1 (default after reset) |
| Operating Mode | CAN frames transmitted and received | Mode[0] = 0 |
| BasicCAN Mode | SJA1000 basic mode, simplified register layout | Clock Divider[7] = 0 |
| PeliCAN Mode | SJA1000 extended mode, full register set | Clock Divider[7] = 1 |
| Listen Only | Silent bus monitoring, no TX, no ACK, no error flags | Mode[1] = 1 (PeliCAN only) |
| Self Test | Internal loopback, no ACK required from bus | Mode[2] = 1 (PeliCAN only) |

### 3.2 State Machine

#### CAN Frame Reception FSM
```
  +----------+
  |  rx_idle |<----------------------------------------------+
  +----------+                                                |
       | SOF (dominant bit)                                   |
       v                                                      |
  +----------+                                                |
  |  rx_id1  | (11 bits of identifier)                        |
  +----------+                                                |
       |                                                      |
       v                                                      |
  +----------+                                                |
  |  rx_rtr1 | (RTR for standard, SRR for extended)           |
  +----------+                                                |
       |                                                      |
       v                                                      |
  +----------+   IDE=1    +---------+                         |
  |  rx_ide  |----------->| rx_id2  | (18 bits extended ID)   |
  +----------+            +---------+                         |
       | IDE=0                 |                              |
       |                  +---------+                         |
       |                  | rx_rtr2 | (RTR extended)           |
       |                  +---------+                         |
       |                       |                              |
       |                  +---------+                         |
       |                  |  rx_r1  | (reserved bit 1)        |
       |                  +---------+                         |
       |                       |                              |
       v                       v                              |
  +----------+                                                |
  |  rx_r0   | (reserved bit 0)                               |
  +----------+                                                |
       |                                                      |
       v                                                      |
  +----------+                                                |
  |  rx_dlc  | (4-bit data length code)                       |
  +----------+                                                |
       |  DLC>0 && !RTR                                       |
       v                                                      |
  +----------+                                                |
  |  rx_data | (0-8 bytes, limited to 8 even if DLC>8)        |
  +----------+                                                |
       |                                                      |
       v                                                      |
  +----------+                                                |
  |  rx_crc  | (15-bit CRC)                                   |
  +----------+                                                |
       |                                                      |
       v                                                      |
  +----------+                                                |
  | rx_crc_lim | (CRC delimiter, must be recessive)           |
  +----------+                                                |
       |                                                      |
       v                                                      |
  +----------+                                                |
  |  rx_ack  | (ACK slot: receiver drives dominant)           |
  +----------+                                                |
       |                                                      |
       v                                                      |
  +----------+                                                |
  | rx_ack_lim | (ACK delimiter, must be recessive)           |
  +----------+                                                |
       |                                                      |
       v                                                      |
  +----------+                                                |
  |  rx_eof  | (7 recessive bits)                             |
  +----------+                                                |
       |                                                      |
       v                                                      |
  +----------+                                                |
  | rx_inter | (3-bit intermission / interframe space)--------+
  +----------+
       |
       +--> Any error in any state --> error_frame
       +--> Dominant in IFS/EOF   --> overload_frame
```

#### Error Frame FSM
```
  +----------------+
  | error_flag     | (6 dominant bits if error-active,
  | (error_cnt1)   |  6 recessive bits if error-passive)
  +----------------+
        |
        v
  +----------------+
  | error_delimiter| (8 recessive bits)
  | (error_cnt2)   |
  +----------------+
        |
        v
  +----------------+
  | intermission   | --> back to rx_idle or rx_id1
  +----------------+
```

#### Reset Behavior
- Mode register bit 0 (reset_mode) defaults to 1 after hardware reset
- CAN core enters reset mode: no bus participation
- All timing/filter/threshold registers are writable only in reset mode
- `tx_o` driven recessive (1'b1)
- `irq_on` deasserted (1'b1, active low)
- Error counters reset to 0
- Error Warning Limit defaults to 96 (decimal)
- RX FIFO cleared
- `clkout_o` outputs clk_i/2 (default clock divider = 0)

### 3.3 Data Path

#### Transmit Path
1. Software enters operating mode (clear reset_mode bit)
2. Software writes frame info + ID + data to TX buffer registers (addresses 16-28 in PeliCAN mode, or 10-19 in BasicCAN mode)
3. Software sets TX Request (Command[0]) or Self RX Request (Command[4])
4. Core waits for bus idle, then begins arbitration
5. BSP serializes the frame: SOF, ID, control, data, CRC, ACK slot, EOF
6. Bit stuffing automatically inserts complement bits after 5 consecutive same-value bits
7. CRC-15 computed over SOF through data field and appended
8. On successful transmission, `transmit_buffer_status` set, TX interrupt generated
9. On arbitration loss, core becomes receiver for that frame

#### Receive Path
1. BTL detects SOF (dominant bit during idle/intermission)
2. BSP deserializes the frame field-by-field through the FSM
3. Bit destuffing removes stuff bits transparently
4. CRC-15 checked against received CRC field
5. If CRC matches, ACK is driven dominant (unless listen-only mode)
6. Acceptance filter checks ID against configured code/mask registers
7. If ID accepted, frame info + ID + data written to 64-byte RX FIFO
8. `receive_buffer_status` set, receive interrupt generated
9. Software reads frame from RX buffer registers, then issues Release Buffer command

#### RX FIFO Architecture
- **Data FIFO**: 64-byte circular buffer (byte-addressable)
- **Length FIFO**: 64-entry array tracking message lengths (4-bit per entry)
- **Overrun FIFO**: 64-entry array tracking per-message overrun status
- **Info counter**: 7-bit counter, tracks number of complete messages (up to 64)
- Write pointer advances as bytes are received
- Release Buffer command advances read pointer by the current message length
- FIFO overrun: if FIFO is full when a new message arrives, the overrun flag is set for that message slot

#### TX Buffer Layout (PeliCAN Extended Mode)

| Address | Standard Frame (IDE=0) | Extended Frame (IDE=1) |
|---------|----------------------|----------------------|
| 16 | Frame Info: {FF, RTR, 2'b00, DLC[3:0]} | Frame Info: {FF, RTR, 2'b00, DLC[3:0]} |
| 17 | ID[10:3] | ID[28:21] |
| 18 | {ID[2:0], RTR, 4'b0000} | ID[20:13] |
| 19 | Data byte 0 | ID[12:5] |
| 20 | Data byte 1 | {ID[4:0], 3'b000} |
| 21 | Data byte 2 | Data byte 0 |
| 22 | Data byte 3 | Data byte 1 |
| 23 | Data byte 4 | Data byte 2 |
| 24 | Data byte 5 | Data byte 3 |
| 25 | Data byte 6 | Data byte 4 |
| 26 | Data byte 7 | Data byte 5 |
| 27 | -- | Data byte 6 |
| 28 | -- | Data byte 7 |

Note: Frame Info byte bit 7 (FF): 0 = standard frame, 1 = extended frame. Bit 6 (RTR): 1 = remote request.

#### TX Buffer Layout (BasicCAN Mode)

| Address | Content |
|---------|---------|
| 10 | {ID[10:3]} |
| 11 | {ID[2:0], RTR, DLC[3:0]} |
| 12-19 | Data bytes 0-7 |

#### Bit Timing

The CAN bit time is divided into segments controlled by BTL registers:

```
|<--- 1 Bit Time --->|
+------+-------------+-------------+
| SYNC | TSEG1       | TSEG2       |
| (1tq)| (1..16 tq)  | (1..8 tq)  |
+------+-------------+-------------+
                      ^
                Sample Point
```

- **Time Quantum (tq)**: `tq = (BRP + 1) * 2 * t_clk_i` where BRP = `baud_r_presc[5:0]`
- **SYNC segment**: Fixed at 1 tq
- **TSEG1** (prop + phase1): `time_segment1[3:0] + 1` tq (1 to 16 tq)
- **TSEG2** (phase2): `time_segment2[2:0] + 1` tq (1 to 8 tq)
- **SJW** (synchronization jump width): `sync_jump_width[1:0] + 1` tq (1 to 4 tq)
- **Sample point**: At the end of TSEG1
- **Triple sampling**: When enabled (`triple_sampling` bit), majority vote of 3 samples taken at the sample point

#### Baud Rate Calculation
```
Baud Rate = f_clk_i / ((BRP + 1) * 2 * (1 + (TSEG1 + 1) + (TSEG2 + 1)))
```

Example: 1 Mbps CAN @ 16 MHz clk_i
```
BRP = 0, TSEG1 = 4, TSEG2 = 1
Baud = 16 MHz / (1 * 2 * (1 + 5 + 2)) = 16 MHz / 16 = 1 Mbps
```

### 3.4 Acceptance Filtering

#### BasicCAN Mode (extended_mode = 0)
- Single acceptance code register (ACR0) and single acceptance mask register (AMR0)
- Filters on ID[10:3] (upper 8 bits of 11-bit standard ID)
- Mask bit = 1 means "don't care" for that bit position
- Mask bit = 0 means "must match" acceptance code

#### PeliCAN Mode, Single Filter (acceptance_filter_mode = 1)
- **Standard frame**: Matches all 11 ID bits, RTR, and first 2 data bytes using ACR0-ACR3 / AMR0-AMR3
- **Extended frame**: Matches all 29 ID bits and RTR using ACR0-ACR3 / AMR0-AMR3

#### PeliCAN Mode, Dual Filter (acceptance_filter_mode = 0)
- Two independent filters, message accepted if either matches
- **Standard frame**: Filter 1 uses ACR0/ACR1/ACR3 + AMR0/AMR1/AMR3; Filter 2 uses ACR2/ACR3 + AMR2/AMR3
- **Extended frame**: Filter 1 matches ID[28:13] using ACR0/ACR1 + AMR0/AMR1; Filter 2 matches ID[28:13] using ACR2/ACR3 + AMR2/AMR3

### 3.5 Error Handling

#### Error Detection

| Error Type | Detection | Condition |
|-----------|-----------|-----------|
| Bit Error | TX bit != sampled bit | During arbitration field: only dominant-sent/recessive-read counts. During ACK: transmitter sending recessive and sampling dominant is not an error. |
| Stuff Error | 6 consecutive same-polarity bits | In the bit-stuffed portion of the frame (SOF through CRC) |
| CRC Error | Received CRC != calculated CRC | Checked at CRC delimiter |
| Form Error | Fixed-form bit has wrong value | CRC delimiter, ACK delimiter, or EOF field not recessive |
| ACK Error | No dominant ACK received | Transmitter samples recessive during ACK slot (not in self-test mode) |

#### Error Confinement State Machine

```
                        +------------------+
              Reset --> | Error Active     |
                        | tx_err_cnt < 128 |
                        | rx_err_cnt < 128 |
                        +------------------+
                               |
              tx_err_cnt >= 128 OR rx_err_cnt >= 128
                               |
                               v
                        +------------------+
                        | Error Passive    |
                        | (6 recessive     |
                        |  error flags)    |
                        +------------------+
                               |
                   tx_err_cnt >= 256
                               |
                               v
                        +------------------+
                        | Bus Off          |
                        | (no bus activity)|
                        +------------------+
                               |
               128 occurrences of 11 consecutive
               recessive bits (reset_mode toggle)
                               |
                               v
                        Back to Error Active
                        (counters reset to 0)
```

- **Error-active node**: Sends 6 dominant bits as error flag, increments error counters
- **Error-passive node**: Sends 6 recessive bits as error flag, increments error counters
- **Bus-off node**: Does not participate on bus. Recovery requires software to toggle reset_mode or detect 128 * 11 recessive bit sequences

#### Error Counter Rules (per CAN 2.0B specification)
- **TX error**: +8 on each transmit error
- **RX error**: +1 on each receive error (some exceptions: +8 for certain conditions)
- **Successful TX**: Counter decremented by 1 (if > 0)
- **Successful RX**: Counter decremented by 1 (if > 0)
- **Error Warning Limit**: Configurable (default 96). When either counter reaches this limit, error_status flag set and error warning interrupt generated.

#### Error Code Capture Register (PeliCAN mode)
- Captures the type and location of the most recent bus error
- Bits [7:6]: Error type (00=bit, 01=form, 10=stuff, 11=other)
- Bit [5]: Error direction (0=TX, 1=RX)
- Bits [4:0]: Segment where error occurred (e.g., SOF, ID, data, CRC, ACK, EOF, intermission, etc.)
- Register is locked after capture until read by software

#### Arbitration Lost Capture Register (PeliCAN mode)
- Captures the bit position where arbitration was lost (5-bit value, 0-31)
- Register is locked after capture until read by software

### 3.6 Interrupt System

| Bit | Name | Condition | Clear |
|-----|------|-----------|-------|
| [0] | Receive Interrupt | Message received and available in RX FIFO | Release Buffer command |
| [1] | Transmit Interrupt | TX buffer becomes free | Read interrupt register |
| [2] | Error Warning Interrupt | Error counter crosses warning limit, or bus-off state changes | Read interrupt register |
| [3] | Data Overrun Interrupt | RX FIFO overrun occurs | Read interrupt register |
| [4] | -- | Reserved (always 0) | -- |
| [5] | Error Passive Interrupt | Node enters or leaves error-passive state | Read interrupt register |
| [6] | Arbitration Lost Interrupt | Arbitration lost during transmission | Read interrupt register |
| [7] | Bus Error Interrupt | Bus error detected | Read interrupt register |

- **irq_on** is active low: driven low when any enabled interrupt is pending
- Reading the interrupt register clears bits [1]-[7]; receive interrupt clears on release_buffer
- In BasicCAN mode, only bits [0]-[3] are available (mapped to mode_basic interrupt enables)
- In PeliCAN mode, all 8 bits available via the Interrupt Enable register (address 4)

### 3.7 Clock Output

- Programmable clock divider on `clkout_o` output
- Divider values: clk/1 (cd=7), clk/2 (cd=0), clk/4 (cd=1), clk/6 (cd=2), clk/8 (cd=3), clk/10 (cd=4), clk/12 (cd=5), clk/14 (cd=6)
- Clock Off bit (Clock Divider[3]): when set, `clkout_o` driven high (clock disabled)

---

## 4. Register Map

### 4.1 Register Summary (PeliCAN / Extended Mode)

| Offset | Name | Access | Reset | Description |
|--------|------|--------|-------|-------------|
| 0 | Mode | R/W | 8'h01 | Mode register |
| 1 | Command | W | 8'h00 | Command register (reads as 0x00) |
| 2 | Status | R | 8'hxx | Status register |
| 3 | Interrupt | R | 8'h00 | Interrupt register (read clears) |
| 4 | Interrupt Enable | R/W | 8'h00 | Interrupt enable (PeliCAN only) |
| 5 | -- | -- | -- | Reserved |
| 6 | Bus Timing 0 | R/W* | 8'h00 | Baud rate prescaler, SJW |
| 7 | Bus Timing 1 | R/W* | 8'h00 | TSEG1, TSEG2, triple sampling |
| 8-10 | -- | -- | -- | Reserved |
| 11 | ALC | R | 8'h00 | Arbitration Lost Capture |
| 12 | ECC | R | 8'h00 | Error Code Capture |
| 13 | EWL | R/W* | 8'd96 | Error Warning Limit |
| 14 | RXERR | R/W* | 8'h00 | RX Error Counter |
| 15 | TXERR | R/W* | 8'h00 | TX Error Counter |
| 16 | ACR0 / TX/RX[0] | R/W* | 8'hxx | Acceptance Code 0 (reset_mode) / TX-RX buffer byte 0 (operating) |
| 17 | ACR1 / TX/RX[1] | R/W* | 8'hxx | Acceptance Code 1 / TX-RX buffer byte 1 |
| 18 | ACR2 / TX/RX[2] | R/W* | 8'hxx | Acceptance Code 2 / TX-RX buffer byte 2 |
| 19 | ACR3 / TX/RX[3] | R/W* | 8'hxx | Acceptance Code 3 / TX-RX buffer byte 3 |
| 20 | AMR0 / TX/RX[4] | R/W* | 8'hxx | Acceptance Mask 0 / TX-RX buffer byte 4 |
| 21 | AMR1 / TX/RX[5] | R/W* | 8'hxx | Acceptance Mask 1 / TX-RX buffer byte 5 |
| 22 | AMR2 / TX/RX[6] | R/W* | 8'hxx | Acceptance Mask 2 / TX-RX buffer byte 6 |
| 23 | AMR3 / TX/RX[7] | R/W* | 8'hxx | Acceptance Mask 3 / TX-RX buffer byte 7 |
| 24-28 | TX/RX[8..12] | R/W | 8'hxx | TX-RX buffer bytes 8-12 |
| 29 | RMC | R | 8'h00 | RX Message Counter |
| 30 | -- | -- | -- | Reserved |
| 31 | CDR | R/W | 8'h00 | Clock Divider register |

\* Writable only in reset mode. Bus Timing, Error Warning Limit, Error Counters, Acceptance Code/Mask registers require reset_mode=1 to write.

### 4.2 Register Details

#### Mode Register (Offset 0)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [7:4] | -- | R | 0 | Reserved (reads as 4'b0000 in PeliCAN) |
| [3] | AFM | R/W* | 0 | Acceptance Filter Mode (1=single, 0=dual). PeliCAN only. |
| [2] | STM | R/W* | 0 | Self Test Mode (1=enabled). PeliCAN only. |
| [1] | LOM | R/W* | 0 | Listen Only Mode (1=enabled). PeliCAN only. |
| [0] | RM | R/W | 1 | Reset Mode (1=reset, 0=operating) |

\* Bits [3:1] writable only when reset_mode=1.

#### Command Register (Offset 1)

| Bit | Name | Access | Description |
|-----|------|--------|-------------|
| [7:5] | -- | -- | Reserved |
| [4] | SRR | W | Self Reception Request (transmit and receive own message) |
| [3] | CDO | W | Clear Data Overrun (clears overrun status flag) |
| [2] | RRB | W | Release Receive Buffer (advances RX FIFO read pointer) |
| [1] | AT | W | Abort Transmission (cancels pending TX, or single-shot if combined with TX request) |
| [0] | TR | W | Transmission Request (initiate frame transmission) |

Note: Writing Command[1]=1 simultaneously with Command[0]=1 or Command[4]=1 enables single-shot transmission (no automatic retransmission on error or arbitration loss).

#### Status Register (Offset 2)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [7] | BS | R | 0 | Bus Status (1=bus-off) |
| [6] | ES | R | 0 | Error Status (1=at least one error counter >= warning limit) |
| [5] | TS | R | 0 | Transmit Status (1=transmitting) |
| [4] | RS | R | 0 | Receive Status (1=receiving) |
| [3] | TCS | R | 1 | Transmission Complete Status (1=last TX completed or aborted) |
| [2] | TBS | R | 1 | Transmit Buffer Status (1=TX buffer available for writing) |
| [1] | DOS | R | 0 | Data Overrun Status (1=FIFO overrun occurred) |
| [0] | RBS | R | 0 | Receive Buffer Status (1=message available in RX FIFO) |

#### Interrupt Register (Offset 3)

| Bit | Name | Access | Description |
|-----|------|--------|-------------|
| [7] | BEI | R | Bus Error Interrupt |
| [6] | ALI | R | Arbitration Lost Interrupt |
| [5] | EPI | R | Error Passive Interrupt |
| [4] | -- | R | Reserved (0) |
| [3] | DOI | R | Data Overrun Interrupt |
| [2] | EI | R | Error Warning Interrupt |
| [1] | TI | R | Transmit Interrupt |
| [0] | RI | R | Receive Interrupt |

Reading this register clears all interrupt flags except RI (cleared by Release Buffer command).

#### Interrupt Enable Register (Offset 4, PeliCAN only)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [7] | BEIE | R/W | 0 | Bus Error Interrupt Enable |
| [6] | ALIE | R/W | 0 | Arbitration Lost Interrupt Enable |
| [5] | EPIE | R/W | 0 | Error Passive Interrupt Enable |
| [4] | -- | R/W | 0 | Reserved |
| [3] | DOIE | R/W | 0 | Data Overrun Interrupt Enable |
| [2] | EIE | R/W | 0 | Error Warning Interrupt Enable |
| [1] | TIE | R/W | 0 | Transmit Interrupt Enable |
| [0] | RIE | R/W | 0 | Receive Interrupt Enable |

#### Bus Timing 0 Register (Offset 6, writable in reset mode only)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [7:6] | SJW | R/W* | 00 | Synchronization Jump Width (value + 1 = 1..4 tq) |
| [5:0] | BRP | R/W* | 000000 | Baud Rate Prescaler (tq = (BRP+1)*2*t_clk) |

#### Bus Timing 1 Register (Offset 7, writable in reset mode only)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [7] | SAM | R/W* | 0 | Triple Sampling (1=3 samples, 0=1 sample) |
| [6:4] | TSEG2 | R/W* | 000 | Time Segment 2 (value + 1 = 1..8 tq) |
| [3:0] | TSEG1 | R/W* | 0000 | Time Segment 1 (value + 1 = 1..16 tq) |

#### Arbitration Lost Capture Register (Offset 11, PeliCAN only)

| Bit | Name | Access | Description |
|-----|------|--------|-------------|
| [7:5] | -- | R | Reserved (0) |
| [4:0] | ALC | R | Bit position where arbitration was lost (0-31) |

Read clears and re-enables capture.

#### Error Code Capture Register (Offset 12, PeliCAN only)

| Bit | Name | Access | Description |
|-----|------|--------|-------------|
| [7:6] | ERRC | R | Error Code: 00=bit, 01=form, 10=stuff, 11=other |
| [5] | DIR | R | Direction: 0=TX, 1=RX |
| [4:0] | SEG | R | Segment code (bus field where error occurred) |

Read clears and re-enables capture.

#### Error Warning Limit Register (Offset 13, PeliCAN only, writable in reset mode)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [7:0] | EWL | R/W* | 8'd96 | Error warning limit threshold |

#### RX/TX Error Counter Registers (Offsets 14-15, PeliCAN only)

| Offset | Name | Access | Reset | Description |
|--------|------|--------|-------|-------------|
| 14 | RXERR | R/W* | 8'h00 | RX error counter (writable in reset mode) |
| 15 | TXERR | R/W* | 8'h00 | TX error counter (writable in reset mode) |

#### RX Message Counter Register (Offset 29, PeliCAN only)

| Bit | Name | Access | Description |
|-----|------|--------|-------------|
| [7] | -- | R | Reserved (0) |
| [6:0] | RMC | R | Number of messages available in RX FIFO (0-64) |

#### Clock Divider Register (Offset 31)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [7] | CANMode | R/W* | 0 | CAN Mode (0=BasicCAN, 1=PeliCAN). Writable in reset mode only. |
| [6:4] | -- | R | 0 | Reserved |
| [3] | CLKOFF | R/W* | 0 | Clock Off (1=clkout disabled, driven high). Writable in reset mode only. |
| [2:0] | CD | R/W | 000 | Clock Divider value (see table below) |

#### Clock Divider Table

| CD[2:0] | Output |
|---------|--------|
| 000 | clk_i / 2 |
| 001 | clk_i / 4 |
| 010 | clk_i / 6 |
| 011 | clk_i / 8 |
| 100 | clk_i / 10 |
| 101 | clk_i / 12 |
| 110 | clk_i / 14 |
| 111 | clk_i / 1 (pass-through) |

---

## 5. Timing and Latency

| Operation | Latency | Conditions |
|-----------|---------|------------|
| Register write (Wishbone) | ~6 wb_clk_i cycles | Due to CDC synchronizer round-trip |
| Register read (Wishbone) | ~6 wb_clk_i cycles | Due to CDC synchronizer round-trip |
| TX request to SOF | 3+ bit times | Bus idle detection (intermission) |
| Standard frame (0 bytes) | 47 bit times | Including stuff bits overhead (worst case ~57) |
| Standard frame (8 bytes) | 111 bit times | Including stuff bits overhead (worst case ~135) |
| Extended frame (0 bytes) | 67 bit times | Including stuff bits overhead (worst case ~81) |
| Extended frame (8 bytes) | 131 bit times | Including stuff bits overhead (worst case ~159) |
| Error recovery (active) | ~17 bit times | 6 flag + 8 delimiter + 3 intermission |
| Bus-off recovery | 128 * 11 bit times | 1408 recessive bit times minimum |
| rx_i synchronization | 2 clk_i cycles | Double flip-flop synchronizer |

---

## 6. Functional Points

### 6.1 Functional Point Table

| FP-ID | Category | Description | Verification Method |
|-------|----------|-------------|---------------------|
| FP-001 | Basic TX | Transmit standard frame (11-bit ID, 0 data bytes) | Directed |
| FP-002 | Basic TX | Transmit standard frame (11-bit ID, 8 data bytes) | Directed |
| FP-003 | Basic TX | Transmit extended frame (29-bit ID, 0 data bytes) | Directed |
| FP-004 | Basic TX | Transmit extended frame (29-bit ID, 8 data bytes) | Directed |
| FP-005 | Basic TX | Transmit remote request frame (standard) | Directed |
| FP-006 | Basic TX | Transmit remote request frame (extended) | Directed |
| FP-007 | Basic RX | Receive standard frame (11-bit ID, 0 data bytes) | Directed |
| FP-008 | Basic RX | Receive standard frame (11-bit ID, 8 data bytes) | Directed |
| FP-009 | Basic RX | Receive extended frame (29-bit ID, 0 data bytes) | Directed |
| FP-010 | Basic RX | Receive extended frame (29-bit ID, 8 data bytes) | Directed |
| FP-011 | Basic RX | Receive remote request frame (standard) | Directed |
| FP-012 | Basic RX | Receive remote request frame (extended) | Directed |
| FP-013 | Register | Read/write all PeliCAN mode registers in reset mode | Directed |
| FP-014 | Register | Verify registers read-only in operating mode (Bus Timing, ACR, AMR, EWL, RXERR, TXERR) | Directed |
| FP-015 | Register | Verify command register self-clearing behavior | Directed |
| FP-016 | Register | Status register reflects correct bus state | Directed |
| FP-017 | Config | Configure baud rate via Bus Timing 0/1 registers | Directed |
| FP-018 | Config | Enable/disable triple sampling (SAM bit) | Directed |
| FP-019 | Config | BasicCAN mode operation (extended_mode=0) | Directed |
| FP-020 | Config | PeliCAN mode operation (extended_mode=1) | Directed |
| FP-021 | Config | Clock divider: all 8 CD values | Directed |
| FP-022 | Config | Clock Off: clkout_o held high when CLKOFF=1 | Directed |
| FP-023 | Filter | BasicCAN acceptance filter (8-bit code/mask on ID[10:3]) | Directed |
| FP-024 | Filter | PeliCAN single filter, standard frame (full ID + RTR + data bytes) | Directed |
| FP-025 | Filter | PeliCAN single filter, extended frame (full 29-bit ID + RTR) | Directed |
| FP-026 | Filter | PeliCAN dual filter, standard frame (two independent filters) | Directed |
| FP-027 | Filter | PeliCAN dual filter, extended frame (two independent filters) | Directed |
| FP-028 | Filter | Acceptance mask all-ones (accept all messages) | Directed |
| FP-029 | Filter | Acceptance mask all-zeros (exact match only) | Directed |
| FP-030 | Filter | Rejected message does not enter RX FIFO | Directed |
| FP-031 | FIFO | RX FIFO single message store and retrieve | Directed |
| FP-032 | FIFO | RX FIFO fill to capacity (64 bytes / multiple messages) | Directed |
| FP-033 | FIFO | RX FIFO overrun detection (overrun_status set) | Directed |
| FP-034 | FIFO | Release Buffer command advances read pointer correctly | Directed |
| FP-035 | FIFO | RX Message Counter increments/decrements correctly | Directed |
| FP-036 | FIFO | RX FIFO empty after reset or entering reset mode | Directed |
| FP-037 | Error | Bit error detection during TX | Directed |
| FP-038 | Error | Stuff error detection (6 consecutive same bits) | Directed |
| FP-039 | Error | CRC error detection (bad CRC in received frame) | Directed |
| FP-040 | Error | Form error detection (bad delimiter or EOF) | Directed |
| FP-041 | Error | ACK error detection (no ACK in normal mode) | Directed |
| FP-042 | Error | Error-active node sends 6 dominant error flag bits | Directed |
| FP-043 | Error | Error-passive node sends 6 recessive error flag bits | Directed |
| FP-044 | Error | TX error counter increments by 8 on TX error | Directed |
| FP-045 | Error | RX error counter increments on RX error | Directed |
| FP-046 | Error | Successful TX decrements TX error counter | Directed |
| FP-047 | Error | Successful RX decrements RX error counter | Directed |
| FP-048 | Error | Error Warning Limit triggers error_status flag and interrupt | Directed |
| FP-049 | Error | Transition to error-passive state (counter >= 128) | Directed |
| FP-050 | Error | Transition to bus-off state (TX counter >= 256) | Directed |
| FP-051 | Error | Bus-off recovery (128 * 11 recessive bits) | Directed |
| FP-052 | Error | bus_off_on output reflects bus-off state | Directed |
| FP-053 | Error | Error Code Capture register captures error type and segment | Directed |
| FP-054 | Error | Arbitration Lost Capture register captures bit position | Directed |
| FP-055 | Error | Configurable Error Warning Limit (non-default value) | Directed |
| FP-056 | Interrupt | Receive interrupt on message arrival | Directed |
| FP-057 | Interrupt | Transmit interrupt on TX buffer free | Directed |
| FP-058 | Interrupt | Error Warning interrupt on counter threshold | Directed |
| FP-059 | Interrupt | Data Overrun interrupt on FIFO overrun | Directed |
| FP-060 | Interrupt | Error Passive interrupt on state change | Directed |
| FP-061 | Interrupt | Arbitration Lost interrupt | Directed |
| FP-062 | Interrupt | Bus Error interrupt | Directed |
| FP-063 | Interrupt | Interrupt enable/disable for each source | Directed |
| FP-064 | Interrupt | irq_on clears after reading interrupt register | Directed |
| FP-065 | Mode | Self-test mode: transmit and receive own frame, no ACK needed | Directed |
| FP-066 | Mode | Listen-only mode: no TX, no ACK, no error flags | Directed |
| FP-067 | Mode | Self RX request (Command[4]): loopback transmission | Directed |
| FP-068 | Mode | Abort TX command cancels pending transmission | Directed |
| FP-069 | Mode | Single-shot transmission (no retransmission on error) | Directed |
| FP-070 | Mode | Clear Data Overrun command clears overrun_status | Directed |
| FP-071 | Protocol | Bit stuffing: stuff bit inserted after 5 same bits | Directed |
| FP-072 | Protocol | Bit destuffing: stuff bits removed transparently | Directed |
| FP-073 | Protocol | CRC-15 generation matches polynomial 0x4599 | Directed |
| FP-074 | Protocol | Arbitration: lower ID wins (dominant bits win) | Directed |
| FP-075 | Protocol | Arbitration lost: transmitter becomes receiver | Directed |
| FP-076 | Protocol | Overload frame generation (dominant during IFS) | Directed |
| FP-077 | Protocol | DLC > 8 treated as DLC = 8 (data limited to 8 bytes) | Directed |
| FP-078 | Boundary | TX data = all zeros (8 bytes of 0x00) | Directed |
| FP-079 | Boundary | TX data = all ones (8 bytes of 0xFF) | Directed |
| FP-080 | Boundary | Minimum baud rate (BRP=63, max TSEG1/TSEG2) | Directed |
| FP-081 | Boundary | Maximum baud rate (BRP=0, min TSEG1/TSEG2) | Directed |
| FP-082 | Boundary | Standard ID = 0x000 (all zeros) | Directed |
| FP-083 | Boundary | Standard ID = 0x7FF (all ones) | Directed |
| FP-084 | Boundary | Extended ID = 0x00000000 (all zeros) | Directed |
| FP-085 | Boundary | Extended ID = 0x1FFFFFFF (all ones) | Directed |
| FP-086 | Random | Random frames (ID, DLC, data, mode) 1000 frames | Constrained random |
| FP-087 | Reset | All registers to default after hardware reset | Directed |
| FP-088 | Reset | Software reset via reset_mode toggle | Directed |
| FP-089 | Reset | Reset during frame transmission aborts cleanly | Directed |
| FP-090 | Stress | 10000 continuous frame TX/RX | Stress |
| FP-091 | CDC | Wishbone access with different wb_clk/clk ratios (1:1, 2:1, 3:1) | Directed |
| FP-092 | Timing | Baud rate accuracy across all BRP/TSEG combinations | Directed |

### 6.2 Coverage Mapping

```systemverilog
covergroup cg_can @(posedge clk_i);
  // Frame format coverage
  cp_frame_format: coverpoint frame_format {
    bins standard = {1'b0};
    bins extended = {1'b1};
  }

  cp_rtr: coverpoint rtr_bit {
    bins data_frame = {1'b0};
    bins remote_frame = {1'b1};
  }

  cx_frame_type: cross cp_frame_format, cp_rtr;  // All 4 frame types

  // Data length code coverage
  cp_dlc: coverpoint dlc[3:0] {
    bins dlc_0 = {4'd0};
    bins dlc_1 = {4'd1};
    bins dlc_2 = {4'd2};
    bins dlc_3 = {4'd3};
    bins dlc_4 = {4'd4};
    bins dlc_5 = {4'd5};
    bins dlc_6 = {4'd6};
    bins dlc_7 = {4'd7};
    bins dlc_8 = {4'd8};
    bins dlc_over8 = {[4'd9:4'd15]};
  }

  // Operating mode coverage
  cp_mode: coverpoint {extended_mode, listen_only, self_test} {
    bins basic_normal    = {3'b000};
    bins pelican_normal  = {3'b100};
    bins pelican_listen  = {3'b110};
    bins pelican_selftest = {3'b101};
  }

  // Acceptance filter mode
  cp_filter_mode: coverpoint {extended_mode, acceptance_filter_mode} {
    bins basic_filter  = {2'b00};
    bins dual_filter   = {2'b10};
    bins single_filter = {2'b11};
  }

  // Error counter ranges
  cp_tx_err_cnt: coverpoint tx_err_cnt[7:0] {
    bins zero = {8'd0};
    bins low = {[8'd1:8'd95]};
    bins warning = {[8'd96:8'd127]};
    bins passive = {[8'd128:8'd255]};
  }

  cp_rx_err_cnt: coverpoint rx_err_cnt[7:0] {
    bins zero = {8'd0};
    bins low = {[8'd1:8'd95]};
    bins warning = {[8'd96:8'd127]};
    bins passive = {[8'd128:8'd255]};
  }

  // Error confinement state
  cp_error_state: coverpoint {node_bus_off, node_error_passive} {
    bins error_active  = {2'b00};
    bins error_passive = {2'b01};
    bins bus_off       = {2'b10};
  }

  // Error type coverage
  cp_error_type: coverpoint error_capture_code[7:6] {
    bins bit_error   = {2'b00};
    bins form_error  = {2'b01};
    bins stuff_error = {2'b10};
    bins other_error = {2'b11};
  }

  // Interrupt coverage
  cp_interrupts: coverpoint irq_reg[7:0] iff (|irq_reg) {
    bins receive_irq     = {8'h01};
    bins transmit_irq    = {8'h02};
    bins error_warn_irq  = {8'h04};
    bins data_overrun_irq = {8'h08};
    bins err_passive_irq = {8'h20};
    bins arb_lost_irq    = {8'h40};
    bins bus_error_irq   = {8'h80};
    bins multi = default;
  }

  // Bus Timing coverage
  cp_brp: coverpoint baud_r_presc[5:0] {
    bins min = {6'd0};
    bins mid = {[6'd1:6'd62]};
    bins max = {6'd63};
  }

  cp_tseg1: coverpoint time_segment1[3:0] {
    bins min = {4'd0};
    bins mid = {[4'd1:4'd14]};
    bins max = {4'd15};
  }

  cp_tseg2: coverpoint time_segment2[2:0] {
    bins min = {3'd0};
    bins mid = {[3'd1:3'd6]};
    bins max = {3'd7};
  }

  cp_triple_sampling: coverpoint triple_sampling {
    bins single = {1'b0};
    bins triple = {1'b1};
  }

  // FIFO status
  cp_fifo_status: coverpoint {info_empty, overrun_status} {
    bins empty = {2'b10};
    bins has_messages = {2'b00};
    bins overrun = {2'b01};
  }

  // Clock divider
  cp_clock_div: coverpoint clock_divider[2:0] {
    bins div[] = {[3'd0:3'd7]};
  }

  // Data corners
  cp_tx_data: coverpoint tx_data iff (tx_valid) {
    bins zero = {8'h00};
    bins ones = {8'hFF};
    bins other = default;
  }

  // Standard ID corners
  cp_std_id: coverpoint id[10:0] iff (!ide) {
    bins all_zero = {11'h000};
    bins all_one  = {11'h7FF};
    bins other = default;
  }
endgroup
```

---

## 7. Verification Hooks

### 7.1 Test Layers

| Layer | Description | Pass Criteria |
|-------|-------------|---------------|
| Smoke | Single TX standard frame, loopback RX | Transmitted data matches received data |
| Functional | All FP-001 to FP-092 | 100% functional point pass |
| Random | 10,000 random frames (ID, DLC, data, format) | All data matches, no unexpected errors |
| Stress | 100,000 continuous frames with error injection | Correct error recovery, no FIFO corruption |

### 7.2 Reference Model

```systemverilog
class can_ref_model;
  // Configuration
  bit extended_mode;
  bit listen_only;
  bit self_test;
  bit [5:0] brp;
  bit [3:0] tseg1;
  bit [2:0] tseg2;
  bit [1:0] sjw;
  bit triple_sampling;
  bit [7:0] ewl;

  // Error counters
  int tx_err_cnt;
  int rx_err_cnt;

  // CRC-15 computation
  function automatic bit [14:0] compute_crc(bit data[], int len);
    bit [14:0] crc = 15'h0;
    for (int i = 0; i < len; i++) begin
      bit crc_next = data[i] ^ crc[14];
      crc = {crc[13:0], 1'b0};
      if (crc_next) crc = crc ^ 15'h4599;
    end
    return crc;
  endfunction

  // Bit time calculation (in clk_i cycles)
  function automatic int bit_time();
    return (brp + 1) * 2 * (1 + tseg1 + 1 + tseg2 + 1);
  endfunction

  // Error confinement state
  function automatic string error_state();
    if (tx_err_cnt >= 256) return "bus_off";
    if (tx_err_cnt >= 128 || rx_err_cnt >= 128) return "error_passive";
    return "error_active";
  endfunction

  // Frame length (bits, not including stuff bits)
  function automatic int frame_bits(bit ide, bit rtr, int dlc);
    int bits = 1;  // SOF
    if (!ide) begin
      bits += 11 + 1 + 1 + 1;  // ID + RTR + IDE + r0
    end else begin
      bits += 11 + 1 + 1 + 18 + 1 + 1 + 1;  // ID1 + SRR + IDE + ID2 + RTR + r1 + r0
    end
    bits += 4;  // DLC
    if (!rtr) bits += (dlc > 8 ? 8 : dlc) * 8;  // Data
    bits += 15 + 1 + 1 + 1 + 7 + 3;  // CRC + CRC_del + ACK + ACK_del + EOF + IFS
    return bits;
  endfunction
endclass
```

### 7.3 Assertions

```systemverilog
// Bus idle: tx_o is recessive when not transmitting
property p_tx_idle;
  @(posedge clk_i) (!transmitting && !error_frame && !overload_frame) |-> tx_o;
endproperty
assert property (p_tx_idle);

// Wishbone acknowledge eventually follows request
property p_wb_ack;
  @(posedge wb_clk_i) (wb_cyc_i && wb_stb_i) |-> ##[1:20] wb_ack_o;
endproperty
assert property (p_wb_ack);

// Error counters never negative (unsigned)
property p_err_cnt_positive;
  @(posedge clk_i) (tx_err_cnt >= 0) && (rx_err_cnt >= 0);
endproperty
assert property (p_err_cnt_positive);

// Bus-off when TX error counter >= 256
property p_bus_off;
  @(posedge clk_i) (tx_err_cnt >= 256) |-> node_bus_off;
endproperty
assert property (p_bus_off);

// Reset mode after hardware reset
property p_reset_mode;
  @(posedge clk_i) $rose(rst) |=> reset_mode;
endproperty
assert property (p_reset_mode);

// EOF is 7 recessive bits (when not transmitter, form error on first 6)
property p_eof_recessive;
  @(posedge clk_i) rx_eof |-> (sampled_bit == 1'b1) || go_error_frame;
endproperty

// CRC delimiter must be recessive
property p_crc_delim;
  @(posedge clk_i) rx_crc_lim && sample_point |-> sampled_bit || go_error_frame;
endproperty

// irq_on is active low
property p_irq_active_low;
  @(posedge clk_i) (|irq_reg && |irq_en) |-> !irq_on;
endproperty

// Listen-only mode: no transmission
property p_listen_only;
  @(posedge clk_i) listen_only_mode |-> !transmitting;
endproperty
assert property (p_listen_only);

// RX FIFO count <= 64
property p_fifo_count;
  @(posedge clk_i) (info_cnt <= 64) && (fifo_cnt <= 64);
endproperty
assert property (p_fifo_count);
```

---

## 8. Constraints and Non-Goals

### 8.1 Design Constraints
- Dual clock domain: `wb_clk_i` (bus) and `clk_i` (CAN core) -- must handle CDC
- Wishbone interface only (CAN_WISHBONE_IF defined); 8051 interface not used
- 64-byte RX FIFO (fixed depth)
- 13-byte TX buffer (fixed, one frame at a time)
- Maximum 8 data bytes per frame (DLC > 8 clamped to 8)
- CAN 2.0B protocol timing constraints apply

### 8.2 Non-Goals / Out of Scope
- **CAN FD**: Not supported (only classic CAN 2.0A/B)
- **Multi-message TX buffer**: Only one frame can be queued for TX at a time
- **Hardware slave select**: Not applicable (CAN is multi-master by design)
- **Overload request from software**: Commented out in RTL, `overload_request` hardwired to 0
- **BIST interface**: Not enabled (CAN_BIST not defined)
- **DMA interface**: Not implemented
- **8051 parallel interface**: Only Wishbone interface is compiled
- **CAN transceiver integration**: tx_o and rx_i connect to external PHY

---

## 9. References

| ID | Description | URL/Citation |
|----|-------------|--------------|
| [1] | OpenCores CAN Controller | https://opencores.org/projects/can |
| [2] | CAN 2.0B Specification (Bosch) | Robert Bosch GmbH, "CAN Specification Version 2.0", 1991 |
| [3] | SJA1000 Data Sheet (NXP/Philips) | https://www.nxp.com/docs/en/data-sheet/SJA1000.pdf |
| [4] | Wishbone B3 Specification | https://cdn.opencores.org/downloads/wbspec_b3.pdf |
| [5] | CAN Protocol (Wikipedia) | https://en.wikipedia.org/wiki/CAN_bus |
