# I2C Master Controller Verification Specification

## Document Info

| Field | Value |
|-------|-------|
| Version | 1.8 |
| Date | 2006-09-04 |
| Design Spec Reference | spec.md |

---

## 1. Verification Scope

### 1.1 Verification Objectives

| Objective | Description |
|-----------|-------------|
| Register access | Prescaler write and readback through WISHBONE interface |
| Write transfer | Write bytes to slave with START and STOP generation |
| Read transfer | Read bytes from slave using repeated START |
| Clock stretching | Slave holds SCL low; master waits and resumes correctly |
| NACK detection | Invalid slave memory address triggers NACK response |
| Multi-master bus | Two I2C masters share the same bus (structural, not exercised) |

### 1.2 Features Verified

| Feature ID | Feature Description | Design Spec Section |
|------------|---------------------|---------------------|
| F-001 | Prescaler register write and readback | 3.2 |
| F-002 | Core enable via CTR register | 3.3 |
| F-003 | Write single byte to slave with START | 4.2 |
| F-004 | Write with auto-increment slave address | 4.2 |
| F-005 | Clock stretching (SCL forced low externally) | 4.5 |
| F-006 | Repeated START for read after write | 4.3 |
| F-007 | Read byte and verify data (0xa5) | 4.3 |
| F-008 | Read byte and verify data (0x5a) | 4.3 |
| F-009 | Sequential read from slave (3rd, 4th bytes) | 4.3 |
| F-010 | NACK on invalid slave memory address (0x10) | 4.1 |
| F-011 | STOP condition generation | 4.1 |
| F-012 | TIP bit polling for transfer completion | 3.7 |

### 1.3 Features NOT Verified

| Exclusion | Rationale |
|-----------|-----------|
| Multi-master arbitration | Two masters instantiated but not used concurrently |
| Interrupt-driven transfers | Testbench uses TIP polling, not interrupt-based flow |
| 10-bit addressing | Only 7-bit addressing tested |
| Fast mode (400 KHz) | Prescaler set for testbench speed, not real 400 KHz |

---

## 2. Verification Architecture

### 2.1 Testbench Block Diagram

```
+------------------------------------------------------------------+
|                      tst_bench_top                                |
|                                                                   |
|  ┌──────────────┐   ┌─────────────┐   ┌───────────────────────┐  |
|  │wb_master_model│──>│i2c_master_top│──>│ I2C Bus (wired-AND)  │  |
|  │ (Wishbone BFM)│   │ (i2c_top)   │   │ pullup + 600ps delay │  |
|  └──────────────┘   ├─────────────┤   │                       │  |
|                      │i2c_master_top│──>│                       │  |
|                      │ (i2c_top2)  │   │                       │  |
|                      └─────────────┘   │                       │  |
|                                        │  ┌─────────────────┐  │  |
|                                        │  │i2c_slave_model  │  │  |
|                                        │  │ addr=0x10       │  │  |
|                                        │  │ 4-byte memory   │  │  |
|                                        │  └─────────────────┘  │  |
|                                        └───────────────────────┘  |
+------------------------------------------------------------------+
```

### 2.2 Testbench Components

| Component | Module | Responsibility |
|-----------|--------|----------------|
| Wishbone Master BFM | wb_master_model | `wb_write()`, `wb_read()`, `wb_cmp()` tasks |
| I2C Master 0 | i2c_master_top (i2c_top) | DUT, selected when adr[3]=0 |
| I2C Master 1 | i2c_master_top (i2c_top2) | Second master, selected when adr[3]=1 |
| I2C Slave | i2c_slave_model | 7-bit address 0x10, 4-byte memory, ACK/NACK |
| I2C Bus | delay modules + pullup | 600 ps propagation delay, wired-AND via tristate |
| Data Mux | combinational | `dat_i = (stb0 & dat0_i) | (stb1 & dat1_i)` |

### 2.3 Clock and Reset

