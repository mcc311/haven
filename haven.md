# HAVEN — Hybrid Automated Verification ENgine

**Version:** 2.4
**Date:** 2026-02-27
**Status:** Implementation Spec
**Target:** Claude Code implementation guide
**Changelog:**
- v2.4 — Phase 0 auto-config from spec, compile-check promoted to Phase 5, unified CLI, self-contained output dirs
- v2.3 — Removed SpyGlass and Verdi (VCS covers their use cases), clarified URG is part of VCS, simplified to 2 EDA tools (VCS + VC Formal), cleaned ablation to 5 configs
- v2.2 — Two-stage design, self-ablation evaluation, mutation testing, LLM role clarification  
- v2.1 — Added EDA tool integration

---

## 1. What is HAVEN

HAVEN is a hybrid framework for automated UVM testbench generation. Unlike pure-LLM approaches (e.g., UVM²), HAVEN assigns each subtask to the optimal tool:

- **Template engine** → deterministic UVM structure (boilerplate)
- **LLM** → semantic understanding tasks (SPEC extraction, test scenario invention, coverage gap analysis)
- **Bayesian Optimization** → numerical optimization (constraint parameter tuning for coverage closure)
- **User-provided reference model** → correctness checking (scoreboard comparison)
- **EDA tools** → simulation, coverage collection, formal dead code proof
  - **VCS** → compile-check (Phase 5), simulation, coverage collection including FSM coverage (Phase 6, 7). URG (bundled with VCS) for structured coverage report parsing
  - **VC Formal** → mathematically prove unreachable code / dead code (Phase 7)

**Core thesis:** LLM is powerful but not universal. Using LLM for deterministic or numerical tasks wastes tokens and introduces unnecessary errors. HAVEN proves that a hybrid approach outperforms pure-LLM.

### 1.1 Two-Stage Design

HAVEN operates in two stages, mirroring how real verification engineers work in parallel with RTL designers:

```
Stage 1 — Generation (SPEC only, no DUT needed):
  Phase 0: Config auto-generation (LLM reads spec)
  Phase 1-4: SPEC → complete UVM testbench
  Phase 5: Compile-check & fix (VCS syntax check)
  Can run on Day 1 when SPEC is ready, before DUT exists
  Output: UVM skeleton + initial test sequences (compile-verified)

Stage 2 — Refinement (DUT + Ref Model needed):
  Phase 6-7: testbench + DUT + Ref Model → simulation → coverage loop
  Runs when DUT and Ref Model are delivered
  Output: improved sequences + coverage report
```

What changes between stages:
```
Fixed after Stage 1 (never changes):
  interface, seq_item, driver, monitor, agent,
  scoreboard, subscriber, env, test, top

Iteratively improved in Stage 2:
  sequences (test scenarios) ← Phase 7 adds new directed tests, BO tunes constraints
  occasional runtime fixes   ← Phase 6 fixes simulation issues
```

### 1.2 LLM's Four Specific Roles

LLM is used ONLY where semantic understanding is irreplaceable:

**Role 1 — Read SPEC (Phase 1):**
Extract function points, protocol behavior, operational flow from natural language spec. No EDA tool can read "encryption completes in 11 cycles after start asserts."

**Role 2 — Write driver/monitor/subscriber behavior (Phase 3):**
Template generates class skeleton, but LLM fills in protocol-specific logic: SPI bit-shifting in driver, transaction boundary detection in monitor, function-point-to-coverpoint mapping in subscriber.

**Role 3 — Invent test scenarios (Phase 4):**
The core value. Template can't invent tests (doesn't understand DUT), BO can't invent tests (only tunes params). Only LLM can reason: "AES needs NIST test vectors, boundary cases, reset mid-encryption, back-to-back with different keys."

**Role 4 — Analyze coverage gaps and write directed tests (Phase 7):**
Read DUT code + coverage report → reason "line 142 is error path, never hit because all tests set key_valid=1" → generate targeted test with key_valid=0. VC Formal proves reachability, but can't tell you HOW to reach it.

### 1.3 Tool Assignment Summary

| Task | Tool | Why Not LLM |
|------|------|-------------|
| UVM skeleton (boilerplate) | Template engine | Deterministic, LLM adds randomness/errors |
| Dead code detection | VC Formal | Mathematical proof — LLM guesses, may miss reachable code |
| Constraint tuning | Bayesian Optimization | Numerical optimization — LLM imprecise at distribution math |
| Correctness checking | User-provided ref model | Must be 100% correct — LLM behavioral models unreliable |
| Simulation + coverage | VCS | EDA tool, not an LLM task |
| SPEC understanding | **LLM** | Natural language, inconsistent format, no universal parser |
| Protocol behavior logic | **LLM** | Needs spec-level understanding of handshake/timing |
| Test scenario invention | **LLM** | Needs creative reasoning about DUT behavior |
| Coverage gap root cause | **LLM** | Needs to read code and reason about reachability path |

---

## 2. Inputs

### 2.1 Input Timing

```
                        Stage 1 (Generation)    Stage 2 (Refinement)
SPEC                          Required               Required
DUT RTL                       Not needed              Required
Ref Model                     Not needed              Required
```

**SPEC is the only input required to generate a testbench.** DUT and Ref Model are only needed when running simulation (Phase 6-7).

This means verification teams can prepare testbenches in parallel with RTL development — exactly how real engineering works.

### 2.2 Configuration

```bash
# Stage 1 — generate testbench from spec (Phase 0-5, default)
haven hdl/aes

# Phase 0 only — auto-generate config
haven hdl/aes --until 0

# Full pipeline with simulation (Stage 1 + 2, Phase 0-7)
haven hdl/aes --until 7

# Resume from previous run
haven --from output/20260227_001234_aes_core
```

**Global config** (`haven.json` at project root):
```json
{
  "llm": {
    "planning_model": "gpt-5.2",
    "coding_model": "gpt-5.2-codex",
    "temperature": 0.3
  },
  "simulation": {
    "tool": "vcs",
    "sim_retry_limit": 10,
    "cov_retry_limit": 10,
    "cov_threshold": 95.0,
    "timeout_seconds": 600
  },
  "eda_tools": {
    "vcs": {
      "bin": "vcs",
      "compile_flags": ["-sverilog", "-ntb_opts", "uvm"],
      "coverage_flags": ["-cm", "line+branch+toggle+fsm+cond"],
      "urg_format": "text"
    },
    "vc_formal": {
      "bin": "vcf",
      "enabled": true,
      "goals": ["deadcode"],
      "timeout_per_property": 300
    }
  },
  "bayesian_opt": {
    "max_iterations": 30,
    "acquisition_function": "EI",
    "initial_random_points": 5
  }
}
```

**Per-design config** auto-generated by Phase 0 (LLM reads spec). Manual overrides via `hdl/{design}/haven.json` if needed.

**LLM model assignment:**
- `planning_model` (gpt-5.2): Phase 0 (config extraction), Phase 1 (SPEC → JSON), Phase 2 (Blueprint), Phase 7 (coverage gap analysis / reasoning)
- `coding_model` (gpt-5.2-codex): Phase 3 (driver/monitor/subscriber code), Phase 4 (sequence code), Phase 5 (compile-check fix), Phase 6 (simulation fix), Phase 7 (directed test code)

### 2.3 Ref Model Integration Modes (Stage 2 only)

User specifies how the ref model should be integrated:

| type | Description | Integration |
|------|-------------|-------------|
| `golden_rtl` | Verilog/SV RTL file | Instantiate in top.sv alongside DUT, share inputs |
| `dpi_c` | C/C++ function | Call via DPI-C from scoreboard |
| `sv_function` | SV behavioral function | Call directly from scoreboard |

### 2.3 What HAVEN Does NOT Do

- Generate reference models (separate research problem)
- RAL / register model generation
- LLM fine-tuning

