# Ethernet MAC 10/100 Mbps Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 1.0 |
| Date | 2026-02-27 |
| Status | Draft |
| License | LGPL (based on OpenCores ethmac) |

---

## 1. Overview

### Purpose
A 10/100 Mbps Ethernet Media Access Controller (MAC) compliant with IEEE 802.3.
Provides frame transmission and reception through an MII PHY interface, with a
Wishbone slave port for host register/buffer-descriptor access and a Wishbone
master port for DMA data transfers to/from system memory.

### Use Cases
- Embedded systems requiring Ethernet connectivity
- SoC network interfaces
- FPGA-based network appliances
- Industrial Ethernet nodes
- IoT gateways

### Key Features
- 10/100 Mbps operation via MII PHY interface
- Full-duplex and half-duplex support
- Wishbone slave interface (registers + buffer descriptors)
- Wishbone master interface (DMA for TX/RX frame data)
- Up to 128 TX and 128 RX buffer descriptors
- TX: automatic preamble, CRC generation, padding, retry on collision
- RX: address filtering (unicast, multicast hash, broadcast, promiscuous)
- IEEE 802.3x PAUSE flow control
- MDIO management interface for PHY register access
- 7 interrupt sources with individual masking
- 64-bit multicast hash table

### Block Diagram

```
                +-----------------------------------------------+
                |                ethmac                          |
                |                                               |
  Wishbone    <=|  Slave IF    Registers    Buffer Descriptors  |
  Host Bus      |              (0x00-0x50)  (0x400-0x7FF)       |
                |                                               |
  Wishbone    <=|  Master IF   TX DMA       RX DMA              |
  Memory Bus    |              Engine       Engine               |
                |                                               |
  MII PHY    <=|  TX Path     RX Path      MDIO Management     |=> int_o
  Interface     |                                               |
                +-----------------------------------------------+

  Slave IF:  Host reads/writes registers and buffer descriptors
  Master IF: DMA engine fetches TX data / stores RX data from/to memory
  MII:       4-bit nibble TX/RX to external PHY, plus MDIO management
```

---

## 2. Interfaces

### 2.1 Port Table

#### Wishbone Slave Interface (Host Registers + Buffer Descriptors)

| Port Name | Direction | Width | Description | Clock Domain | Reset Value |
|-----------|-----------|-------|-------------|--------------|-------------|
| wb_clk_i | input | 1 | System clock | -- | -- |
| wb_rst_i | input | 1 | Active-high synchronous reset | -- | -- |
| wb_adr_i | input | 12 | Address (register + BD region) | wb_clk_i | -- |
| wb_dat_i | input | 32 | Write data | wb_clk_i | -- |
| wb_dat_o | output | 32 | Read data | wb_clk_i | 32'h0 |
| wb_sel_i | input | 4 | Byte select | wb_clk_i | -- |
| wb_we_i | input | 1 | Write enable | wb_clk_i | -- |
| wb_cyc_i | input | 1 | Bus cycle valid | wb_clk_i | -- |
| wb_stb_i | input | 1 | Strobe / chip select | wb_clk_i | -- |
| wb_ack_o | output | 1 | Acknowledge | wb_clk_i | 1'b0 |
| wb_err_o | output | 1 | Bus error | wb_clk_i | 1'b0 |

#### Wishbone Master Interface (DMA)

| Port Name | Direction | Width | Description | Clock Domain | Reset Value |
|-----------|-----------|-------|-------------|--------------|-------------|
| m_wb_adr_o | output | 32 | DMA address | wb_clk_i | 32'h0 |
| m_wb_dat_o | output | 32 | DMA write data (TX frame) | wb_clk_i | 32'h0 |
| m_wb_dat_i | input | 32 | DMA read data (RX frame) | wb_clk_i | -- |
| m_wb_sel_o | output | 4 | DMA byte select | wb_clk_i | 4'hF |
| m_wb_we_o | output | 1 | DMA write enable | wb_clk_i | 1'b0 |
| m_wb_cyc_o | output | 1 | DMA bus cycle | wb_clk_i | 1'b0 |
| m_wb_stb_o | output | 1 | DMA strobe | wb_clk_i | 1'b0 |
| m_wb_ack_i | input | 1 | DMA acknowledge | wb_clk_i | -- |
| m_wb_err_i | input | 1 | DMA bus error | wb_clk_i | -- |
| m_wb_cti_o | output | 3 | Cycle type identifier | wb_clk_i | 3'b000 |
| m_wb_bte_o | output | 2 | Burst type extension | wb_clk_i | 2'b00 |

#### MII PHY Interface

| Port Name | Direction | Width | Description | Clock Domain | Reset Value |
|-----------|-----------|-------|-------------|--------------|-------------|
| mtx_clk_pad_i | input | 1 | TX clock from PHY (25 MHz / 2.5 MHz) | -- | -- |
| mtxd_pad_o | output | 4 | TX data nibble | mtx_clk_pad_i | 4'h0 |
| mtxen_pad_o | output | 1 | TX enable | mtx_clk_pad_i | 1'b0 |
| mtxerr_pad_o | output | 1 | TX error | mtx_clk_pad_i | 1'b0 |
| mrx_clk_pad_i | input | 1 | RX clock from PHY (25 MHz / 2.5 MHz) | -- | -- |
| mrxd_pad_i | input | 4 | RX data nibble | mrx_clk_pad_i | -- |
| mrxdv_pad_i | input | 1 | RX data valid | mrx_clk_pad_i | -- |
| mrxerr_pad_i | input | 1 | RX error | mrx_clk_pad_i | -- |
| mcoll_pad_i | input | 1 | Collision detected | mrx_clk_pad_i | -- |
| mcrs_pad_i | input | 1 | Carrier sense | mrx_clk_pad_i | -- |

