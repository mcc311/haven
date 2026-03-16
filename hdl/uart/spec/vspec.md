# UART16550 Verification Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 1.0 |
| Date | 2025-06-06 |
| Status | Draft |
| Design Spec Reference | spec_uart_en.md |
| Design Spec Version | 1.0 |

---

## 1. Verification Scope

### 1.1 Verification Objectives

| Objective | Description |
|-----------|-------------|
| Functional correctness | TX/RX data integrity across all configurations |
| Register compliance | 16550-compatible register behavior |
| FIFO operation | 16-byte TX/RX FIFOs with trigger levels |
| Interrupt generation | All interrupt sources and priorities |
| Error detection | Overrun, parity, framing, break errors |
| Protocol compliance | Serial line timing and format |
| Reset behavior | All registers to default values |

### 1.2 Features to Verify

| Feature ID | Feature Description | Design Spec Section |
|------------|---------------------|---------------------|
| F-001 | TX single byte | 3.3 |
| F-002 | RX single byte | 3.3 |
| F-003 | Loopback mode | 3.1 (MCR[4]) |
| F-004 | Data bits: 5, 6, 7, 8 | 3.1 (LCR[1:0]) |
| F-005 | Stop bits: 1, 1.5, 2 | 3.1 (LCR[2]) |
| F-006 | Parity: none, odd, even, mark, space | 3.1 (LCR[5:3]) |
| F-007 | Baud rate configuration | 4.2 (DLL/DLM) |
| F-008 | TX FIFO (16 bytes) | 3.3 |
| F-009 | RX FIFO (16 bytes) | 3.3 |
| F-010 | RX FIFO trigger levels | 4.2 (FCR[7:6]) |
| F-011 | FIFO reset | 4.2 (FCR[1:2]) |
| F-012 | RX data available interrupt | 4.2 (IER[0]) |
| F-013 | TX holding register empty interrupt | 4.2 (IER[1]) |
| F-014 | Line status interrupt | 4.2 (IER[2]) |
| F-015 | Modem status interrupt | 4.2 (IER[3]) |
| F-016 | Character timeout interrupt | 4.2 (IIR) |
| F-017 | Interrupt priority | 4.2 (IIR) |
| F-018 | Overrun error | 3.4 |
| F-019 | Parity error | 3.4 |
| F-020 | Framing error | 3.4 |
| F-021 | Break detection | 3.4 |
| F-022 | Modem control (RTS/DTR) | 4.2 (MCR) |
| F-023 | Modem status (CTS/DSR/DCD/RI) | 4.2 (MSR) |
| F-024 | DLAB access | 4.2 (LCR[7]) |
| F-025 | Break control | 4.2 (LCR[6]) |
| F-026 | Wishbone bus protocol | 2.2 |
| F-027 | Reset behavior | 3.2 |

### 1.3 Features NOT Verified (Exclusions)

| Exclusion | Rationale |
|-----------|-----------|
| DMA support | Not implemented per spec Section 8.2 |
| Auto-flow control | Not implemented per spec Section 8.2 |
| IrDA mode | Not implemented per spec Section 8.2 |
| 9-bit mode | Not supported per spec Section 8.2 |
| Synthesis timing | Verification focuses on functional correctness |

---

## 2. Verification Architecture

### 2.1 Testbench Block Diagram

```
+-----------------------------------------------------------------------------+
|                              tb_uart                                        |
|  +------------------+    +---------+    +------------------+    +--------+  |
|  | Wishbone Master  |--->|  UART   |--->| Serial Monitor   |--->| Checker|  |
|  | (reg access)     |    | (DUT)   |    | (bit-level)      |    | vs Ref |  |
|  +------------------+    +---------+    +------------------+    +--------+  |
|         |                     |                 |                   |       |
|         v                     v                 v                   v       |
|  +------------------+    +---------+    +------------------+    +--------+  |
|  | Serial Driver    |--->| stx_o   |    | Reference Model  |    | Result |  |
|  | (TX stimulus)    |    | srx_i   |<---| uart_ref         |    | Logger |  |
|  +------------------+    +---------+    +------------------+    +--------+  |
|                               |                                             |
|                               v                                             |
|                      +------------------+                                   |
|                      | Coverage         |                                   |
|                      | cg_uart          |                                   |
|                      +------------------+                                   |
+-----------------------------------------------------------------------------+
```

### 2.2 Testbench Components

| Component | Responsibility | Implementation |
|-----------|----------------|----------------|
| Wishbone Master | Register read/write | Tasks: wb_write(), wb_read() |
| Serial Driver | Generate RX stimulus | Task: send_serial_byte() |
| Serial Monitor | Capture TX output | Always block sampling stx_o |
| Reference Model | Compute expected frame/data | Class: uart_ref_model |
| Checker | Compare DUT vs reference | Immediate assertion + $error |
| Coverage Collector | Track functional coverage | covergroup cg_uart |
| Result Logger | Report pass/fail, coverage | $display + $finish exit code |

