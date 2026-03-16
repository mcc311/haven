# SPI Master Verification Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 1.0 |
| Date | 2025-06-06 |
| Status | Draft |
| Design Spec Reference | spec_spi_en.md |
| Design Spec Version | 1.0 |

---

## 1. Verification Scope

### 1.1 Verification Objectives

| Objective | Description |
|-----------|-------------|
| Functional correctness | TX/RX data integrity across all SPI modes |
| Protocol compliance | All 4 SPI modes (CPOL/CPHA) correct timing |
| Clock divider accuracy | All 12 divider settings produce correct SCK |
| FIFO operation | 4-entry TX/RX FIFOs with flags |
| Interrupt generation | SPIF after configurable transfer count |
| Register compliance | M68HC11 compatible register behavior |
| Reset behavior | All registers to default values |

### 1.2 Features to Verify

| Feature ID | Feature Description | Design Spec Section |
|------------|---------------------|---------------------|
| F-001 | SPI Mode 0 (CPOL=0, CPHA=0) | 2.2 |
| F-002 | SPI Mode 1 (CPOL=0, CPHA=1) | 2.2 |
| F-003 | SPI Mode 2 (CPOL=1, CPHA=0) | 2.2 |
| F-004 | SPI Mode 3 (CPOL=1, CPHA=1) | 2.2 |
| F-005 | Clock dividers (2 to 4096) | 4.2 |
| F-006 | Write FIFO (4 entries) | 3.3 |
| F-007 | Read FIFO (4 entries) | 3.3 |
| F-008 | FIFO status flags | 4.2 (SPSR) |
| F-009 | Write collision (WCOL) | 3.4 |
| F-010 | Interrupt count (ICNT) | 4.2 (SPER) |
| F-011 | Interrupt enable (SPIE) | 4.2 (SPCR) |
| F-012 | SPIF flag and clear | 4.2 (SPSR) |
| F-013 | SPI enable (SPE) | 4.2 (SPCR) |
| F-014 | FIFO reset on SPE clear | 3.3 |
| F-015 | Wishbone bus protocol | 2.2 |
| F-016 | Reset behavior | 3.2 |

### 1.3 Features NOT Verified (Exclusions)

| Exclusion | Rationale |
|-----------|-----------|
| Slave mode | Not implemented per spec Section 8.2 |
| Slave Select (SS) | External GPIO per spec Section 8.2 |
| Variable word length | Fixed 8-bit per spec Section 8.2 |
| DMA interface | Not implemented per spec Section 8.2 |
| Reserved divider (ESPR=11) | Undefined behavior per spec |
| Synthesis timing | Verification focuses on functional correctness |

---

## 2. Verification Architecture

### 2.1 Testbench Block Diagram

```
+-----------------------------------------------------------------------------+
|                              tb_spi                                         |
|  +------------------+    +---------+    +------------------+    +--------+  |
|  | Wishbone Master  |--->|   SPI   |--->| SPI Monitor      |--->| Checker|  |
|  | (reg access)     |    | (DUT)   |    | (bit-level)      |    | vs Ref |  |
|  +------------------+    +---------+    +------------------+    +--------+  |
|         |                     |                 |                   |       |
|         v                     v                 v                   v       |
|  +------------------+    +---------+    +------------------+    +--------+  |
|  | SPI Slave Model  |<---|  sck_o  |    | Reference Model  |    | Result |  |
|  | (loopback/resp)  |    | mosi_o  |--->| spi_ref          |    | Logger |  |
|  +------------------+    | miso_i  |    +------------------+    +--------+  |
|                          +---------+                                        |
|                               |                                             |
|                               v                                             |
|                      +------------------+                                   |
|                      | Coverage         |                                   |
|                      | cg_spi           |                                   |
|                      +------------------+                                   |
+-----------------------------------------------------------------------------+
```

### 2.2 Testbench Components

| Component | Responsibility | Implementation |
|-----------|----------------|----------------|
| Wishbone Master | Register read/write | Tasks: wb_write(), wb_read() |
| SPI Slave Model | Respond to SPI transactions | Module: spi_slave_bfm |
| SPI Monitor | Capture SCK/MOSI/MISO | Always block sampling edges |
| Reference Model | Compute expected data | Class: spi_ref_model |
| Checker | Compare DUT vs reference | Immediate assertion + $error |
| Coverage Collector | Track functional coverage | covergroup cg_spi |
| Result Logger | Report pass/fail, coverage | $display + $finish exit code |

### 2.3 Clock and Reset Strategy

| Signal | Specification |
|--------|---------------|
| Clock period | 20ns (50 MHz) |
| Reset duration | 10 clock cycles |
| Reset type | Asynchronous, active-low (rst_i) |
| SPI clock | Derived from clk_i via divider |