#### MDIO Management Interface

| Port Name | Direction | Width | Description | Clock Domain | Reset Value |
|-----------|-----------|-------|-------------|--------------|-------------|
| mdc_pad_o | output | 1 | MDIO clock | wb_clk_i | 1'b0 |
| md_pad_i | input | 1 | MDIO data in | wb_clk_i | -- |
| md_pad_o | output | 1 | MDIO data out | wb_clk_i | 1'b0 |
| md_padoe_o | output | 1 | MDIO output enable (active high) | wb_clk_i | 1'b0 |

#### Miscellaneous

| Port Name | Direction | Width | Description | Clock Domain | Reset Value |
|-----------|-----------|-------|-------------|--------------|-------------|
| int_o | output | 1 | Interrupt output (active high) | wb_clk_i | 1'b0 |

### 2.2 Protocol Description

#### Wishbone Slave Protocol
- Classic single-cycle read/write for register accesses (0x00-0x50)
- Classic single-cycle read/write for buffer descriptor accesses (0x400-0x7FF)
- `wb_ack_o` asserts when `wb_stb_i && wb_cyc_i` and access is valid
- `wb_err_o` asserts for invalid accesses
- 32-bit data bus, 4-bit byte select

#### Wishbone Master Protocol
- Burst transfers using `m_wb_cti_o` (cycle type) and `m_wb_bte_o` (burst type)
- Used for DMA of TX frame data (read from memory) and RX frame data (write to memory)
- Master asserts `m_wb_cyc_o` and `m_wb_stb_o`, waits for `m_wb_ack_i`

#### MII Interface
- 4-bit nibble interface to external PHY
- TX: MAC drives `mtxd_pad_o` and `mtxen_pad_o` on rising edge of `mtx_clk_pad_i`
- RX: MAC samples `mrxd_pad_i` and `mrxdv_pad_i` on rising edge of `mrx_clk_pad_i`
- 25 MHz clock for 100 Mbps, 2.5 MHz for 10 Mbps (clock provided by PHY)

#### MDIO Management Protocol
- Serial management interface to read/write PHY registers
- `mdc_pad_o` is the management clock (divided from `wb_clk_i` via MIIMODER.CLKDIV)
- Bidirectional data via `md_pad_o` / `md_pad_i` with `md_padoe_o` tristate control
- IEEE 802.3 clause 22 management frame format (preamble, start, opcode, PHY addr, reg addr, turnaround, data)

---

## 3. Functional Description

### 3.1 Operating Modes

| Mode | Description | Configuration |
|------|-------------|---------------|
| TX Disabled | No frame transmission | MODER[1] TXEN = 0 |
| TX Enabled | Transmit frames from TX BDs | MODER[1] TXEN = 1 |
| RX Disabled | No frame reception | MODER[0] RXEN = 0 |
| RX Enabled | Receive frames into RX BDs | MODER[0] RXEN = 1 |
| Full Duplex | Simultaneous TX/RX, no collision | MODER[10] FULLD = 1 |
| Half Duplex | Shared medium, collision handling | MODER[10] FULLD = 0 |
| Loopback | TX data looped back to RX | MODER[7] LOOPBCK = 1 |
| Promiscuous | Accept all frames regardless of address | MODER[5] PRO = 1 |

### 3.2 Transmit Path

#### TX State Machine
```
      +----------+
      | IDLE     |<-----------------------------+
      +----------+                              |
           | TXEN=1 && TX BD ready              |
           v                                    |
      +----------+                              |
      | PREAMBLE | (7 bytes 0x55 + 1 byte SFD)  |
      +----------+                              |
           |                                    |
           v                                    |
      +----------+                              |
      | DATA     | (DMA fetch + nibble shift)   |
      +----------+                              |
           |                                    |
           v                                    |
      +----------+                              |
      | PAD      | (if frame < 64 bytes, PAD=1) |
      +----------+                              |
           |                                    |
           v                                    |
      +----------+                              |
      | CRC      | (append 4-byte FCS, CRCEN=1) |
      +----------+                              |
           |                                    |
           v                                    |
      +----------+                              |
      | DONE     | (update BD status) ----------+
      +----------+
```

1. Software prepares TX buffer descriptor: sets pointer to frame data in memory, frame length, and READY bit.
2. MAC fetches frame data via Wishbone master DMA.
3. MAC prepends preamble (if NOPRE=0) and SFD.
4. Frame data shifted out as nibbles on `mtxd_pad_o`.
5. If frame < minimum size and PAD=1, zero-padding appended.
6. If CRCEN=1, 32-bit CRC (FCS) appended.
7. On collision (half duplex): jam signal sent, backoff, retry up to COLLCONF.MAXRET times.
8. BD status updated: READY cleared, error/status bits set.

#### TX Features
- Automatic preamble/SFD insertion (disable with NOPRE)
- Automatic CRC generation (CRCEN) or delayed CRC (DLYCRCEN)
- Automatic padding to minimum frame size (PAD)
- Collision retry with configurable backoff (half duplex)
- Huge packet support (HUGEN bypasses max length check)

### 3.3 Receive Path

#### RX State Machine
```
      +----------+
      | IDLE     |<--------------------------+
      +----------+                           |
           | RXEN=1 && mrxdv_pad_i           |
           v                                 |
      +----------+                           |
      | PREAMBLE | (detect SFD 0xD)          |
      +----------+                           |
           |                                 |
           v                                 |
      +----------+                           |
      | DATA     | (nibble assemble + DMA)   |
      +----------+                           |
           |                                 |
           v                                 |
      +----------+                           |
      | CHECK    | (CRC, length, address) ---+
      +----------+
```