### 2.3 Clock and Reset Strategy

| Signal | Specification |
|--------|---------------|
| Clock period | 20ns (50 MHz) |
| Reset duration | 10 clock cycles |
| Reset type | Synchronous, active-high (rst_i) |
| Baud clock | Derived from clk_i via divisor |

---

## 3. Stimulus Strategy

### 3.1 Stimulus Categories

| Category | Description | Test Cases |
|----------|-------------|------------|
| Basic | Single byte TX/RX | TC-001 to TC-003 |
| Configuration | Data/stop/parity formats | TC-004 to TC-009 |
| FIFO | Fill, trigger, reset | TC-010 to TC-014 |
| Interrupt | All interrupt sources | TC-015 to TC-020 |
| Error | Overrun, parity, framing, break | TC-021 to TC-024 |
| Modem | Control and status signals | TC-025 to TC-027 |
| Boundary | DLAB, break control | TC-028 to TC-029 |
| Random | Random config and data | TC-030 (1000 frames) |
| Stress | Continuous operation | TC-033 |

### 3.2 Stimulus Generation Method

| Signal | Width | Range/Constraints | Generation Method |
|--------|-------|-------------------|-------------------|
| wb_dat_i | 8 | Full range | Directed + random |
| wb_adr_i | 3 | 0-7 | All registers |
| srx_i | 1 | Serial frame | Serial driver task |
| divisor | 16 | 1-65535 | Directed corners + random |
| LCR config | 8 | All valid combos | Exhaustive + random |

### 3.3 Randomization Constraints

```systemverilog
class uart_stimulus;
  rand bit [7:0] tx_data;
  rand bit [15:0] divisor;
  rand bit [1:0] data_bits;   // 0=5, 1=6, 2=7, 3=8
  rand bit stop_bits;         // 0=1, 1=2
  rand bit [2:0] parity_cfg;  // LCR[5:3]
  rand bit loopback;

  // Valid divisor (avoid 0)
  constraint c_valid_divisor {
    divisor >= 1;
    divisor <= 65535;
  }

  // Divisor distribution (corners + typical)
  constraint c_divisor_dist {
    divisor dist {
      16'd1 := 5,           // Max baud
      16'd27 := 10,         // ~115200 @ 50MHz
      16'd651 := 10,        // ~4800 @ 50MHz
      16'd65535 := 5,       // Min baud
      [16'd2:16'd65534] := 70
    };
  }

  // Data distribution
  constraint c_data_dist {
    tx_data dist {
      8'h00 := 5,
      8'hFF := 5,
      8'h55 := 5,           // Alternating
      8'hAA := 5,           // Alternating
      [8'h01:8'hFE] := 80
    };
  }

  // Parity configuration
  constraint c_parity_valid {
    parity_cfg inside {3'b000, 3'b001, 3'b011, 3'b101, 3'b111};
  }
endclass
```

### 3.4 Stimulus Sequences

| Sequence ID | Description | Steps |
|-------------|-------------|-------|
| SEQ-001 | TX single byte | 1. Configure LCR → 2. Set divisor → 3. Write THR → 4. Wait TEMT → 5. Verify stx_o |
| SEQ-002 | RX single byte | 1. Configure LCR → 2. Set divisor → 3. Drive srx_i → 4. Wait DR → 5. Read RBR |
| SEQ-003 | Loopback | 1. Set MCR[4]=1 → 2. Write THR → 3. Wait DR → 4. Read RBR → 5. Compare |
| SEQ-004 | FIFO fill | 1. Enable FIFO → 2. Write 16 bytes to THR → 3. Verify LSR[5]=0 |
| SEQ-005 | RX trigger | 1. Set trigger level → 2. Send N bytes → 3. Verify interrupt |
| SEQ-006 | Error inject | 1. Configure format → 2. Send malformed frame → 3. Check LSR errors |

---

## 4. Checking Strategy

### 4.1 Checking Methods

| Method | Application |
|--------|-------------|
| Reference Model Comparison | TX frame encoding, RX data extraction |
| Bit-level Verification | Serial line timing and format |
| Register Value Check | Read-back verification |
| Interrupt Verification | Source identification and clearing |

### 4.2 Reference Model Specification

| Output Signal | Reference Model Function | Tolerance |
|---------------|--------------------------|-----------|
| stx_o frame | encode_frame(data, config) | Exact bit match |
| RBR data | decode_frame(srx_i, config) | Exact byte match |
| LSR errors | check_errors(frame, config) | Exact flag match |
| Interrupt | predict_interrupt(state) | Exact match |