---

## 3. Stimulus Strategy

### 3.1 Stimulus Categories

| Category | Description | Test Cases |
|----------|-------------|------------|
| Basic | Single byte TX/RX per mode | TC-001 to TC-004 |
| Configuration | Clock dividers, modes | TC-005 to TC-008 |
| FIFO | Fill, flags, overflow | TC-009 to TC-017 |
| Interrupt | ICNT, SPIE, flag clear | TC-018 to TC-024 |
| Sequence | Burst, streaming | TC-025 to TC-026 |
| Boundary | Min/max divider, data corners | TC-027 to TC-030 |
| Random | Random config and data | TC-031 (1000 transfers) |
| Reset | Initialization, mid-transfer | TC-032 to TC-033 |
| Stress | Continuous operation | TC-035 |

### 3.2 Stimulus Generation Method

| Signal | Width | Range/Constraints | Generation Method |
|--------|-------|-------------------|-------------------|
| dat_i | 8 | Full range | Directed + random |
| adr_i | 2 | 0-3 | All registers |
| CPOL | 1 | 0, 1 | All modes |
| CPHA | 1 | 0, 1 | All modes |
| ESPR/SPR | 4 | 0-11 valid, 12-15 reserved | All valid dividers |
| ICNT | 2 | 0-3 | All counts |
| miso_i | 1 | Response data | Slave model |

### 3.3 Randomization Constraints

```systemverilog
class spi_stimulus;
  rand bit [7:0] tx_data;
  rand bit cpol, cpha;
  rand bit [1:0] espr;
  rand bit [1:0] spr;
  rand bit [1:0] icnt;
  rand bit spie;

  // Valid divider (exclude reserved ESPR=11)
  constraint c_valid_divider {
    espr inside {2'b00, 2'b01, 2'b10};
  }

  // Data distribution
  constraint c_data_dist {
    tx_data dist {
      8'h00 := 5,
      8'hFF := 5,
      8'h55 := 5,
      8'hAA := 5,
      [8'h01:8'hFE] := 80
    };
  }

  // Mode distribution (equal)
  constraint c_mode_dist {
    cpol dist {1'b0 := 50, 1'b1 := 50};
    cpha dist {1'b0 := 50, 1'b1 := 50};
  }

  // Get divider value
  function int get_divider();
    case ({espr, spr})
      4'b0000: return 2;
      4'b0001: return 4;
      4'b0010: return 16;
      4'b0011: return 32;
      4'b0100: return 8;
      4'b0101: return 64;
      4'b0110: return 128;
      4'b0111: return 256;
      4'b1000: return 512;
      4'b1001: return 1024;
      4'b1010: return 2048;
      4'b1011: return 4096;
      default: return 0;  // Reserved
    endcase
  endfunction
endclass
```

### 3.4 Stimulus Sequences

| Sequence ID | Description | Steps |
|-------------|-------------|-------|
| SEQ-001 | Single transfer | 1. Configure SPCR/SPER → 2. Set SPE=1 → 3. Write SPDR → 4. Wait SPIF → 5. Read SPDR |
| SEQ-002 | Burst transfer | 1. Configure → 2. Write 4 bytes to SPDR → 3. Wait SPIF → 4. Read 4 bytes |
| SEQ-003 | Mode change | 1. Transfer Mode 0 → 2. Clear SPE → 3. Change CPOL/CPHA → 4. Set SPE → 5. Transfer |
| SEQ-004 | Divider change | 1. Transfer @ div=2 → 2. Change ESPR/SPR → 3. Transfer @ new div |
| SEQ-005 | FIFO overflow | 1. Write 5 bytes to SPDR → 2. Check WCOL → 3. Verify data |
| SEQ-006 | Interrupt test | 1. Set ICNT → 2. Enable SPIE → 3. Transfer ICNT+1 bytes → 4. Check inta_o |

---

## 4. Checking Strategy

### 4.1 Checking Methods

| Method | Application |
|--------|-------------|
| Reference Model Comparison | TX/RX data, SCK timing |
| Bit-level Verification | SPI protocol timing |
| Register Value Check | Read-back verification |
| Interrupt Verification | SPIF timing and inta_o |

### 4.2 Reference Model Specification

| Output Signal | Reference Model Function | Tolerance |
|---------------|--------------------------|-----------|
| mosi_o | shift_out(tx_data, cpol, cpha) | Exact bit match |
| RX data | shift_in(miso_i, cpol, cpha) | Exact byte match |
| sck_o period | clk_period × divider | ±1 cycle |
| sck_o idle | cpol | Exact match |

