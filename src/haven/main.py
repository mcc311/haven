"""HAVEN entry point — CLI and orchestration."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

from haven.utils.llm_client import reset_token_tracker
from haven.utils.output_manager import OutputManager

log = logging.getLogger("haven")

# Default global config path (project root)
_DEFAULT_GLOBAL_CONFIG = Path("haven.json")

# Stage 1 = Phase 0-5 (gen + compile-check), Stage 2 = Phase 6-7
_STAGE1_END = 5
_STAGE2_END = 7


def cli() -> None:
    """Parse CLI arguments and dispatch."""
    load_dotenv()  # Load .env (OPENAI_API_KEY, etc.)

    parser = argparse.ArgumentParser(
        prog="haven",
        description="HAVEN — Hybrid Automated Verification ENgine",
        epilog="Examples:\n"
               "  haven hdl/alu                      # Stage 1 (Phase 0-5)\n"
               "  haven hdl/alu --until 0            # Phase 0 only (config)\n"
               "  haven hdl/alu --until 4            # Phase 0-4 (skip compile-check)\n"
               "  haven hdl/alu --until 7            # Full pipeline (needs VCS)\n",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "designs", nargs="+", type=Path,
        help="Design directories (e.g., hdl/aes hdl/spi)",
    )
    parser.add_argument(
        "--until", type=int, default=None,
        help="Stop after this phase (0-7). Default: 5 (Stage 1 + compile-check).",
    )
    parser.add_argument(
        "--config", "-c", type=Path, default=None,
        help="Global config file (default: haven.json)",
    )
    parser.add_argument(
        "--output-dir", "-o", type=Path, default=Path("output"),
        help="Output directory (default: output/)",
    )
    parser.add_argument(
        "--ablation", choices=["A", "NP"], default=None,
        help=(
            "Ablation config: A=w/o Template (all 12 components to LLM), "
            "NP=w/o Planning (skip Phase 1-2). Default: full pipeline."
        ),
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true",
        help="Enable DEBUG logging.",
    )

    args = parser.parse_args()

    _setup_logging(args.verbose)
    haven_run(args)


def _setup_logging(verbose: bool) -> None:
    """Configure logging."""
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    for noisy in ("httpcore", "httpx", "openai", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


# ── Config loading ────────────────────────────────────────────


def _load_global_config(config_path: Path | None) -> dict:
    """Load global haven.json config."""
    path = config_path or _DEFAULT_GLOBAL_CONFIG
    if path.exists():
        with path.open() as f:
            log.info("Loaded global config: %s", path)
            return json.load(f)
    if config_path is not None:
        log.error("Config file not found: %s", config_path)
        sys.exit(1)
    log.warning("No haven.json found — using defaults.")
    return {}


def _save_token_summary(om: OutputManager, tracker) -> None:
    """Save token usage summary to IR and status.json."""
    summary = tracker.summary()
    total = summary["total"]
    if total["calls"] > 0:
        om.save_ir_json("metrics", "token_usage", summary)
        log.info(
            "Token usage: %d calls, %d prompt + %d completion = %d total tokens",
            total["calls"], total["prompt_tokens"],
            total["completion_tokens"], total["total_tokens"],
        )


def _load_design_override(design_root: Path) -> dict | None:
    """Load per-design haven.json override (optional)."""
    override_path = design_root / "haven.json"
    if override_path.exists():
        with override_path.open() as f:
            log.info("Loaded design override: %s", override_path)
            return json.load(f)
    return None


def _build_task_config(
    global_config: dict,
    design_root: Path,
    output_dir: Path,
) -> tuple[dict, OutputManager]:
    """Run Phase 0 and build a complete task config for a design.

    Returns (full_config, output_manager).
    """
    from haven.phases.config_generator import ConfigGenerator

    design_root = Path(design_root).resolve()
    override = _load_design_override(design_root)

    # Phase 0: auto-generate task config via LLM
    log.info("[Phase 0/7] Auto-generating config from spec (RTL scanned for file list only)...")
    from haven.utils.llm_client import get_token_tracker
    get_token_tracker().set_phase(0)
    gen = ConfigGenerator(config=global_config)
    task_config = gen.run(design_root, override=override)
    module_name = task_config["module_name"]

    # Create output manager
    om = OutputManager(output_dir, module_name)
    om.update_status(0, "running")

    # Save Phase 0 output
    om.save_config(task_config)
    om.update_status(0, "completed")

    # Ablation A (w/o Template): only changes component routing in Phase 3
    # (handled by TestbenchGenerator). Ref model, BO, VC Formal stay enabled.
    # Ablation NP (w/o Planning): skips Phase 1-2 (handled by graph builder).

    # Assemble full config: global settings + task
    full_config = global_config.copy()
    full_config["task"] = task_config
    full_config["output_dir"] = str(output_dir)

    clock_port = task_config.get("clock", {}).get("port", "?")
    reset_name = task_config.get("reset", {}).get("name", "?")
    reset_level = task_config.get("reset", {}).get("level", "?")
    log.info("[Phase 0/7] Config: module=%s, clock=%s, reset=%s (%s). Next: spec processing.",
             module_name, clock_port, reset_name, reset_level)
    return full_config, om


# ── Unified run ───────────────────────────────────────────────


def haven_run(args: argparse.Namespace) -> None:
    """Unified entry point for all pipeline runs."""
    global_config = _load_global_config(args.config)
    until_phase = args.until

    # Inject ablation config
    ablation = getattr(args, "ablation", None)
    if ablation:
        global_config["ablation"] = ablation
        log.info("Ablation config: %s", ablation)

    # Default: Stage 1 (Phase 0-5)
    if until_phase is None:
        until_phase = _STAGE1_END

    for design_path in args.designs:
        if not design_path.exists():
            log.error("Design directory not found: %s", design_path)
            sys.exit(1)

    for i, design_path in enumerate(args.designs):
        log.info("=" * 60)
        log.info("Design %d/%d: %s", i + 1, len(args.designs), design_path)
        log.info("=" * 60)

        t_start = time.monotonic()
        tracker = reset_token_tracker()
        full_config, om = _build_task_config(global_config, design_path, args.output_dir)

        if until_phase <= 0:
            log.info("Stopped after Phase 0 (--until 0). Config -> %s", om.run_dir)
            continue

        if until_phase <= _STAGE1_END:
            # Stage 1 only (Phase 1-5)
            _run_generation_graph(full_config, om, until_phase)
        else:
            # Full pipeline: Stage 1 (Phase 1-5) then Stage 2 (Phase 6-7)
            stage1_ok = _run_generation_graph(full_config, om, _STAGE1_END)
            if stage1_ok:
                _run_stage2_graph(full_config, om, until_phase)
            else:
                log.warning("Skipping Stage 2 for %s — Stage 1 compile failed.",
                            full_config["task"].get("module_name", "DUT"))

        # Save metrics: token usage + wall-clock time
        wall_seconds = round(time.monotonic() - t_start, 1)
        _save_token_summary(om, tracker)
        om.save_ir_json("metrics", "timing", {"wall_clock_seconds": wall_seconds})
        log.info("Wall-clock time: %.1f seconds", wall_seconds)

    log.info("All tasks complete.")


def _run_generation_graph(
    config: dict,
    om: OutputManager,
    until_phase: int,
) -> bool:
    """Run the Stage 1 LangGraph generation pipeline.

    Returns True if Stage 1 completed successfully (compile passed),
    False if Phase 5 compile-check failed.
    """
    from haven.graph.task_graph import build_generation_graph

    task = config["task"]
    module = task.get("module_name", "DUT")

    initial_state = {
        "config": config,
        "task": task,
        "output_manager": om,
    }

    ablation = config.get("ablation")
    graph = build_generation_graph(
        start_phase=1, until_phase=until_phase, ablation=ablation,
    )
    result = graph.invoke(initial_state)

    components = result.get("components", {})
    sequences = result.get("sequences", [])

    if components:
        om.save_final(module, components, sequences,
                      bfm_components=result.get("bfm_components"))
        log.info(
            "Task %s: generated %d components + %d sequences -> %s",
            module, len(components), len(sequences), om.run_dir,
        )

    # Check Phase 5 compile result (only relevant when until_phase >= 5)
    compile_passed = result.get("compile_passed", True)
    if until_phase >= 5 and not compile_passed:
        log.error("Task %s: Phase 5 compile-check FAILED — skipping Stage 2.", module)
        om.update_status(5, "failed")
        return False
    return True


def _run_stage2_graph(
    config: dict,
    om: OutputManager,
    until_phase: int,
) -> None:
    """Run the Stage 2 LangGraph pipeline (Phase 6-7).

    Requires Stage 1 output (components + sequences) in ``om.final_dir``.
    """
    from haven.graph.task_graph import build_stage2_graph

    task = config["task"]
    module = task.get("module_name", "DUT")

    initial_state: dict = {
        "config": config,
        "task": task,
        "output_manager": om,
    }

    # Load Stage 1 output from final/
    initial_state["components"] = _load_components_from_final(om.final_dir, module)
    initial_state["sequences"] = _load_sequences_from_final(om.final_dir)

    # Load blueprint and structured_spec from IR (needed by Phase 7)
    initial_state = _load_state_from_ir(initial_state, om.ir_dir, start_phase=6)

    if not initial_state.get("components"):
        log.error("[Stage 2] No components found — cannot run simulation.")
        return

    log.info(
        "[Stage 2] Starting with %d components + %d sequences",
        len(initial_state.get("components", {})),
        len(initial_state.get("sequences", [])),
    )

    graph = build_stage2_graph()
    result = graph.invoke(initial_state)

    # Use best-of-all snapshot if it exists and is better than final
    total_cov = result.get("coverage_info", {}).get("total_coverage", 0.0)
    best_cov = result.get("best_total_coverage", 0.0)

    if best_cov > total_cov and result.get("best_components"):
        log.info(
            "[Stage 2] Restoring best snapshot: %.1f%% (final iteration was %.1f%%)",
            best_cov, total_cov,
        )
        components = result["best_components"]
        sequences = result["best_sequences"]
        cov = result.get("best_coverage_info", {}).get("summary", {})
        total_cov = best_cov
    else:
        components = result.get("components", {})
        sequences = result.get("sequences", [])
        cov = result.get("coverage_info", {}).get("summary", {})

    if components:
        om.save_final(module, components, sequences,
                      bfm_components=result.get("bfm_components"))

    log.info(
        "Task %s Stage 2 complete — coverage: %.1f%% %s, iterations: %d -> %s",
        module, total_cov, cov, result.get("iteration", 0), om.run_dir,
    )

    # Cross-run best-snapshot tracking
    design_root = Path(config.get("task", {}).get("root", ""))
    if design_root.is_dir():
        best = OutputManager.load_best_record(design_root)
        if best is None or total_cov > best["coverage"]:
            OutputManager.save_best_record(
                design_root, total_cov, cov, str(om.run_dir),
            )
        elif total_cov < best["coverage"] - 5.0:
            log.warning(
                "Coverage regression: %.1f%% vs historical best %.1f%% (%s). "
                "Consider: uv run haven --from %s --until 7",
                total_cov, best["coverage"], best["output_dir"],
                best["output_dir"],
            )


def _load_components_from_final(final_dir: Path, module_name: str) -> dict[str, str]:
    """Load UVM components from final/ directory."""
    components: dict[str, str] = {}
    prefix = f"{module_name}_"

    for f in final_dir.glob("*.sv"):
        name = f.stem
        if name.startswith(prefix):
            comp_type = name[len(prefix):]
            components[comp_type] = f.read_text()

    # Also load filelist
    for f in final_dir.glob("*.f"):
        name = f.stem
        if name.startswith(prefix):
            comp_type = name[len(prefix):]
            components[comp_type] = f.read_text()

    return components


def _load_sequences_from_final(final_dir: Path) -> list[str]:
    """Load sequence files from final/ directory (1-indexed)."""
    sequences: list[str] = []
    seq_files = sorted(final_dir.glob("sequence_*.sv"))
    for f in seq_files:
        sequences.append(f.read_text())
    return sequences


def _load_state_from_ir(
    state: dict,
    ir_dir: Path,
    start_phase: int,
) -> dict:
    """Load previous IR artifacts into graph state for resume."""
    task = state["task"]
    root = Path(task["root"])

    spec_path = root / task["spec"]
    if spec_path.exists():
        state["raw_spec"] = spec_path.read_text()

    state["iteration"] = 0
    state["bo_history"] = []
    state["excluded_lines"] = []
    state["coverage_progression"] = []

    if start_phase >= 2:
        p1 = ir_dir / "phase1_structured_spec.json"
        if p1.exists():
            state["structured_spec"] = json.loads(p1.read_text())

    if start_phase >= 3:
        # Prefer Phase 2B blueprint (has reactive mode + bfm_configs) over Phase 2
        p2b_bp = ir_dir / "phase2b_blueprint.json"
        p2 = ir_dir / "phase2_blueprint.json"
        bp_path = p2b_bp if p2b_bp.exists() else p2
        if bp_path.exists():
            from haven.phases.testbench_generator import filter_infra_signals, ensure_ref_model_fields
            bp = json.loads(bp_path.read_text())
            state["blueprint"] = ensure_ref_model_fields(filter_infra_signals(bp))

    # Load protocol flows (Phase 2B) and DSL sequences (Phase 4B) for Stage 2
    p2b = ir_dir / "phase2b_protocol_flows.json"
    if p2b.exists():
        state["protocol_flows"] = json.loads(p2b.read_text())

    p4b = ir_dir / "phase4b_dsl_sequences.json"
    if p4b.exists():
        state["dsl_sequences"] = json.loads(p4b.read_text())

    # Only load components/sequences from IR if not already populated
    # (e.g. Stage 2 loads from final/ which takes priority)
    if not state.get("components"):
        if start_phase >= 4:
            p3_dir = ir_dir / "phase3_components"
            if p3_dir.exists():
                components = {}
                for f in p3_dir.glob("*.sv"):
                    components[f.stem] = f.read_text()
                state["components"] = components

        if start_phase >= 5:
            # Also load deferred components (test, pkg, filelist) from Phase 4
            p4_deferred = ir_dir / "phase4_deferred"
            if p4_deferred and p4_deferred.exists():
                components = state.get("components", {})
                for f in p4_deferred.glob("*.sv"):
                    components[f.stem] = f.read_text()
                state["components"] = components

    # Re-render BFM components from blueprint bfm_configs (deterministic)
    bp_bfm = state.get("blueprint", {}).get("bfm_configs", [])
    if bp_bfm and not state.get("bfm_components"):
        from haven.dsl.schema import BFMConfig
        from haven.utils.bfm_renderer import BFMRenderer
        bfm_configs = [BFMConfig(**c) for c in bp_bfm]
        state["bfm_components"] = BFMRenderer().render_all(bfm_configs)

    if not state.get("sequences"):
        if start_phase >= 5:
            p4_dir = ir_dir / "phase4_sequences"
            if p4_dir.exists():
                sequences = []
                for f in sorted(p4_dir.glob("sequence_*.sv")):
                    sequences.append(f.read_text())
                state["sequences"] = sequences

    if start_phase >= 6:
        # Load Phase 5 compile-check results (components may have been fixed)
        p5_dir = ir_dir / "phase5_compile_check"
        if p5_dir and p5_dir.exists():
            p5_result = ir_dir / "phase5_compile_check_result.json"
            if p5_result.exists():
                state["compile_passed"] = json.loads(p5_result.read_text()).get("compile_passed", False)

    return state