1. MAC detects preamble and SFD on `mrxd_pad_i` when `mrxdv_pad_i` is asserted.
2. Frame data assembled from nibbles into bytes, stored to memory via Wishbone master DMA.
3. Address filtering applied (see Section 3.5).
4. CRC checked (if enabled).
5. BD status updated with frame length and error flags.
6. If no RX BD available (BUSY), frame is discarded and BUSY interrupt raised.

#### RX Features
- Automatic preamble/SFD stripping
- CRC checking
- Minimum/maximum length enforcement (PACKETLEN register)
- Small packet reception (RECSMALL)
- Address filtering (unicast, multicast, broadcast, promiscuous)

### 3.4 Buffer Descriptors

Buffer descriptors occupy the address range 0x400-0x7FF in the Wishbone slave address space. Each BD consists of two 32-bit words.

#### TX Buffer Descriptor Format

| Word | Bits | Name | Description |
|------|------|------|-------------|
| 0 | [15:0] | LEN | Frame length in bytes |
| 0 | [16] | RD | Ready (1 = ready for TX, cleared by MAC) |
| 0 | [17] | IRQ | Generate interrupt after transmission |
| 0 | [18] | WR | Wrap (return to first TX BD after this one) |
| 0 | [19] | PAD | Pad short frames to minimum size |
| 0 | [20] | CRC | Append CRC |
| 0 | [24] | UR | Underrun error (set by MAC) |
| 0 | [28] | RL | Retry limit reached (set by MAC) |
| 0 | [29] | LC | Late collision (set by MAC) |
| 0 | [30] | DF | Defer indication (set by MAC) |
| 0 | [31] | CS | Carrier sense lost (set by MAC) |
| 0 | [27:25] | RTRY | Retry count (set by MAC) |
| 1 | [31:0] | TXPNT | TX data pointer (memory address) |

#### RX Buffer Descriptor Format

| Word | Bits | Name | Description |
|------|------|------|-------------|
| 0 | [15:0] | LEN | Received frame length (set by MAC) |
| 0 | [16] | E | Empty (1 = available for RX, cleared by MAC) |
| 0 | [17] | IRQ | Generate interrupt after reception |
| 0 | [18] | WR | Wrap (return to first RX BD after this one) |
| 0 | [24] | OR | Overrun error (set by MAC) |
| 0 | [25] | IS | Invalid symbol (set by MAC) |
| 0 | [26] | DN | Dribble nibble (set by MAC) |
| 0 | [27] | TL | Too long (set by MAC) |
| 0 | [28] | SF | Short frame (set by MAC) |
| 0 | [29] | CRC | CRC error (set by MAC) |
| 0 | [30] | LC | Late collision (set by MAC) |
| 0 | [31] | CF | Control frame received (set by MAC) |
| 1 | [31:0] | RXPNT | RX data pointer (memory address) |

#### BD Allocation
- TX_BD_NUM register (offset 0x20) sets the number of TX buffer descriptors (0-128).
- RX buffer descriptors = 128 - TX_BD_NUM.
- TX BDs start at offset 0x400, RX BDs start immediately after TX BDs.

### 3.5 Address Filtering

Received frames are filtered based on the destination MAC address:

| Filter Mode | Condition | Configuration |
|-------------|-----------|---------------|
| Promiscuous | Accept all frames | MODER[5] PRO = 1 |
| Unicast | DA matches MAC_ADDR0/1 | Default (always active) |
| Broadcast | DA = FF:FF:FF:FF:FF:FF | Accepted unless MODER[3] BRO = 1 |
| Multicast hash | CRC[5:0] of DA indexes HASH0/HASH1 | MODER[4] IAM = 1 |

The MAC address is programmed in MAC_ADDR0 (bytes 2-5) and MAC_ADDR1 (bytes 0-1).

The 64-bit hash table (HASH0 + HASH1) provides multicast filtering: bits [5:0] of the CRC-32 of the destination address index into the hash table. If the indexed bit is 1, the frame is accepted.

### 3.6 Flow Control

When CTRLMODER.TXFLOW = 1:
- Software can trigger a PAUSE frame by writing to TXCTRL (pause time value).
- MAC automatically transmits an IEEE 802.3x PAUSE control frame.

When CTRLMODER.RXFLOW = 1:
- MAC recognizes received PAUSE frames and pauses transmission for the specified time.

### 3.7 MDIO Management

The MDIO interface allows reading and writing PHY registers:

1. Set PHY address and register address in MIIADDRESS.
2. For write: set data in MIITX_DATA, trigger write via MIICOMMAND.WCTRLDATA.
3. For read: trigger read via MIICOMMAND.RSTAT.
4. Poll MIISTATUS.BUSY until operation completes.
5. For read: result available in MIIRX_DATA.

MDIO clock frequency: `f_mdc = f_wb_clk / ((MIIMODER.CLKDIV + 1) * 2)`

### 3.8 Interrupt System

Seven interrupt sources, each with a corresponding bit in INT_SOURCE and INT_MASK:

| Bit | Name | Trigger |
|-----|------|---------|
| [0] | TXB | TX buffer transmitted successfully |
| [1] | TXE | TX error (underrun, retry limit, late collision, carrier sense lost) |
| [2] | RXB | RX frame received successfully |
| [3] | RXE | RX error (too long, too short, CRC error, etc.) |
| [4] | BUSY | RX frame discarded (no empty RX BD available) |
| [5] | TXC | TX control frame sent |
| [6] | RXC | RX control frame received |