```systemverilog
class spi_ref_model;
  // Configuration
  bit cpol, cpha;
  int divider;

  // Expected SCK idle state
  function automatic bit sck_idle();
    return cpol;
  endfunction

  // Expected sample edge (for MISO capture)
  function automatic bit sample_on_rising();
    return (cpol == cpha);  // Mode 0,3: rising; Mode 1,2: falling
  endfunction

  // Expected shift edge (for MOSI change)
  function automatic bit shift_on_rising();
    return (cpol != cpha);  // Mode 0,3: falling; Mode 1,2: rising
  endfunction

  // Compute expected RX data from MISO sequence
  function automatic bit [7:0] compute_rx(input bit miso_bits[8]);
    bit [7:0] data;
    for (int i = 0; i < 8; i++)
      data[7-i] = miso_bits[i];  // MSB first
    return data;
  endfunction

  // Compute expected MOSI sequence from TX data
  function automatic void compute_mosi(
    input bit [7:0] tx_data,
    output bit mosi_bits[8]
  );
    for (int i = 0; i < 8; i++)
      mosi_bits[i] = tx_data[7-i];  // MSB first
  endfunction

  // Compute SCK period in clock cycles
  function automatic int sck_period();
    return divider;
  endfunction
endclass
```

### 4.3 Assertion Specification

| Assert ID | Property | Type | Severity |
|-----------|----------|------|----------|
| A-001 | Wishbone ack same cycle as stb & cyc | SVA | Error |
| A-002 | SCK idle = CPOL when SPE=1 and WFEMPTY | SVA | Error |
| A-003 | FIFO depth ≤ 4 | SVA | Error |
| A-004 | MSTR bit always 1 | SVA | Error |
| A-005 | After reset: SPCR = 0x10 | Immediate | Error |
| A-006 | After reset: SPSR = 0x05 | Immediate | Error |
| A-007 | After reset: SPER = 0x00 | Immediate | Error |
| A-008 | SPIF set after ICNT+1 transfers | SVA | Error |
| A-009 | No SCK toggle when SPE=0 | SVA | Error |
| A-010 | inta_o = SPIE & SPIF | SVA | Error |

```systemverilog
// A-001: Wishbone acknowledge timing (same cycle)
property p_wb_ack;
  @(posedge clk_i) disable iff (!rst_i)
    (stb_i && cyc_i) |-> ack_o;
endproperty
assert property (p_wb_ack) else $error("A-001 FAIL: WB ack timing");

// A-002: SCK idle matches CPOL
property p_sck_idle;
  @(posedge clk_i) disable iff (!rst_i)
    (dut.spcr_reg[6] && dut.spsr_reg[2]) |-> (sck_o == dut.spcr_reg[3]);
endproperty
assert property (p_sck_idle) else $error("A-002 FAIL: SCK idle != CPOL");

// A-003: FIFO depth
property p_fifo_depth;
  @(posedge clk_i) disable iff (!rst_i)
    (dut.wfifo_count <= 4) && (dut.rfifo_count <= 4);
endproperty
assert property (p_fifo_depth) else $error("A-003 FAIL: FIFO overflow");

// A-004: MSTR always 1
property p_mstr_fixed;
  @(posedge clk_i) disable iff (!rst_i)
    dut.spcr_reg[4] == 1'b1;
endproperty
assert property (p_mstr_fixed) else $error("A-004 FAIL: MSTR not 1");

// A-005: Reset SPCR value
always @(negedge rst_i) begin
  @(posedge clk_i);
  assert (dut.spcr_reg == 8'h10) else $error("A-005 FAIL: SPCR reset value");
end

// A-009: No SCK toggle when disabled
property p_no_sck_disabled;
  @(posedge clk_i) disable iff (!rst_i)
    !dut.spcr_reg[6] |-> $stable(sck_o);
endproperty
assert property (p_no_sck_disabled) else $error("A-009 FAIL: SCK toggle when SPE=0");

// A-010: Interrupt output
property p_inta;
  @(posedge clk_i) disable iff (!rst_i)
    inta_o == (dut.spcr_reg[7] && dut.spsr_reg[7]);
endproperty
assert property (p_inta) else $error("A-010 FAIL: inta_o mismatch");
```

### 4.4 Error Detection and Reporting

| Error Type | Detection Method | Report Format |
|------------|------------------|---------------|
| Data mismatch | Checker comparison | `$error("DATA MISMATCH: exp=%h act=%h")` |
| Timing error | SCK period check | `$error("SCK TIMING: exp=%d act=%d cycles")` |
| Protocol error | Bit-level check | `$error("PROTOCOL: %s at bit %d")` |
| Flag error | Register check | `$error("FLAG ERROR: %s exp=%b act=%b")` |

---

## 5. Coverage Requirements

### 5.1 Coverage Goals

