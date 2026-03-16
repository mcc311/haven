"""Smoke test: can the LLM generate a config-varying test for SDRAM?

Sends coverage gaps + existing testbench context to the LLM and asks it
to produce a UVM test that varies cfg_* signals between sequences.
"""
import os, sys, json
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

load_dotenv()

llm = ChatOpenAI(model="gpt-5.2-codex", temperature=0.3, max_tokens=4096)

PROMPT = """\
You are a UVM verification engineer. You have an SDRAM controller testbench with the following coverage results:

## Coverage Dashboard (41.72% total)
- Line: 68.67%, Cond: 44.44%, Toggle: 15.78%, FSM: 27.03%, Branch: 52.67%
- Module `sync_fifo` has **0% coverage** — never exercised

## Key Observation
The testbench has `cfg_*` configuration signals (driven as static constants in top.sv):
```
cfg_sdr_en = 1'b1
cfg_sdr_width = 2'b01     // 16-bit mode only
cfg_colbits = 2'b01       // 9-bit column only
cfg_sdr_mode_reg = 13'h0033
cfg_sdr_cas = 3'd3        // CAS=3 only
cfg_sdr_tras_d = 4'd5
cfg_sdr_trp_d = 4'd2
cfg_sdr_trcd_d = 4'd2
cfg_sdr_trcar_d = 4'd8
cfg_sdr_twr_d = 4'd2
cfg_sdr_rfsh = 12'd780
cfg_sdr_rfmax = 3'd4
cfg_req_depth = 2'd2
```

These never change → FSM states and datapaths for other widths/configs are never covered.

## Interface (signals available to drive)
```systemverilog
interface sdrc_top_if(input logic wb_clk_i, input logic wb_rst_i);
  logic cfg_sdr_en;
  logic [1:0] cfg_sdr_width;   // 2'b00=32bit, 2'b01=16bit, 2'b10=8bit
  logic [1:0] cfg_colbits;     // 2'b00=8, 2'b01=9, 2'b10=10, 2'b11=11
  logic [12:0] cfg_sdr_mode_reg;
  logic [3:0] cfg_sdr_tras_d;
  logic [3:0] cfg_sdr_trp_d;
  logic [3:0] cfg_sdr_trcd_d;
  logic [2:0] cfg_sdr_cas;
  logic [3:0] cfg_sdr_trcar_d;
  logic [3:0] cfg_sdr_twr_d;
  logic [11:0] cfg_sdr_rfsh;
  logic [2:0] cfg_sdr_rfmax;
  logic [1:0] cfg_req_depth;
  logic sdram_resetn;
  logic sdr_init_done;
  // ... Wishbone signals (wb_stb_i, wb_cyc_i, etc.) ...
endinterface
```

## Existing Driver (Wishbone master, template-generated)
The driver only drives `wb_*` signals. It does NOT touch `cfg_*`.

## Existing Sequences
8 sequences exist, all use fixed config. They do write/read via Wishbone.

## Task
Generate a **single new UVM sequence** class that:
1. Drives `cfg_*` signals directly via `vif` to test MULTIPLE configurations
2. For each config: disable controller → change config → re-enable → wait for `sdr_init_done` → do write/read traffic
3. Test at least these configurations:
   - 32-bit width (cfg_sdr_width=2'b00), CAS=2
   - 16-bit width (cfg_sdr_width=2'b01), CAS=3
   - 8-bit width (cfg_sdr_width=2'b10), CAS=2, different colbits
4. Use `virtual sdrc_top_if vif` obtained from config_db in the parent test

## Constraints
- The sequence needs vif access. You can either:
  (a) Make it a `uvm_sequence` that gets `vif` from config_db in `body()`, or
  (b) Make it a task in the test class itself
- Must wait for `sdr_init_done` after each config change before issuing traffic
- Must do actual Wishbone write+read to exercise the datapath (drive wb_* via vif directly, since the sequence has vif)
- Output ONLY the SystemVerilog code, no explanation
"""

resp = llm.invoke(PROMPT)
print("=" * 80)
print("LLM Response:")
print("=" * 80)
print(resp.content)
print("=" * 80)
print(f"\nTokens: {resp.response_metadata.get('token_usage', {})}")