```systemverilog
class uart_ref_model;
  // Configuration state
  bit [15:0] divisor;
  bit [1:0] data_bits;    // 0=5, 1=6, 2=7, 3=8
  bit stop_bits;          // 0=1, 1=2
  bit parity_en;
  bit even_parity;
  bit stick_parity;

  // Encode TX frame
  function automatic void encode_frame(
    input bit [7:0] data,
    output bit frame[],
    output int frame_len
  );
    int idx = 0;
    int num_data = data_bits + 5;
    bit parity_bit;

    // Start bit
    frame[idx++] = 1'b0;

    // Data bits (LSB first)
    for (int i = 0; i < num_data; i++)
      frame[idx++] = data[i];

    // Parity bit
    if (parity_en) begin
      if (stick_parity)
        parity_bit = even_parity ? 1'b0 : 1'b1;
      else begin
        parity_bit = ^data[num_data-1:0];
        if (!even_parity) parity_bit = ~parity_bit;
      end
      frame[idx++] = parity_bit;
    end

    // Stop bit(s)
    frame[idx++] = 1'b1;
    if (stop_bits)
      frame[idx++] = 1'b1;

    frame_len = idx;
  endfunction

  // Decode RX frame
  function automatic bit [7:0] decode_frame(
    input bit frame[],
    output bit parity_error,
    output bit framing_error
  );
    int idx = 1;  // Skip start bit
    int num_data = data_bits + 5;
    bit [7:0] data = 8'h00;
    bit expected_parity, actual_parity;

    // Extract data bits
    for (int i = 0; i < num_data; i++)
      data[i] = frame[idx++];

    // Check parity
    parity_error = 1'b0;
    if (parity_en) begin
      actual_parity = frame[idx++];
      if (stick_parity)
        expected_parity = even_parity ? 1'b0 : 1'b1;
      else begin
        expected_parity = ^data[num_data-1:0];
        if (!even_parity) expected_parity = ~expected_parity;
      end
      parity_error = (actual_parity !== expected_parity);
    end

    // Check stop bit
    framing_error = (frame[idx] !== 1'b1);

    return data;
  endfunction

  // Calculate bit period in clock cycles
  function automatic int get_bit_period();
    return divisor * 16;
  endfunction
endclass
```

### 4.3 Assertion Specification

| Assert ID | Property | Type | Severity |
|-----------|----------|------|----------|
| A-001 | Wishbone ack 1 cycle after stb & cyc | SVA | Error |
| A-002 | TX idle state is mark (high) | SVA | Error |
| A-003 | TX start bit is space (low) | SVA | Error |
| A-004 | FIFO depth ≤ 16 | SVA | Error |
| A-005 | After reset: LSR = 0x60 | Immediate | Error |
| A-006 | After reset: IIR = 0xC1 | Immediate | Error |
| A-007 | After reset: stx_o = 1 | Immediate | Error |
| A-008 | Interrupt cleared after appropriate read | SVA | Error |
| A-009 | THRE set when TX FIFO empty | SVA | Error |
| A-010 | DR set when RX FIFO not empty | SVA | Error |

```systemverilog
// A-001: Wishbone acknowledge timing
property p_wb_ack;
  @(posedge clk_i) disable iff (rst_i)
    (wb_stb_i && wb_cyc_i && !wb_ack_o) |=> wb_ack_o;
endproperty
assert property (p_wb_ack) else $error("A-001 FAIL: WB ack timing");

// A-002: TX idle is mark
property p_tx_idle_mark;
  @(posedge clk_i) disable iff (rst_i)
    (dut.lsr_reg[6] && dut.lsr_reg[5]) |-> stx_o;
endproperty
assert property (p_tx_idle_mark) else $error("A-002 FAIL: TX idle not mark");

// A-004: FIFO depth
property p_fifo_depth;
  @(posedge clk_i) disable iff (rst_i)
    (dut.rx_fifo_count <= 16) && (dut.tx_fifo_count <= 16);
endproperty
assert property (p_fifo_depth) else $error("A-004 FAIL: FIFO overflow");

// A-005: Reset LSR value
always @(posedge clk_i) begin
  if (rst_i) begin
    @(posedge clk_i);
    assert (dut.lsr_reg == 8'h60) else $error("A-005 FAIL: LSR reset value");
  end
end

// A-009: THRE reflects TX FIFO empty
property p_thre_fifo;
  @(posedge clk_i) disable iff (rst_i)
    (dut.tx_fifo_count == 0) |-> dut.lsr_reg[5];
endproperty
assert property (p_thre_fifo) else $error("A-009 FAIL: THRE mismatch");

// A-010: DR reflects RX FIFO not empty
property p_dr_fifo;
  @(posedge clk_i) disable iff (rst_i)
    (dut.rx_fifo_count > 0) |-> dut.lsr_reg[0];
endproperty
assert property (p_dr_fifo) else $error("A-010 FAIL: DR mismatch");
```