| Coverage Type | Target | Notes |
|---------------|--------|-------|
| Line Coverage | ≥95% | |
| Branch Coverage | ≥90% | |
| Toggle Coverage | ≥85% | |
| FSM State Coverage | 100% | Transfer FSM |
| Functional Coverage | 100% | All bins hit |

### 5.2 Functional Coverage Specification

#### 5.2.1 Coverpoint Specification

| Coverpoint ID | Signal/Expression | Bins | Rationale |
|---------------|-------------------|------|-----------|
| CP-001 | CPOL | {0, 1} | Both polarities |
| CP-002 | CPHA | {0, 1} | Both phases |
| CP-003 | {ESPR, SPR} | 12 valid dividers | All clock rates |
| CP-004 | ICNT | {0, 1, 2, 3} | All interrupt counts |
| CP-005 | WFIFO status | {empty, partial, full} | Write FIFO states |
| CP-006 | RFIFO status | {empty, partial, full} | Read FIFO states |
| CP-007 | WCOL | {0, 1} | Write collision |
| CP-008 | TX data | {0x00, 0xFF, 0x55, 0xAA} | Data corners |
| CP-009 | SPIE | {0, 1} | Interrupt enable |
| CP-010 | SPE | {0, 1} | SPI enable |

#### 5.2.2 Cross Coverage Specification

| Cross ID | Coverpoints | Purpose |
|----------|-------------|---------|
| CX-001 | CPOL × CPHA | All 4 SPI modes |
| CX-002 | mode × divider | All modes with all dividers |
| CX-003 | mode × tx_data | All modes with corner data |
| CX-004 | ICNT × transfer_count | Interrupt at all counts |
| CX-005 | WFIFO_status × WCOL | Collision with FIFO states |

#### 5.2.3 Covergroup Implementation

```systemverilog
covergroup cg_spi @(posedge clk_i);
  // CP-001: Clock polarity
  cp_cpol: coverpoint dut.spcr_reg[3] {
    bins pol_0 = {1'b0};
    bins pol_1 = {1'b1};
  }

  // CP-002: Clock phase
  cp_cpha: coverpoint dut.spcr_reg[2] {
    bins pha_0 = {1'b0};
    bins pha_1 = {1'b1};
  }

  // CP-003: Clock divider
  cp_divider: coverpoint {dut.sper_reg[1:0], dut.spcr_reg[1:0]} {
    bins div_2 = {4'b0000};
    bins div_4 = {4'b0001};
    bins div_8 = {4'b0100};
    bins div_16 = {4'b0010};
    bins div_32 = {4'b0011};
    bins div_64 = {4'b0101};
    bins div_128 = {4'b0110};
    bins div_256 = {4'b0111};
    bins div_512 = {4'b1000};
    bins div_1024 = {4'b1001};
    bins div_2048 = {4'b1010};
    bins div_4096 = {4'b1011};
    illegal_bins reserved = {[4'b1100:4'b1111]};
  }

  // CP-004: Interrupt count
  cp_icnt: coverpoint dut.sper_reg[7:6] {
    bins icnt_1 = {2'b00};
    bins icnt_2 = {2'b01};
    bins icnt_3 = {2'b10};
    bins icnt_4 = {2'b11};
  }

  // CP-005: Write FIFO status
  cp_wfifo_status: coverpoint {dut.spsr_reg[3], dut.spsr_reg[2]} {
    bins empty = {2'b01};
    bins partial = {2'b00};
    bins full = {2'b10};
  }

  // CP-006: Read FIFO status
  cp_rfifo_status: coverpoint {dut.spsr_reg[1], dut.spsr_reg[0]} {
    bins empty = {2'b01};
    bins partial = {2'b00};
    bins full = {2'b10};
  }

  // CP-007: Write collision
  cp_wcol: coverpoint dut.spsr_reg[6] {
    bins no_collision = {1'b0};
    bins collision = {1'b1};
  }

  // CP-008: TX data corners (sample on SPDR write)
  cp_tx_data: coverpoint dat_i iff (stb_i && cyc_i && we_i && adr_i == 2'h2) {
    bins zero = {8'h00};
    bins ones = {8'hFF};
    bins alt_01 = {8'h55};
    bins alt_10 = {8'hAA};
    bins other = default;
  }

  // CP-009: Interrupt enable
  cp_spie: coverpoint dut.spcr_reg[7] {
    bins disabled = {1'b0};
    bins enabled = {1'b1};
  }

  // CP-010: SPI enable
  cp_spe: coverpoint dut.spcr_reg[6] {
    bins disabled = {1'b0};
    bins enabled = {1'b1};
  }

  // CX-001: SPI mode cross
  cx_spi_mode: cross cp_cpol, cp_cpha;

  // CX-002: Mode × divider (sample subset)
  cx_mode_divider: cross cx_spi_mode, cp_divider {
    // Reduce bins by ignoring some combinations
    ignore_bins fast_modes = binsof(cp_divider) intersect {[4'b1000:4'b1011]};
  }

  // CX-003: Mode × data
  cx_mode_data: cross cx_spi_mode, cp_tx_data;

  // CX-004: ICNT × SPIF
  cx_icnt_spif: cross cp_icnt, cp_spie;

  // CX-005: WFIFO × WCOL
  cx_wfifo_wcol: cross cp_wfifo_status, cp_wcol;
endgroup

// Transfer FSM coverage
covergroup cg_spi_fsm @(posedge clk_i);
  cp_state: coverpoint dut.state {
    bins idle = {IDLE};
    bins load = {LOAD};
    bins shift = {SHIFT};
    bins store = {STORE};
  }

  cp_trans: coverpoint dut.state {
    bins idle_to_load = (IDLE => LOAD);
    bins load_to_shift = (LOAD => SHIFT);
    bins shift_to_store = (SHIFT => STORE);
    bins store_to_idle = (STORE => IDLE);
    bins store_to_load = (STORE => LOAD);  // Back-to-back
  }
endgroup
```