### 2.4 EDA Tool Requirements

| Tool | Vendor | License | Used In | Required? |
|------|--------|---------|---------|-----------|
| VCS + URG | Synopsys | TSRI | Phase 5 (compile-check), 6, 7 (simulation, coverage) | **Yes** |
| VC Formal | Synopsys | TSRI | Phase 7 (dead code proof) | Recommended |

Note: URG is bundled with VCS and used for structured coverage report parsing.

**Graceful degradation:** If VC Formal is unavailable, HAVEN falls back to LLM guessing dead code (unreliable, risk of false-dead classification). VCS is required — there is no fallback for simulation.

---

## 3. Pipeline Architecture

### 3.1 Overview

```
                         HAVEN Pipeline

  ┌─────────────────────────────────────────────────────────┐
  │ STAGE 1 — Generation (SPEC only, no DUT needed)         │
  │                                                         │
  │  Phase 0: Config Auto-Generation ────────── (LLM)       │
  │    Design dir → task config (module, clock, reset)      │
  │                                                         │
  │  Phase 1: SPEC Processing ─────────────────── (LLM)     │
  │    Raw SPEC → Structured JSON                           │
  │    (IO spec, function points, protocol, behavior)       │
  │                                                         │
  │  Phase 2: Architecture Planning ──────────── (LLM)      │
  │    Structured JSON → UVM Blueprint                      │
  │    (topology, data contracts, TLM mapping, tasks)       │
  │                                                         │
  │  Phase 3: Testbench Generation ──── (Template + LLM)    │
  │    Blueprint → UVM components                           │
  │    Template: interface, sequencer, agent, scoreboard,   │
  │              env, test, top, filelist                    │
  │    LLM:     seq_item, driver, monitor, subscriber       │
  │                                                         │
  │  Phase 4: Sequence Generation ─────────────── (LLM)     │
  │    Function points + DUT behavior → test scenarios      │
  │    (directed tests + constrained random)                │
  │                                                         │
  │  Phase 5: Compile-Check & Fix ───── (VCS + LLM fix)     │
  │    VCS syntax check → LLM auto-fix (up to 5 iters)     │
  │                                                         │
  │  Output: Complete UVM testbench (compile-verified)      │
  ├─────────────────────────────────────────────────────────┤
  │ STAGE 2 — Refinement (DUT + Ref Model required)         │
  │                                                         │
  │  Phase 6: Simulation & Repair ────── (VCS + LLM fix)    │
  │    Compile → simulate → fix runtime issues              │
  │    Collect coverage via URG                              │
  │                                                         │
  │  Phase 7: Coverage Improvement ── (LLM + BO + VC Formal)│
  │    Distribution gap → Bayesian Optimization             │
  │    Behavioral gap  → LLM directed test generation       │
  │    Unreachable?    → VC Formal proves dead code         │
  │    Loop until coverage target                           │
  │                                                         │
  │  Output: Improved sequences + coverage report           │
  │  (testbench skeleton unchanged from Stage 1)            │
  └─────────────────────────────────────────────────────────┘
```

### 3.2 LangGraph Task Graph

```python
# src/graph/task_graph.py

from langgraph.graph import StateGraph, END
from src.graph.state import HAVENState

def build_haven_graph():
    graph = StateGraph(HAVENState)

    graph.add_node("init", node_init)
    graph.add_node("spec_process", node_spec_process)           # Phase 1
    graph.add_node("arch_plan", node_arch_plan)                 # Phase 2
    graph.add_node("testbench_gen", node_testbench_gen)         # Phase 3
    graph.add_node("sequence_gen", node_sequence_gen)           # Phase 4
    graph.add_node("compile_check", node_compile_check)         # Phase 5
    graph.add_node("simulation", node_simulation)               # Phase 6
    graph.add_node("coverage_improve", node_coverage_improve)   # Phase 7

    graph.set_entry_point("init")
    graph.add_edge("init", "spec_process")
    graph.add_edge("spec_process", "arch_plan")
    graph.add_edge("arch_plan", "testbench_gen")
    graph.add_edge("testbench_gen", "sequence_gen")
    graph.add_edge("sequence_gen", "compile_check")
    graph.add_edge("compile_check", "simulation")
    graph.add_edge("simulation", "coverage_improve")

    graph.add_conditional_edges("coverage_improve", coverage_router, {
        "done": END,
        "retry_sequence": "sequence_gen",
        "retry_bo": "coverage_improve",
    })

    return graph.compile()
```

### 3.3 State Definition

```python
# src/graph/state.py

from typing import TypedDict, Optional

class HAVENState(TypedDict, total=False):
    # Config
    config: dict
    task: dict

    # Phase 1 outputs
    raw_spec: str
    structured_spec: dict           # Preprocessed SPEC JSON

    # Phase 2 outputs
    blueprint: dict                 # UVM Blueprint JSON

    # Phase 3 outputs
    components: dict[str, str]      # component_name → generated code
    validation_results: dict[str, bool]

    # Phase 4 outputs
    sequences: list[str]            # list of sequence code strings

    # Phase 5 outputs (compile-check)
    compile_passed: bool

    # Phase 6 outputs (simulation)
    simulation_passed: bool
    sim_log: str

    # Phase 7 outputs (coverage)
    coverage_info: dict             # parsed coverage data
    coverage_met: bool
    iteration: int
    bo_history: list[dict]          # BO iteration history
```

---

## 4. Phase 1: SPEC Processing

### 4.1 Purpose

Transform raw natural language spec into structured JSON. LLM is irreplaceable here — specs have inconsistent formats, cannot write a universal parser.

Phase 1 is purely SPEC-driven — no DUT or EDA tools are needed. IO port correctness is validated later in Phase 5 (compile-check) via VCS compile errors.

### 4.2 Implementation

```python
# src/phases/spec_processor.py

class SpecProcessor:
    """Phase 1: SPEC → Structured JSON (LLM only)"""

    def run(self, raw_spec: str) -> dict:
        # LLM extracts verification-relevant info from SPEC
        prompt = self._build_prompt(raw_spec)
        llm_result = llm_call(prompt, response_format="json")
        return llm_result
```

### 4.3 Output Schema

```json
{
  "module_name": "AES_Encrypt",
  "description": "128-bit AES encryption module",
  "io_specification": {
    "clocks": [{"name": "clk", "description": "system clock"}],
    "resets": [{"name": "rst_n", "polarity": "active_low", "type": "async"}],
    "inputs": [
      {"name": "plaintext", "width": 128, "description": "input data to encrypt"},
      {"name": "key", "width": 128, "description": "encryption key"},
      {"name": "start", "width": 1, "description": "start encryption pulse"}
    ],
    "outputs": [
      {"name": "ciphertext", "width": 128, "description": "encrypted output"},
      {"name": "done", "width": 1, "description": "encryption complete flag"}
    ]
  },
  "function_points": [
    {"id": "FP_001", "category": "functional", "description": "Basic encryption with known key and plaintext", "priority": "critical"},
    {"id": "FP_002", "category": "boundary", "description": "All-zero key encryption", "priority": "high"},
    {"id": "FP_003", "category": "boundary", "description": "All-one key encryption", "priority": "high"},
    {"id": "FP_004", "category": "error", "description": "Reset during encryption", "priority": "high"},
    {"id": "FP_005", "category": "functional", "description": "Back-to-back encryption with different keys", "priority": "medium"}
  ],
  "protocol": {
    "type": "custom_handshake",
    "handshake_signals": {"request": "start", "acknowledge": "done"},
    "timing_constraints": ["done asserts N cycles after start"],
    "transaction_phases": ["idle", "load_key", "encrypt_rounds", "output"]
  },
  "operational_flow": {
    "initialization_sequence": ["assert rst_n low for 5 cycles", "release reset"],
    "normal_operation": ["set key and plaintext", "pulse start", "wait for done", "read ciphertext"],
    "error_conditions": ["reset during encryption should abort gracefully"],
    "edge_cases": ["back-to-back start without waiting for done"]
  },
  "circuit_behavior": {
    "functional_modes": ["encrypt"],
    "state_machines": [
      {
        "name": "main_fsm",
        "states": ["IDLE", "KEY_EXPAND", "ENCRYPT", "DONE"],
        "transitions": [
          {"from": "IDLE", "to": "KEY_EXPAND", "condition": "start == 1"},
          {"from": "KEY_EXPAND", "to": "ENCRYPT", "condition": "key_ready"},
          {"from": "ENCRYPT", "to": "DONE", "condition": "round == 10"},
          {"from": "DONE", "to": "IDLE", "condition": "always"}
        ]
      }
    ]
  }
}
```

