# AXI4-Lite RAM Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 1.0 |
| Date | 2018 |
| Status | Stable |
| License | MIT |
| Author | Alex Forencich |
| Source | github.com/alexforencich/verilog-axi |

---

## 1. Overview

### Purpose
The AXI4-Lite RAM is a simple single-port memory block with an AXI4-Lite slave interface. It provides basic read/write storage accessible via AXI4-Lite transactions.

### Use Cases
- Register file for AXI4-Lite peripherals
- Configuration storage
- Small scratch-pad memory
- AXI4-Lite protocol testing

### Key Features
- Standard AXI4-Lite slave interface
- Parameterizable data width (default 32 bits)
- Parameterizable address width (default 10 bits = 1024 words)
- Byte-level write strobes (WSTRB)
- Optional pipeline register on read data output
- Synchronous active-high reset
- Always returns OKAY response (BRESP=0, RRESP=0)

---

## 2. Interface

### 2.1 System Signals

| Port | Width | Direction | Description |
|------|-------|-----------|-------------|
| clk | 1 | Input | System clock |
| rst | 1 | Input | Synchronous active-high reset |

### 2.2 AXI4-Lite Slave Interface

#### Write Address Channel

| Port | Width | Direction | Description |
|------|-------|-----------|-------------|
| s_axil_awaddr | ADDR_WIDTH (10) | Input | Write address |
| s_axil_awprot | 3 | Input | Write protection type (ignored) |
| s_axil_awvalid | 1 | Input | Write address valid |
| s_axil_awready | 1 | Output | Write address ready |

#### Write Data Channel

| Port | Width | Direction | Description |
|------|-------|-----------|-------------|
| s_axil_wdata | DATA_WIDTH (32) | Input | Write data |
| s_axil_wstrb | STRB_WIDTH (4) | Input | Write byte strobes |
| s_axil_wvalid | 1 | Input | Write data valid |
| s_axil_wready | 1 | Output | Write data ready |

#### Write Response Channel

| Port | Width | Direction | Description |
|------|-------|-----------|-------------|
| s_axil_bresp | 2 | Output | Write response (always OKAY=0) |
| s_axil_bvalid | 1 | Output | Write response valid |
| s_axil_bready | 1 | Input | Write response ready |

#### Read Address Channel

| Port | Width | Direction | Description |
|------|-------|-----------|-------------|
| s_axil_araddr | ADDR_WIDTH (10) | Input | Read address |
| s_axil_arprot | 3 | Input | Read protection type (ignored) |
| s_axil_arvalid | 1 | Input | Read address valid |
| s_axil_arready | 1 | Output | Read address ready |

#### Read Data Channel

| Port | Width | Direction | Description |
|------|-------|-----------|-------------|
| s_axil_rdata | DATA_WIDTH (32) | Output | Read data |
| s_axil_rresp | 2 | Output | Read response (always OKAY=0) |
| s_axil_rvalid | 1 | Output | Read data valid |
| s_axil_rready | 1 | Input | Read data ready |

---

## 3. Parameters

| Parameter | Default | Description |
|-----------|---------|-------------|
| DATA_WIDTH | 32 | Data bus width in bits |
| ADDR_WIDTH | 10 | Address bus width in bits (1024 words) |
| STRB_WIDTH | DATA_WIDTH/8 | Write strobe width (derived) |
| PIPELINE_OUTPUT | 0 | Extra pipeline register on read output |

---

## 4. Operation

### 4.1 Reset
Synchronous active-high reset. Clears all handshake registers. Memory contents are initialized to zero at elaboration.

### 4.2 Write Operation
1. Master asserts AWVALID and WVALID simultaneously (both must be high).
2. Slave accepts when both channels are valid and no pending B response.
3. AWREADY and WREADY pulse for one cycle.
4. Data written to memory using WSTRB for byte enables.
5. BVALID asserts; slave waits for BREADY to complete.
6. BRESP is always OKAY (2'b00).

### 4.3 Read Operation
1. Master asserts ARVALID with address.
2. Slave accepts when R channel is available.
3. ARREADY pulses for one cycle.
4. Memory read data placed on RDATA; RVALID asserts.
5. Slave waits for RREADY to complete.
6. RRESP is always OKAY (2'b00).

### 4.4 Write Strobes
Each bit of WSTRB corresponds to one byte of WDATA. Only bytes with WSTRB=1 are written. This allows partial word writes.

### 4.5 Address Decoding
The lower bits of the address are used for word selection: addr >> $clog2(STRB_WIDTH). Upper bits are ignored (address wraps).

---

## 5. Timing

- All operations synchronous to clk.
- Reset is synchronous active-high.
- Write: requires both AW and W channels valid simultaneously. Single-cycle accept.
- Read: single-cycle address accept, data available next cycle (or with pipeline delay if PIPELINE_OUTPUT=1).
- Back-to-back transactions supported (no dead cycles required).