### 5.3 Coverage Exclusions

| Exclusion | Location | Rationale |
|-----------|----------|-----------|
| Reserved divider (ESPR=11) | CP-003 | Undefined behavior |
| Slave mode | — | Not implemented |

---

## 6. Test Case Specification

### 6.1 Test Case Categories

| Category | Purpose | Count |
|----------|---------|-------|
| Basic | Single byte per mode | 4 |
| Configuration | Dividers, modes | 4 |
| FIFO | Buffer operations | 9 |
| Interrupt | ICNT, SPIE, flags | 7 |
| Sequence | Burst, streaming | 2 |
| Boundary | Min/max, data corners | 4 |
| Random | Coverage closure | 1 (1000 transfers) |
| Reset | Initialization | 2 |
| Timing | SCK accuracy | 1 |
| Stress | Continuous operation | 1 |

### 6.2 Test Case Table

| TC-ID | Category | Description | Stimulus | Expected Result | FP Coverage |
|-------|----------|-------------|----------|-----------------|-------------|
| TC-001 | Basic | Mode 0 TX/RX | CPOL=0,CPHA=0, tx=0x55 | rx=loopback | FP-001 |
| TC-002 | Basic | Mode 1 TX/RX | CPOL=0,CPHA=1, tx=0xAA | rx=loopback | FP-002 |
| TC-003 | Basic | Mode 2 TX/RX | CPOL=1,CPHA=0, tx=0x55 | rx=loopback | FP-003 |
| TC-004 | Basic | Mode 3 TX/RX | CPOL=1,CPHA=1, tx=0xAA | rx=loopback | FP-004 |
| TC-005 | Config | Register R/W | Write/read all regs | Read = written | FP-005 |
| TC-006 | Config | All 12 dividers | Each ESPR/SPR combo | Correct SCK freq | FP-006 |
| TC-007 | Config | CPOL=0 idle | SPE=1, WFEMPTY | sck_o = 0 | FP-007 |
| TC-008 | Config | CPOL=1 idle | SPE=1, WFEMPTY | sck_o = 1 | FP-008 |
| TC-009 | FIFO | Write FIFO fill 4 | Write 4 bytes | WFFULL=1 | FP-009 |
| TC-010 | FIFO | Read FIFO fill 4 | Receive 4 bytes | RFFULL=1 | FP-010 |
| TC-011 | FIFO | WFEMPTY flag | After TX complete | WFEMPTY=1 | FP-011 |
| TC-012 | FIFO | WFFULL flag | Write 4 bytes | WFFULL=1 | FP-012 |
| TC-013 | FIFO | RFEMPTY flag | After read all | RFEMPTY=1 | FP-013 |
| TC-014 | FIFO | RFFULL flag | Receive 4 bytes | RFFULL=1 | FP-014 |
| TC-015 | FIFO | Write collision | Write 5th byte | WCOL=1 | FP-015 |
| TC-016 | FIFO | Read FIFO overflow | Receive 5 bytes | Silent overflow | FP-016 |
| TC-017 | FIFO | FIFO reset on SPE=0 | Clear SPE | FIFOs empty | FP-017 |
| TC-018 | Interrupt | SPIF after 1 (ICNT=00) | 1 transfer | SPIF=1 | FP-018 |
| TC-019 | Interrupt | SPIF after 2 (ICNT=01) | 2 transfers | SPIF=1 after 2nd | FP-019 |
| TC-020 | Interrupt | SPIF after 3 (ICNT=10) | 3 transfers | SPIF=1 after 3rd | FP-020 |
| TC-021 | Interrupt | SPIF after 4 (ICNT=11) | 4 transfers | SPIF=1 after 4th | FP-021 |
| TC-022 | Interrupt | SPIE enable/disable | Toggle SPIE | inta_o follows | FP-022 |
| TC-023 | Interrupt | SPIF clear | Write 1 to SPIF | SPIF=0 | FP-023 |
| TC-024 | Interrupt | WCOL clear | Write 1 to WCOL | WCOL=0 | FP-024 |
| TC-025 | Sequence | 4-byte burst | Write 4, wait, read 4 | All match | FP-025 |
| TC-026 | Sequence | 16-byte stream | Continuous TX/RX | All match | FP-026 |
| TC-027 | Boundary | Min divider (÷2) | ESPR=00,SPR=00 | Max SCK freq | FP-027 |
| TC-028 | Boundary | Max divider (÷4096) | ESPR=10,SPR=11 | Min SCK freq | FP-028 |
| TC-029 | Boundary | TX data = 0x00 | tx=0x00 | rx=0x00 | FP-029 |
| TC-030 | Boundary | TX data = 0xFF | tx=0xFF | rx=0xFF | FP-030 |
| TC-031 | Random | 1000 random transfers | Random mode/data | All match | FP-031 |
| TC-032 | Reset | Register defaults | Assert reset | SPCR=0x10, etc. | FP-032 |
| TC-033 | Reset | Reset during transfer | Reset mid-transfer | Clean abort | FP-033 |
| TC-034 | Timing | SCK frequency | Measure period | Within ±1 cycle | FP-034 |
| TC-035 | Stress | 10000 transfers | Continuous | No errors | FP-035 |