| Signal | Specification |
|--------|---------------|
| Clock period | 10 ns (100 MHz), `always #5 clk = ~clk` |
| Timescale | 1ns / 10ps |
| Reset | Active-low asynchronous (`rstn`), assert for 1 clock cycle |
| Reset sequence | rstn=1 → rstn=0 (1 cycle) → rstn=1 |

### 2.4 I2C Bus Model

| Parameter | Value |
|-----------|-------|
| Prescaler | PRERlo=0xc8, PRERhi=0x00 (prescale=200) |
| Bus delay | 600 ps per `delay` module |
| Pull-ups | `pullup` primitives on SCL and SDA |
| Slave address | 7'b0010_000 (0x10) |
| Slave memory | 4 bytes (addresses 0-3 valid, 4-15 NACK) |

---

## 3. Test Scenarios

### 3.1 Test Sequence

| TC-ID | Description | Expected Result |
|-------|-------------|-----------------|
| TC-001 | Program prescaler: write 0xc8 to PRERlo, 0x00 to PRERhi | -- |
| TC-002 | Read back prescaler registers | PRERlo=0xc8, PRERhi=0x00 |
| TC-003 | Enable core: write 0x80 to CTR | -- |
| TC-004 | Write to slave addr 0x10: START + address + WR | Slave ACKs |
| TC-005 | Write memory address 0x01 to slave | Slave ACKs |
| TC-006 | Write data 0xa5 to slave (with clock stretching) | Data stored at slave mem[1] |
| TC-007 | Write data 0x5a + STOP (auto-increment to mem[2]) | Data stored at slave mem[2] |
| TC-008 | Read from slave: repeated START, address 0x01 | -- |
| TC-009 | Read first byte | Data = 0xa5 |
| TC-010 | Read second byte | Data = 0x5a |
| TC-011 | Read 3rd and 4th bytes (sequential) | Values from mem[3], mem[0] |
| TC-012 | Write invalid memory address 0x10 to slave | Slave sends NACK (sr[7]=1) |
| TC-013 | Generate STOP condition | Bus released |

### 3.2 Clock Stretching Test

Between TC-006 and TC-007, the testbench forces SCL low for 100 us to simulate
a slave inserting wait states:

```verilog
while (scl) #1;
force scl = 1'b0;
#100000;
release scl;
```

The master must detect the held SCL, freeze its state machine, and resume correctly
after SCL is released.

---

## 4. Checking Strategy

### 4.1 Checking Methods

| Method | Application |
|--------|-------------|
| Register readback | `wb_cmp()` task: read and compare prescaler values |
| Data comparison | Read RXR and compare with expected 0xa5, 0x5a |
| NACK check | Read SR and verify bit 7 (RxACK) = 1 for invalid address |
| TIP polling | `while(q[1]) wb_read(SR, q)` — verify transfer completes |

### 4.2 Error Tracking

```verilog
integer error_count;
// ...
if (qq !== 8'ha5) begin
    $display("\nERROR: Expected a5, received %x at time %t", qq, $time);
    error_count = error_count + 1;
end
```

Errors are counted (not halted). All checks run to completion.

---

## 5. Pass/Fail Criteria

### 5.1 Test Execution Criteria

| Criterion | Requirement |
|-----------|-------------|
| All data checks pass | Read bytes match expected 0xa5 and 0x5a |
| NACK correctly detected | SR[7]=1 after writing invalid slave address |
| Clock stretching handled | Transfer completes after forced SCL hold |
| "TEST PASSED" displayed | error_count = 0 at end of simulation |
| Simulation completes | $finish reached after 25 us post-test delay |

### 5.2 Test Flow Summary

```
1. Reset system (active-low async reset)
2. Program prescaler (PRERlo=0xc8, PRERhi=0x00)
3. Verify prescaler readback
4. Enable core (CTR=0x80)
5. Write 0xa5 to slave[0x01], 0x5a to slave[0x02] with STOP
   (includes 100us clock stretch test)
6. Repeated START, read back slave[0x01]=0xa5, slave[0x02]=0x5a
7. Sequential read of slave[0x03] and slave[0x00]
8. Invalid address (0x10) → verify NACK
9. STOP → wait 25us → report PASS/FAIL
```