### 4.5 Prompt: `prompts/spec_preprocess.md`

```markdown
You are a senior IC verification engineer.

## TASK
Extract verification-relevant information from the design specification.
Output as JSON matching the schema below exactly.

## INPUT
### Design Specification:
{raw_spec}

### DUT Code (for cross-reference):
{dut_code}

## OUTPUT SCHEMA
{schema}

## RULES
1. Extract ALL input/output signals with exact names and widths from DUT code
2. Generate function points covering: normal operation, boundary cases, error conditions, reset behavior
3. Identify protocol handshake signals and timing constraints
4. Describe state machine transitions if present
5. Do NOT invent signals not in the DUT code
6. Do NOT include implementation details — focus on WHAT the design does, not HOW
```

---

## 5. Phase 2: Architecture Planning

### 5.1 Purpose

Generate a UVM Blueprint JSON that defines the complete testbench architecture before any code is written. This eliminates UVM²'s bottom-up problem. LLM infers FSM behavior from the structured spec; FSM coverage is later validated by VCS `-cm fsm` in Phase 6/7.

### 5.2 Implementation

```python
# src/phases/arch_planner.py

class ArchPlanner:
    """Phase 2: Structured Spec → UVM Blueprint"""

    def run(self, structured_spec: dict, ref_model_config: dict) -> dict:
        # LLM generates Blueprint (infers FSM from structured spec)
        prompt = self._build_prompt(structured_spec, ref_model_config)
        blueprint = llm_call(prompt, response_format="json")
        blueprint = self._inject_ref_model_config(blueprint, ref_model_config)
        return blueprint
```

### 5.3 Blueprint Schema

```json
{
  "module_name": "AES_Encrypt",
  "topology": {
    "num_agents": 1,
    "agents": [
      {
        "name": "aes",
        "mode": "ACTIVE",
        "input_signals": ["plaintext", "key", "start"],
        "output_signals": ["ciphertext", "done"]
      }
    ]
  },
  // Multi-agent example (SPI: Wishbone bus + SPI interface):
  // "topology": {
  //   "num_agents": 2,
  //   "agents": [
  //     {"name": "wb",  "mode": "ACTIVE",  "input_signals": [...], "output_signals": [...]},
  //     {"name": "spi", "mode": "ACTIVE",  "input_signals": [...], "output_signals": [...]}
  //   ]
  // }
  // Per-agent components: wb__driver, wb__monitor, spi__driver, spi__monitor, etc.
  // Shared components: interface, seq_item, scoreboard, env, test, top
  "data_contracts": {
    "seq_item_fields": [
      {"name": "plaintext", "type": "bit", "width": 128, "direction": "input", "is_rand": true, "constraints": []},
      {"name": "key", "type": "bit", "width": 128, "direction": "input", "is_rand": true, "constraints": []},
      {"name": "start", "type": "bit", "width": 1, "direction": "input", "is_rand": false, "constraints": []},
      {"name": "ciphertext", "type": "bit", "width": 128, "direction": "output", "is_rand": false, "constraints": []},
      {"name": "done", "type": "bit", "width": 1, "direction": "output", "is_rand": false, "constraints": []}
    ]
  },
  "tlm_mapping": [
    {"source": "agent.monitor.ap", "target": "scoreboard.actual_fifo.analysis_export", "type": "AES_Encrypt_seq_item"},
    {"source": "agent.monitor.ap", "target": "subscriber.analysis_export", "type": "AES_Encrypt_seq_item"},
    {"source": "ref_monitor.ap", "target": "scoreboard.expected_fifo.analysis_export", "type": "AES_Encrypt_seq_item"}
  ],
  "component_tasks": {
    "driver": {
      "driving_strategy": "Drive plaintext, key on posedge clk, pulse start for 1 cycle, wait for done",
      "reset_handling": "Drive rst_n low for 5 cycles at start of each sequence"
    },
    "monitor": {
      "sampling_strategy": "Sample inputs when start rises, sample outputs when done rises",
      "transaction_boundary": "Transaction starts at start posedge, ends at done posedge"
    }
  },
  "ref_model": {
    "type": "golden_rtl",
    "path": "./ref_model/AES_Encrypt_golden.v",
    "module_name": "AES_Encrypt_golden",
    "output_signals": ["ciphertext", "done"]
  },
  "component_assignment": {
    "template": ["interface", "sequencer", "agent", "scoreboard", "env", "test", "top", "filelist"],
    "llm": ["seq_item", "driver", "monitor", "subscriber", "sequence"]
  },
  "generation_order": [
    "interface", "seq_item", "sequencer", "driver", "monitor",
    "agent", "subscriber", "scoreboard", "env", "sequence", "test", "top", "filelist"
  ]
}
```

---

## 6. Phase 3: Testbench Generation

### 6.1 Template Engine

```python
# src/phases/testbench_generator.py

class TestbenchGenerator:
    """Phase 3: Blueprint → UVM components (Template + LLM hybrid)"""

    def run(self, blueprint: dict, structured_spec: dict) -> dict[str, str]:
        components = {}

        for comp_name in blueprint["generation_order"]:
            if comp_name in blueprint["component_assignment"]["template"]:
                code = self.template_engine.render(comp_name, blueprint)
            else:
                code = self.llm_generate(comp_name, blueprint, structured_spec, components)
                # Validate against blueprint
                result = self.arch_assist.validate(code, comp_name, blueprint, components)
                if not result.ok:
                    code = self.llm_regenerate(comp_name, blueprint, structured_spec, components, result.errors)

            components[comp_name] = code

        return components
```

### 6.2 Template Components (No LLM)

All templates use Jinja2. Located in `src/templates/`.

**interface.sv.j2:**
```systemverilog
// Template-generated — no LLM needed
interface {{module_name}}_if(input logic clk, input logic {{reset.name}});
  {% for sig in io.inputs %}
  logic {% if sig.width > 1 %}[{{sig.width-1}}:0] {% endif %}{{sig.name}};
  {% endfor %}
  {% for sig in io.outputs %}
  logic {% if sig.width > 1 %}[{{sig.width-1}}:0] {% endif %}{{sig.name}};
  {% endfor %}

  modport driver_mp(
    output {% for sig in io.inputs %}{{sig.name}}{% if not loop.last %}, {% endif %}{% endfor %},
    input  {% for sig in io.outputs %}{{sig.name}}{% if not loop.last %}, {% endif %}{% endfor %}
  );

  modport monitor_mp(
    input {% for sig in all_signals %}{{sig.name}}{% if not loop.last %}, {% endif %}{% endfor %}
  );
endinterface
```

**sequencer.sv.j2:**
```systemverilog
// Template-generated — pure boilerplate
class {{module_name}}_sequencer extends uvm_sequencer #({{module_name}}_seq_item);
  `uvm_component_utils({{module_name}}_sequencer)
  function new(string name = "{{module_name}}_sequencer", uvm_component parent = null);
    super.new(name, parent);
  endfunction