### 6.3 Test Case Implementation Template

```systemverilog
// Wishbone write task
task automatic wb_write(input [1:0] addr, input [7:0] data);
  @(posedge clk_i);
  adr_i <= addr;
  dat_i <= data;
  we_i <= 1'b1;
  stb_i <= 1'b1;
  cyc_i <= 1'b1;
  @(posedge clk_i);  // ack same cycle
  stb_i <= 1'b0;
  cyc_i <= 1'b0;
  we_i <= 1'b0;
endtask

// Wishbone read task
task automatic wb_read(input [1:0] addr, output [7:0] data);
  @(posedge clk_i);
  adr_i <= addr;
  we_i <= 1'b0;
  stb_i <= 1'b1;
  cyc_i <= 1'b1;
  @(posedge clk_i);  // ack same cycle
  data = dat_o;
  stb_i <= 1'b0;
  cyc_i <= 1'b0;
endtask

// Configure SPI mode and divider
task automatic configure_spi(
  input bit cpol, cpha,
  input bit [1:0] espr, spr,
  input bit [1:0] icnt,
  input bit spie
);
  bit [7:0] spcr_val, sper_val;

  // SPCR: SPIE, SPE=0, MSTR=1, CPOL, CPHA, SPR
  spcr_val = {spie, 1'b0, 1'b0, 1'b1, cpol, cpha, spr};
  wb_write(2'h0, spcr_val);

  // SPER: ICNT, reserved, ESPR
  sper_val = {icnt, 4'b0000, espr};
  wb_write(2'h3, sper_val);

  // Enable SPI
  spcr_val[6] = 1'b1;
  wb_write(2'h0, spcr_val);
endtask

// Single byte transfer with loopback check
task automatic test_single_transfer(
  input bit [7:0] tx_data,
  input bit cpol, cpha,
  input string tc_name
);
  bit [7:0] rx_data;
  bit [7:0] spsr;

  $display("%s - START", tc_name);

  // Configure
  configure_spi(cpol, cpha, 2'b00, 2'b00, 2'b00, 1'b0);

  // Write TX data
  wb_write(2'h2, tx_data);

  // Wait for transfer complete (poll SPIF)
  do begin
    wb_read(2'h1, spsr);
  end while (!spsr[7]);

  // Clear SPIF
  wb_write(2'h1, 8'h80);

  // Read RX data
  wb_read(2'h2, rx_data);

  // Check (loopback: rx should equal tx)
  if (rx_data !== tx_data) begin
    $error("%s FAIL: tx=%h rx=%h", tc_name, tx_data, rx_data);
    error_count++;
  end else begin
    $display("%s - PASS", tc_name);
  end
endtask

// Test SPIF timing with ICNT
task automatic test_spif_icnt(
  input bit [1:0] icnt,
  input string tc_name
);
  bit [7:0] spsr;
  int expected_count = icnt + 1;

  $display("%s - START (ICNT=%d, expect SPIF after %d transfers)", tc_name, icnt, expected_count);

  // Configure with specified ICNT
  configure_spi(1'b0, 1'b0, 2'b00, 2'b00, icnt, 1'b0);

  // Perform transfers
  for (int i = 0; i < expected_count; i++) begin
    wb_write(2'h2, 8'hA5);

    // Wait for this transfer to complete
    repeat (20) @(posedge clk_i);  // Divider=2, 8 bits = 16 cycles + overhead

    // Check SPIF
    wb_read(2'h1, spsr);

    if (i < expected_count - 1) begin
      // SPIF should NOT be set yet
      if (spsr[7]) begin
        $error("%s FAIL: SPIF set early at transfer %d", tc_name, i+1);
        error_count++;
        return;
      end
    end else begin
      // SPIF should be set now
      if (!spsr[7]) begin
        $error("%s FAIL: SPIF not set after %d transfers", tc_name, expected_count);
        error_count++;
        return;
      end
    end
  end

  // Clear SPIF
  wb_write(2'h1, 8'h80);

  $display("%s - PASS", tc_name);
endtask
```