- `int_o` = |(INT_SOURCE & INT_MASK)
- INT_SOURCE bits are cleared by writing 1 to the corresponding bit (W1C).

### 3.9 Reset Behavior

On assertion of `wb_rst_i` (active-high synchronous reset):
- MODER resets to 0x0000_A000 (CRCEN=1, PAD=1, all else disabled)
- All other registers reset to 0x0000_0000 (except PACKETLEN, IPGT, IPGR1, IPGR2, COLLCONF which have defined defaults)
- TX and RX engines halted
- All buffer descriptor READY/EMPTY bits cleared
- Wishbone master bus released (m_wb_cyc_o = 0, m_wb_stb_o = 0)
- MII outputs deasserted (mtxen_pad_o = 0, mtxerr_pad_o = 0)
- Interrupt output deasserted (int_o = 0)

---

## 4. Register Map

### 4.1 Register Summary

| Offset | Name | Access | Reset | Description |
|--------|------|--------|-------|-------------|
| 0x00 | MODER | R/W | 0x0000_A000 | Mode register |
| 0x04 | INT_SOURCE | R/W1C | 0x0000_0000 | Interrupt source (write 1 to clear) |
| 0x08 | INT_MASK | R/W | 0x0000_0000 | Interrupt mask |
| 0x0C | IPGT | R/W | 0x0000_0012 | Back-to-back inter-packet gap |
| 0x10 | IPGR1 | R/W | 0x0000_000C | Non-back-to-back IPG part 1 |
| 0x14 | IPGR2 | R/W | 0x0000_0012 | Non-back-to-back IPG part 2 |
| 0x18 | PACKETLEN | R/W | 0x0040_0600 | Packet length (min[31:16] / max[15:0]) |
| 0x1C | COLLCONF | R/W | 0x000F_003F | Collision configuration |
| 0x20 | TX_BD_NUM | R/W | 0x0000_0040 | TX buffer descriptor count (default 64) |
| 0x24 | CTRLMODER | R/W | 0x0000_0000 | Control module mode register |
| 0x28 | MIIMODER | R/W | 0x0000_0064 | MII mode register |
| 0x2C | MIICOMMAND | R/W | 0x0000_0000 | MII command register |
| 0x30 | MIIADDRESS | R/W | 0x0000_0000 | MII PHY + register address |
| 0x34 | MIITX_DATA | R/W | 0x0000_0000 | MII TX data |
| 0x38 | MIIRX_DATA | R | 0x0000_0000 | MII RX data |
| 0x3C | MIISTATUS | R | 0x0000_0000 | MII status |
| 0x40 | MAC_ADDR0 | R/W | 0x0000_0000 | MAC address bytes [5:2] |
| 0x44 | MAC_ADDR1 | R/W | 0x0000_0000 | MAC address bytes [1:0] |
| 0x48 | HASH0 | R/W | 0x0000_0000 | Multicast hash table [31:0] |
| 0x4C | HASH1 | R/W | 0x0000_0000 | Multicast hash table [63:32] |
| 0x50 | TXCTRL | R/W | 0x0000_0000 | TX control (PAUSE time) |

### 4.2 Register Details

#### MODER -- Mode Register (Offset 0x00)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [0] | RXEN | R/W | 0 | Receive enable |
| [1] | TXEN | R/W | 0 | Transmit enable |
| [2] | NOPRE | R/W | 0 | No preamble (1 = suppress preamble/SFD) |
| [3] | BRO | R/W | 0 | Reject broadcast frames |
| [4] | IAM | R/W | 0 | Individual address mode (multicast hash) |
| [5] | PRO | R/W | 0 | Promiscuous mode |
| [6] | IFG | R/W | 0 | Accept any inter-frame gap |
| [7] | LOOPBCK | R/W | 0 | Internal loopback |
| [8] | NOBCKOF | R/W | 0 | No backoff on collision |
| [9] | EXDFREN | R/W | 0 | Excess defer enable |
| [10] | FULLD | R/W | 0 | Full duplex mode |
| [11] | -- | R | 0 | Reserved |
| [12] | DLYCRCEN | R/W | 0 | Delayed CRC enable |
| [13] | CRCEN | R/W | 1 | CRC enable (reset = 1) |
| [14] | HUGEN | R/W | 0 | Accept huge packets (no max length check) |
| [15] | PAD | R/W | 1 | Pad short frames (reset = 1) |
| [16] | RECSMALL | R/W | 0 | Receive small packets (< min length) |
| [31:17] | -- | R | 0 | Reserved |

#### INT_SOURCE -- Interrupt Source Register (Offset 0x04)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [0] | TXB | R/W1C | 0 | TX buffer transmitted |
| [1] | TXE | R/W1C | 0 | TX error |
| [2] | RXB | R/W1C | 0 | RX frame received |
| [3] | RXE | R/W1C | 0 | RX error |
| [4] | BUSY | R/W1C | 0 | RX busy (frame discarded) |
| [5] | TXC | R/W1C | 0 | TX control frame sent |
| [6] | RXC | R/W1C | 0 | RX control frame received |
| [31:7] | -- | R | 0 | Reserved |

#### INT_MASK -- Interrupt Mask Register (Offset 0x08)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [0] | TXB_M | R/W | 0 | Mask for TXB interrupt |
| [1] | TXE_M | R/W | 0 | Mask for TXE interrupt |
| [2] | RXB_M | R/W | 0 | Mask for RXB interrupt |
| [3] | RXE_M | R/W | 0 | Mask for RXE interrupt |
| [4] | BUSY_M | R/W | 0 | Mask for BUSY interrupt |
| [5] | TXC_M | R/W | 0 | Mask for TXC interrupt |
| [6] | RXC_M | R/W | 0 | Mask for RXC interrupt |
| [31:7] | -- | R | 0 | Reserved |

