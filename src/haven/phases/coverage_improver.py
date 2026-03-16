"""Phase 7: Coverage Improvement — gap classification + VC Formal + orchestration."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from haven.phases.bo_optimizer import (
    BOConstraintTemplate,
    BOOptimizer,
    DSLParamBOOptimizer,
    _extract_rand_fields,
    _remove_bo_blocks,
    _remove_constraint_by_name,
)
from haven.phases.llm_gap_analyzer import LLMGapAnalyzer
from haven.phases.testbench_generator import ComponentOutput
from haven.utils.llm_client import LLMClient

log = logging.getLogger(__name__)


def _parse_reg_addr(reg: dict) -> int | None:
    """Extract integer address from a register_map entry.

    Handles multiple key names (addr, offset, address) and Verilog literal
    formats like ``8'h60``, ``32'h0000_0060``, plain hex ``0x60``, or int.
    """
    raw = reg.get("addr") or reg.get("offset") or reg.get("address")
    if raw is None:
        return None
    if isinstance(raw, int):
        return raw
    s = str(raw).strip().replace("_", "")
    # Verilog literal: N'hXXXX or N'bXXXX or N'dXXXX
    m = re.match(r"(\d+)'([hHbBdDoO])([0-9a-fA-F]+)", s)
    if m:
        base_char = m.group(2).lower()
        digits = m.group(3)
        base = {"h": 16, "b": 2, "d": 10, "o": 8}[base_char]
        return int(digits, base)
    # Python/C hex: 0x60
    try:
        return int(s, 0)
    except ValueError:
        return None


def _sanitize_sequence(code: str, seq_item_code: str = "") -> str | None:
    """Fix common LLM mistakes in Phase 7 generated sequences.

    Returns None if the sequence is unsalvageable (e.g. references BFM
    virtual interfaces directly — sequences should only use seq_item fields).
    """
    # 0. Reject sequences that directly reference BFM virtual interfaces.
    #    BFMs are autonomous; sequences should drive DUT via seq_item only.
    if re.search(r'\bvirtual\s+\w+_bfm\b', code):
        log.warning("[Phase 7] Rejected sequence — direct BFM virtual interface reference.")
        return None

    lines = code.splitlines()
    result = []
    for line in lines:
        # 1. Drop any line referencing p_sequencer (null.vif would also fail)
        if re.search(r'\bp_sequencer\b', line):
            log.warning("[Phase 7] Removed p_sequencer reference: %s", line.strip())
            continue
        result.append(line)
    code = "\n".join(result)

    # 2. Fix ref-inherited params:
    #    task automatic foo(ref T a, bit b) → task automatic foo(ref T a, input bit b)
    #    Match: after a ref param + comma, if next param has no direction keyword
    def _fix_ref_inherit(m):
        return m.group(1) + " input " + m.group(2)
    code = re.sub(
        r'(\bref\b[^,)]+,)\s*(?!input\b|output\b|inout\b|ref\b)(\w)',
        _fix_ref_inherit, code,
    )

    # 3. Fix inline randomize constraints on non-rand fields (CNST-CIF)
    #    and function-call assignments (TMAFTC)
    if seq_item_code:
        from haven.phases.sequence_generator import (
            _extract_nonrand_fields,
            _extract_rand_field_names,
            _fix_function_call_assignments,
            _fix_inline_constraints,
        )
        nonrand = _extract_nonrand_fields(seq_item_code)
        if nonrand:
            code = _fix_inline_constraints(code, nonrand)
        all_fields = nonrand | _extract_rand_field_names(seq_item_code)
        if all_fields:
            code = _fix_function_call_assignments(code, all_fields)

    return code


# Priority for stubborn gap batching (lower = higher priority)
_GAP_PRIORITY: dict[str, int] = {
    "line": 0,
    "branch": 1,
    "fsm": 2,
    "toggle": 3,
    "cond": 4,
}


@dataclass
class CoverageGap:
    """A classified coverage gap."""

    type: str  # "distribution" | "behavioral" | "proven_dead" | "unknown" | "stubborn"
    detail: dict
    confidence: str = "heuristic"  # "formal" if VC Formal proved it


class CoverageImprover:
    """Orchestrate Phase 7 coverage-driven improvement loop.

    Classifies coverage gaps into 5 categories and routes each to the
    optimal solver:
    - distribution -> Bayesian Optimization (BO)
    - behavioral -> LLM directed test generation
    - proven_dead -> VC Formal exclusion
    - unknown -> LLM fallback
    - stubborn -> VC Formal witness (gaps surviving ≥1 iteration)
    """

    def __init__(self, config: dict | None = None) -> None:
        self._config = config or {}
        self.bo_optimizer = BOOptimizer(config=self._config)
        self.dsl_bo_optimizer = DSLParamBOOptimizer(config=self._config)
        self.llm_analyzer = LLMGapAnalyzer(config=self._config)
        self._last_formal_log: str = ""  # kept for backward compat

    def classify_gaps(
        self,
        coverage: dict,
        dut_code: str,
        config: dict,
    ) -> list[CoverageGap]:
        """Classify each uncovered item into one of 4 gap types.

        Parameters
        ----------
        coverage:
            Parsed coverage data from URG.
        dut_code:
            DUT source code.
        config:
            Full HAVEN configuration dict.

        Returns
        -------
        list[CoverageGap]
            Classified gaps.
        """
        gaps: list[CoverageGap] = []

        # Step 1: VC Formal dead code detection
        # Note: VC Formal now runs in node_simulation (Phase 6) and saves
        # dead_code.el to final/.  URG natively excludes proven-dead items
        # via -elfile, so the coverage data we receive here already has
        # proven-dead items removed.  We no longer need manual signal matching.
        #
        # We still keep a lightweight fallback for classify_gaps to mark
        # any remaining proven-dead items (e.g. if .el was not applied).

        # Step 2: Classify each gap
        # Note: proven-dead items are already excluded by URG via -elfile,
        # so all items here are genuinely uncovered.
        raw_uncovered = coverage.get("uncovered", [])
        log.info(
            "[Phase 7] classify_gaps: %d raw uncovered items to classify.",
            len(raw_uncovered),
        )
        for gap in raw_uncovered:
            if self._is_distribution_gap(gap):
                gaps.append(CoverageGap(type="distribution", detail=gap))
            elif self._is_behavioral_gap(gap):
                gaps.append(CoverageGap(type="behavioral", detail=gap))
            else:
                gaps.append(CoverageGap(type="unknown", detail=gap))

        # Log classification breakdown
        _cls_counts = {}
        for g in gaps:
            _cls_counts[g.type] = _cls_counts.get(g.type, 0) + 1
        log.info("[Phase 7] classify_gaps result: %s (total=%d)", _cls_counts, len(gaps))

        return gaps

    def improve(self, coverage: dict, dut_code: str, state: dict) -> dict:
        """Run one iteration of coverage improvement.

        Parameters
        ----------
        coverage:
            Parsed coverage data from URG.
        dut_code:
            DUT source code.
        state:
            Current HAVENState dict (mutated in place).

        Returns
        -------
        dict
            Updated state.
        """
        config = state["config"]
        # Merge task-level fields into config so classify_gaps can find them
        task = state.get("task", {})
        config_with_task = {
            **config,
            "rtl_files": task.get("rtl_files", []),
            "module_name": task.get("module_name", config.get("module_name", "")),
            "clock_port": config.get("clock_port", task.get("clock_port", "clk")),
            "reset_name": config.get("reset_name", task.get("reset_name", "rst")),
            "reset_level": config.get("reset_level", task.get("reset_level", "high")),
        }
        gaps = self.classify_gaps(coverage, dut_code, config_with_task)

        iteration = state.get("iteration", 0)

        # Reclassify stubborn gaps: gaps surviving ≥1 BO+LLM iteration
        prev_keys: set[tuple[str, int]] = state.get("prev_uncovered_keys", set())
        if iteration >= 1 and prev_keys:
            stubborn_reclassified = 0
            for g in gaps:
                if g.type in ("behavioral", "unknown"):
                    gk = (g.detail.get("file", ""), g.detail.get("line", 0))
                    if gk in prev_keys:
                        g.type = "stubborn"
                        stubborn_reclassified += 1
            if stubborn_reclassified:
                log.info("[Phase 7] Reclassified %d surviving gaps as stubborn.", stubborn_reclassified)

        distribution_gaps = [g for g in gaps if g.type == "distribution"]
        behavioral_gaps = [g for g in gaps if g.type == "behavioral"]
        proven_dead = [g for g in gaps if g.type == "proven_dead"]
        unknown = [g for g in gaps if g.type == "unknown"]
        stubborn = [g for g in gaps if g.type == "stubborn"]

        log.info(
            "[Phase 7] Gap classification: %d distribution, %d behavioral, "
            "%d proven_dead, %d unknown, %d stubborn",
            len(distribution_gaps), len(behavioral_gaps),
            len(proven_dead), len(unknown), len(stubborn),
        )

        new_sequences = list(state.get("sequences", []))
        state["_prev_seq_count"] = len(new_sequences)

        # seq_item source for sanitizing LLM-generated sequences (CNST-CIF fix)
        seq_item_code = state.get("components", {}).get("seq_item", "")

        # Extract context for LLM directed tests (Phase 7 only — never Stage 1)
        protocol_raw = state.get("structured_spec", {}).get("protocol_raw", "")
        component_tasks = state.get("blueprint", {}).get("component_tasks", {})
        # Concatenate all driver codes (multi-agent or single)
        _comps = state.get("components", {})
        _drv_keys = [k for k in _comps if k == "driver" or k.endswith("__driver")]
        driver_code = "\n".join(_comps.get(k, "") for k in _drv_keys) if _drv_keys else ""
        module_name = task.get("module_name", "DUT")

        # Proven dead code -> exclude from coverage target
        if proven_dead:
            log.info("VC Formal proved %d lines unreachable — excluded from target.", len(proven_dead))
            state["excluded_lines"] = [
                (g.detail.get("file", ""), g.detail.get("line", 0))
                for g in proven_dead
            ]

        # DSL param BO: tune structural params (id_value, dlc, etc.) when DSL was used
        dsl_sequences = state.get("dsl_sequences")
        if distribution_gaps and dsl_sequences:
            dsl_bo_result = self.dsl_bo_optimizer.optimize(dsl_sequences, state)
            if dsl_bo_result.get("all_scores"):
                state.setdefault("bo_history", []).append(dsl_bo_result)
                log.info(
                    "DSL param BO: best=%.1f%%, accumulated=%.1f%%",
                    dsl_bo_result.get("best_coverage", 0),
                    dsl_bo_result.get("accumulated_coverage", 0),
                )
                om = state.get("output_manager")
                if om:
                    om.save_ir_json("phase7", f"dsl_bo_result_iter{iteration}", {
                        "best_params": {
                            k: int(v) for k, v in dsl_bo_result.get("best_params", {}).items()
                        },
                        "best_coverage": float(dsl_bo_result.get("best_coverage", 0)),
                        "accumulated_coverage": float(dsl_bo_result.get("accumulated_coverage", 0)),
                        "trials": len(dsl_bo_result.get("all_scores", [])),
                    })

        # BO handles distribution gaps (disabled in ablation A/B/C)
        bo_enabled = config.get("bayesian_opt", {}).get("enabled", True)
        if distribution_gaps and not bo_enabled:
            log.info("[Ablation] BO disabled — %d distribution gaps routed to LLM.", len(distribution_gaps))
            behavioral_gaps.extend(distribution_gaps)
            distribution_gaps = []
        if distribution_gaps:
            seq_item_code = state.get("components", {}).get("seq_item", "")
            rand_fields = _extract_rand_fields(seq_item_code)

            if rand_fields:
                # Always regenerate: gaps change each iteration, LLM should re-target
                template = self._generate_bo_template(
                    distribution_gaps, dut_code, seq_item_code, rand_fields, state,
                )
                if template:
                    bo_result = self.bo_optimizer.optimize(template, state)
                    state.setdefault("bo_history", []).append(bo_result)
                    log.info(
                        "BO optimization: best_coverage=%.1f%%, accumulated=%.1f%%",
                        bo_result.get("best_coverage", 0),
                        bo_result.get("accumulated_coverage", 0),
                    )

                    # Save BO result to IR (convert numpy int64 → Python int)
                    om = state.get("output_manager")
                    if om:
                        best_params = {
                            k: int(v) for k, v in bo_result.get("best_params", {}).items()
                        }
                        om.save_ir_json("phase7", f"bo_result_iter{iteration}", {
                            "best_params": best_params,
                            "best_coverage": float(bo_result.get("best_coverage", 0)),
                            "accumulated_coverage": float(bo_result.get("accumulated_coverage", 0)),
                            "trials": len(bo_result.get("all_scores", [])),
                            "all_scores": [float(s) for s in bo_result.get("all_scores", [])],
                        })

                    # Apply best weights as hardcoded constraint to seq_item
                    # Guard: skip if BO found no meaningful variation (all trials same score)
                    all_scores = bo_result.get("all_scores", [])
                    score_range = (max(all_scores) - min(all_scores)) if all_scores else 0.0
                    if all_scores and score_range < 0.5:
                        log.info(
                            "BO guard: all %d trials within %.1f%% of each other "
                            "(min=%.1f%%, max=%.1f%%) — routing %d distribution gaps to LLM.",
                            len(all_scores), score_range,
                            min(all_scores), max(all_scores),
                            len(distribution_gaps),
                        )
                        # Route unresolvable distribution gaps to behavioral path
                        behavioral_gaps.extend(distribution_gaps)
                    elif bo_result.get("best_constraint_code"):
                        state["components"]["seq_item"] = _apply_best_constraint(
                            seq_item_code, bo_result["best_constraint_code"],
                        )
                        log.info("Applied BO best constraint to seq_item.")
                else:
                    log.info("LLM failed to generate BO template — skipping BO.")
            else:
                log.debug("No rand fields found in seq_item — skipping BO.")

        # Toggle sweep: inject a deterministic pattern sequence to improve toggle coverage.
        # Runs when distribution (toggle/cond) gaps are dominant and haven't been solved by BO.
        toggle_gaps = [g for g in distribution_gaps if g.detail.get("type") == "toggle"]
        if toggle_gaps and dsl_sequences:
            sweep_seq = self._generate_toggle_sweep(state)
            if sweep_seq:
                new_sequences.append(sweep_seq)
                log.info("[Phase 7] Added toggle sweep sequence.")

        # Config mode sweep: deterministic enumeration of config bit combinations
        if toggle_gaps and dsl_sequences and iteration == 0:
            config_seq = self._generate_config_sweep(state)
            if config_seq:
                new_sequences.append(config_seq)
                log.info("[Phase 7] Added config mode sweep sequence.")

        # FIFO stress: fill/drain/overflow for FIFO-related coverage gaps
        fifo_gaps = [
            g for g in (distribution_gaps + behavioral_gaps)
            if "fifo" in g.detail.get("module", "").lower()
            or "fifo" in g.detail.get("context", "").lower()
            or any(
                kw in (g.detail.get("signal", "") + " " + g.detail.get("context", "")).lower()
                for kw in ("push", "pop", "ptr", "full", "empty")
            )
        ]
        if fifo_gaps and dsl_sequences and iteration == 0:
            fifo_seq = self._generate_fifo_stress(state)
            if fifo_seq:
                new_sequences.append(fifo_seq)
                log.info("[Phase 7] Added FIFO stress sequence.")

        # Structural gap: RTL-code-aware DSL sequence generation
        # Runs before generic DSL gap — uses RTL context for more targeted sequences
        if behavioral_gaps and dsl_sequences:
            structural_result = self._generate_structural_gap_sequences(
                behavioral_gaps, state,
            )
            if structural_result:
                new_sequences.extend(structural_result)
                log.info("[Phase 7] Generated %d structural gap sequences.", len(structural_result))
                # Remove gaps that were addressed by structural sequences
                behavioral_gaps = []

        # DSL gap: generate new DSL sequences targeting uncovered paths
        if behavioral_gaps and dsl_sequences:
            dsl_gap_result = self._generate_dsl_gap_sequences(
                behavioral_gaps, dsl_sequences, state,
            )
            if dsl_gap_result:
                new_sequences.extend(dsl_gap_result)
                log.info("[Phase 7] Generated %d new DSL gap sequences.", len(dsl_gap_result))
                # Clear behavioral_gaps so the old LLM path doesn't also run
                behavioral_gaps = []

        # Extract register_map for LLM context
        protocol_flows_dict = state.get("protocol_flows", {})
        _raw_reg_map = protocol_flows_dict.get("register_map", [])
        reg_map_data = [
            r.model_dump() if hasattr(r, "model_dump") else r
            for r in _raw_reg_map
        ] if _raw_reg_map else None

        # LLM handles behavioral gaps (now with full context)
        if behavioral_gaps:
            directed_test = self.llm_analyzer.analyze_and_generate(
                behavioral_gaps, dut_code, new_sequences,
                state.get("components", {}).get("seq_item", ""),
                module_name=module_name,
                fsm_info=state.get("blueprint", {}).get("fsm_info"),
                protocol_raw=protocol_raw,
                component_tasks=component_tasks,
                driver_code=driver_code,
                register_map=reg_map_data,
            )
            if directed_test:
                directed_test = _sanitize_sequence(directed_test, seq_item_code)
                if directed_test:
                    new_sequences.append(directed_test)

        # Unknown gaps -> LLM tries (now with full context)
        if unknown:
            log.info("%d gaps with uncertain reachability — LLM will attempt.", len(unknown))
            directed_test = self.llm_analyzer.analyze_and_generate(
                unknown, dut_code, new_sequences,
                state.get("components", {}).get("seq_item", ""),
                module_name=module_name,
                protocol_raw=protocol_raw,
                component_tasks=component_tasks,
                driver_code=driver_code,
                register_map=reg_map_data,
            )
            if directed_test:
                directed_test = _sanitize_sequence(directed_test, seq_item_code)
                if directed_test:
                    new_sequences.append(directed_test)

        # Stubborn gaps -> VC Formal witness (top-10 by priority) -> LLM -> UVM sequence
        vcf_config = config.get("eda_tools", {}).get("vc_formal", {})
        if stubborn and vcf_config.get("enabled", False):
            stubborn_batch = sorted(
                stubborn,
                key=lambda g: _GAP_PRIORITY.get(g.detail.get("type", ""), 99),
            )[:10]
            target_lines = [
                (g.detail.get("file", ""), g.detail.get("line", 0))
                for g in stubborn_batch
                if g.detail.get("file") and g.detail.get("line")
            ]
            if target_lines:
                try:
                    from haven.eda.vc_formal_utils import run_vc_formal_witness

                    rtl_files = task.get("rtl_files", [])
                    if rtl_files:
                        result = run_vc_formal_witness(
                            rtl_files, vcf_config, target_lines,
                            top_module=config_with_task.get("module_name", ""),
                            clock_port=config_with_task.get("clock_port", "clk"),
                            reset_name=config_with_task.get("reset_name", "rst"),
                            reset_level=config_with_task.get("reset_level", "high"),
                            eda_env=config.get("eda_env"),
                        )
                        witnesses = result.get("witnesses", [])
                        if witnesses:
                            log.info("[Phase 7] VC Formal: %d witnesses generated.", len(witnesses))
                            witness_seqs = [_sanitize_sequence(s, seq_item_code) for s in self._witnesses_to_sequences(witnesses, state)]
                            new_sequences.extend(s for s in witness_seqs if s)
                        if result.get("inconclusive"):
                            log.info(
                                "[Phase 7] VC Formal: %d targets inconclusive (bounded check limit).",
                                len(result["inconclusive"]),
                            )
                        # Save witness info + log to IR
                        om = state.get("output_manager")
                        if om:
                            om.save_ir_json("phase7", f"witness_iter{iteration}", {
                                "witness_count": len(witnesses),
                                "inconclusive_count": len(result.get("inconclusive", [])),
                                "proven_uncoverable": len(result.get("proven_uncoverable", [])),
                            })
                            if result.get("log"):
                                om.save_ir_text(
                                    "phase7", f"vc_formal_witness_iter{iteration}",
                                    result["log"], ext=".log",
                                )
                except Exception as e:
                    log.warning("[Phase 7] VC Formal witness failed: %s", e)
        elif stubborn:
            # VC Formal not enabled — use LLM with full context for stubborn gaps
            log.info("%d stubborn gaps — VC Formal disabled, using LLM with context.", len(stubborn))
            directed_test = self.llm_analyzer.analyze_and_generate(
                stubborn, dut_code, new_sequences,
                state.get("components", {}).get("seq_item", ""),
                module_name=module_name,
                fsm_info=state.get("blueprint", {}).get("fsm_info"),
                protocol_raw=protocol_raw,
                component_tasks=component_tasks,
                driver_code=driver_code,
                register_map=reg_map_data,
            )
            if directed_test:
                directed_test = _sanitize_sequence(directed_test, seq_item_code)
                if directed_test:
                    new_sequences.append(directed_test)

        # Track uncovered keys for stubborn detection in next iteration
        current_keys: set[tuple[str, int]] = set()
        for g in gaps:
            if g.type != "proven_dead":
                current_keys.add((g.detail.get("file", ""), g.detail.get("line", 0)))
        state["prev_uncovered_keys"] = current_keys

        state["sequences"] = new_sequences
        state["iteration"] = iteration + 1

        # Save iteration summary to IR
        om = state.get("output_manager")
        if om:
            om.save_ir_json("phase7", f"coverage_iter{iteration}", {
                "distribution_count": len(distribution_gaps),
                "behavioral_count": len(behavioral_gaps),
                "proven_dead_count": len(proven_dead),
                "unknown_count": len(unknown),
                "stubborn_count": len(stubborn),
                "witness_count": len([g for g in stubborn if vcf_config.get("enabled", False)]),
                "total_sequences": len(new_sequences),
            })

        return state

    # ── Witness → UVM sequence ──────────────────────────────

    def _witnesses_to_sequences(self, witnesses: list[dict], state: dict) -> list[str]:
        """Convert VC Formal witness traces to UVM test sequences via LLM.

        Each witness is sent to the LLM with driver code context so it can
        bridge signal-level traces to transaction-level seq_items.
        """
        config = state.get("config", self._config)
        llm = LLMClient.for_coding(config)

        prompt_text = llm.load_prompt("gen_witness_sequence")
        if not prompt_text:
            log.warning("gen_witness_sequence prompt not found — skipping witness conversion.")
            return []

        # Concatenate all driver codes (multi-agent or single)
        _wcomps = state.get("components", {})
        _wdrv_keys = [k for k in _wcomps if k == "driver" or k.endswith("__driver")]
        driver_code = "\n".join(_wcomps.get(k, "") for k in _wdrv_keys) if _wdrv_keys else ""
        seq_item_def = _wcomps.get("seq_item", "")
        module_name = state.get("task", {}).get("module_name", "DUT")

        sequences: list[str] = []
        for w in witnesses:
            prompt = prompt_text.format(
                module_name=module_name,
                witness_trace=w["trace"][:3000],
                target_file=w["file"],
                target_line=w["line"],
                driver_code=driver_code[:2000] if driver_code else "(none)",
                seq_item_fields_json=seq_item_def[:1000] if seq_item_def else "(not available)",
            )
            try:
                result = llm.call_structured(prompt, ComponentOutput)
                if result.code:
                    sequences.append(result.code)
            except Exception as e:
                log.warning(
                    "[Phase 7] Witness→sequence failed for %s:%d: %s",
                    w["file"], w["line"], e,
                )
        return sequences

    # ── DSL gap sequence generation ─────────────────────────

    def _generate_dsl_gap_sequences(
        self,
        behavioral_gaps: list[CoverageGap],
        dsl_sequences: dict,
        state: dict,
    ) -> list[str]:
        """Generate new DSL sequences targeting coverage gaps.

        Uses the DSL gap prompt to have LLM produce structured DSL sequences,
        then deterministically converts them to SV via codegen.

        Returns list of SV code strings (empty on failure).
        """
        import json
        from haven.dsl.codegen import DSLCodegen
        from haven.dsl.schema import DSLSequenceSet
        from haven.phases.protocol_flow_extractor import ProtocolFlows

        config = state.get("config", self._config)
        llm = LLMClient.for_coding(config)
        module_name = state.get("task", {}).get("module_name", "DUT")

        prompt_text = llm.load_prompt("gen_sequence_dsl_gap")
        if not prompt_text:
            log.warning("gen_sequence_dsl_gap prompt not found — falling back to LLM SV.")
            return []

        # Load protocol flows for context
        pf_dict = state.get("protocol_flows", {})
        protocol_flows = ProtocolFlows(**pf_dict) if pf_dict else ProtocolFlows()
        bus_mapping = protocol_flows.bus_field_mapping

        seq_item_fields = state.get("blueprint", {}).get("data_contracts", {}).get("seq_item_fields", [])

        # Build gap summary
        gap_details = []
        for g in behavioral_gaps[:30]:
            gap_details.append(str(g.detail))

        prompt = prompt_text.format(
            module_name=module_name,
            existing_dsl_json=json.dumps(dsl_sequences, indent=2)[:4000],
            protocol_flows_json=json.dumps(
                pf_dict, indent=2,
            )[:3000] if pf_dict else "{}",
            coverage_gaps_json="\n".join(f"- {d}" for d in gap_details),
            bus_field_mapping_json=json.dumps(
                bus_mapping.model_dump() if bus_mapping else None, indent=2,
            ),
            seq_item_fields_json=json.dumps(seq_item_fields, indent=2)[:2000],
        )

        try:
            result = llm.call_structured(prompt, DSLSequenceSet)
        except Exception as e:
            log.warning("[Phase 7] DSL gap generation failed: %s", e)
            return []

        if result is None or not result.sequences:
            return []

        # Update stored DSL sequences
        dsl_sequences.setdefault("sequences", []).extend(
            [s.model_dump() for s in result.sequences],
        )
        state["dsl_sequences"] = dsl_sequences

        # Codegen — with constraint safety filtering (same as Phase 4)
        codegen = DSLCodegen()
        sv_codes = []
        seq_item_code = state.get("components", {}).get("seq_item", "")

        # Build field sets for constraint safety (mirrors DSLCodegen.generate())
        all_fields: set[str] = set()
        exclude_fields: set[str] = set()
        if seq_item_code:
            from haven.utils.field_extractor import parse_seq_item_fields
            parsed = parse_seq_item_fields(seq_item_code)
            all_fields = parsed.all_names
            exclude_fields = set(parsed.nonrand)
        # Bus handshake signals are always non-rand
        if bus_mapping:
            for attr in ("cyc", "stb", "ack"):
                val = getattr(bus_mapping, attr, None)
                if val:
                    exclude_fields.add(val)

        for seq in result.sequences:
            sv = codegen.generate_single(
                seq, module_name, bus_mapping,
                all_fields=all_fields,
                exclude_fields=exclude_fields,
            )
            sv = _sanitize_sequence(sv, seq_item_code)
            if sv:
                sv_codes.append(sv)

        return sv_codes

    # ── Structural gap → targeted DSL sequences ─────────────

    def _generate_structural_gap_sequences(
        self,
        behavioral_gaps: list[CoverageGap],
        state: dict,
    ) -> list[str]:
        """Generate DSL sequences by analyzing uncovered RTL code regions.

        Groups uncovered line/branch/fsm gaps by source file, reads RTL code
        around those lines, matches to Phase 2B operation_flows, and asks LLM
        to generate targeted DSL sequences.

        Returns list of SV code strings (empty on failure).
        """
        import json
        from haven.dsl.codegen import DSLCodegen
        from haven.dsl.schema import DSLSequenceSet
        from haven.phases.protocol_flow_extractor import ProtocolFlows

        config = state.get("config", self._config)
        llm = LLMClient.for_coding(config)
        module_name = state.get("task", {}).get("module_name", "DUT")

        prompt_text = llm.load_prompt("gen_structural_sequence")
        if not prompt_text:
            log.warning("gen_structural_sequence prompt not found — skipping structural gap.")
            return []

        # Only line/branch/fsm gaps have meaningful RTL location info
        located_gaps = [
            g for g in behavioral_gaps
            if g.detail.get("file") and g.detail.get("line")
            and g.detail.get("type") in ("line", "branch", "fsm")
        ]
        if not located_gaps:
            return []

        # Group by source file
        file_groups: dict[str, list[int]] = {}
        for g in located_gaps:
            f = g.detail["file"]
            file_groups.setdefault(f, []).append(g.detail["line"])

        # Read RTL context around uncovered lines (±5 lines)
        rtl_regions_parts: list[str] = []
        for filepath, lines in list(file_groups.items())[:5]:  # limit files
            lines = sorted(set(lines))
            try:
                src = Path(filepath).read_text(errors="replace").splitlines()
            except (OSError, FileNotFoundError):
                continue

            # Merge nearby lines into regions
            regions: list[tuple[int, int]] = []
            for ln in lines:
                start = max(0, ln - 6)
                end = min(len(src), ln + 5)
                if regions and start <= regions[-1][1] + 2:
                    regions[-1] = (regions[-1][0], end)
                else:
                    regions.append((start, end))

            parts = [f"### File: {filepath}"]
            for start, end in regions[:8]:  # limit regions per file
                parts.append(f"Lines {start + 1}-{end}:")
                for i in range(start, end):
                    marker = ">>>" if (i + 1) in lines else "   "
                    parts.append(f"  {marker} {i + 1}: {src[i]}")
            rtl_regions_parts.append("\n".join(parts))

        if not rtl_regions_parts:
            return []

        rtl_regions = "\n\n".join(rtl_regions_parts)

        # Load protocol flows for operation_flows and register_map
        pf_dict = state.get("protocol_flows", {})
        protocol_flows = ProtocolFlows(**pf_dict) if pf_dict else ProtocolFlows()
        bus_mapping = protocol_flows.bus_field_mapping

        op_flows = [
            {"name": f.name, "steps": f.steps, "precondition": f.precondition,
             "postcondition": f.postcondition}
            for f in protocol_flows.operation_flows
        ]
        reg_map = [
            {"name": r.name, "addr": r.addr,
             "fields": [{"name": f.name, "bits": f.bits} for f in r.fields]}
            for r in protocol_flows.register_map
        ]

        seq_item_fields = state.get("blueprint", {}).get(
            "data_contracts", {},
        ).get("seq_item_fields", [])

        prompt = prompt_text.format(
            module_name=module_name,
            rtl_regions=rtl_regions[:6000],
            operation_flows_json=json.dumps(op_flows, indent=2)[:3000],
            register_map_json=json.dumps(reg_map, indent=2)[:2000],
            bus_field_mapping_json=json.dumps(
                bus_mapping.model_dump() if bus_mapping else None, indent=2,
            ),
            seq_item_fields_json=json.dumps(seq_item_fields, indent=2)[:2000],
        )

        try:
            result = llm.call_structured(prompt, DSLSequenceSet)
        except Exception as e:
            log.warning("[Phase 7] Structural gap sequence generation failed: %s", e)
            return []

        if result is None or not result.sequences:
            return []

        log.info(
            "[Phase 7] Structural analysis: %d files, %d uncovered lines → %d sequences",
            len(file_groups), sum(len(v) for v in file_groups.values()),
            len(result.sequences),
        )

        # Update stored DSL sequences
        dsl_sequences = state.get("dsl_sequences", {})
        dsl_sequences.setdefault("sequences", []).extend(
            [s.model_dump() for s in result.sequences],
        )
        state["dsl_sequences"] = dsl_sequences

        # Codegen with constraint safety
        codegen = DSLCodegen()
        sv_codes = []
        seq_item_code = state.get("components", {}).get("seq_item", "")

        all_fields: set[str] = set()
        exclude_fields: set[str] = set()
        if seq_item_code:
            from haven.utils.field_extractor import parse_seq_item_fields
            parsed = parse_seq_item_fields(seq_item_code)
            all_fields = parsed.all_names
            exclude_fields = set(parsed.nonrand)
        if bus_mapping:
            for attr in ("cyc", "stb", "ack"):
                val = getattr(bus_mapping, attr, None)
                if val:
                    exclude_fields.add(val)

        for seq in result.sequences:
            sv = codegen.generate_single(
                seq, module_name, bus_mapping,
                all_fields=all_fields,
                exclude_fields=exclude_fields,
            )
            sv = _sanitize_sequence(sv, seq_item_code)
            if sv:
                sv_codes.append(sv)

        return sv_codes

    # ── BO template generation ───────────────────────────────

    def _generate_bo_template(
        self,
        distribution_gaps: list[CoverageGap],
        dut_code: str,
        seq_item_code: str,
        rand_fields: dict[str, int],
        state: dict,
    ) -> BOConstraintTemplate | None:
        """Use LLM to generate a plusargs-based BO constraint template.

        Returns None if generation fails or no valid template is produced.
        """
        config = state.get("config", self._config)
        llm = LLMClient.for_planning(config)

        prompt_text = llm.load_prompt("gen_bo_constraints")
        if not prompt_text:
            log.warning("gen_bo_constraints prompt not found — skipping BO template gen.")
            return None

        # Build rand fields summary
        rand_summary_lines = []
        for name, width in rand_fields.items():
            if width == 1:
                rand_summary_lines.append(f"rand logic {name};")
            else:
                rand_summary_lines.append(f"rand logic [{width - 1}:0] {name};")
        rand_summary = "\n".join(rand_summary_lines)

        # Build gap summary (limit context)
        gap_details = []
        for g in distribution_gaps[:30]:
            gap_details.append(str(g.detail))
        gaps_text = "\n".join(f"- {d}" for d in gap_details)

        # DUT summary (first 2000 chars to avoid prompt overflow)
        dut_summary = dut_code[:2000] if dut_code else "(DUT code not available)"

        # Build BO history summary for LLM context
        bo_history = state.get("bo_history", [])
        if bo_history:
            history_lines = []
            for i, h in enumerate(bo_history):
                params_str = ", ".join(f"{k}={v}" for k, v in h.get("best_params", {}).items())
                history_lines.append(
                    f"- Iteration {i + 1}: best={h.get('best_coverage', 0):.1f}%, "
                    f"accumulated={h.get('accumulated_coverage', 0):.1f}%, "
                    f"params=[{params_str}]"
                )
            bo_history_text = "\n".join(history_lines)
        else:
            bo_history_text = "(first iteration — no previous BO data)"

        prompt = prompt_text.format(
            dut_summary=dut_summary,
            rand_fields=rand_summary,
            distribution_gaps=gaps_text,
            bo_history=bo_history_text,
        )

        try:
            result = llm.call_structured(prompt, BOConstraintTemplate)
        except Exception as e:
            log.warning("LLM BO template generation failed: %s", e)
            return None

        # Validate: ≤ 8 params
        if len(result.params) > 8:
            log.info("LLM generated %d params — truncating to 8.", len(result.params))
            result.params = result.params[:8]

        # Validate: all params have valid ranges
        valid_params = [p for p in result.params if p.low < p.high]
        if not valid_params:
            log.warning("No valid BO params after validation — skipping.")
            return None
        result.params = valid_params

        log.info(
            "[Phase 7] LLM generated BO template: %d weight params",
            len(result.params),
        )
        log.info("[Phase 7] BO reasoning: %s", result.reasoning[:200])
        return result

    def _generate_toggle_sweep(self, state: dict) -> str | None:
        """Generate a deterministic sequence that writes toggle-maximizing patterns.

        Iteration 0: constant patterns + walking-1/0 + addr sweep + config sweep.
        Iteration 1+: walking-1/0 only (constants already applied).
        """
        pf = state.get("protocol_flows", {})
        reg_map = pf.get("register_map", [])
        bus_mapping = pf.get("bus_field_mapping")
        if not bus_mapping:
            return None

        iteration = state.get("iteration", 0)
        module_name = state.get("task", {}).get("module_name", "DUT")
        we_field = bus_mapping.get("we", "cfg_we")
        addr_field = bus_mapping.get("awaddr") or bus_mapping.get("addr", "cfg_awaddr_i")
        data_field = bus_mapping.get("wdata") or bus_mapping.get("data", "cfg_wdata_i")
        raddr_field = bus_mapping.get("araddr") or bus_mapping.get("addr", "cfg_araddr_i")

        # Collect register addresses
        addrs = []
        for reg in reg_map:
            parsed = _parse_reg_addr(reg)
            if parsed is not None:
                addrs.append(parsed)
        if not addrs:
            addrs = list(range(0, 0x30, 4))

        seq_name = "seq_toggle_sweep" if iteration == 0 else f"seq_toggle_walk_{iteration}"
        lines = [
            f"// Phase 7 toggle sweep (iter {iteration}) — deterministic patterns",
            f"class {seq_name} extends uvm_sequence #({module_name}_seq_item);",
            f"  `uvm_object_utils({seq_name})",
            f"",
            f"  function new(string name = \"{seq_name}\");",
            f"    super.new(name);",
            f"  endfunction",
            f"",
            f"  task body();",
            f"    {module_name}_seq_item txn;",
        ]

        wstrb_field = bus_mapping.get("wstrb") or bus_mapping.get("sel")

        def _emit_write(addr_hex: str, data_expr: str) -> list[str]:
            """Helper to emit a write transaction."""
            blk = [
                f"    txn = {module_name}_seq_item::type_id::create(\"txn\");",
                f"    start_item(txn);",
                f"    txn.{we_field} = 1'b1;",
                f"    txn.{addr_field} = {addr_hex};",
                f"    txn.{data_field} = {data_expr};",
            ]
            if wstrb_field:
                blk.append(f"    txn.{wstrb_field} = 4'hF;")
            blk.append(f"    finish_item(txn);")
            return blk

        def _emit_read(addr_hex: str) -> list[str]:
            """Helper to emit a read transaction."""
            return [
                f"    txn = {module_name}_seq_item::type_id::create(\"txn\");",
                f"    start_item(txn);",
                f"    txn.{we_field} = 1'b0;",
                f"    txn.{raddr_field} = {addr_hex};",
                f"    finish_item(txn);",
            ]

        # --- Iteration 0: constant patterns ---
        if iteration == 0:
            patterns = [
                "32'h0000_0000", "32'hFFFF_FFFF", "32'h5555_5555", "32'hAAAA_AAAA",
                "32'h0F0F_0F0F", "32'hF0F0_F0F0", "32'h00FF_00FF", "32'hFF00_FF00",
            ]
            for addr in addrs:
                addr_hex = f"32'h{addr:08X}"
                for pat in patterns:
                    lines.extend(_emit_write(addr_hex, pat))
                # Read back after all patterns for this addr
                lines.extend(_emit_read(addr_hex))

        # --- Walking-1 and walking-0 per register (all iterations) ---
        lines.append(f"    // Walking-1 and walking-0 per register")
        for addr in addrs:
            addr_hex = f"32'h{addr:08X}"
            lines.append(f"    for (int i = 0; i < 32; i++) begin")
            # Walking-1: write
            lines.extend(_emit_write(addr_hex, "(32'h1 << i)"))
            # Read-back to drain AXI BVALID / toggle read path
            lines.extend(_emit_read(addr_hex))
            # Walking-0: write
            lines.extend(_emit_write(addr_hex, "~(32'h1 << i)"))
            lines.extend(_emit_read(addr_hex))
            lines.append(f"    end")

        # --- Address bus walking-1 sweep (all iterations) ---
        if addrs:
            addr_base = min(addrs)
            # Determine valid address bits from register map range
            addr_max = max(addrs)
            addr_bits = max(addr_max.bit_length(), 8)  # at least 8 bits
            lines.append(f"    // Address bus walking-1 sweep")
            lines.append(f"    for (int i = 0; i < {addr_bits}; i++) begin")
            addr_expr = f"(32'h{addr_base:08X} | (32'h1 << i))"
            # Write with walking-1 addr
            lines.extend(_emit_write(addr_expr, "32'hA5A5_A5A5"))
            # Read at same addr (DECERR on out-of-range reads is benign)
            lines.extend(_emit_read(addr_expr))
            lines.append(f"    end")

        # --- Iteration 0: high-address-bit toggle ---
        if iteration == 0:
            for hi_addr in [0x100, 0x200, 0x400, 0x800, 0x1000, 0x8000, 0x10000]:
                lines.append(f"    // Toggle upper addr bits: 0x{hi_addr:X}")
                lines.extend(_emit_write(f"32'h{hi_addr:08X}", "32'hDEAD_BEEF"))

        lines.extend([
            f"  endtask",
            f"endclass",
        ])
        return "\n".join(lines)

    def _generate_config_sweep(self, state: dict) -> str | None:
        """Generate deterministic config-bit combination sweep.

        Enumerates all combinations of small config fields (mode, polarity,
        enable, etc.) from the register map. Caps at 32 combinations.
        """
        import itertools
        import random as _rand

        pf = state.get("protocol_flows", {})
        reg_map = pf.get("register_map", [])
        bus_mapping = pf.get("bus_field_mapping")
        if not bus_mapping or not reg_map:
            return None

        module_name = state.get("task", {}).get("module_name", "DUT")
        we_field = bus_mapping.get("we", "cfg_we")
        addr_field = bus_mapping.get("awaddr") or bus_mapping.get("addr", "cfg_awaddr_i")
        data_field = bus_mapping.get("wdata") or bus_mapping.get("data", "cfg_wdata_i")
        raddr_field = bus_mapping.get("araddr") or bus_mapping.get("addr", "cfg_araddr_i")
        wstrb_field = bus_mapping.get("wstrb") or bus_mapping.get("sel")

        # Config field detection patterns
        _CONFIG_NAMES = re.compile(
            r'(?:_mode|pol|pha|_en$|_first|_loop|master|_div|_sel|cpol|cpha|lsb)',
            re.IGNORECASE,
        )
        _EXCLUDE_NAMES = re.compile(
            r'(?:status|flag|ready|valid|data|irq|pending|clear|busy|error|overflow|underflow)',
            re.IGNORECASE,
        )

        # Find config fields across all registers
        config_fields: list[dict] = []  # {reg_addr, bit_lo, bit_hi, name, reg_name}
        for reg in reg_map:
            reg_addr = _parse_reg_addr(reg)
            if reg_addr is None:
                continue
            reg_access = reg.get("access", reg.get("rw", "rw"))
            if "w" not in str(reg_access).lower():
                continue  # read-only register
            fields = reg.get("fields", [])
            for field in fields:
                fname = field.get("name", "")
                faccess = field.get("access", reg_access)
                if "w" not in str(faccess).lower():
                    continue
                bits_str = field.get("bits", field.get("bit_width", ""))
                # Parse bit width
                bit_width = 1
                bit_lo = 0
                if isinstance(bits_str, int):
                    bit_width = bits_str
                elif isinstance(bits_str, str):
                    m = re.match(r'\[?(\d+)(?::(\d+))?\]?', bits_str)
                    if m:
                        hi = int(m.group(1))
                        lo = int(m.group(2)) if m.group(2) else hi
                        bit_width = hi - lo + 1
                        bit_lo = lo

                is_primary = bool(_CONFIG_NAMES.search(fname))
                is_excluded = bool(_EXCLUDE_NAMES.search(fname))
                if is_primary or (not is_excluded and bit_width <= 2):
                    config_fields.append({
                        "reg_addr": reg_addr,
                        "reg_name": reg.get("name", ""),
                        "bit_lo": bit_lo,
                        "bit_width": bit_width,
                        "name": fname,
                    })

        if not config_fields:
            log.debug("[Phase 7] No config fields found for config sweep.")
            return None

        log.info(
            "[Phase 7] Config sweep: %d config fields found: %s",
            len(config_fields),
            [f["name"] for f in config_fields],
        )

        # Generate all combinations (each field: 0..2^width-1)
        field_values = []
        for f in config_fields:
            field_values.append(list(range(min(2 ** f["bit_width"], 4))))  # cap per-field to 4

        combos = list(itertools.product(*field_values))
        if len(combos) > 32:
            _rand.seed(42)  # deterministic sampling
            combos = _rand.sample(combos, 32)

        # Group fields by register address for efficient writes
        reg_field_groups: dict[int, list[int]] = {}  # addr -> [field indices]
        for i, f in enumerate(config_fields):
            reg_field_groups.setdefault(f["reg_addr"], []).append(i)

        # Find a status register (for read-back after config)
        status_addr = None
        for reg in reg_map:
            rname = reg.get("name", "").lower()
            raccess = reg.get("access", "").lower()
            if "r" in raccess and any(kw in rname for kw in ("status", "sr", "stat")):
                sa = _parse_reg_addr(reg)
                if sa is not None:
                    status_addr = sa
                    break

        lines = [
            f"// Phase 7 config mode sweep — {len(combos)} combinations",
            f"class seq_config_sweep extends uvm_sequence #({module_name}_seq_item);",
            f"  `uvm_object_utils(seq_config_sweep)",
            f"",
            f"  function new(string name = \"seq_config_sweep\");",
            f"    super.new(name);",
            f"  endfunction",
            f"",
            f"  task body();",
            f"    {module_name}_seq_item txn;",
        ]

        for combo_idx, combo in enumerate(combos):
            lines.append(f"    // Config combination {combo_idx}: {combo}")
            # Build per-register write values
            reg_vals: dict[int, int] = {}
            for i, val in enumerate(combo):
                f = config_fields[i]
                addr = f["reg_addr"]
                reg_vals.setdefault(addr, 0)
                reg_vals[addr] |= (val << f["bit_lo"])

            # Write config registers
            for addr, val in reg_vals.items():
                addr_hex = f"32'h{addr:08X}"
                val_hex = f"32'h{val:08X}"
                lines.append(f"    txn = {module_name}_seq_item::type_id::create(\"txn\");")
                lines.append(f"    start_item(txn);")
                lines.append(f"    txn.{we_field} = 1'b1;")
                lines.append(f"    txn.{addr_field} = {addr_hex};")
                lines.append(f"    txn.{data_field} = {val_hex};")
                if wstrb_field:
                    lines.append(f"    txn.{wstrb_field} = 4'hF;")
                lines.append(f"    finish_item(txn);")

            # 3x randomize_send to exercise the design under this config
            lines.append(f"    repeat (3) begin")
            lines.append(f"      txn = {module_name}_seq_item::type_id::create(\"txn\");")
            lines.append(f"      start_item(txn);")
            lines.append(f"      assert(txn.randomize());")
            lines.append(f"      finish_item(txn);")
            lines.append(f"    end")

            # Read status register if available
            if status_addr is not None:
                lines.append(f"    txn = {module_name}_seq_item::type_id::create(\"txn\");")
                lines.append(f"    start_item(txn);")
                lines.append(f"    txn.{we_field} = 1'b0;")
                lines.append(f"    txn.{raddr_field} = 32'h{status_addr:08X};")
                lines.append(f"    finish_item(txn);")

        lines.extend([
            f"  endtask",
            f"endclass",
        ])
        return "\n".join(lines)

    def _generate_fifo_stress(self, state: dict) -> str | None:
        """Generate FIFO stress sequence: fill, drain, simultaneous, overflow.

        Detects TX/RX data and status register addresses from register_map.
        Uses fixed-count loops (no while loops) to avoid infinite simulation.
        """
        pf = state.get("protocol_flows", {})
        reg_map = pf.get("register_map", [])
        bus_mapping = pf.get("bus_field_mapping")
        if not bus_mapping or not reg_map:
            return None

        module_name = state.get("task", {}).get("module_name", "DUT")
        we_field = bus_mapping.get("we", "cfg_we")
        addr_field = bus_mapping.get("awaddr") or bus_mapping.get("addr", "cfg_awaddr_i")
        data_field = bus_mapping.get("wdata") or bus_mapping.get("data", "cfg_wdata_i")
        raddr_field = bus_mapping.get("araddr") or bus_mapping.get("addr", "cfg_araddr_i")
        wstrb_field = bus_mapping.get("wstrb") or bus_mapping.get("sel")

        # Find TX data, RX data, and status registers
        tx_addr = rx_addr = sr_addr = None
        for reg in reg_map:
            rname = reg.get("name", "").lower()
            addr = _parse_reg_addr(reg)
            if addr is None:
                continue
            if any(kw in rname for kw in ("dtr", "tx_data", "txdata", "tx_reg", "txdr")):
                tx_addr = addr
            elif any(kw in rname for kw in ("drr", "rx_data", "rxdata", "rx_reg", "rxdr")):
                rx_addr = addr
            elif any(kw in rname for kw in ("sr", "status", "stat")):
                sr_addr = addr

        if tx_addr is None and rx_addr is None:
            log.debug("[Phase 7] No TX/RX data registers found for FIFO stress.")
            return None

        lines = [
            f"// Phase 7 FIFO stress — fill/drain/overflow patterns",
            f"class seq_fifo_stress extends uvm_sequence #({module_name}_seq_item);",
            f"  `uvm_object_utils(seq_fifo_stress)",
            f"",
            f"  function new(string name = \"seq_fifo_stress\");",
            f"    super.new(name);",
            f"  endfunction",
            f"",
            f"  task body();",
            f"    {module_name}_seq_item txn;",
        ]

        def _emit_write(addr_val: int, data_expr: str) -> list[str]:
            blk = [
                f"    txn = {module_name}_seq_item::type_id::create(\"txn\");",
                f"    start_item(txn);",
                f"    txn.{we_field} = 1'b1;",
                f"    txn.{addr_field} = 32'h{addr_val:08X};",
                f"    txn.{data_field} = {data_expr};",
            ]
            if wstrb_field:
                blk.append(f"    txn.{wstrb_field} = 4'hF;")
            blk.append(f"    finish_item(txn);")
            return blk

        def _emit_read(addr_val: int) -> list[str]:
            return [
                f"    txn = {module_name}_seq_item::type_id::create(\"txn\");",
                f"    start_item(txn);",
                f"    txn.{we_field} = 1'b0;",
                f"    txn.{raddr_field} = 32'h{addr_val:08X};",
                f"    finish_item(txn);",
            ]

        # Phase 1: Fill TX FIFO (32 writes)
        if tx_addr is not None:
            lines.append(f"    // Fill TX FIFO (32 entries)")
            lines.append(f"    for (int i = 0; i < 32; i++) begin")
            lines.extend([f"  {l}" for l in _emit_write(tx_addr, "(32'hA5 + i)")])
            lines.append(f"    end")

            # Check status after fill
            if sr_addr is not None:
                lines.append(f"    // Read status after fill")
                lines.extend(_emit_read(sr_addr))

            # Overflow: 1 extra write when TX_FULL
            lines.append(f"    // Overflow: extra write when FIFO full")
            lines.extend(_emit_write(tx_addr, "32'hDEAD_BEEF"))

        # Phase 2: Drain RX FIFO (32 reads)
        if rx_addr is not None:
            lines.append(f"    // Drain RX FIFO (32 reads)")
            lines.append(f"    for (int i = 0; i < 32; i++) begin")
            lines.extend([f"  {l}" for l in _emit_read(rx_addr)])
            lines.append(f"    end")

            if sr_addr is not None:
                lines.append(f"    // Read status after drain")
                lines.extend(_emit_read(sr_addr))

        # Phase 3: Simultaneous push+pop (alternating write→read)
        if tx_addr is not None and rx_addr is not None:
            lines.append(f"    // Simultaneous push+pop (16 cycles)")
            lines.append(f"    for (int i = 0; i < 16; i++) begin")
            lines.extend([f"  {l}" for l in _emit_write(tx_addr, "(32'hB0 + i)")])
            lines.extend([f"  {l}" for l in _emit_read(rx_addr)])
            lines.append(f"    end")

        lines.extend([
            f"  endtask",
            f"endclass",
        ])
        return "\n".join(lines)

    @staticmethod
    def _is_distribution_gap(gap: dict) -> bool:
        """Heuristic: distribution gaps are toggle or low-hit-rate functional bins."""
        gap_type = gap.get("type", "")
        return gap_type in ("toggle", "cond")

    @staticmethod
    def _is_behavioral_gap(gap: dict) -> bool:
        """Heuristic: behavioral gaps are zero-hit line/branch/fsm gaps."""
        gap_type = gap.get("type", "")
        hit_rate = gap.get("hit_rate", 0)
        return gap_type in ("line", "branch", "fsm") and hit_rate == 0


def _apply_best_constraint(seq_item_code: str, best_constraint_code: str) -> str:
    """Apply the BO-optimal constraint as a hardcoded block in seq_item.

    Removes any BO markers/plusargs and inserts a clean constraint with
    literal weight values (no plusargs needed — this is for Phase 6 re-sim).
    """
    # Remove BO blocks (declarations, plusargs init, old constraint)
    code = _remove_bo_blocks(seq_item_code)

    # Remove any existing bo_coverage_targets constraint
    code = _remove_constraint_by_name(code, "bo_coverage_targets")

    # Insert the hardcoded constraint before endclass
    constraint_block = f"\n  {best_constraint_code}\n"
    code = re.sub(r'(\n\s*endclass)', constraint_block + r'\1', code, count=1)

    return code