---

## 7. Pass/Fail Criteria

### 7.1 Test Execution Criteria

| Criterion | Requirement |
|-----------|-------------|
| All test cases pass | 0 errors in TC-001 to TC-035 |
| No assertion failures | A-001 to A-010 never fire |
| No X/Z on outputs | dat_o, sck_o, mosi_o, inta_o always defined |
| Simulation completes | No timeout (limit: 50M cycles) |

### 7.2 Coverage Closure Criteria

| Metric | Minimum | Target |
|--------|---------|--------|
| Line coverage | 95% | 100% |
| Branch coverage | 90% | 95% |
| Toggle coverage | 85% | 90% |
| FSM state coverage | 100% | 100% |
| FSM transition coverage | 100% | 100% |
| Functional coverage | 100% | 100% |

### 7.3 Exit Criteria

Verification complete when:

1. ✅ All 35 test cases pass
2. ✅ All 10 assertions pass
3. ✅ Functional coverage = 100%
4. ✅ Code coverage meets minimums
5. ✅ All 35 design spec FPs traced to passing tests

### 7.4 Simulation Exit Code

```systemverilog
final begin
  real func_cov = cg_spi.get_coverage();
  real fsm_cov = cg_spi_fsm.get_coverage();

  if (error_count == 0 && func_cov >= 100.0) begin
    $display("=== SPI VERIFICATION PASSED ===");
    $display("Errors: 0");
    $display("Functional Coverage: %0.2f%%", func_cov);
    $display("FSM Coverage: %0.2f%%", fsm_cov);
    $finish(0);
  end else begin
    $display("=== SPI VERIFICATION FAILED ===");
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
| Timeout | 50,000,000 cycles |
| Random seed | Configurable via +seed= |
| Default divider | 2 (fastest) |
| Clock frequency | 50 MHz |

### 8.3 Known Limitations

| Limitation | Impact | Mitigation |
|------------|--------|------------|
| Long simulation for slow dividers | ÷4096 takes many cycles | Use fast divider for stress tests |
| No slave select | External GPIO required | Test with loopback only |

---

## Appendix A: Traceability Matrix

| Design FP-ID | Description | Test Cases | Coverpoints | Assertions |
|--------------|-------------|------------|-------------|------------|
| FP-001 | Mode 0 TX/RX | TC-001 | CX-001 | A-002 |
| FP-002 | Mode 1 TX/RX | TC-002 | CX-001 | A-002 |
| FP-003 | Mode 2 TX/RX | TC-003 | CX-001 | A-002 |
| FP-004 | Mode 3 TX/RX | TC-004 | CX-001 | A-002 |
| FP-005 | Register R/W | TC-005 | — | A-001 |
| FP-006 | All dividers | TC-006 | CP-003 | — |
| FP-007 | CPOL=0 idle | TC-007 | CP-001 | A-002 |
| FP-008 | CPOL=1 idle | TC-008 | CP-001 | A-002 |
| FP-009 | Write FIFO fill | TC-009 | CP-005 | A-003 |
| FP-010 | Read FIFO fill | TC-010 | CP-006 | A-003 |
| FP-011 | WFEMPTY flag | TC-011 | CP-005 | — |
| FP-012 | WFFULL flag | TC-012 | CP-005 | — |
| FP-013 | RFEMPTY flag | TC-013 | CP-006 | — |
| FP-014 | RFFULL flag | TC-014 | CP-006 | — |
| FP-015 | Write collision | TC-015 | CP-007, CX-005 | — |
| FP-016 | Read FIFO overflow | TC-016 | CP-006 | — |
| FP-017 | FIFO reset | TC-017 | CP-010 | — |
| FP-018 | SPIF ICNT=00 | TC-018 | CP-004 | A-008 |
| FP-019 | SPIF ICNT=01 | TC-019 | CP-004 | A-008 |
| FP-020 | SPIF ICNT=10 | TC-020 | CP-004 | A-008 |
| FP-021 | SPIF ICNT=11 | TC-021 | CP-004 | A-008 |
| FP-022 | SPIE enable | TC-022 | CP-009 | A-010 |
| FP-023 | SPIF clear | TC-023 | — | — |
| FP-024 | WCOL clear | TC-024 | CP-007 | — |
| FP-025 | 4-byte burst | TC-025 | — | — |
| FP-026 | 16-byte stream | TC-026 | — | — |
| FP-027 | Min divider | TC-027 | CP-003 | — |
| FP-028 | Max divider | TC-028 | CP-003 | — |
| FP-029 | TX data 0x00 | TC-029 | CP-008 | — |
| FP-030 | TX data 0xFF | TC-030 | CP-008 | — |
| FP-031 | Random | TC-031 | CX-001-005 | — |
| FP-032 | Reset defaults | TC-032 | — | A-005, A-006, A-007 |
| FP-033 | Reset mid-transfer | TC-033 | — | — |
| FP-034 | SCK accuracy | TC-034 | — | — |
| FP-035 | Stress test | TC-035 | — | — |

---

## Appendix B: SPI Timing Details

### B.1 SCK Period Calculation

```
SCK Period (cycles) = Divider
SCK Frequency = clk_i frequency / Divider