#### IPGT -- Back-to-Back IPG Register (Offset 0x0C)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [6:0] | IPGT | R/W | 0x12 | Back-to-back inter-packet gap (default 0x12 for full duplex) |
| [31:7] | -- | R | 0 | Reserved |

#### IPGR1 -- Non-Back-to-Back IPG Register 1 (Offset 0x10)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [6:0] | IPGR1 | R/W | 0x0C | Non-back-to-back IPG part 1 |
| [31:7] | -- | R | 0 | Reserved |

#### IPGR2 -- Non-Back-to-Back IPG Register 2 (Offset 0x14)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [6:0] | IPGR2 | R/W | 0x12 | Non-back-to-back IPG part 2 |
| [31:7] | -- | R | 0 | Reserved |

#### PACKETLEN -- Packet Length Register (Offset 0x18)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [15:0] | MAXFL | R/W | 0x0600 | Maximum frame length (1536 bytes) |
| [31:16] | MINFL | R/W | 0x0040 | Minimum frame length (64 bytes) |

#### COLLCONF -- Collision Configuration Register (Offset 0x1C)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [5:0] | COLLVALID | R/W | 0x3F | Collision valid window (nibble count) |
| [19:16] | MAXRET | R/W | 0xF | Maximum retry count on collision |
| [31:20], [15:6] | -- | R | 0 | Reserved |

#### TX_BD_NUM -- TX Buffer Descriptor Number Register (Offset 0x20)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [7:0] | TX_BD_NUM | R/W | 0x40 | Number of TX buffer descriptors (0-128) |
| [31:8] | -- | R | 0 | Reserved |

RX buffer descriptors = 128 - TX_BD_NUM.

#### CTRLMODER -- Control Module Mode Register (Offset 0x24)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [0] | PASSALL | R/W | 0 | Pass all RX control frames to host |
| [1] | RXFLOW | R/W | 0 | Enable RX flow control (honor PAUSE) |
| [2] | TXFLOW | R/W | 0 | Enable TX flow control (send PAUSE) |
| [31:3] | -- | R | 0 | Reserved |

#### MIIMODER -- MII Mode Register (Offset 0x28)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [7:0] | CLKDIV | R/W | 0x64 | MDC clock divider |
| [8] | NOPRE | R/W | 0 | Suppress MDIO preamble |
| [9] | MIIRST | R/W | 0 | MII module reset |
| [31:10] | -- | R | 0 | Reserved |

MDC frequency = `wb_clk_i / ((CLKDIV + 1) * 2)`. Default CLKDIV=0x64 (100) gives `f_mdc = f_clk / 202`.

#### MIICOMMAND -- MII Command Register (Offset 0x2C)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [0] | SCANSTAT | R/W | 0 | Continuous scan (auto-read PHY status) |
| [1] | RSTAT | R/W | 0 | Read status (trigger single PHY read) |
| [2] | WCTRLDATA | R/W | 0 | Write control data (trigger PHY write) |
| [31:3] | -- | R | 0 | Reserved |

#### MIIADDRESS -- MII Address Register (Offset 0x30)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [4:0] | FIAD | R/W | 0 | PHY address |
| [12:8] | RGAD | R/W | 0 | Register address within PHY |
| [31:13], [7:5] | -- | R | 0 | Reserved |

#### MIITX_DATA -- MII TX Data Register (Offset 0x34)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [15:0] | CTRLDATA | R/W | 0 | Data to write to PHY register |
| [31:16] | -- | R | 0 | Reserved |

#### MIIRX_DATA -- MII RX Data Register (Offset 0x38)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [15:0] | PRSD | R | 0 | Data read from PHY register |
| [31:16] | -- | R | 0 | Reserved |

#### MIISTATUS -- MII Status Register (Offset 0x3C)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [0] | LINKFAIL | R | 0 | Link failure detected (from PHY scan) |
| [1] | BUSY | R | 0 | MII operation in progress |
| [2] | NVALID | R | 0 | Scanned data not yet valid |
| [31:3] | -- | R | 0 | Reserved |

#### MAC_ADDR0 -- MAC Address Register 0 (Offset 0x40)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | MAC_ADDR[47:16] | R/W | 0 | MAC address bytes 5,4,3,2 |

#### MAC_ADDR1 -- MAC Address Register 1 (Offset 0x44)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [15:0] | MAC_ADDR[15:0] | R/W | 0 | MAC address bytes 1,0 |
| [31:16] | -- | R | 0 | Reserved |

#### HASH0 -- Hash Register 0 (Offset 0x48)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | HASH[31:0] | R/W | 0 | Multicast hash table bits [31:0] |

#### HASH1 -- Hash Register 1 (Offset 0x4C)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [31:0] | HASH[63:32] | R/W | 0 | Multicast hash table bits [63:32] |

#### TXCTRL -- TX Control Register (Offset 0x50)

| Bit | Name | Access | Reset | Description |
|-----|------|--------|-------|-------------|
| [15:0] | TXPAUSETV | R/W | 0 | Pause time value for TX PAUSE frame |
| [16] | TXPAUSERQ | R/W | 0 | TX PAUSE frame request |
| [31:17] | -- | R | 0 | Reserved |

---

## 5. Timing and Latency