### 4.4 Error Detection and Reporting

| Error Type | Detection Method | Report Format |
|------------|------------------|---------------|
| Data mismatch | Checker comparison | `$error("DATA MISMATCH: exp=%h act=%h")` |
| Frame error | Bit-level check | `$error("FRAME ERROR: bit %d exp=%b act=%b")` |
| Register error | Read-back check | `$error("REG ERROR: addr=%h exp=%h act=%h")` |
| Interrupt error | IIR check | `$error("INT ERROR: exp=%h act=%h")` |

---

## 5. Coverage Requirements

### 5.1 Coverage Goals

| Coverage Type | Target | Notes |
|---------------|--------|-------|
| Line Coverage | ≥95% | |
| Branch Coverage | ≥90% | |
| Toggle Coverage | ≥85% | |
| FSM State Coverage | 100% | TX and RX FSMs |
| Functional Coverage | 100% | All bins hit |

### 5.2 Functional Coverage Specification

#### 5.2.1 Coverpoint Specification

| Coverpoint ID | Signal/Expression | Bins | Rationale |
|---------------|-------------------|------|-----------|
| CP-001 | LCR[1:0] (data bits) | {5, 6, 7, 8} | All data widths |
| CP-002 | LCR[2] (stop bits) | {1, 2} | Both stop configs |
| CP-003 | LCR[5:3] (parity) | {none, odd, even, mark, space} | All parity modes |
| CP-004 | FCR[7:6] (RX trigger) | {1, 4, 8, 14} | All trigger levels |
| CP-005 | IIR[3:1] (int type) | {LSR, RX, timeout, THR, MSR} | All interrupt sources |
| CP-006 | LSR[4:1] (errors) | {none, OE, PE, FE, BI} | All error types |
| CP-007 | MCR[4] (loopback) | {0, 1} | Both modes |
| CP-008 | divisor | {1, 27, 651, 65535} | Baud rate corners |
| CP-009 | TX data | {0x00, 0xFF, 0x55, 0xAA} | Data corners |
| CP-010 | FIFO fill level | {0, 1, 8, 15, 16} | FIFO depth corners |

#### 5.2.2 Cross Coverage Specification

| Cross ID | Coverpoints | Purpose |
|----------|-------------|---------|
| CX-001 | data_bits × stop_bits × parity | All format combinations |
| CX-002 | data_bits × tx_data | All widths with corner data |
| CX-003 | trigger_level × fifo_fill | Trigger at all levels |
| CX-004 | error_type × int_enabled | Errors with/without interrupt |
| CX-005 | loopback × format | Loopback with all formats |

#### 5.2.3 Covergroup Implementation

