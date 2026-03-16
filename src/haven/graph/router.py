"""Conditional edge routers for the HAVEN pipeline."""

from __future__ import annotations

import logging
from typing import Literal

from haven.graph.state import HAVENState

log = logging.getLogger(__name__)


def simulation_gate(state: HAVENState) -> Literal["improve", "done"]:
    """Gate after Phase 6: only proceed to Phase 7 if simulation passed.

    Returns
    -------
    "improve"
        Compile + simulation succeeded, coverage data available → Phase 7.
    "done"
        Phase 6 failed (compile or sim) → stop pipeline.
        If a best snapshot exists, _run_stage2_graph will restore it.
    """
    if not state.get("simulation_passed", False):
        best = state.get("best_total_coverage", 0.0)
        if best > 0:
            log.warning(
                "[Phase 6] Simulation did not pass this iteration — "
                "will use best snapshot (%.1f%%).", best,
            )
        else:
            log.warning("[Phase 6] Simulation did not pass — skipping Phase 7.")
        return "done"
    if not state.get("coverage_info"):
        log.warning("[Phase 6] No coverage data — skipping Phase 7.")
        return "done"
    return "improve"


def coverage_router_v2(state: HAVENState) -> Literal["done", "retry"]:
    """Route after Phase 7 (coverage improvement).

    Returns
    -------
    "done"
        Coverage target met, max iterations reached, or simulation failed.
    "retry"
        Re-run simulation with updated sequences/constraints.
    """
    config = state["config"]
    cov_threshold = config.get("simulation", {}).get("cov_threshold", 100.0)
    max_iter = config.get("simulation", {}).get("cov_retry_limit", 5)
    iteration = state.get("iteration", 0)

    # If simulation never passed, stop — no point retrying coverage
    if not state.get("simulation_passed", False):
        log.warning("Simulation did not pass — stopping coverage loop.")
        return "done"

    if state.get("coverage_met", False):
        log.info("Coverage target %.1f%% met — done.", cov_threshold)
        return "done"

    if iteration >= max_iter:
        log.warning("Max coverage iterations (%d) reached — stopping.", max_iter)
        return "done"

    # Early stop: no meaningful coverage improvement since last iteration
    prev_cov = state.get("_prev_iteration_coverage", 0.0)
    curr_cov = state.get("best_total_coverage", 0.0)
    if iteration >= 1 and curr_cov > 0 and (curr_cov - prev_cov) < 0.1:
        log.info(
            "Coverage stalled (%.1f%% → %.1f%%, delta < 0.1pp) — stopping early.",
            prev_cov, curr_cov,
        )
        return "done"

    log.info("Coverage not met (iteration %d/%d) — retry with new tests.", iteration, max_iter)
    return "retry"