| Operation | Latency | Conditions |
|-----------|---------|------------|
| Register read (slave) | 1 cycle | Wishbone classic single-cycle |
| Register write (slave) | 1 cycle | Wishbone classic single-cycle |
| BD read/write (slave) | 1 cycle | Wishbone classic single-cycle |
| DMA word transfer | 1+ cycles | Depends on memory bus |
| TX frame latency | Variable | Preamble (16 nibbles) + data + pad + CRC |
| RX frame latency | Variable | Preamble detection + data + CRC check |
| MDIO read | ~64+ MDC cycles | Preamble + frame + turnaround |
| MDIO write | ~64+ MDC cycles | Preamble + frame |
| Interrupt assertion | 1 cycle | After event, if mask bit set |

#### Example: Minimum frame at 100 Mbps
```
Preamble/SFD: 8 bytes = 16 nibbles @ 25 MHz = 640 ns
Data (64 bytes): 128 nibbles @ 25 MHz = 5.12 us
CRC (4 bytes):   8 nibbles @ 25 MHz = 320 ns
Total minimum frame: ~6.08 us
```

---

## 6. Functional Points

### 6.1 Functional Point Table

| FP-ID | Category | Description | Verification Method |
|-------|----------|-------------|---------------------|
| FP-001 | Basic | Register read/write for all 21 registers | Directed |
| FP-002 | Basic | MODER reset value is 0x0000_A000 (CRCEN=1, PAD=1) | Directed |
| FP-003 | Basic | All registers return correct reset values | Directed |
| FP-004 | TX | Single frame transmission (64 bytes, minimum) | Directed |
| FP-005 | TX | Frame transmission with automatic preamble/SFD | Directed |
| FP-006 | TX | Frame transmission with automatic CRC (CRCEN=1) | Directed |
| FP-007 | TX | Frame transmission with automatic padding (PAD=1) | Directed |
| FP-008 | TX | Frame transmission without preamble (NOPRE=1) | Directed |
| FP-009 | TX | Frame transmission without CRC (CRCEN=0) | Directed |
| FP-010 | TX | TX disabled (TXEN=0) prevents transmission | Directed |
| FP-011 | TX | Huge packet transmission (HUGEN=1, > max length) | Directed |
| FP-012 | TX | Multiple frames using multiple TX BDs | Directed |
| FP-013 | TX | TX BD wrap bit (WR) returns to first BD | Directed |
| FP-014 | TX | TX BD IRQ bit triggers TXB interrupt | Directed |
| FP-015 | TX | TX BD READY bit cleared by MAC after send | Directed |
| FP-016 | RX | Single frame reception (64 bytes, minimum) | Directed |
| FP-017 | RX | Frame reception with CRC check | Directed |
| FP-018 | RX | RX disabled (RXEN=0) rejects all frames | Directed |
| FP-019 | RX | Frame length written to RX BD | Directed |
| FP-020 | RX | Multiple frames using multiple RX BDs | Directed |
| FP-021 | RX | RX BD wrap bit (WR) returns to first BD | Directed |
| FP-022 | RX | RX BD IRQ bit triggers RXB interrupt | Directed |
| FP-023 | RX | RX BD EMPTY bit cleared by MAC after receive | Directed |
| FP-024 | RX | BUSY interrupt when no empty RX BD available | Directed |
| FP-025 | RX | Small packet reception (RECSMALL=1) | Directed |
| FP-026 | RX | Maximum length enforcement (frame > MAXFL rejected) | Directed |
| FP-027 | Filter | Unicast: accept frames matching MAC_ADDR0/1 | Directed |
| FP-028 | Filter | Unicast: reject frames with non-matching DA | Directed |
| FP-029 | Filter | Broadcast accept (BRO=0) | Directed |
| FP-030 | Filter | Broadcast reject (BRO=1) | Directed |
| FP-031 | Filter | Promiscuous mode (PRO=1) accepts all frames | Directed |
| FP-032 | Filter | Multicast hash filtering (IAM=1) accept | Directed |
| FP-033 | Filter | Multicast hash filtering (IAM=1) reject | Directed |
| FP-034 | Duplex | Full duplex TX and RX simultaneously (FULLD=1) | Directed |
| FP-035 | Duplex | Half duplex collision detection and retry | Directed |
| FP-036 | Duplex | Collision retry up to MAXRET limit | Directed |
| FP-037 | Duplex | Retry limit reached sets RL in TX BD | Directed |
| FP-038 | Loopback | Internal loopback (LOOPBCK=1) TX data appears on RX | Directed |
| FP-039 | Interrupt | TXB interrupt on successful TX (mask enabled) | Directed |
| FP-040 | Interrupt | TXE interrupt on TX error | Directed |
| FP-041 | Interrupt | RXB interrupt on successful RX (mask enabled) | Directed |
| FP-042 | Interrupt | RXE interrupt on RX error | Directed |
| FP-043 | Interrupt | BUSY interrupt on RX BD exhaustion | Directed |
| FP-044 | Interrupt | TXC interrupt on TX control frame | Directed |
| FP-045 | Interrupt | RXC interrupt on RX control frame | Directed |
| FP-046 | Interrupt | INT_SOURCE write-1-to-clear clears interrupt | Directed |
| FP-047 | Interrupt | INT_MASK enables/disables individual interrupts | Directed |
| FP-048 | Interrupt | int_o deasserted when all sources cleared | Directed |
| FP-049 | MDIO | PHY register read via MIICOMMAND.RSTAT | Directed |
| FP-050 | MDIO | PHY register write via MIICOMMAND.WCTRLDATA | Directed |
| FP-051 | MDIO | MIISTATUS.BUSY asserted during MDIO operation | Directed |
| FP-052 | MDIO | MDC clock frequency matches CLKDIV setting | Directed |
| FP-053 | MDIO | Scan mode (SCANSTAT) continuous read | Directed |
| FP-054 | MDIO | MDIO preamble suppression (MIIMODER.NOPRE=1) | Directed |
| FP-055 | FlowCtrl | TX PAUSE frame generation (TXFLOW=1) | Directed |
| FP-056 | FlowCtrl | RX PAUSE frame recognition pauses TX (RXFLOW=1) | Directed |
| FP-057 | BD | TX_BD_NUM = 0 (all BDs are RX) | Directed |
| FP-058 | BD | TX_BD_NUM = 128 (all BDs are TX) | Directed |
| FP-059 | BD | TX_BD_NUM = 64 (default, 64 TX + 64 RX) | Directed |
| FP-060 | DMA | Wishbone master burst read for TX data | Directed |
| FP-061 | DMA | Wishbone master burst write for RX data | Directed |
| FP-062 | DMA | DMA error handling (m_wb_err_i) | Directed |
| FP-063 | Config | IPG register values affect inter-frame timing | Directed |
| FP-064 | Config | PACKETLEN min/max length configuration | Directed |
| FP-065 | Config | Collision valid window (COLLVALID) | Directed |
| FP-066 | Boundary | TX frame = minimum length (64 bytes) | Directed |
| FP-067 | Boundary | TX frame = maximum length (1536 bytes) | Directed |
| FP-068 | Boundary | TX data = all zeros payload | Directed |
| FP-069 | Boundary | TX data = all ones payload | Directed |
| FP-070 | Random | Random frame lengths, random data (1000 frames) | Constrained random |
| FP-071 | Reset | All registers reset to defaults on wb_rst_i | Directed |
| FP-072 | Reset | Reset during TX aborts frame cleanly | Directed |
| FP-073 | Reset | Reset during RX aborts frame cleanly | Directed |
| FP-074 | Reset | Reset releases Wishbone master bus | Directed |
| FP-075 | Stress | 10000 back-to-back TX frames | Stress |
| FP-076 | Stress | 10000 back-to-back RX frames | Stress |
| FP-077 | Stress | Simultaneous TX and RX (full duplex) sustained | Stress |
| FP-078 | Error | TX underrun (DMA too slow) sets UR bit | Directed |
| FP-079 | Error | RX CRC error detected and reported | Directed |
| FP-080 | Error | RX too-long frame detected (TL bit) | Directed |
| FP-081 | Error | Late collision detected (LC bit) | Directed |
| FP-082 | Error | Carrier sense lost during TX (CS bit) | Directed |