```systemverilog
covergroup cg_uart @(posedge clk_i);
  // CP-001: Data bits
  cp_data_bits: coverpoint dut.lcr_reg[1:0] {
    bins bits_5 = {2'b00};
    bins bits_6 = {2'b01};
    bins bits_7 = {2'b10};
    bins bits_8 = {2'b11};
  }

  // CP-002: Stop bits
  cp_stop_bits: coverpoint dut.lcr_reg[2] {
    bins stop_1 = {1'b0};
    bins stop_2 = {1'b1};
  }

  // CP-003: Parity configuration
  cp_parity: coverpoint dut.lcr_reg[5:3] {
    bins none = {3'b000, 3'b010, 3'b100, 3'b110};
    bins odd = {3'b001};
    bins even = {3'b011};
    bins mark = {3'b101};
    bins space = {3'b111};
  }

  // CP-004: RX FIFO trigger level
  cp_rx_trigger: coverpoint dut.fcr_reg[7:6] iff (dut.fcr_reg[0]) {
    bins trig_1 = {2'b00};
    bins trig_4 = {2'b01};
    bins trig_8 = {2'b10};
    bins trig_14 = {2'b11};
  }

  // CP-005: Interrupt type
  cp_int_type: coverpoint dut.iir_reg[3:1] iff (!dut.iir_reg[0]) {
    bins line_status = {3'b011};
    bins rx_data = {3'b010};
    bins char_timeout = {3'b110};
    bins thr_empty = {3'b001};
    bins modem_status = {3'b000};
  }

  // CP-006: Error flags
  cp_errors: coverpoint dut.lsr_reg[4:1] {
    bins no_error = {4'b0000};
    bins overrun = {4'b0010};
    bins parity = {4'b0100};
    bins framing = {4'b1000};
    bins break_int = {4'b0001};  // Note: BI is bit 4
  }

  // CP-007: Loopback mode
  cp_loopback: coverpoint dut.mcr_reg[4] {
    bins normal = {1'b0};
    bins loopback = {1'b1};
  }

  // CP-008: Divisor corners
  cp_divisor: coverpoint {dut.dlm_reg, dut.dll_reg} {
    bins min_div = {16'd1};
    bins baud_115200 = {[16'd26:16'd28]};
    bins baud_9600 = {[16'd324:16'd326]};
    bins max_div = {16'd65535};
    bins other = default;
  }

  // CP-009: TX data corners
  cp_tx_data: coverpoint dut.thr_reg {
    bins all_zero = {8'h00};
    bins all_one = {8'hFF};
    bins alt_01 = {8'h55};
    bins alt_10 = {8'hAA};
    bins other = default;
  }

  // CP-010: FIFO fill level
  cp_rx_fifo_level: coverpoint dut.rx_fifo_count {
    bins empty = {0};
    bins low = {[1:3]};
    bins mid = {[4:7]};
    bins high = {[8:13]};
    bins near_full = {[14:15]};
    bins full = {16};
  }

  // CX-001: Format cross
  cx_format: cross cp_data_bits, cp_stop_bits, cp_parity;

  // CX-003: Trigger × fill level
  cx_trigger_fill: cross cp_rx_trigger, cp_rx_fifo_level;

  // CX-005: Loopback × format
  cx_loopback_format: cross cp_loopback, cp_data_bits, cp_parity;
endgroup

// TX FSM coverage
covergroup cg_uart_tx_fsm @(posedge clk_i);
  cp_tx_state: coverpoint dut.tx_state {
    bins idle = {TX_IDLE};
    bins start = {TX_START};
    bins data = {TX_DATA};
    bins parity = {TX_PARITY};
    bins stop = {TX_STOP};
  }

  cp_tx_trans: coverpoint dut.tx_state {
    bins idle_to_start = (TX_IDLE => TX_START);
    bins start_to_data = (TX_START => TX_DATA);
    bins data_to_parity = (TX_DATA => TX_PARITY);
    bins data_to_stop = (TX_DATA => TX_STOP);
    bins parity_to_stop = (TX_PARITY => TX_STOP);
    bins stop_to_idle = (TX_STOP => TX_IDLE);
    bins stop_to_start = (TX_STOP => TX_START);
  }
endgroup

// RX FSM coverage
covergroup cg_uart_rx_fsm @(posedge clk_i);
  cp_rx_state: coverpoint dut.rx_state {
    bins idle = {RX_IDLE};
    bins start = {RX_START};
    bins data = {RX_DATA};
    bins parity = {RX_PARITY};
    bins stop = {RX_STOP};
  }

  cp_rx_trans: coverpoint dut.rx_state {
    bins idle_to_start = (RX_IDLE => RX_START);
    bins start_to_data = (RX_START => RX_DATA);
    bins start_to_idle = (RX_START => RX_IDLE);  // False start
    bins data_to_parity = (RX_DATA => RX_PARITY);
    bins data_to_stop = (RX_DATA => RX_STOP);
    bins parity_to_stop = (RX_PARITY => RX_STOP);
    bins stop_to_idle = (RX_STOP => RX_IDLE);
  }
endgroup
```

### 5.3 Coverage Exclusions

| Exclusion | Location | Rationale |
|-----------|----------|-----------|
| DMA mode bits | FCR[3] | Not implemented |
| Invalid parity configs | LCR[5:3] | Only valid combinations |
| Divisor = 0 | DLL/DLM | Invalid configuration |

---

## 6. Test Case Specification

### 6.1 Test Case Categories

| Category | Purpose | Count |
|----------|---------|-------|
| Basic | Single byte TX/RX | 3 |
| Configuration | Format options | 6 |
| FIFO | Buffer operations | 5 |
| Interrupt | All sources | 6 |
| Error | Error detection | 4 |
| Modem | Control/status | 3 |
| Boundary | Edge cases | 2 |
| Random | Coverage closure | 1 (1000 frames) |
| Reset | Initialization | 1 |
| Stress | Continuous operation | 1 |

### 6.2 Test Case Table

