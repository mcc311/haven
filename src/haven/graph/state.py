"""HAVENState — central state definition for the LangGraph pipeline."""

from __future__ import annotations

from typing import Any, TypedDict


class HAVENState(TypedDict, total=False):
    # ── Config ───────────────────────────────────────────────
    config: dict
    task: dict

    # ── Output management ────────────────────────────────────
    output_manager: Any  # OutputManager instance (not serializable)
    _testbench_generator: Any  # TestbenchGenerator (for deferred subscriber gen)

    # ── Phase 1 outputs ─────────────────────────────────────
    raw_spec: str
    structured_spec: dict  # Preprocessed SPEC JSON

    # ── Phase 2 outputs ─────────────────────────────────────
    blueprint: dict  # UVM Blueprint JSON

    # ── Phase 3 outputs ─────────────────────────────────────
    components: dict[str, str]  # component_name -> generated code
    bfm_components: dict[str, str]  # BFM module name -> generated code

    # ── Phase 2B outputs (Protocol Flow Extraction) ─────────
    protocol_flows: dict  # ProtocolFlows as dict

    # ── Phase 4 outputs ─────────────────────────────────────
    sequences: list[str]  # list of sequence code strings
    dsl_sequences: dict  # DSLSequenceSet as dict (for IR/resume)

    # ── Phase 5 outputs ─────────────────────────────────────
    compile_passed: bool
    simulation_passed: bool
    sim_log: str

    # ── Phase 6 outputs ─────────────────────────────────────
    coverage_info: dict  # parsed coverage data
    coverage_met: bool
    iteration: int
    bo_history: list[dict]  # BO iteration history
    excluded_lines: list[tuple[str, int]]  # VC Formal proven-dead lines

    # ── Best-of-all tracking (across iterations) ──────────
    best_total_coverage: float
    best_coverage_info: dict
    best_components: dict[str, str]
    best_sequences: list[str]

    # ── Coverage progression (for paper figures) ──────────
    coverage_progression: list[dict]  # [{phase, iteration, total_coverage, summary}]