endclass
```

**agent.sv.j2:**
```systemverilog
// Template-generated
class {{module_name}}_agent extends uvm_agent;
  `uvm_component_utils({{module_name}}_agent)

  {{module_name}}_driver    m_driver;
  {{module_name}}_monitor   m_monitor;
  {{module_name}}_sequencer m_sequencer;

  function new(string name = "{{module_name}}_agent", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  function void build_phase(uvm_phase phase);
    super.build_phase(phase);
    if (get_is_active() == UVM_ACTIVE) begin
      m_driver    = {{module_name}}_driver::type_id::create("m_driver", this);
      m_sequencer = {{module_name}}_sequencer::type_id::create("m_sequencer", this);
    end
    m_monitor = {{module_name}}_monitor::type_id::create("m_monitor", this);
  endfunction

  function void connect_phase(uvm_phase phase);
    super.connect_phase(phase);
    if (get_is_active() == UVM_ACTIVE)
      m_driver.seq_item_port.connect(m_sequencer.seq_item_export);
  endfunction
endclass
```

**scoreboard.sv.j2** (ref model provided, just wire comparison):
```systemverilog
// Template-generated — ref model is provided, no LLM behavioral modeling needed
class {{module_name}}_scoreboard extends uvm_scoreboard;
  `uvm_component_utils({{module_name}}_scoreboard)

  uvm_tlm_analysis_fifo #({{module_name}}_seq_item) actual_fifo;
  uvm_tlm_analysis_fifo #({{module_name}}_seq_item) expected_fifo;

  int pass_count = 0;
  int fail_count = 0;

  function new(string name = "{{module_name}}_scoreboard", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  function void build_phase(uvm_phase phase);
    super.build_phase(phase);
    actual_fifo   = new("actual_fifo", this);
    expected_fifo = new("expected_fifo", this);
  endfunction

  task run_phase(uvm_phase phase);
    {{module_name}}_seq_item actual_txn, expected_txn;
    forever begin
      actual_fifo.get(actual_txn);
      expected_fifo.get(expected_txn);
      compare(actual_txn, expected_txn);
    end
  endtask

  function void compare({{module_name}}_seq_item actual, {{module_name}}_seq_item expected);
    {% for sig in ref_model.output_signals %}
    if (actual.{{sig}} !== expected.{{sig}}) begin
      `uvm_error("SCOREBOARD", $sformatf("MISMATCH on {{sig}}: actual=0x%0h expected=0x%0h", actual.{{sig}}, expected.{{sig}}))
      fail_count++;
      return;
    end
    {% endfor %}
    pass_count++;
  endfunction

  function void report_phase(uvm_phase phase);
    `uvm_info("SCOREBOARD", $sformatf("Results: %0d PASS, %0d FAIL", pass_count, fail_count), UVM_LOW)
  endfunction
endclass
```

**env.sv.j2:**
```systemverilog
// Template-generated
class {{module_name}}_env extends uvm_env;
  `uvm_component_utils({{module_name}}_env)

  {{module_name}}_agent      m_agent;
  {{module_name}}_scoreboard m_scoreboard;
  {{module_name}}_subscriber m_subscriber;

  function new(string name = "{{module_name}}_env", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  function void build_phase(uvm_phase phase);
    super.build_phase(phase);
    m_agent      = {{module_name}}_agent::type_id::create("m_agent", this);
    m_scoreboard = {{module_name}}_scoreboard::type_id::create("m_scoreboard", this);
    m_subscriber = {{module_name}}_subscriber::type_id::create("m_subscriber", this);
  endfunction

  function void connect_phase(uvm_phase phase);
    super.connect_phase(phase);
    // Monitor → scoreboard actual port
    m_agent.m_monitor.ap.connect(m_scoreboard.actual_fifo.analysis_export);
    // Monitor → subscriber
    m_agent.m_monitor.ap.connect(m_subscriber.analysis_export);
    // Ref model monitor → scoreboard expected port (connected in top.sv)
  endfunction
endclass
```

**top.sv.j2** (integrates DUT + ref model + interface):
```systemverilog
// Template-generated
module {{module_name}}_top;
  import uvm_pkg::*;
  `include "uvm_macros.svh"

  // Clock and reset
  logic clk;
  logic {{reset.name}};

  initial begin
    clk = 0;
    forever #5 clk = ~clk;
  end

  initial begin
    {{reset.name}} = {% if reset.level == "low" %}1'b0{% else %}1'b1{% endif %};
    #100;
    {{reset.name}} = {% if reset.level == "low" %}1'b1{% else %}1'b0{% endif %};
  end

  // Interface
  {{module_name}}_if vif(clk, {{reset.name}});

  // DUT
  {{module_name}} u_dut (
    .clk(clk),
    .{{reset.name}}({{reset.name}}),
    {% for sig in io.inputs %}
    .{{sig.name}}(vif.{{sig.name}}),
    {% endfor %}
    {% for sig in io.outputs %}
    .{{sig.name}}(vif.{{sig.name}}){% if not loop.last %},{% endif %}

    {% endfor %}
  );

  {% if ref_model.type == "golden_rtl" %}
  // Golden RTL reference model (same inputs, separate output wires)
  {% for sig in ref_model.output_signals %}
  wire {% if sig.width > 1 %}[{{sig.width-1}}:0] {% endif %}golden_{{sig.name}};
  {% endfor %}

  {{ref_model.module_name}} u_golden (
    .clk(clk),
    .{{reset.name}}({{reset.name}}),
    {% for sig in io.inputs %}
    .{{sig.name}}(vif.{{sig.name}}),
    {% endfor %}
    {% for sig in ref_model.output_signals %}
    .{{sig.name}}(golden_{{sig.name}}){% if not loop.last %},{% endif %}

    {% endfor %}
  );
  {% endif %}

  // UVM config
  initial begin
    uvm_config_db#(virtual {{module_name}}_if)::set(null, "*", "vif", vif);
    run_test("{{module_name}}_test");
  end
endmodule
```

### 6.3 LLM-Generated Components

These require semantic understanding. Each has a dedicated prompt in `src/prompts/`.

**seq_item** — LLM decides rand/non-rand, writes constraints:
- Input: Blueprint `data_contracts`, protocol spec
- Key decisions: which fields `rand`, constraint blocks, `convert2string()`

**driver** — LLM implements protocol timing:
- Input: Blueprint `component_tasks.driver`, interface, seq_item
- Key decisions: clock edge, handshake sequence, reset handling

**monitor** — LLM detects transaction boundaries:
- Input: Blueprint `component_tasks.monitor`, interface, seq_item
- Key decisions: when transaction starts/ends, what to sample

**subscriber** — LLM maps function points to coverpoints:
- Input: Function points, seq_item definition
- Key decisions: coverpoint per signal, bins from function points, cross coverage

### 6.4 Per-Component Validation (Arch Assist)

After each LLM-generated component, validate against Blueprint:

```python
# src/phases/arch_assist.py

class ArchAssist:
    """Rule-based validator (no LLM needed for basic checks)"""

    def validate(self, code: str, comp_name: str, blueprint: dict, existing: dict) -> ValidationResult:
        errors = []

        # Check class name
        expected_class = f"{blueprint['module_name']}_{comp_name}"
        if expected_class not in code:
            errors.append(f"Class name mismatch: expected {expected_class}")

        # Check signal names exist
        for field in blueprint["data_contracts"]["seq_item_fields"]:
            if comp_name in ["driver", "monitor", "seq_item"]:
                if field["name"] not in code:
                    errors.append(f"Missing signal: {field['name']}")

        # Check TLM port declarations
        if comp_name == "monitor":
            if "uvm_analysis_port" not in code:
                errors.append("Monitor missing analysis_port declaration")

        return ValidationResult(ok=len(errors) == 0, errors=errors)
```

### 6.5 Generation Order & Dependencies

```
Level 0: interface (template)       ← depends on: io_specification
Level 1: seq_item (LLM)            ← depends on: interface
Level 2: sequencer (template)       ← depends on: seq_item
         driver (LLM)              ← depends on: interface, seq_item, protocol
         monitor (LLM)             ← depends on: interface, seq_item
Level 3: agent (template)           ← depends on: driver, monitor, sequencer
         subscriber (LLM)          ← depends on: seq_item, function_points
Level 4: scoreboard (template)      ← depends on: seq_item, ref_model config
Level 5: env (template)             ← depends on: agent, scoreboard, subscriber
Level 6: sequence (LLM, Phase 4)   ← depends on: seq_item, function_points
Level 7: test (template)            ← depends on: env, sequence
Level 8: top (template)             ← depends on: DUT, interface, ref_model
Level 9: filelist (template)        ← depends on: all files
```

---

## 7. Phase 4: Sequence Generation

### 7.1 Why This is HAVEN's Core Value

This is where LLM is truly irreplaceable:
- Template can't invent test scenarios (doesn't understand DUT behavior)
- BO can't invent test scenarios (only tunes existing constraints)
- Only LLM can read the spec and reason about what needs testing

### 7.2 LLM Task

```
Input:
  - function_points (from Phase 1)
  - circuit_behavior (from Phase 1)
  - seq_item definition (from Phase 3)
  - protocol specification

Output:
  - Multiple UVM sequence classes
  - Each targets specific function points
  - Mix of directed tests and constrained random
```

### 7.3 Sequence Types

**Directed tests** (LLM invents based on spec understanding):
```
Type                    Example (AES)
Known-answer            NIST test vectors (LLM "knows" AES has standard vectors)
Boundary                key = all zeros, plaintext = all ones
Error condition         Assert reset mid-encryption
Sequential behavior     Back-to-back encryption with different keys
State machine           Force every FSM transition
```

**Constrained random** (LLM writes initial constraints, BO tunes later):
```systemverilog
class {{module_name}}_random_seq extends uvm_sequence #({{module_name}}_seq_item);
  `uvm_object_utils({{module_name}}_random_seq)
  
  // These constraint parameters will be tuned by BO in Phase 7
  int unsigned num_transactions = 10000;
  
  task body();
    {{module_name}}_seq_item txn;
    repeat (num_transactions) begin
      txn = {{module_name}}_seq_item::type_id::create("txn");
      start_item(txn);
      assert(txn.randomize());
      finish_item(txn);
    end
  endtask
endclass
```

### 7.4 Prompt: `prompts/gen_sequence.md`

```markdown
You are a senior IC verification engineer.

## TASK
Generate UVM test sequences for {{module_name}}.

## CONTEXT
### Function Points:
{{function_points_json}}

### Circuit Behavior:
{{circuit_behavior_json}}

### Seq Item Fields:
{{seq_item_fields_json}}

### Protocol:
{{protocol_json}}

## REQUIREMENTS
1. Generate one directed test sequence per function point
2. Generate one constrained random sequence with at least 10000 transactions
3. Each sequence must extend uvm_sequence #({{module_name}}_seq_item)
4. Use `start_item` / `finish_item` pattern (NOT `uvm_do`)
5. Include reset at the beginning of each sequence
6. For directed tests, set specific values using txn.field = value (not randomize)
7. For constrained random, use txn.randomize() with constraints
8. Add meaningful comments explaining WHY each test scenario exists
```

---

## 8. Phase 6: Simulation & Repair

### 8.1 Flow

```python
# src/phases/simulation_runner.py

class SimulationRunner:
    def run(self, components: dict, config: dict) -> SimResult:
        for attempt in range(config["simulation"]["sim_retry_limit"]):
            # Step 1: Write all files to output directory
            self.write_files(components)

            # Step 2: VCS compile (with coverage enabled)
            compile_result = self.vcs_compile(config)
            if not compile_result.ok:
                components = self.fix_compile_errors(compile_result.errors, components)
                continue

            # Step 3: VCS simulate
            sim_result = self.vcs_simulate()
            if not sim_result.ok:
                components = self.fix_sim_errors(sim_result.errors, components)
                continue

            # Step 4: Collect coverage via URG (bundled with VCS)
            coverage = self.collect_coverage_urg(config)
            return SimResult(ok=True, coverage=coverage)

        return SimResult(ok=False, error="Max retries exceeded")

    def vcs_compile(self, config: dict) -> CompileResult:
        """VCS compile with coverage instrumentation."""
        vcs_cfg = config["eda_tools"]["vcs"]

        compile_flags = vcs_cfg["compile_flags"].copy()
        coverage_flags = vcs_cfg["coverage_flags"].copy()

        flags = compile_flags + coverage_flags
        cmd = f"{vcs_cfg['bin']} {' '.join(flags)} -f filelist.f -o simv"
        result = subprocess.run(cmd, shell=True, capture_output=True, text=True)
        return CompileResult(ok=result.returncode == 0, log=result.stdout + result.stderr)

    def collect_coverage_urg(self, config: dict) -> dict:
        """Use URG (bundled with VCS) for structured coverage report."""
        vcs_cfg = config["eda_tools"]["vcs"]
        urg_format = vcs_cfg.get("urg_format", "text")

        cmd = f"urg -dir cov.vdb -metric line+branch+toggle+fsm+cond -format {urg_format}"
        result = subprocess.run(cmd, shell=True, capture_output=True, text=True)
        return parse_urg_output(result.stdout, urg_format)
```

### 8.2 URG Coverage Parsing

URG is bundled with VCS and provides structured coverage reports in text format, much more reliable than parsing HTML.

```python
# src/utils/urg_utils.py

def parse_urg_output(output: str, fmt: str) -> dict:
    """
    Parse URG text output into structured coverage data.
    
    Much more reliable than parsing HTML reports (BeautifulSoup approach in UVM²).
    URG text format has consistent, machine-parseable structure.
    
    Returns:
    {
        "summary": {
            "line": 85.3, "branch": 72.1, "toggle": 68.9,
            "fsm": 90.0, "condition": 65.4
        },
        "uncovered": [
            {"type": "line", "file": "AES_Encrypt.v", "line": 142, 
             "code": "if (key_valid == 0)", "hit_rate": 0},
            {"type": "branch", "file": "AES_Encrypt.v", "line": 89,
             "code": "else branch of if(start)", "hit_rate": 0},
            {"type": "fsm", "fsm": "main_fsm", "transition": "IDLE→ERROR",
             "hit_rate": 0},
            {"type": "functional", "coverpoint": "addr_cp", "bin": "[8:15]",
             "hit_rate": 5},
            ...
        ],
        "per_module": { ... }
    }
    """
    ...
```

### 8.2 Error Fix Priority

Fix in dependency order — fixing a foundation component may resolve downstream errors:

```python
ERROR_FIX_PRIORITY = {
    "interface": 0,
    "seq_item": 1,
    "driver": 2,
    "monitor": 2,
    "sequencer": 3,
    "agent": 4,
    "subscriber": 4,
    "scoreboard": 4,
    "sequence": 5,
    "env": 6,
    "test": 7,
    "top": 8,
}
```

### 8.3 Error Fix Strategy

- Include UVM Blueprint in fix prompts (LLM knows architectural intent)
- Phased: compile errors → fix → simulate → fix (not mixed)
- Dedup: group identical error types, fix root cause once
- Priority: fix foundation components first (interface/seq_item before env/top)

---

## 9. Phase 7: Coverage-Driven Improvement

### 9.1 Gap Classification (Enhanced with VC Formal)

```python
# src/phases/coverage_improver.py

class CoverageImprover:
    def classify_gaps(self, coverage: dict, dut_code: str, config: dict) -> list[CoverageGap]:
        gaps = []

        # Step 1: Run VC Formal to identify provably unreachable code
        proven_dead = set()
        if config["eda_tools"]["vc_formal"]["enabled"]:
            formal_result = self.run_vc_formal(dut_code, config)
            proven_dead = formal_result["proven_unreachable"]  # set of (file, line)
            inconclusive = formal_result["inconclusive"]       # timeout, couldn't prove

        # Step 2: Classify each coverage gap
        for gap in coverage["uncovered"]:
            gap_key = (gap["file"], gap["line"])

            if gap_key in proven_dead:
                # VC Formal mathematically proved this code is unreachable
                gaps.append(CoverageGap(type="proven_dead", detail=gap, confidence="formal"))
            elif self._is_distribution_gap(gap):
                gaps.append(CoverageGap(type="distribution", detail=gap))
            elif self._is_behavioral_gap(gap):
                gaps.append(CoverageGap(type="behavioral", detail=gap))
            else:
                # LLM guesses (fallback when VC Formal disabled or inconclusive)
                gaps.append(CoverageGap(type="unknown", detail=gap))

        return gaps
```

### 9.2 VC Formal Dead Code Analysis

```python
# src/utils/vc_formal_utils.py

def run_vc_formal_deadcode(dut_path: str, vcf_config: dict) -> dict:
    """
    Run VC Formal with dead code detection goal.
    
    VC Formal statically analyzes RTL and uses formal methods to 
    PROVE whether code lines are reachable or unreachable.
    
    This replaces LLM's unreliable "guess" about dead code with
    mathematical certainty.
    """
    # Write VC Formal TCL script
    tcl_content = f"""
analyze -format sverilog {dut_path}
elaborate
check_deadcode -goal deadcode
set_timeout {vcf_config['timeout_per_property']}
prove -all
report -file deadcode_report.txt
    """
    write_file("vcf_deadcode.tcl", tcl_content)
    
    cmd = f"{vcf_config['bin']} -f vcf_deadcode.tcl"
    result = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    
    return parse_vcf_deadcode_report("deadcode_report.txt")

def parse_vcf_deadcode_report(report_path: str) -> dict:
    """
    Parse VC Formal dead code report.
    
    Returns:
    {
        "proven_unreachable": {("AES_Encrypt.v", 142), ("AES_Encrypt.v", 143), ...},
        "proven_reachable": {("AES_Encrypt.v", 89), ...},
        "inconclusive": {("AES_Encrypt.v", 203), ...},  # Timeout, couldn't prove either way
        "summary": {
            "total_lines": 684,
            "proven_dead": 12,
            "proven_reachable": 650,
            "inconclusive": 22
        }
    }
    """
    ...
```

**Why VC Formal is a game-changer for HAVEN:**

```
Without VC Formal (UVM², pure-LLM):
  Coverage gap at line 142 → LLM guesses "probably dead code" → skips it
  Reality: line 142 IS reachable via rare input combo → MISSED BUG
  
  Coverage gap at line 203 → LLM guesses "needs directed test" → wastes time
  Reality: line 203 is truly dead code → WASTED EFFORT

With VC Formal (HAVEN):
  Coverage gap at line 142 → VC Formal: "REACHABLE" → LLM generates directed test → BUG FOUND
  Coverage gap at line 203 → VC Formal: "PROVEN UNREACHABLE" → exclude → NO WASTED EFFORT
```

**Coverage target adjustment:**

```python
def adjust_coverage_target(coverage: dict, formal_result: dict, original_target: float) -> float:
    """
    Adjust coverage target to exclude proven dead code.
    
    Example:
      Original target: 95%
      Total coverable lines: 684
      Proven dead lines: 12
      Adjusted coverable: 672
      Adjusted target: 95% of 672 = 638.4 lines
      
    This prevents chasing impossible coverage numbers due to dead code.
    """
    dead_count = formal_result["summary"]["proven_dead"]
    total = formal_result["summary"]["total_lines"]
    adjustable = total - dead_count
    return original_target  # Same %, but denominator excludes dead code
```

### 9.3 Bayesian Optimization (Distribution Gaps)

```python
# src/phases/bo_optimizer.py

from skopt import gp_minimize
from skopt.space import Integer, Real

class BOOptimizer:
    """Optimize constraint parameters to maximize coverage."""

    def __init__(self, config: dict):
        self.max_iter = config["bayesian_opt"]["max_iterations"]
        self.acq_func = config["bayesian_opt"]["acquisition_function"]

    def optimize(self, param_space: list, sim_runner, current_sequences: list) -> dict:
        """
        param_space: list of (name, low, high) tuples for constraint params
        sim_runner: function that takes params → runs VCS → returns coverage
        """
        dimensions = [Integer(lo, hi, name=name) for name, lo, hi in param_space]

        def objective(params):
            constraint_code = self._generate_constraints(param_space, params)
            modified_seq = self._inject_constraints(current_sequences, constraint_code)
            coverage = sim_runner(modified_seq)
            return -coverage  # Negative because gp_minimize minimizes

        result = gp_minimize(
            objective,
            dimensions=dimensions,
            n_calls=self.max_iter,
            n_initial_points=5,
            acq_func=self.acq_func,
        )

        return {
            "best_params": dict(zip([p[0] for p in param_space], result.x)),
            "best_coverage": -result.fun,
            "n_calls": len(result.func_vals),
        }
```

### 9.4 LLM Gap Analysis (Behavioral Gaps)

```python
# src/phases/llm_gap_analyzer.py

class LLMGapAnalyzer:
    """Analyze behavioral coverage gaps and generate directed tests."""

    def analyze_and_generate(self, gaps: list[CoverageGap], dut_code: str,
                              existing_sequences: list, seq_item_def: str) -> str:
        """
        LLM reads DUT code + coverage gaps → reasons about root cause → generates directed test.
        FSM coverage gaps (from VCS -cm fsm) help target specific uncovered transitions.
        """
        prompt = self._build_prompt(gaps, dut_code, existing_sequences, seq_item_def)
        new_sequence = llm_call(prompt)
        return new_sequence
```

**Prompt: `prompts/analyze_coverage_gap.md`**

```markdown
You are a senior IC verification engineer analyzing coverage gaps.

## TASK
1. Read the uncovered lines/branches in the DUT code
2. Explain WHY they are not hit by current tests
3. Generate a NEW directed test sequence that specifically targets these gaps

## UNCOVERED CODE
{{uncovered_lines_with_context}}

## FSM COVERAGE GAPS (from VCS -cm fsm)
{{fsm_coverage_gaps}}

## CURRENT TEST INVENTORY
{{existing_sequence_descriptions}}

## SEQ ITEM DEFINITION
{{seq_item_code}}

## VC FORMAL RESULTS
The following lines are PROVEN UNREACHABLE (do not target these):
{{proven_dead_lines}}

## RULES
1. Your new sequence must be different from existing ones
2. Do NOT attempt to cover lines marked as PROVEN UNREACHABLE
3. Use FSM coverage gap info to plan state traversal sequences
4. Explain your reasoning: what input pattern will hit the uncovered code
5. Use specific signal values, not random
6. Output a complete UVM sequence class
```

### 9.5 Hybrid Loop (Updated with 4-way classification)

```python
# src/phases/coverage_improver.py (continued)

def improve(self, coverage: dict, dut_code: str, state: HAVENState) -> HAVENState:
    gaps = self.classify_gaps(coverage, dut_code, state["config"])

    distribution_gaps = [g for g in gaps if g.type == "distribution"]
    behavioral_gaps   = [g for g in gaps if g.type == "behavioral"]
    proven_dead       = [g for g in gaps if g.type == "proven_dead"]
    unknown           = [g for g in gaps if g.type == "unknown"]

    new_sequences = list(state["sequences"])

    # Proven dead code → exclude from coverage target (VC Formal)
    if proven_dead:
        log.info(f"VC Formal proved {len(proven_dead)} lines unreachable — excluded from target")
        state["excluded_lines"] = [(g.detail["file"], g.detail["line"]) for g in proven_dead]

    # BO handles distribution gaps
    if distribution_gaps:
        param_space = self._extract_param_space(distribution_gaps, state)
        bo_result = self.bo_optimizer.optimize(param_space, self.sim_runner, new_sequences)
        new_sequences = self._apply_bo_result(new_sequences, bo_result)

    # LLM handles behavioral gaps
    if behavioral_gaps:
        directed_test = self.llm_analyzer.analyze_and_generate(
            behavioral_gaps, dut_code, new_sequences,
            state["components"]["seq_item"]
        )
        new_sequences.append(directed_test)

    # Unknown gaps → LLM tries (fallback when VC Formal disabled/inconclusive)
    if unknown:
        log.info(f"{len(unknown)} gaps with uncertain reachability — LLM will attempt")
        directed_test = self.llm_analyzer.analyze_and_generate(
            unknown, dut_code, new_sequences, state["components"]["seq_item"]
        )
        new_sequences.append(directed_test)

    state["sequences"] = new_sequences
    state["iteration"] += 1
    return state
```

---

## 10. Evaluation Framework

### 10.1 Metrics

**Correctness:**
| Metric | How | Ground Truth |
|--------|-----|-------------|
| SRG (compile success rate) | # components compile / total | Binary |
| Scoreboard mismatch rate | # mismatch / total transactions | Ref model |
| Bug detection rate | # caught mutations / # injected | Mutation testing |

**Coverage:**
| Metric | Source |
|--------|--------|
| Line / Branch / Toggle / FSM coverage | VCS + URG report |
| Functional coverage | Subscriber covergroup |
| Convergence curve | Coverage % vs # simulations |

**Efficiency:**
| Metric | Description |
|--------|-------------|
| Total LLM tokens | Across all calls |
| Token breakdown | % on template-tasks vs high-value tasks |
| # simulations to N% coverage | Convergence speed |
| Wall time | End-to-end per design |

**SPEC Extraction:**
| Metric | Ground Truth |
|--------|-------------|
| IO precision / recall | RTL port list (auto-validated) |
| Function point coverage | Human-labeled (manual review) |

### 10.2 Ablation Study (Self-Comparison)

No external baseline needed. HAVEN compares against its own reduced configurations by toggling tools on/off:

```
Config A: LLM-only
          All components generated by LLM (no template, no BO, no EDA tools)
          This is the "pure-LLM" approach

Config B: A + Template engine
          Skeleton components use template, LLM only for behavior
          → Measures: token waste on boilerplate

Config C: B + Ref Model scoreboard
          User-provided ref model enables correctness checking
          → Measures: impact of actual scoreboard comparison

Config D: C + Bayesian Optimization
          BO handles distribution gaps in coverage loop
          → Measures: BO vs LLM for constraint tuning

Config E: D + VC Formal (Full HAVEN)
          Formal dead code proof replaces LLM guessing
          → Measures: formal vs LLM for unreachable code detection

Full HAVEN = Config E

Expected results table:
                          Coverage  Bug Det.  Token   Sims to 90%  SRG
Config A (LLM-only)        ~72%      ~60%     120k      —          ~80%
Config B (+ Template)       ~73%      ~61%      55k     —          ~95%
Config C (+ Ref Model)      ~74%     ↑~85%      55k     —          ~95%
Config D (+ BO)            ↑~82%      ~86%      58k     18         ~95%
Config E (+ VC Formal)     ↑~85%*     ~86%      58k     15         ~95%
─────────────────────────────────────────────────────────────────────────
Each row adds exactly one tool → shows that tool's isolated contribution
* adjusted coverage after excluding proven dead code
```

### 10.3 Mutation Testing (Bug Detection Rate)

```
For each benchmark design:
  1. Inject 20-25 mutations into DUT (mix of manual + auto-generated):
  
     Manual (5-10 per design, high quality):
     - Flip bit selection (e.g., data[7] → data[6])
     - Change FSM condition (e.g., == → !=)
     - Off-by-one counter (e.g., round == 10 → round == 9)
     - Remove edge case handler
     - Change reset value
     
     Auto-generated (10-15 per design, via script):
     - Operator replacement (+ → -, == → !=, && → ||)
     - Constant ±1
     - Condition negation (if(x) → if(!x))
     - Bit index shift ([7] → [8])
  
  2. For each mutant:
     - Swap DUT file (testbench unchanged)
     - Run VCS simulation
     - Check if scoreboard reports mismatch
  
  3. Metric: Bug Detection Rate = caught / total injected

Implementation:
  scripts/generate_mutations.py   → auto-generate mutations from DUT
  scripts/run_mutation_testing.py  → batch-run all mutants, collect results
  
  Each mutation saved as separate file:
  dataset/AES_Encrypt/mutations/
  ├── mut_001_bit_flip.v
  ├── mut_002_fsm_condition.v
  ├── ...
  └── manifest.json  (mutation ID, type, description, file path)
```

**Key insight:** The same testbench (generated once by HAVEN) is reused for all mutations. Only the DUT file is swapped. This is spec-driven verification — testbench is independent of DUT implementation.

### 10.4 VC Formal Evaluation (NEW)

```
Compare dead code detection accuracy:

Method              | True Dead | True Reachable | False Dead (DANGEROUS) | False Reachable
--------------------|-----------|----------------|----------------------|----------------
LLM guess           | ?         | ?              | ? (missed bugs)      | ? (wasted effort)
VC Formal           | Proven    | Proven         | 0 (guaranteed)       | Inconclusive only
LLM + VC Formal     | Proven    | Proven         | 0                    | LLM handles inconclusive

Key metric: "False Dead Rate" — how often LLM incorrectly marks reachable code as dead
If LLM false-dead rate > 0% → proves VC Formal is necessary
```

### 10.5 Key Figures for Paper

**Table 1: End-to-End Results (Full HAVEN)**
```
Design | SRG  | Line | Branch | Toggle | FSM  | Func. | Bug Det. | Token | Sims
-------|------|------|--------|--------|------|-------|----------|-------|-----
AES    | 100% | 92%  | 85%    | 78%    | 95%  | 88%   | 90%      | 45k   | 12
ALU    | 100% | 95%  | 90%    | 85%    | -    | 92%   | 95%      | 30k   | 8
...
→ Absolute performance of Full HAVEN, no comparison needed
```

**Table 2: Ablation Study (Main Experiment)**
```
Config                          | Coverage | Bug Det. | Token | Sims to 90% | SRG
A: LLM-only                    |          |          |       |             |
B: + Template                   |          |          | ↓↓    |             | ↑
C: + Ref Model                  |          | ↑↑↑      |       |             |
D: + BO                         | ↑        |          |       | ↓↓          |
E: + VC Formal (Full HAVEN)     | ↑*       |          |       | ↓           |
→ Each row adds one tool, shows isolated contribution
```

**Figure 1: Coverage Convergence Curve (Most Important)**
```
Y = coverage %, X = Phase 7 iteration count
Lines: Config A (LLM-only) / Config D (+BO) / Full HAVEN
→ Shows: initial sequence quality (iteration 0) and improvement speed
```

**Figure 2: Initial Sequence Quality (Phase 4 output, before any simulation)**
```
Bar chart per design: coverage from Phase 4 sequences alone (first simulation)
→ Shows how good LLM is at inventing test scenarios from SPEC alone
```

**Figure 3: LLM Token Breakdown**
```
Stacked bar comparing Config A vs Full HAVEN:
  Config A: [boilerplate 60% | behavior 20% | sequence 15% | fix 5%]
  HAVEN:    [spec 10% | sequence 50% | gap analysis 30% | fix 10%]
→ Shows LLM effort redirected from boilerplate to high-value tasks
```

**Figure 4: Coverage Gap Closure by Type**
```
Distribution gaps:  BO >> LLM
Behavioral gaps:    LLM >> BO
Mixed:              Hybrid >> both
→ Directly supports "right tool for right job"
```

**Figure 5: Dead Code Detection — VC Formal vs LLM**
```
Per design:
  Total uncovered lines
  ├─ VC Formal: proven dead (correct exclusion)
  ├─ VC Formal: proven reachable (correctly targeted)
  ├─ LLM guess: correctly identified dead
  ├─ LLM guess: FALSE DEAD (reachable but LLM said dead → DANGEROUS)
  └─ LLM guess: FALSE REACHABLE (dead but LLM wasted effort targeting)
→ Proves VC Formal eliminates false-dead risk
```

**Figure 6: Bug Detection Rate per Design**
```
Bar chart per design: Full HAVEN bug detection rate
→ Shows HAVEN's absolute bug-finding capability via mutation testing
```

### 10.6 Benchmark Suite

All benchmarks live in `hdl/{design}/` with subdirectories: `rtl/`, `tb/`, `spec/` (spec.md, impl_spec.md, vspec.md).

| Design | Total LOC | Key Challenge | Explicit FSM |
|--------|-----------|---------------|--------------|
| ALU | 482 | FP32 + integer ops, 10 opcodes, pipeline counters | No |
| AES | 586 | AES-128/192/256, multi-round pipeline, key expansion | Yes (ST_IDLE/INIT/ROUND/DONE) |
| I2C | 1,281 | Multi-master, arbitration, clock stretching, Wishbone | Yes (18-bit state in byte_ctrl) |
| SHA3 | 499 | Keccak-f[1600], 24-round, streaming input | Minimal |
| SPI | 352 | 4 SPI modes, FIFO, programmable clock divider | Yes (ST_IDLE/TRANSFER/STORE) |
| UART | 683 | 16550-compatible, 5 parity modes, 16-byte FIFOs, Wishbone B3 | Minimal |

---

## 11. File Structure

```
haven/
├── src/
│   ├── graph/
│   │   ├── task_graph.py           # LangGraph pipeline definition
│   │   ├── state.py                # HAVENState TypedDict
│   │   └── router.py               # Conditional edge logic
│   ├── phases/
│   │   ├── config_generator.py     # Phase 0: LLM spec extraction → task config
│   │   ├── spec_processor.py       # Phase 1: SPEC → structured JSON (LLM)
│   │   ├── arch_planner.py         # Phase 2: structured spec → Blueprint
│   │   ├── testbench_generator.py  # Phase 3: Blueprint → UVM (template + LLM)
│   │   ├── arch_assist.py          # Phase 3: per-component validation
│   │   ├── sequence_generator.py   # Phase 4: function points + FSM → sequences
│   │   ├── simulation_runner.py    # Phase 6: VCS compile + sim + coverage
│   │   ├── coverage_improver.py    # Phase 7: gap classification + VC Formal + orchestration
│   │   ├── bo_optimizer.py         # Phase 7: Bayesian Optimization
│   │   └── llm_gap_analyzer.py     # Phase 7: LLM coverage gap analysis
│   ├── templates/                   # Jinja2 templates (no LLM)
│   │   ├── interface.sv.j2
│   │   ├── sequencer.sv.j2
│   │   ├── agent.sv.j2
│   │   ├── scoreboard.sv.j2
│   │   ├── env.sv.j2
│   │   ├── test.sv.j2
│   │   ├── top.sv.j2
│   │   └── filelist.f.j2
│   ├── prompts/                     # LLM prompts
│   │   ├── spec_preprocess.md
│   │   ├── gen_blueprint.md
│   │   ├── gen_seq_item.md
│   │   ├── gen_driver.md
│   │   ├── gen_monitor.md
│   │   ├── gen_subscriber.md
│   │   ├── gen_sequence.md
│   │   ├── analyze_coverage_gap.md
│   │   ├── gen_directed_test.md
│   │   └── fix_component.md
│   ├── eda/                         # EDA tool wrappers
│   │   ├── vcs_utils.py            # VCS: compile, simulate, coverage
│   │   ├── urg_utils.py            # URG (bundled with VCS): coverage parsing
│   │   └── vc_formal_utils.py      # VC Formal: dead code proof
│   ├── utils/
│   │   ├── llm_client.py           # LLM API wrapper
│   │   └── template_engine.py      # Jinja2 renderer
│   └── main.py                      # Entry point
├── config/
│   └── config.json                  # User configuration (including EDA tool paths)
├── scripts/                         # Evaluation scripts
│   ├── generate_mutations.py        # Auto-generate RTL mutations from DUT
│   └── run_mutation_testing.py      # Batch-run mutants, collect bug detection results
├── hdl/                             # Benchmark designs (9 designs)
│   ├── alu/
│   │   ├── rtl/alu_top.v
│   │   ├── spec/spec.md
│   │   ├── tb/
│   │   └── mutations/               # For evaluation
│   │       ├── mut_001_bit_flip.v
│   │       └── manifest.json
│   ├── aes/
│   ├── i2c/
│   ├── sha3/
│   ├── spi/
│   └── uart/
├── output/                          # Generated testbenches
├── requirements.txt
└── README.md
```

---

## 12. Future Work

**Multi-agent topology:** ✅ Implemented. Phase 2 Blueprint specifies `topology.agents[]` with per-agent name, mode (ACTIVE/PASSIVE), and signal lists. Phase 3 generates per-agent components (driver, monitor, sequencer, agent wrapper) and shared components (interface, seq_item, scoreboard, env, test, top). Naming convention: `{agent_name}__{comp_type}` (double underscore). Templates use `{% if agents %}` branching for backward-compatible single/multi-agent support. Passive agents skip driver/sequencer generation. Verified: SPI dual-agent (wb + spi) 22,313 PASS / 0 FAIL; ALU single-agent byte-identical.

**Reference model generation:** LLM generating behavioral ref models from SPEC. Separate paper.

**RAL support:** Register Abstraction Layer for register-heavy designs.

---

## 13. Paper Summary

**Title:** HAVEN: Hybrid Automated Verification Engine — Letting LLMs Do What LLMs Do Best

**Core argument:** Automated UVM testbench generation involves subtasks of fundamentally different natures — deterministic structure, numerical optimization, formal analysis, and semantic understanding. Assigning all to LLM wastes tokens on tasks LLM is not good at, while underperforming on tasks where specialized tools excel. HAVEN assigns each subtask to the optimal tool and proves through ablation that every assignment improves results.

**Contributions:**
1. **Task decomposition:** Systematic classification of UVM generation subtasks into deterministic / EDA-analyzable / numerical / semantic — identifying where LLM adds value vs where it doesn't
2. **Hybrid architecture:** Template + EDA (VCS, VC Formal) + BO + LLM, each subtask uses optimal tool
3. **Spec-driven generation:** Testbench generated purely from SPEC (Phase 1-4), independent of DUT implementation — enables parallel development with RTL team
4. **Formal dead code elimination:** VC Formal mathematically proves unreachable code, eliminating both false-dead (missed bugs) and false-reachable (wasted effort)
5. **Evaluation methodology:** Mutation testing for bug detection rate, plus ablation study proving each tool's contribution in isolation
6. **Experimental proof:** Self-ablation (Config A→E) showing monotonic improvement as each specialized tool is added

**Paper story:**
> Automated UVM testbench generation involves diverse subtasks: boilerplate structure, test scenario invention, constraint tuning, and dead code detection. We observe that these tasks have fundamentally different natures — some are deterministic, some numerical, some require formal proof, and some need semantic understanding. We propose HAVEN, which assigns each task to the optimal tool. Through ablation on 9 benchmark designs, we show that each tool replacement brings measurable improvement: template engine reduces token waste by N%, BO achieves M× faster coverage convergence than LLM for distribution gaps, and VC Formal eliminates X% false-dead classifications. The full hybrid achieves Z% average bug detection rate via mutation testing.