| TC-ID | Category | Description | Stimulus | Expected Result | FP Coverage |
|-------|----------|-------------|----------|-----------------|-------------|
| TC-001 | Basic | TX single byte 8N1 | Write 0x55 to THR | stx_o frame matches | FP-001 |
| TC-002 | Basic | RX single byte 8N1 | Drive 0xAA on srx_i | RBR = 0xAA | FP-002 |
| TC-003 | Basic | Loopback mode | MCR[4]=1, write THR | RBR = THR | FP-003 |
| TC-004 | Config | Data bits 5 | LCR[1:0]=00 | 5-bit frame | FP-005 |
| TC-005 | Config | Data bits 6 | LCR[1:0]=01 | 6-bit frame | FP-005 |
| TC-006 | Config | Data bits 7 | LCR[1:0]=10 | 7-bit frame | FP-005 |
| TC-007 | Config | Stop bits 2 | LCR[2]=1 | 2 stop bits | FP-006 |
| TC-008 | Config | Parity odd/even/mark/space | LCR[5:3] variants | Correct parity | FP-007 |
| TC-009 | Config | Baud rate min/max | Divisor 1, 65535 | Correct timing | FP-008, FP-009 |
| TC-010 | FIFO | TX FIFO fill 16 | Write 16 bytes | LSR[5]=0 | FP-010 |
| TC-011 | FIFO | RX FIFO fill 16 | Receive 16 bytes | LSR[0]=1, no OE | FP-011 |
| TC-012 | FIFO | RX trigger 1/4/8/14 | FCR[7:6] variants | Interrupt at level | FP-012 |
| TC-013 | FIFO | TX FIFO reset | FCR[2]=1 | TX FIFO empty | FP-013 |
| TC-014 | FIFO | RX FIFO reset | FCR[1]=1 | RX FIFO empty | FP-014 |
| TC-015 | Interrupt | RX data available | IER[0]=1, receive | int_o=1, IIR=0x04 | FP-015 |
| TC-016 | Interrupt | THR empty | IER[1]=1, TX done | int_o=1, IIR=0x02 | FP-016 |
| TC-017 | Interrupt | Line status | IER[2]=1, error | int_o=1, IIR=0x06 | FP-017 |
| TC-018 | Interrupt | Modem status | IER[3]=1, CTS change | int_o=1, IIR=0x00 | FP-018 |
| TC-019 | Interrupt | Character timeout | No read after RX | int_o=1, IIR=0x0C | FP-019 |
| TC-020 | Interrupt | Priority | Multiple sources | Highest priority first | FP-020 |
| TC-021 | Error | Overrun | RX FIFO full + new byte | LSR[1]=1 | FP-021 |
| TC-022 | Error | Parity error | Wrong parity bit | LSR[2]=1 | FP-022 |
| TC-023 | Error | Framing error | Stop bit = 0 | LSR[3]=1 | FP-023 |
| TC-024 | Error | Break detection | srx_i low > 1 char | LSR[4]=1 | FP-024 |
| TC-025 | Modem | RTS/CTS | MCR[1], cts_i | rts_o, MSR[4] | FP-025 |
| TC-026 | Modem | DTR/DSR | MCR[0], dsr_i | dtr_o, MSR[5] | FP-026 |
| TC-027 | Modem | DCD/RI | dcd_i, ri_i | MSR[7:6] | FP-027 |
| TC-028 | Boundary | DLAB toggle | LCR[7]=1/0 | Access DLL/DLM vs RBR/THR | FP-028 |
| TC-029 | Boundary | Break control | LCR[6]=1 | stx_o forced low | FP-029 |
| TC-030 | Random | 1000 random frames | Random config/data | All match | FP-030 |
| TC-031 | Timing | Baud accuracy | Measure bit period | Within 2% | FP-031 |
| TC-032 | Reset | Register defaults | Assert reset | All regs default | FP-032 |
| TC-033 | Stress | 10000 bytes continuous | Max baud TX/RX | No errors | FP-033 |

### 6.3 Test Case Implementation Template

