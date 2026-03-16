# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

HAVEN (Hybrid Automated Verification ENgine) is a framework for automated UVM testbench generation. It combines template engines, LLMs, Bayesian Optimization, and EDA tools (VCS + VC Formal) rather than relying on a pure-LLM approach.

The core thesis: assign each subtask to the optimal tool — templates for deterministic UVM boilerplate, LLMs for semantic understanding (spec extraction, test scenario invention, coverage gap analysis), BO for numerical optimization, and EDA tools for simulation and formal proofs.

## Repository Structure

- `haven.md` — v2.3 implementation spec (the authoritative design document)
- `haven.json` — Global config (LLM models, simulation, EDA tool settings)
- `hdl/` — HDL benchmark suite (16 designs): alu, aes, sha3, spi, simple_spi, uart, i2c, gpio, can, ethmac, sdram, axil_ram, ue_gpio, ue_spi, ue_timer, ue_uart
  - Each design has `rtl/`, `tb/`, and `spec/` (spec.md, impl_spec.md, vspec.md)
  - Optional `haven.json` per design for manual overrides
- `src/haven/` — Python package (LangGraph pipeline, phases, templates, prompts, EDA wrappers, utils)
- `config/` — Legacy JSON config files (replaced by Phase 0 auto-generation)
- `output/` — Generated testbenches (timestamped: `output/{YYYYMMDD_HHMMSS}_{module}/`)

## Architecture: Two-Stage, 8-Phase Pipeline

The pipeline is a LangGraph `StateGraph` (`src/haven/graph/task_graph.py`):

**Stage 1 — Generation (SPEC-only, no DUT):** `haven hdl/aes`
0. **Phase 0 — Config Auto-Generation** (`config_generator.py`): LLM spec extraction → task config.
1. **Phase 1 — SPEC Processing** (LLM: gpt-5.2): Raw spec → structured JSON.
2. **Phase 2 — Architecture Planning** (LLM: gpt-5.2): Structured spec → UVM Blueprint JSON.
3. **Phase 3 — Testbench Generation** (Template + LLM: gpt-5.2-codex): Blueprint → UVM components.
4. **Phase 4 — Sequence Generation** (LLM: gpt-5.2-codex): Function points → test sequences.
5. **Phase 5 — Compile-Check & Fix** (VCS + LLM: gpt-5.2-codex): Syntax verification + auto-fix.

**Stage 2 — Refinement (DUT required):** `haven hdl/aes --until 7`
6. **Phase 6 — Simulation & Repair** (VCS + LLM: gpt-5.2-codex): Compile → fix → simulate → coverage.
7. **Phase 7 — Coverage Improvement** (LLM + BO + VC Formal): Gap classification → targeted improvement.

## LLM Model Assignment

- **Unified model** (gpt-5.2-codex): All phases (0-7)
- LLM client: `langchain_openai.ChatOpenAI` (via `src/haven/utils/llm_client.py`)
- API key: `OPENAI_API_KEY` in `.env`

## Key Design Decisions

- **Spec-driven generation**: Phase 1-4 use ONLY the specification. DUT is not read until Phase 5.
- **Phase 0 auto-config**: No manual per-design JSON needed. LLM reads spec + RTL ports → extracts clock, reset, static_signals, extra_resets, bfm_configs. Per-design `haven.json` only contains optional `ref_model` (DPI-C).
- **Self-contained output**: Each run dir has `status.json` for progress tracking, `ir/phase0_config.json` for config, absolute RTL paths in `filelist.f` so VCS can run directly from `final/`.
- **Component split**: Template handles 10 deterministic components; LLM handles 2 semantic components (seq_item, subscriber).
- **EDA tools (2 only)**: VCS+URG (simulation + coverage) and VC Formal (dead code proof, optional).
- **Coverage gap classification**: 4-way — distribution (BO), behavioral (LLM), proven_dead (VC Formal), unknown (LLM fallback).
- **IR logging**: Intermediate results saved to `output/{timestamp}_{module}/ir/` after each phase.
- **Error fix priority**: interface(0) → seq_item(1) → driver/monitor(2) → sequencer(3) → agent/subscriber/scoreboard(4) → sequence(5) → env(6) → test(7) → top(8).

## Build & Run

```bash
uv sync                                    # Install dependencies

# Stage 1 — generate testbench from spec (default: Phase 0-5)
uv run haven hdl/aes
uv run haven hdl/aes --until 0             # Phase 0 only (auto-gen config)
uv run haven hdl/aes hdl/spi               # Multiple designs

# Resume from previous run
uv run haven --from output/20260227_001234_aes_core
uv run haven --from output/20260227_001234_aes_core --until 2

# Stage 2 — full pipeline with simulation (requires VCS)
uv run haven hdl/aes --until 7

uv run haven --help                        # CLI help
```

## EDA Tool Environment

Shell: `tcsh`. Synopsys tools (2024.09-sp2):
```tcsh
source /usr/cad/synopsys/CIC/vcs.cshrc        # VCS — simulation + coverage + URG
```

VC Formal: installed at `/usr/cad/synopsys/vc_static/2024.09-sp2/bin/vcf`.

## Dependencies

Python: `langgraph`, `langchain-openai`, `scikit-optimize` (BO), `jinja2` (templates), `python-dotenv`.