### 6.2 Coverage Mapping

```systemverilog
covergroup cg_ethmac @(posedge wb_clk_i);

  // MODER configuration coverage
  cp_rxen: coverpoint moder_reg[0] {
    bins disabled = {1'b0};
    bins enabled  = {1'b1};
  }

  cp_txen: coverpoint moder_reg[1] {
    bins disabled = {1'b0};
    bins enabled  = {1'b1};
  }

  cp_fulld: coverpoint moder_reg[10] {
    bins half_duplex = {1'b0};
    bins full_duplex = {1'b1};
  }

  cp_loopback: coverpoint moder_reg[7] {
    bins normal   = {1'b0};
    bins loopback = {1'b1};
  }

  cp_crcen: coverpoint moder_reg[13] {
    bins crc_off = {1'b0};
    bins crc_on  = {1'b1};
  }

  cp_pad: coverpoint moder_reg[15] {
    bins pad_off = {1'b0};
    bins pad_on  = {1'b1};
  }

  cp_pro: coverpoint moder_reg[5] {
    bins normal      = {1'b0};
    bins promiscuous = {1'b1};
  }

  cp_bro: coverpoint moder_reg[3] {
    bins accept_bcast = {1'b0};
    bins reject_bcast = {1'b1};
  }

  cp_iam: coverpoint moder_reg[4] {
    bins no_hash = {1'b0};
    bins hash    = {1'b1};
  }

  // TX/RX enable cross
  cx_txrx_enable: cross cp_txen, cp_rxen;

  // Duplex x TX/RX
  cx_duplex_txrx: cross cp_fulld, cp_txen, cp_rxen;

  // Interrupt source coverage
  cp_int_source: coverpoint int_source_reg[6:0] {
    bins txb  = {7'b0000001};
    bins txe  = {7'b0000010};
    bins rxb  = {7'b0000100};
    bins rxe  = {7'b0001000};
    bins busy = {7'b0010000};
    bins txc  = {7'b0100000};
    bins rxc  = {7'b1000000};
    bins none = {7'b0000000};
    bins other = default;
  }

  // TX BD status coverage
  cp_tx_bd_err: coverpoint tx_bd_status iff (tx_bd_done) {
    bins no_error  = {1'b0};
    bins underrun  = {1'b1} iff (tx_bd_ur);
    bins retry_lim = {1'b1} iff (tx_bd_rl);
    bins late_coll = {1'b1} iff (tx_bd_lc);
    bins cs_lost   = {1'b1} iff (tx_bd_cs);
  }

  // RX BD status coverage
  cp_rx_bd_err: coverpoint rx_bd_status iff (rx_bd_done) {
    bins no_error    = {1'b0};
    bins overrun     = {1'b1} iff (rx_bd_or);
    bins crc_error   = {1'b1} iff (rx_bd_crc);
    bins too_long    = {1'b1} iff (rx_bd_tl);
    bins short_frame = {1'b1} iff (rx_bd_sf);
  }

  // Frame length coverage
  cp_tx_frame_len: coverpoint tx_frame_length iff (tx_frame_valid) {
    bins min_frame   = {[0:63]};
    bins normal      = {[64:1518]};
    bins max_frame   = {[1519:1536]};
    bins huge        = {[1537:$]};
  }

  cp_rx_frame_len: coverpoint rx_frame_length iff (rx_frame_valid) {
    bins min_frame   = {[0:63]};
    bins normal      = {[64:1518]};
    bins max_frame   = {[1519:1536]};
    bins huge        = {[1537:$]};
  }

  // TX_BD_NUM configuration
  cp_tx_bd_num: coverpoint tx_bd_num_reg[7:0] {
    bins zero     = {8'h00};
    bins low      = {[8'h01:8'h1F]};
    bins default_ = {8'h40};
    bins high     = {[8'h41:8'h7F]};
    bins max      = {8'h80};
  }

  // Address filter mode cross
  cx_addr_filter: cross cp_pro, cp_bro, cp_iam;

endgroup
```