```systemverilog
// Wishbone write task
task automatic wb_write(input [2:0] addr, input [7:0] data);
  @(posedge clk_i);
  wb_adr_i <= addr;
  wb_dat_i <= data;
  wb_we_i <= 1'b1;
  wb_stb_i <= 1'b1;
  wb_cyc_i <= 1'b1;
  @(posedge clk_i iff wb_ack_o);
  wb_stb_i <= 1'b0;
  wb_cyc_i <= 1'b0;
  wb_we_i <= 1'b0;
endtask

// Wishbone read task
task automatic wb_read(input [2:0] addr, output [7:0] data);
  @(posedge clk_i);
  wb_adr_i <= addr;
  wb_we_i <= 1'b0;
  wb_stb_i <= 1'b1;
  wb_cyc_i <= 1'b1;
  @(posedge clk_i iff wb_ack_o);
  data = wb_dat_o;
  wb_stb_i <= 1'b0;
  wb_cyc_i <= 1'b0;
endtask

// Send serial byte on srx_i
task automatic send_serial_byte(
  input [7:0] data,
  input int bit_period,
  input int num_data_bits,
  input bit parity_en,
  input bit even_parity
);
  bit parity_bit;

  // Start bit
  srx_i <= 1'b0;
  repeat (bit_period) @(posedge clk_i);

  // Data bits (LSB first)
  for (int i = 0; i < num_data_bits; i++) begin
    srx_i <= data[i];
    repeat (bit_period) @(posedge clk_i);
  end

  // Parity bit
  if (parity_en) begin
    parity_bit = ^data[num_data_bits-1:0];
    if (!even_parity) parity_bit = ~parity_bit;
    srx_i <= parity_bit;
    repeat (bit_period) @(posedge clk_i);
  end

  // Stop bit
  srx_i <= 1'b1;
  repeat (bit_period) @(posedge clk_i);
endtask

// Test case: TX single byte
task automatic test_tx_single_byte(input [7:0] test_data, input string tc_name);
  bit [10:0] expected_frame;
  bit [10:0] actual_frame;
  int frame_idx;

  $display("%s - START", tc_name);

  // Configure 8N1
  wb_write(3'h3, 8'h03);  // LCR: 8 data bits, 1 stop, no parity

  // Set divisor (115200 @ 50MHz)
  wb_write(3'h3, 8'h83);  // LCR: DLAB=1
  wb_write(3'h0, 8'd27);  // DLL
  wb_write(3'h1, 8'd0);   // DLM
  wb_write(3'h3, 8'h03);  // LCR: DLAB=0

  // Write data
  wb_write(3'h0, test_data);

  // Capture TX frame
  frame_idx = 0;
  wait (stx_o == 1'b0);  // Start bit
  repeat (BIT_PERIOD/2) @(posedge clk_i);  // Sample mid-bit

  for (int i = 0; i < 10; i++) begin
    actual_frame[i] = stx_o;
    repeat (BIT_PERIOD) @(posedge clk_i);
  end

  // Build expected frame
  expected_frame = {1'b1, test_data, 1'b0};  // stop, data, start

  // Check
  if (actual_frame !== expected_frame) begin
    $error("%s FAIL: exp=%b act=%b", tc_name, expected_frame, actual_frame);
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
| All test cases pass | 0 errors in TC-001 to TC-033 |
| No assertion failures | A-001 to A-010 never fire |
| No X/Z on outputs | wb_dat_o, stx_o, int_o always defined |
| Simulation completes | No timeout (limit: 100M cycles) |

### 7.2 Coverage Closure Criteria

| Metric | Minimum | Target |
|--------|---------|--------|
| Line coverage | 95% | 100% |
| Branch coverage | 90% | 95% |
| Toggle coverage | 85% | 90% |
| TX FSM state coverage | 100% | 100% |
| RX FSM state coverage | 100% | 100% |
| FSM transition coverage | 100% | 100% |
| Functional coverage | 100% | 100% |

### 7.3 Exit Criteria

Verification complete when:

1. ✅ All 33 test cases pass
2. ✅ All 10 assertions pass
3. ✅ Functional coverage = 100%
4. ✅ Code coverage meets minimums
5. ✅ All 33 design spec FPs traced to passing tests

### 7.4 Simulation Exit Code

```systemverilog
final begin
  real func_cov = cg_uart.get_coverage();
  real tx_fsm_cov = cg_uart_tx_fsm.get_coverage();
  real rx_fsm_cov = cg_uart_rx_fsm.get_coverage();

  if (error_count == 0 && func_cov >= 100.0) begin
    $display("=== UART VERIFICATION PASSED ===");
    $display("Errors: 0");
    $display("Functional Coverage: %0.2f%%", func_cov);
    $display("TX FSM Coverage: %0.2f%%", tx_fsm_cov);
    $display("RX FSM Coverage: %0.2f%%", rx_fsm_cov);
    $finish(0);
  end else begin
    $display("=== UART VERIFICATION FAILED ===");
    $display("Errors: %0d", error_count);
    $display("Functional Coverage: %0.2f%%", func_cov);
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

### 8.2 Simulation Parameters

| Parameter | Value |
|-----------|-------|
| Timeout | 100,000,000 cycles |
| Random seed | Configurable via +seed= |
| Default baud | 115200 (divisor=27 @ 50MHz) |
| Clock frequency | 50 MHz |

### 8.3 Known Limitations

| Limitation | Impact | Mitigation |
|------------|--------|------------|
| Baud rate accuracy | ±2% due to integer divisor | Test actual vs expected timing |
| Long simulation time | Low baud rates take many cycles | Use high baud for stress tests |

---

## Appendix A: Traceability Matrix