Example @ 50 MHz:
  Divider=2:    SCK = 25 MHz
  Divider=64:   SCK = 781.25 kHz
  Divider=4096: SCK = 12.2 kHz
```

### B.2 Transfer Timing

```
Transfer Time (cycles) = 8 × Divider + overhead

Example @ Divider=2:
  Transfer Time ≈ 8 × 2 + 2 = 18 cycles
  Transfer Time @ 50MHz = 360 ns
```

### B.3 Mode Timing Diagrams

```
Mode 0 (CPOL=0, CPHA=0):
  SCK:  ____/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\____
  MOSI: ====X D7 X D6 X D5 X D4 X D3 X D2 X D1 X D0 X========
             ↑    ↑    ↑    ↑    ↑    ↑    ↑    ↑
          Sample on rising edge

Mode 1 (CPOL=0, CPHA=1):
  SCK:  ____/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\____
  MOSI: ========X D7 X D6 X D5 X D4 X D3 X D2 X D1 X D0 X====
                   ↑    ↑    ↑    ↑    ↑    ↑    ↑    ↑
                Sample on falling edge

Mode 2 (CPOL=1, CPHA=0):
  SCK:  ‾‾‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\‾‾‾‾
  MOSI: ====X D7 X D6 X D5 X D4 X D3 X D2 X D1 X D0 X========
             ↑    ↑    ↑    ↑    ↑    ↑    ↑    ↑
          Sample on falling edge

Mode 3 (CPOL=1, CPHA=1):
  SCK:  ‾‾‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\__/‾‾\‾‾‾‾
  MOSI: ========X D7 X D6 X D5 X D4 X D3 X D2 X D1 X D0 X====
                   ↑    ↑    ↑    ↑    ↑    ↑    ↑    ↑
                Sample on rising edge
```

---

## Appendix C: SPI Slave BFM

```systemverilog
// Simple SPI slave model for loopback testing
module spi_slave_bfm (
  input  wire sck,
  input  wire mosi,
  output reg  miso,
  input  wire cpol,
  input  wire cpha
);
  bit [7:0] shift_reg;
  int bit_count;
  wire sample_edge, shift_edge;

  // Determine edges based on mode
  assign sample_edge = (cpol == cpha) ? sck : ~sck;  // Rising for mode 0,3
  assign shift_edge = (cpol != cpha) ? sck : ~sck;   // Falling for mode 0,3

  // Sample MOSI on sample edge
  always @(posedge sample_edge) begin
    shift_reg <= {shift_reg[6:0], mosi};
    bit_count <= bit_count + 1;
  end

  // Shift out MISO on shift edge (loopback: echo received data)
  always @(posedge shift_edge or negedge shift_edge) begin
    if (cpha == 0) begin
      // CPHA=0: shift on opposite edge from sample
      miso <= shift_reg[7];
    end
  end

  // For CPHA=1, shift before first clock
  always @(negedge sample_edge) begin
    if (cpha == 1) begin
      miso <= shift_reg[7];
    end
  end

  // Reset
  initial begin
    shift_reg = 8'h00;
    bit_count = 0;
    miso = 1'b0;
  end
endmodule
```