---

## 7. Verification Hooks

### 7.1 Test Layers

| Layer | Description | Pass Criteria |
|-------|-------------|---------------|
| Smoke | Single TX + single RX in loopback | Frame data matches |
| Functional | All FP-001 to FP-082 | 100% functional point pass |
| Random | 10,000 random TX/RX frames | All frame data matches, no unexpected errors |
| Stress | 100,000 TX + RX frames | No BD corruption, no DMA errors, no missed frames |

### 7.2 Reference Model

```systemverilog
class ethmac_ref_model;
  // Configuration
  bit [47:0] mac_addr;
  bit [63:0] hash_table;
  bit        promiscuous, reject_bcast, hash_enable;
  bit        crc_enable, pad_enable, full_duplex;

  // Address filter model
  function automatic bit accept_frame(input bit [47:0] da);
    if (promiscuous) return 1;
    if (da == mac_addr) return 1;                        // Unicast match
    if (da == 48'hFFFF_FFFF_FFFF && !reject_bcast) return 1; // Broadcast
    if (hash_enable && da[0]) begin                      // Multicast
      bit [5:0] hash_idx = crc32(da) & 6'h3F;
      return hash_table[hash_idx];
    end
    return 0;
  endfunction

  // CRC model
  function automatic bit [31:0] crc32(input byte data[$]);
    // IEEE 802.3 CRC-32
    // Standard polynomial: 0x04C11DB7
    return computed_crc;
  endfunction

  // Padding model
  function automatic byte pad_frame(input byte frame[$]);
    while (frame.size() < 60) frame.push_back(8'h00);  // Pad to min - CRC
    return frame;
  endfunction

  // Interrupt model
  function automatic bit compute_int(input bit [6:0] source, input bit [6:0] mask);
    return |(source & mask);
  endfunction
endclass
```

### 7.3 Assertions

```systemverilog
// Wishbone slave acknowledge timing
property p_wb_slave_ack;
  @(posedge wb_clk_i) (wb_stb_i && wb_cyc_i) |-> ##[0:1] wb_ack_o;
endproperty
assert property (p_wb_slave_ack);

// Wishbone master releases bus after reset
property p_master_reset;
  @(posedge wb_clk_i) wb_rst_i |=> (!m_wb_cyc_o && !m_wb_stb_o);
endproperty
assert property (p_master_reset);

// TX enable required for transmission
property p_tx_enable;
  @(posedge wb_clk_i) !moder_reg[1] |-> !mtxen_pad_o;
endproperty
assert property (p_tx_enable);

// Interrupt output matches source AND mask
property p_int_output;
  @(posedge wb_clk_i) int_o == |(int_source_reg[6:0] & int_mask_reg[6:0]);
endproperty
assert property (p_int_output);

// TX BD READY cleared after transmission
property p_tx_bd_ready_clear;
  @(posedge wb_clk_i) (tx_bd_ready && tx_complete) |=> !tx_bd_ready;
endproperty
assert property (p_tx_bd_ready_clear);

// RX BD EMPTY cleared after reception
property p_rx_bd_empty_clear;
  @(posedge wb_clk_i) (rx_bd_empty && rx_complete) |=> !rx_bd_empty;
endproperty
assert property (p_rx_bd_empty_clear);

// No DMA activity when TX and RX both disabled
property p_no_dma_disabled;
  @(posedge wb_clk_i) (!moder_reg[0] && !moder_reg[1]) |-> !m_wb_cyc_o;
endproperty
assert property (p_no_dma_disabled);
```

---

## 8. Constraints and Non-Goals

### 8.1 Design Constraints
- Three clock domains: `wb_clk_i`, `mtx_clk_pad_i`, `mrx_clk_pad_i`
- Wishbone B3 interface (slave classic, master with burst)
- MII only (no RMII, GMII, or RGMII)
- Maximum 128 total buffer descriptors
- 32-bit data bus width

### 8.2 Non-Goals / Out of Scope
- **RMII/GMII/RGMII**: Only MII (4-bit) interface supported
- **1000 Mbps (Gigabit)**: Only 10/100 Mbps supported
- **Jumbo frames**: Not natively supported (use HUGEN for oversized)
- **VLAN tagging**: Not handled by hardware
- **TCP/IP offload**: No checksum offload; handled by software
- **Wake-on-LAN**: Not implemented
- **PCI/AXI bus**: Wishbone only
- **PHY auto-negotiation**: Must be configured via MDIO by software
- **Multi-port**: Single MAC instance

---

## 9. References

| ID | Description | URL/Citation |
|----|-------------|--------------|
| [1] | OpenCores Ethernet MAC | https://opencores.org/projects/ethmac |
| [2] | eth_speci.pdf | Ethernet MAC 10/100 Mbps Specification, OpenCores |
| [3] | IEEE 802.3 | IEEE Standard for Ethernet |
| [4] | Wishbone B3 Specification | https://cdn.opencores.org/downloads/wbspec_b3.pdf |
| [5] | IEEE 802.3x | Flow Control (PAUSE) specification |