| Design FP-ID | Description | Test Cases | Coverpoints | Assertions |
|--------------|-------------|------------|-------------|------------|
| FP-001 | TX single byte | TC-001 | CP-009 | A-002, A-003 |
| FP-002 | RX single byte | TC-002 | CP-009 | A-010 |
| FP-003 | Loopback | TC-003 | CP-007 | — |
| FP-004 | Register R/W | TC-028, TC-032 | — | A-001 |
| FP-005 | Data bits 5/6/7/8 | TC-004-006 | CP-001, CX-001 | — |
| FP-006 | Stop bits 1/2 | TC-007 | CP-002, CX-001 | — |
| FP-007 | Parity modes | TC-008 | CP-003, CX-001 | — |
| FP-008 | Baud max | TC-009 | CP-008 | — |
| FP-009 | Baud min | TC-009 | CP-008 | — |
| FP-010 | TX FIFO 16 | TC-010 | CP-010 | A-004 |
| FP-011 | RX FIFO 16 | TC-011 | CP-010 | A-004 |
| FP-012 | RX trigger levels | TC-012 | CP-004, CX-003 | — |
| FP-013 | TX FIFO reset | TC-013 | — | — |
| FP-014 | RX FIFO reset | TC-014 | — | — |
| FP-015 | RX data interrupt | TC-015 | CP-005 | A-008 |
| FP-016 | THR empty interrupt | TC-016 | CP-005 | A-008, A-009 |
| FP-017 | Line status interrupt | TC-017 | CP-005 | A-008 |
| FP-018 | Modem status interrupt | TC-018 | CP-005 | A-008 |
| FP-019 | Char timeout interrupt | TC-019 | CP-005 | — |
| FP-020 | Interrupt priority | TC-020 | CP-005 | — |
| FP-021 | Overrun error | TC-021 | CP-006 | — |
| FP-022 | Parity error | TC-022 | CP-006 | — |
| FP-023 | Framing error | TC-023 | CP-006 | — |
| FP-024 | Break detection | TC-024 | CP-006 | — |
| FP-025 | RTS/CTS | TC-025 | — | — |
| FP-026 | DTR/DSR | TC-026 | — | — |
| FP-027 | DCD/RI | TC-027 | — | — |
| FP-028 | DLAB access | TC-028 | — | — |
| FP-029 | Break control | TC-029 | — | — |
| FP-030 | Random frames | TC-030 | CX-001 | — |
| FP-031 | Baud accuracy | TC-031 | — | — |
| FP-032 | Reset defaults | TC-032 | — | A-005, A-006, A-007 |
| FP-033 | Stress test | TC-033 | — | — |

---

## Appendix B: Serial Frame Timing

### B.1 Bit Period Calculation

```
Bit Period (cycles) = Divisor × 16
Frame Time (cycles) = Bit Period × (1 + data_bits + parity + stop_bits)

Example: 8N1 @ divisor=27
  Bit Period = 27 × 16 = 432 cycles
  Frame Time = 432 × (1 + 8 + 0 + 1) = 4320 cycles
  Frame Time @ 50MHz = 4320 × 20ns = 86.4 µs
```

### B.2 Sampling Points

```
RX samples at 16× oversampling:
  - Start bit detection: falling edge on srx_i
  - Mid-bit sample: 8 samples after edge (sample 7-8-9 for majority vote)
  - Data/parity/stop: every 16 samples from start bit center
```

---

## Appendix C: Register Access Sequences

### C.1 Baud Rate Configuration

```systemverilog
task automatic set_baud_rate(input int divisor);
  bit [7:0] lcr_save;

  // Save LCR
  wb_read(3'h3, lcr_save);

  // Set DLAB
  wb_write(3'h3, lcr_save | 8'h80);

  // Write divisor
  wb_write(3'h0, divisor[7:0]);   // DLL
  wb_write(3'h1, divisor[15:8]);  // DLM

  // Restore LCR (clear DLAB)
  wb_write(3'h3, lcr_save & 8'h7F);
endtask
```

### C.2 FIFO Enable and Configure

```systemverilog
task automatic configure_fifo(input bit enable, input [1:0] rx_trigger);
  bit [7:0] fcr_val;

  fcr_val = {rx_trigger, 4'b0000, enable};
  wb_write(3'h2, fcr_val);

  // Optionally reset FIFOs
  wb_write(3'h2, fcr_val | 8'h06);  // Set RFIFOR and XFIFOR
endtask
```

### C.3 Interrupt Enable

```systemverilog
task automatic enable_interrupts(
  input bit rx_data_en,
  input bit thr_empty_en,
  input bit line_status_en,
  input bit modem_status_en
);
  bit [7:0] ier_val;

  ier_val = {4'b0000, modem_status_en, line_status_en, thr_empty_en, rx_data_en};
  wb_write(3'h1, ier_val);
endtask
```
