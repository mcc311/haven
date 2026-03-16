"""LangGraph task graph definition for the HAVEN pipeline."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from langgraph.graph import END, StateGraph

from haven.eda.vcs_utils import (
    vcs_compile, vcs_simulate, vcs_syntax_check, extract_sim_errors,
    parse_scoreboard_results, detect_sim_timeout,
)
from haven.eda.urg_utils import run_urg, parse_urg_output
from haven.graph.router import coverage_router_v2, simulation_gate
from haven.graph.state import HAVENState
from haven.phases.arch_planner import ArchPlanner
from haven.phases.coverage_improver import CoverageImprover
from haven.phases.dsl_generator import DSLGenerator
from haven.phases.protocol_flow_extractor import ProtocolFlowExtractor
from haven.phases.spec_processor import SpecProcessor
from haven.dsl.codegen import DSLCodegen, dsl_filter_stats
from haven.phases.testbench_generator import (
    TestbenchGenerator,
    filter_infra_signals, ensure_ref_model_fields, is_infra_signal,
)
from haven.utils.llm_client import LLMClient, get_token_tracker
from haven.utils.sv_fixups import (
    apply_post_generation_fixups,
    qualify_bare_enums,
)
from haven.graph.bfm_utils import (
    derive_bfm_configs, drop_conflicting_bfms, fill_empty_bfm_signals,
    fill_missing_bfm_signals,
    auto_select_bus_clock, inject_reactive_agents,
)
from haven.graph.compile_utils import (
    build_protected_set, compile_check_seq_item, fix_component,
    broadcast_sequence_fix, parse_error_components, resync_sequences,
    write_check_files, write_check_filelist,
)
from haven.graph.simulation_repair import (
    clean_vcs_artifacts, scoreboard_repair, smoke_test_regen,
    run_smoke_test, try_regenerate_sequences,
)
from haven.graph.rendering import render_templates, rerender_deferred_templates
from haven.graph.rtl_utils import validate_blueprint_ports

log = logging.getLogger(__name__)


def _om(state: HAVENState):
    """Get OutputManager from state (may be None)."""
    return state.get("output_manager")


def _fix_constraint_syntax(sequences: list[str]) -> list[str]:
    """Fix VCS constraint syntax: ensure trailing ';' before '}' in randomize-with.

    VCS requires ``randomize() with { expr; }`` not ``randomize() with { expr }``.
    Missing trailing semicolon causes ``Error-[SE] Syntax error``.
    """
    fixed = []
    for seq_code in sequences:
        out_lines = []
        for line in seq_code.splitlines(keepends=True):
            if "randomize()" in line and "with" in line:
                idx = line.rfind("}")
                if idx > 0:
                    before = line[:idx].rstrip()
                    if before and before[-1] != ";":
                        line = before + "; " + line[idx:]
            out_lines.append(line)
        fixed.append("".join(out_lines))
    return fixed


# ── Node functions ────────────────────────────────────────────


def node_init(state: HAVENState) -> HAVENState:
    """Load raw spec into state.  DUT is not read until Phase 5."""
    task = state["task"]
    root = Path(task["root"])

    spec_path = root / task["spec"]
    state["raw_spec"] = spec_path.read_text()
    state["iteration"] = 0
    state["bo_history"] = []
    state["excluded_lines"] = []
    state["coverage_progression"] = []

    om = _om(state)
    if om:
        om.save_ir_text("phase0_init", "raw_spec", state["raw_spec"], ext=".md")

    log.info("Initialized task for module %s (spec=%s)", task["module_name"], spec_path)
    return state


def _status(state: HAVENState, phase: int, status: str, **extra) -> None:
    """Update status.json if OutputManager is available."""
    om = _om(state)
    if om:
        om.update_status(phase, status, **extra)


def node_spec_process(state: HAVENState) -> HAVENState:
    """Phase 1: SPEC processing (LLM only — spec-driven)."""
    log.info("[Phase 1/7] Extracting structured spec from raw specification...")
    _status(state, 1, "running")
    get_token_tracker().set_phase(1)
    processor = SpecProcessor(config=state["config"])
    state["structured_spec"] = processor.run(state["raw_spec"], state["config"])

    om = _om(state)
    if om:
        om.save_ir_json("phase1", "structured_spec", state["structured_spec"])

    fp_count = len(state["structured_spec"].get("function_points", []))
    io_count = len(state["structured_spec"].get("io_specification", {}).get("ports", []))
    log.info("[Phase 1/7] Done — %d ports, %d function points. Next: architecture planning.",
             io_count, fp_count)
    _status(state, 1, "completed")
    return state


def node_arch_plan(state: HAVENState) -> HAVENState:
    """Phase 2: Architecture planning (LLM only — spec-driven)."""
    log.info("[Phase 2/7] Planning UVM architecture from structured spec...")
    _status(state, 2, "running")
    get_token_tracker().set_phase(2)
    planner = ArchPlanner(config=state["config"])
    ref_model_config = state["task"].get("ref_model", {})

    state["blueprint"] = planner.run(state["structured_spec"], ref_model_config, state["config"])
    state["blueprint"] = filter_infra_signals(state["blueprint"])
    state["blueprint"] = ensure_ref_model_fields(state["blueprint"])

    # Cross-check blueprint IO against actual RTL ports (ground truth)
    validate_blueprint_ports(state)

    om = _om(state)
    if om:
        om.save_ir_json("phase2", "blueprint", state["blueprint"])

    log.info("[Phase 2/7] Done — UVM blueprint generated. Next: protocol flow extraction.")
    _status(state, 2, "completed")
    return state


def _parse_spec_port_table(raw_spec: str) -> list[dict]:
    """Parse IO port table from raw spec markdown (heuristic, no LLM).

    Looks for markdown tables with columns like Port Name, Direction, Width.
    Returns a list of port dicts compatible with blueprint io_specification.ports.
    """
    ports: list[dict] = []
    # Find lines that look like markdown table rows with port info
    for m in re.finditer(
        r"^\|\s*(\w+)\s*\|\s*(input|output|inout)\s*\|\s*(\d+)\s*\|",
        raw_spec, re.MULTILINE | re.IGNORECASE,
    ):
        ports.append({
            "name": m.group(1),
            "direction": m.group(2).lower(),
            "width": int(m.group(3)),
        })
    return ports


def node_bypass_planning(state: HAVENState) -> HAVENState:
    """Ablation NP: skip Phase 1-2 planning, construct minimal spec + blueprint.

    Uses simple heuristics (no LLM) to extract IO from the raw spec's markdown
    port table.  Produces a minimal structured_spec and blueprint so Phase 3+
    can still run, but without the rich planning context that Phase 1-2 provide.
    """
    log.info("[Ablation NP] Bypassing Phase 1-2 (no planning)...")
    _status(state, 1, "completed", note="ablation_NP_bypassed")
    _status(state, 2, "completed", note="ablation_NP_bypassed")

    task = state["task"]
    raw_spec = state.get("raw_spec", "")
    module_name = task.get("module_name", "DUT")
    clock_cfg = task.get("clock", {"port": "clk", "period_ns": 10})
    reset_cfg = task.get("reset", {"name": "rst_n", "level": "low"})
    ref_model = task.get("ref_model", {})

    # Heuristic IO extraction from spec markdown
    ports = _parse_spec_port_table(raw_spec)
    clock_port = clock_cfg.get("port", "clk")
    reset_name = reset_cfg.get("name", "rst_n")

    # Split into inputs/outputs (template engine expects this format)
    inputs = [p for p in ports if p["direction"] == "input"]
    outputs = [p for p in ports if p["direction"] == "output"]

    # Build seq_item_fields from non-clk/rst ports
    seq_item_fields = []
    for p in ports:
        if is_infra_signal(p["name"], clock_port, reset_name):
            continue
        seq_item_fields.append({
            "name": p["name"],
            "type": "logic",
            "width": p["width"],
            "direction": p["direction"],
            "is_rand": p["direction"] == "input",
            "constraints": [],
        })

    # Extract protocol section verbatim (reuse SpecProcessor helper)
    protocol_raw = SpecProcessor._extract_protocol_section(raw_spec)

    io_spec = {"ports": ports, "inputs": inputs, "outputs": outputs}

    # Minimal structured_spec — no function points, no circuit behavior
    state["structured_spec"] = {
        "module_name": module_name,
        "io_specification": io_spec,
        "function_points": [],
        "circuit_behavior": {},
        "protocol": {},
        "protocol_raw": protocol_raw,
        "reset": reset_cfg,
        "clock": clock_cfg,
    }

    # Minimal blueprint — no component_tasks, no detailed topology
    state["blueprint"] = {
        "module_name": module_name,
        "clock": clock_cfg,
        "reset": reset_cfg,
        "ref_model": ref_model,
        "io_specification": io_spec,
        "data_contracts": {"seq_item_fields": seq_item_fields},
        "component_tasks": {},
        "generation_order": [
            "interface", "seq_item", "sequencer", "driver", "monitor",
            "agent", "subscriber", "scoreboard", "env", "test", "pkg",
            "top", "filelist",
        ],
    }
    state["blueprint"] = ensure_ref_model_fields(state["blueprint"])

    om = _om(state)
    if om:
        om.save_ir_json("phase1", "structured_spec", state["structured_spec"])
        om.save_ir_json("phase2", "blueprint", state["blueprint"])

    log.info(
        "[Ablation NP] Bypass done — %d ports extracted, %d seq_item fields.",
        len(ports), len(seq_item_fields),
    )
    return state


def node_testbench_gen(state: HAVENState) -> HAVENState:
    """Phase 3: Testbench generation (Template + LLM)."""
    log.info("[Phase 3/7] Generating UVM components (templates + LLM for seq_item)...")
    _status(state, 3, "running")
    get_token_tracker().set_phase(3)

    # Inject haven.json top-level config into blueprint for template rendering
    task = state["task"]
    for key in ("static_signals", "extra_resets"):
        if key in task:
            state["blueprint"][key] = task[key]

    # Apply BFM parameter overrides from haven.json (e.g., clock_domain)
    bfm_overrides = task.get("bfm_overrides", {})
    if bfm_overrides and state["blueprint"].get("bfm_configs"):
        for bfm in state["blueprint"]["bfm_configs"]:
            proto = bfm.get("protocol", "")
            if proto in bfm_overrides:
                bfm.setdefault("params", {}).update(bfm_overrides[proto].get("params", {}))
                if "signals" in bfm_overrides[proto]:
                    bfm["signals"] = bfm_overrides[proto]["signals"]

    generator = TestbenchGenerator(config=state["config"])

    state["components"] = generator.run(
        state["blueprint"],
        state["structured_spec"],
        protocol_flows=state.get("protocol_flows"),
        defer_subscriber=True,
    )
    # Stash generator for Phase 4 to generate subscriber in parallel
    state["_testbench_generator"] = generator

    # Apply all post-generation fixups via consolidated dispatcher
    pf = state.get("protocol_flows", {})
    lb_conns = pf.get("loopback_connections", [])
    lb_targets = {c["to_signal"] for c in lb_conns} if lb_conns else None
    task = state["task"]

    state["components"] = apply_post_generation_fixups(
        state["components"],
        seq_item_code=state["components"].get("seq_item", ""),
        seq_item_fields=state["blueprint"].get("data_contracts", {}).get("seq_item_fields", []),
        loopback_targets=lb_targets,
        rtl_files=task.get("rtl_files", []),
        module_name=task.get("module_name", "DUT"),
        clock_port=state["blueprint"].get("clock", {}).get("port", "clk"),
        reset_name=state["blueprint"].get("reset", {}).get("name", "rst_n"),
    )

    om = _om(state)
    if om:
        om.save_components("phase3_components", state["components"])

    log.info("[Phase 3/7] Done — %d components (subscriber deferred). Next: sequences + subscriber in parallel.",
             len(state["components"]))
    _status(state, 3, "completed")
    return state


def node_protocol_flow(state: HAVENState) -> HAVENState:
    """Phase 2B: Protocol flow extraction (runs after Phase 1, parallel to Phase 2A).

    Extracts register map, bus field mapping, operation flows, and FSM walk
    targets from the structured spec.  Output feeds DSL sequence generation.
    """
    log.info("[Phase 2B] Extracting register map, bus mapping, and operation flows...")
    get_token_tracker().set_phase("2B")
    module_name = state["task"].get("module_name", "DUT")
    config = state["config"]

    # Collect RTL port names for BFM signal validation
    rtl_port_names: set[str] | None = None
    blueprint = state.get("blueprint", {})
    io_spec = blueprint.get("io_specification", {})
    bp_ports = io_spec.get("inputs", []) + io_spec.get("outputs", [])
    if bp_ports:
        rtl_port_names = {p["name"] for p in bp_ports}

    extractor = ProtocolFlowExtractor(config=config)
    protocol_flows = extractor.run(
        state["structured_spec"], module_name, rtl_port_names=rtl_port_names,
    )

    om = _om(state)

    # Auto-detect bus clock: if Wishbone bus signals share a prefix (e.g. "wb_")
    # and a matching clock input exists, use it as the primary clock so that
    # the driver/monitor template operates in the correct clock domain.
    auto_select_bus_clock(state, protocol_flows)

    # Inject bfm_configs from Phase 0 / haven.json into protocol_flows
    task = state["task"]
    json_bfm_cfgs = task.get("bfm_configs", [])
    if json_bfm_cfgs:
        from haven.dsl.schema import BFMConfig
        _KNOWN_PROTOCOLS = set(BFMConfig.model_fields["protocol"].annotation.__args__)
        existing_protos = {b.protocol for b in protocol_flows.bfm_configs}
        for raw in json_bfm_cfgs:
            proto = raw.get("protocol", "") if isinstance(raw, dict) else getattr(raw, "protocol", "")
            if proto not in _KNOWN_PROTOCOLS:
                log.warning("[Phase 2B] Skipping unknown BFM protocol: %s", proto)
                continue
            bfm = BFMConfig(**raw) if isinstance(raw, dict) else raw
            if bfm.protocol not in existing_protos:
                protocol_flows.bfm_configs.append(bfm)
                existing_protos.add(bfm.protocol)
                log.info("[Phase 2B] Injected haven.json BFM: %s", bfm.protocol)
            else:
                # Override signals/params from haven.json for existing BFM
                for b in protocol_flows.bfm_configs:
                    if b.protocol == bfm.protocol:
                        b.signals.update(bfm.signals)
                        b.params.update(bfm.params)
                        log.info("[Phase 2B] Merged haven.json overrides into BFM: %s", bfm.protocol)
                        break

    # Auto-fill empty-signal BFMs preserved from LLM extraction
    fill_empty_bfm_signals(protocol_flows, state["blueprint"])

    # Derive missing BFM configs from agent_needs (deterministic signal matching)
    derive_bfm_configs(protocol_flows, state["blueprint"])

    # Drop BFMs whose output signals conflict with DUT outputs.
    # E.g. a wishbone_slave BFM driving dat_o/ack_o when the DUT is already
    # the slave (DUT already drives those signals) → multi-driver VCS error.
    drop_conflicting_bfms(protocol_flows, state["blueprint"])

    # Fill missing BFM signal mappings (e.g. SPI sclk→sck_o, ss_n→1'b0)
    fill_missing_bfm_signals(protocol_flows, state["blueprint"])

    # Drop BFMs that still have no signal mappings after all fill steps —
    # they produce broken instantiations in top.sv (e.g. only .clk/.rst).
    if protocol_flows.bfm_configs:
        before = len(protocol_flows.bfm_configs)
        protocol_flows.bfm_configs = [
            b for b in protocol_flows.bfm_configs if b.signals
        ]
        dropped = before - len(protocol_flows.bfm_configs)
        if dropped:
            log.warning("[Phase 2B] Dropped %d BFM(s) with no signal mappings.", dropped)

    # Store protocol flows + BFM configs in blueprint for template rendering
    state["protocol_flows"] = protocol_flows.model_dump()
    if om:
        om.save_ir_json("phase2b", "protocol_flows", state["protocol_flows"])
    state["blueprint"]["protocol_flows"] = state["protocol_flows"]
    bfm_configs = protocol_flows.bfm_configs
    if bfm_configs:
        bfm_dicts = [b.model_dump() for b in bfm_configs]
        state["blueprint"]["bfm_configs"] = bfm_dicts

        # Render BFM modules and store as components
        from haven.utils.bfm_renderer import BFMRenderer
        bfm_renderer = BFMRenderer()
        bfm_components = bfm_renderer.render_all(bfm_configs)
        state.setdefault("bfm_components", {}).update(bfm_components)
        log.info("[Phase 2B] Rendered %d BFM modules: %s",
                 len(bfm_components), list(bfm_components.keys()))

    log.info(
        "[Phase 2B] Done — bus_mapping=%s, %d registers, %d flows, %d BFMs. Next: testbench generation.",
        "yes" if protocol_flows.bus_field_mapping else "no",
        len(protocol_flows.register_map),
        len(protocol_flows.operation_flows),
        len(bfm_configs),
    )

    # Remove bus handshake signals from seq_item_fields — these are
    # driven by the Wishbone driver template, not randomized by seq_item.
    if protocol_flows.bus_field_mapping:
        bfm_map = protocol_flows.bus_field_mapping
        handshake_names = {
            v for k, v in [
                ("cyc", bfm_map.cyc), ("stb", bfm_map.stb), ("ack", bfm_map.ack),
            ] if v
        }
        if handshake_names:
            fields = state["blueprint"].get("data_contracts", {}).get("seq_item_fields", [])
            before = len(fields)
            fields = [f for f in fields if f.get("name") not in handshake_names]
            removed = before - len(fields)
            if removed:
                state["blueprint"]["data_contracts"]["seq_item_fields"] = fields
                log.info("[Phase 2B] Removed %d bus handshake signal(s) from seq_item_fields: %s",
                         removed, handshake_names)

    # Inject reactive agents into blueprint (single call — idempotent)
    inject_reactive_agents(state)

    # Re-save blueprint to IR so resume picks up reactive mode + bfm_configs
    if om:
        om.save_ir_json("phase2b", "blueprint", state["blueprint"])

    return state


def node_sequence_gen(state: HAVENState) -> HAVENState:
    """Phase 4: DSL sequence generation + subscriber (parallel) + deferred templates.

    Runs two tasks in parallel via ThreadPoolExecutor:
      A. Subscriber generation (deferred from Phase 3)
      B. DSL sequence generation → codegen → enum fixes

    After both complete, renders deferred templates (test, pkg, filelist).
    """
    log.info("[Phase 4/7] Checking seq_item syntax, then generating sequences + subscriber in parallel...")
    _status(state, 4, "running")
    get_token_tracker().set_phase(4)
    module_name = state["task"].get("module_name", "DUT")
    config = state["config"]

    # Load protocol flows from Phase 2B
    from haven.phases.protocol_flow_extractor import ProtocolFlows
    pf_dict = state.get("protocol_flows", {})
    protocol_flows = ProtocolFlows(**pf_dict) if pf_dict else ProtocolFlows()

    # Phase 3.5: Early seq_item compile check — ensure seq_item is
    # syntactically valid BEFORE DSL codegen consumes its field names.
    components = dict(state.get("components", {}))
    components = compile_check_seq_item(state, components)
    state["components"] = components

    # ── Parallel execution: subscriber + sequences ──────────────
    from concurrent.futures import ThreadPoolExecutor

    # Skip subscriber generation if already present (e.g. resume, or non-deferred Phase 3)
    need_subscriber = "subscriber" not in components

    def _generate_sequences():
        """Phase 4B+4C: DSL generation → codegen."""
        dsl_gen = DSLGenerator(config=config)
        dsl_set = dsl_gen.run(
            protocol_flows=protocol_flows,
            structured_spec=state["structured_spec"],
            blueprint=state["blueprint"],
            module_name=module_name,
            seq_item_code=components.get("seq_item", ""),
        )

        codegen = DSLCodegen()
        bus_mapping = protocol_flows.bus_field_mapping
        seq_item_fields = state["blueprint"].get("data_contracts", {}).get("seq_item_fields", [])
        bfm_configs = state.get("blueprint", {}).get("bfm_configs", [])
        sequences = codegen.generate(
            dsl_set, bus_mapping, seq_item_fields,
            seq_item_code=components.get("seq_item", ""),
            bfm_configs=bfm_configs,
        )

        # Save DSL filter stats for paper instrumentation
        state["dsl_filter_stats"] = dsl_filter_stats.to_dict()
        log.info("[Phase 4B] DSL filter stats: %s", state["dsl_filter_stats"])

        # Qualify bare enum references
        si_code = components.get("seq_item", "")
        if si_code:
            sequences = qualify_bare_enums(sequences, si_code, module_name)

        return dsl_set, sequences

    def _generate_subscriber():
        """Deferred subscriber generation (from Phase 3)."""
        generator = state.get("_testbench_generator")
        if generator is None:
            # Fallback: no generator stashed (e.g. resume from IR)
            generator = TestbenchGenerator(config=config)
        return generator.generate_subscriber(
            state["blueprint"],
            state["structured_spec"],
            components,
        )

    # Run sequence gen + subscriber gen in parallel
    if need_subscriber:
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_seq = pool.submit(_generate_sequences)
            fut_sub = pool.submit(_generate_subscriber)

            dsl_set, sequences = fut_seq.result()
            subscriber_components = fut_sub.result()

        # Merge subscriber into components
        state["components"].update(subscriber_components)
        log.info("[Phase 4] Subscriber generated in parallel: %s",
                 list(subscriber_components.keys()))
    else:
        dsl_set, sequences = _generate_sequences()
        log.info("[Phase 4] Subscriber already present — skipped parallel generation.")

    state["dsl_sequences"] = dsl_set.model_dump()
    state["sequences"] = sequences

    # Render deferred templates
    render_templates(state)

    om = _om(state)
    if om:
        om.save_ir_json("phase4b", "dsl_sequences", state["dsl_sequences"])
        om.save_sequences("phase4_sequences", state["sequences"])
        om.save_components("phase4_deferred", {
            "pkg": state["components"]["pkg"],
            "filelist": state["components"]["filelist"],
        })
        if state.get("dsl_filter_stats"):
            om.save_ir_json("metrics", "dsl_filter_stats", state["dsl_filter_stats"])

    log.info("[Phase 4/7] Done — %d sequences generated. Next: compile check (full assembly).",
             len(state["sequences"]))
    _status(state, 4, "completed")
    return state


def node_compile_check(state: HAVENState) -> HAVENState:
    """Phase 5: Compile-check — VCS syntax verification (no DUT) + LLM auto-fix loop.

    Compiles interface + pkg (which ``include``s all components + sequences)
    to catch syntax/naming errors.  If errors are found, identifies the
    root-cause component via dependency priority and uses LLM to fix it.
    """
    log.info("[Phase 5/7] Compile-checking full assembly (all components + sequences)...")
    _status(state, 5, "running")
    get_token_tracker().set_phase(5)
    om = _om(state)
    task = state["task"]
    module_name = task.get("module_name", "DUT")
    config = state["config"]
    retry_limit = config.get("simulation", {}).get("sim_retry_limit", 5)

    # Ablation A: no template-protected components (all LLM-generated)
    ablation = config.get("ablation")
    blueprint = state.get("blueprint", {})
    components = dict(state["components"])  # mutable copy
    protected = frozenset() if ablation == "A" else build_protected_set(blueprint, components)
    sequences = list(state["sequences"])

    if not om:
        log.warning("[Compile Check] No OutputManager — skipping.")
        return state

    # Clean any previous artifacts
    check_dir = om.run_dir / "compile_check"
    check_dir.mkdir(exist_ok=True)

    llm = LLMClient.for_coding(config)
    last_errors: list[str] = []  # track last errors for IR saving
    last_compile_log = ""

    # Track seq_item changes across iterations for DSL re-sync
    prev_seq_item = components.get("seq_item", "")

    for attempt in range(retry_limit):
        # Write files to compile_check dir
        write_check_files(check_dir, module_name, components, sequences,
                           bfm_components=state.get("bfm_components"))
        # Use real filelist (with RTL) to catch port mismatches early
        real_filelist = components.get("filelist")
        filelist_name = write_check_filelist(
            check_dir, module_name, filelist_content=real_filelist,
        )

        result = vcs_syntax_check(filelist_name, str(check_dir), config=config)
        last_compile_log = result.get("log", "")

        if result["ok"]:
            log.info("[Compile Check] PASS (attempt %d/%d)", attempt + 1, retry_limit)
            state["compile_passed"] = True
            last_errors = []
            break

        error_lines = result["errors"]
        last_errors = error_lines

        # Detect EDA infrastructure failures (license, network) — no point
        # retrying with LLM fixes when VCS itself didn't run.
        if not error_lines and "Failed to obtain license" in last_compile_log:
            log.warning("[Compile Check] VCS license failure (attempt %d/%d) — retrying...", attempt + 1, retry_limit)
            continue

        log.warning(
            "[Compile Check] FAIL (attempt %d/%d): %d errors",
            attempt + 1, retry_limit, len(error_lines),
        )

        # Identify ALL affected components sorted by priority
        affected = parse_error_components(
            error_lines, module_name, components, len(sequences),
            protected=protected,
        )
        if not affected:
            log.warning("[Compile Check] Could not identify affected components from errors.")
            for err_line in error_lines[:5]:
                log.warning("[Compile Check]   Error: %s", err_line.strip()[:200])
            affected = [("seq_item", "seq_item")]

        # Fix all affected items in one iteration (foundation first)
        fixed_count = 0
        for comp_type, key in affected:
            if comp_type == "sequence" and key.startswith("seq:"):
                seq_idx = int(key.split(":")[1]) - 1  # 0-based
                original = sequences[seq_idx]
                # Protect DSL-generated sequences with $root BFM refs
                # LLM rewrites break these (e.g. replaces $root with virtual interface)
                if "// DSL-generated" in original and "$root." in original:
                    log.info(
                        "[Compile Check] Skipping sequence_%d — DSL-generated with $root BFM refs (protected).",
                        seq_idx + 1,
                    )
                    continue
                log.info("[Compile Check] Fixing sequence_%d (+ broadcasting to similar)...", seq_idx + 1)
                fixed = fix_component(
                    llm, f"sequence_{seq_idx + 1}", original, error_lines,
                )
                sequences[seq_idx] = fixed
                # Broadcast: apply same fix pattern to remaining sequences
                # that share the same structural issue
                sequences = broadcast_sequence_fix(
                    original, fixed, sequences, seq_idx,
                )
                fixed_count += 1
            elif comp_type in components:
                log.info("[Compile Check] Fixing %s...", comp_type)
                components[comp_type] = fix_component(
                    llm, comp_type, components[comp_type], error_lines,
                )
                # Re-apply rand qualifier fixup after LLM fix
                if comp_type == "seq_item":
                    from haven.phases.testbench_generator import _fix_rand_qualifiers
                    components["seq_item"] = _fix_rand_qualifiers(
                        components["seq_item"], blueprint,
                    )
                fixed_count += 1
        log.info("[Compile Check] Fixed %d items this iteration.", fixed_count)

        # Detect seq_item changes — re-sync DSL sequences if seq_item was modified
        if state.get("dsl_sequences") and components.get("seq_item", "") != prev_seq_item:
            log.warning("[Compile Check] seq_item changed — re-syncing DSL sequences.")
            sequences = resync_sequences(state, components)
            # Re-render deferred templates to match new sequences
            state["components"] = components
            state["sequences"] = sequences
            render_templates(state)
            components = dict(state["components"])
            sequences = list(state["sequences"])
            prev_seq_item = components.get("seq_item", "")
    else:
        log.error("[Compile Check] Max retries (%d) exceeded.", retry_limit)
        state["compile_passed"] = False

    # Re-apply subscriber fixups — Phase 5 LLM fix can regenerate
    # subscribers and undo the vif→txn replacements from Phase 3.
    seq_item_code = components.get("seq_item", "")
    if seq_item_code:
        from haven.utils.sv_fixups import fix_subscriber_vif_refs
        for key in list(components):
            if key == "subscriber" or key.endswith("__subscriber"):
                components[key] = fix_subscriber_vif_refs(components[key], seq_item_code)

    # Update state with (possibly fixed) components/sequences
    state["components"] = components
    state["sequences"] = sequences

    if om:
        ir_data: dict = {
            "compile_passed": state.get("compile_passed", False),
            "attempts": min(attempt + 1, retry_limit),
        }
        if last_errors:
            ir_data["errors"] = last_errors
            ir_data["error_count"] = len(last_errors)
        om.save_ir_json("phase5_compile_check", "result", ir_data)
        if last_compile_log:
            om.save_ir_text("phase5_compile_check", "compile", last_compile_log, ext=".log")
        # Save fixed components + sequences as Phase 5 checkpoint
        om.save_components("phase5_components", components)
        om.save_sequences("phase5_sequences", sequences)

    _status(state, 5, "completed")
    return state


def node_simulation(state: HAVENState) -> HAVENState:
    """Phase 6: VCS compile (with DUT) + simulate + URG coverage.

    Includes a smoke test after compilation to detect stuck drivers early,
    and scoreboard-driven auto-repair: if simulation passes but
    scoreboard shows >50% FAIL (systematic timing bugs in driver/monitor),
    triggers a 3-round LLM repair loop using protocol context from the
    blueprint and diagnostic hints from mismatch patterns.
    """
    log.info("[Phase 6/7] Compiling with DUT and running simulation...")
    _status(state, 6, "running")
    get_token_tracker().set_phase(6)
    om = _om(state)
    task = state["task"]
    module_name = task["module_name"]
    config = state["config"]
    retry_limit = config.get("simulation", {}).get("sim_retry_limit", 5)

    if not om:
        log.error("[Phase 6] No OutputManager — cannot run simulation.")
        state["compile_passed"] = False
        state["simulation_passed"] = False
        _status(state, 6, "failed")
        return state

    final_dir = om.final_dir

    # Re-render deferred templates (pkg/filelist/test) so they match current
    # sequences.  Critical when resuming from Phase 4 (--from-phase 4) because
    # Phase 4 regenerates sequences but the old pkg/filelist may still reference
    # the previous set.
    rerender_deferred_templates(state)

    components = dict(state["components"])
    sequences = list(state["sequences"])

    # Write BFM module files (once, before compile loop)
    bfm_components = state.get("bfm_components", {})
    if bfm_components:
        for name, code in bfm_components.items():
            (final_dir / f"{name}.sv").write_text(code)
        log.info("[Phase 6] Wrote %d BFM modules to final dir.", len(bfm_components))

    # Clean stale VCS artifacts to avoid incremental compile corruption
    clean_vcs_artifacts(final_dir)

    # Re-write all files (may have been updated by Phase 7 iteration)
    write_check_files(final_dir, module_name, components, sequences)

    filelist_name = f"{module_name}_filelist.f"
    llm = LLMClient.for_coding(config)

    compile_passed = False
    sim_passed = False
    last_phase6_errors: list[str] = []  # track errors for IR saving
    last_compile_log = ""
    last_urg_output = ""
    total_attempts = 0
    scoreboard_results: dict = {}

    # Track seq_item changes for DSL re-sync
    prev_seq_item_p6 = components.get("seq_item", "")

    for attempt in range(retry_limit):
        total_attempts = attempt + 1
        log.info("[Phase 6] Attempt %d/%d — compiling with VCS...", total_attempts, retry_limit)

        # ── Step 1: VCS compile (WITH DUT — real filelist with RTL paths) ──
        compile_result = vcs_compile(filelist_name, cwd=str(final_dir), config=config)
        last_compile_log = compile_result.get("log", "")
        if not compile_result["ok"]:
            last_phase6_errors = compile_result["errors"]
            log.warning(
                "[Phase 6] Compile FAIL (attempt %d): %d errors",
                attempt + 1, len(compile_result["errors"]),
            )

            # Detect license failure — no parsed errors but VCS couldn't run.
            if not compile_result["errors"] and "Failed to obtain license" in last_compile_log:
                log.warning("[Phase 6] VCS license failure (attempt %d) — retrying...", attempt + 1)
                continue

            # Detect non-code errors (VCS flag issues, license, etc.)
            # These can't be fixed by modifying SV code — bail out immediately.
            non_code_errors = [
                e for e in compile_result["errors"]
                if any(tag in e for tag in ("CM-ARGPL", "LIC-", "NOFILE"))
            ]
            if non_code_errors:
                log.error(
                    "[Phase 6] Non-code VCS error detected (flag/license/file issue):\n%s",
                    "\n".join(non_code_errors[:3]),
                )
                break

            affected = parse_error_components(
                compile_result["errors"], module_name, components, len(sequences),
            )
            if not affected:
                affected = [("seq_item", "seq_item")]

            for comp_type, key in affected:
                if comp_type == "sequence" and key.startswith("seq:"):
                    idx = int(key.split(":")[1]) - 1
                    if 0 <= idx < len(sequences):
                        sequences[idx] = fix_component(
                            llm, f"sequence_{idx + 1}", sequences[idx],
                            compile_result["errors"],
                        )
                elif comp_type in components:
                    components[comp_type] = fix_component(
                        llm, comp_type, components[comp_type],
                        compile_result["errors"],
                    )

            # Detect seq_item changes — re-sync DSL sequences
            if state.get("dsl_sequences") and components.get("seq_item", "") != prev_seq_item_p6:
                log.warning("[Phase 6] seq_item changed during compile fix — re-syncing DSL sequences.")
                state["components"] = components
                sequences = resync_sequences(state, components)
                state["sequences"] = sequences
                render_templates(state)
                components = dict(state["components"])
                sequences = list(state["sequences"])
                prev_seq_item_p6 = components.get("seq_item", "")

            write_check_files(final_dir, module_name, components, sequences)
            continue

        compile_passed = True

        # ── Step 1.5: Smoke test (first iteration only) ─────────
        # Quick sim to detect stuck drivers before the full sim timeout.
        iteration = state.get("iteration", 0)
        if iteration == 0 and attempt == 0:
            log.info("[Phase 6] Compile OK. Running smoke test to check driver connectivity...")
            smoke_sb, smoke_log = run_smoke_test(str(final_dir), config, module_name)
            if smoke_sb["total"] == 0:
                timed_out = detect_sim_timeout(smoke_log)
                log.warning(
                    "[Phase 6] Smoke test: 0 transactions (%s) — "
                    "triggering multi-attempt regeneration before full sim.",
                    "driver stuck / PH_TIMEOUT" if timed_out else "DUT produced no output",
                )
                regen_comps, regen_seqs, regen_ok = smoke_test_regen(
                    sim_log=smoke_log,
                    components=components,
                    sequences=sequences,
                    blueprint=state.get("blueprint", {}),
                    structured_spec=state.get("structured_spec", {}),
                    config=config,
                    module_name=module_name,
                    final_dir=final_dir,
                    filelist_name=filelist_name,
                    task=task,
                    state=state,
                )
                components = regen_comps
                sequences = regen_seqs
                if regen_ok:
                    log.info("[Phase 6] Smoke test regen succeeded — proceeding to full sim.")
                    # Files already written by _try_regenerate_driver; need recompile
                    clean_vcs_artifacts(final_dir)
                    write_check_files(final_dir, module_name, components, sequences)
                    recompile = vcs_compile(filelist_name, cwd=str(final_dir), config=config)
                    if not recompile["ok"]:
                        log.warning("[Phase 6] Post-smoke-regen recompile failed.")
                        last_phase6_errors = recompile["errors"]
                        continue
                else:
                    log.warning(
                        "[Phase 6] Smoke test regen exhausted — proceeding with best-effort driver."
                    )
                    clean_vcs_artifacts(final_dir)
                    write_check_files(final_dir, module_name, components, sequences)
                    recompile = vcs_compile(filelist_name, cwd=str(final_dir), config=config)
                    if not recompile["ok"]:
                        last_phase6_errors = recompile["errors"]
                        continue

        # ── Step 2: VCS simulate ──────────────────────────────────
        log.info("[Phase 6] Running full simulation...")
        sim_result = vcs_simulate(
            cwd=str(final_dir), config=config, module_name=module_name,
        )

        # Detect PH_TIMEOUT (VCS returns ok=True but sim is dead)
        if sim_result["ok"] and detect_sim_timeout(sim_result["log"]):
            log.warning(
                "[Phase 6] PH_TIMEOUT detected — simulation hung (driver stuck?). "
                "Routing to scoreboard repair."
            )
            # Don't treat as compile/sim error — go directly to scoreboard repair
            # which will detect 0 transactions and trigger regeneration.
            sim_result["timed_out"] = True

        if not sim_result["ok"]:
            sim_errors = extract_sim_errors(sim_result["log"])
            last_phase6_errors = sim_errors
            log.warning("[Phase 6] Simulation FAIL (attempt %d)", attempt + 1)
            if sim_errors:
                affected = parse_error_components(
                    sim_errors, module_name, components, len(sequences),
                )
                if not affected:
                    affected = [("driver", "driver")]

                for comp_type, key in affected:
                    if comp_type == "sequence" and key.startswith("seq:"):
                        idx = int(key.split(":")[1]) - 1
                        if 0 <= idx < len(sequences):
                            sequences[idx] = fix_component(
                                llm, f"sequence_{idx + 1}", sequences[idx],
                                sim_errors,
                            )
                    elif comp_type in components:
                        components[comp_type] = fix_component(
                            llm, comp_type, components[comp_type],
                            sim_errors,
                        )

                write_check_files(final_dir, module_name, components, sequences)
            continue

        sim_passed = True

        # ── Step 2.5: Scoreboard-driven repair ───────────────────
        # Simulation passed (no crash), but scoreboard may show systematic
        # FAIL from driver/monitor timing bugs.  Detect and auto-fix.
        components, sequences, sim_log_updated = scoreboard_repair(
            sim_log=sim_result["log"],
            components=components,
            sequences=sequences,
            blueprint=state.get("blueprint", {}),
            structured_spec=state.get("structured_spec", {}),
            config=config,
            module_name=module_name,
            final_dir=final_dir,
            filelist_name=filelist_name,
            task=task,
            state=state,
        )
        sim_result["log"] = sim_log_updated

        # Capture scoreboard results for metrics
        sb = parse_scoreboard_results(sim_log_updated)
        scoreboard_results = {
            "pass_count": sb.get("pass_count", 0),
            "fail_count": sb.get("fail_count", 0),
            "total_transactions": sb.get("total", 0),
        }

        # ── Step 2.9: VC Formal dead code exclusion (once) ──────────
        el_path = final_dir / "dead_code.el"
        if not el_path.exists():
            vcf_config = config.get("eda_tools", {}).get("vc_formal", {})
            if vcf_config.get("enabled", False):
                try:
                    from haven.eda.vc_formal_utils import run_vc_formal_deadcode
                    rtl_files = task.get("rtl_files", [])
                    if rtl_files:
                        log.info("[Phase 6] Running VC Formal dead code detection...")
                        formal_result = run_vc_formal_deadcode(
                            rtl_files, vcf_config,
                            top_module=task.get("module_name", ""),
                            clock_port=config.get("clock_port", task.get("clock_port", "clk")),
                            reset_name=config.get("reset_name", task.get("reset_name", "rst")),
                            reset_level=config.get("reset_level", task.get("reset_level", "high")),
                            eda_env=config.get("eda_env"),
                        )
                        el_content = formal_result.get("el_content", "")
                        if el_content:
                            el_path.write_text(el_content)
                            log.info("[Phase 6] Saved VC Formal exclusion: %s (%d items)",
                                     el_path, formal_result.get("exclusion_count", 0))
                        # Save log to IR
                        om = _om(state)
                        if om:
                            iteration = state.get("iteration", 0)
                            om.save_ir_text("phase7", f"vc_formal_iter{iteration}",
                                            formal_result.get("log", ""), ext=".log")
                except Exception as e:
                    log.warning("VC Formal failed in Phase 6: %s", e)

        # ── Step 3: URG coverage ──────────────────────────────────
        log.info("[Phase 6] Simulation passed. Collecting coverage with URG...")
        urg_output = run_urg(cwd=str(final_dir), config=config, module_name=module_name)
        last_urg_output = urg_output
        coverage = parse_urg_output(urg_output)

        state["compile_passed"] = True
        state["simulation_passed"] = True
        state["sim_log"] = sim_result["log"]
        state["coverage_info"] = coverage
        state["components"] = components
        state["sequences"] = sequences

        total_cov = coverage.get("total_coverage", 0.0)
        summary = coverage.get("summary", {})
        log.info(
            "[Phase 6/7] Done — coverage: %.1f%% (%s). Next: coverage improvement (if needed).",
            total_cov, summary,
        )

        # ── Low-coverage sequence regen ──────────────────────
        # If initial coverage is very low (< 50%) and this is the first
        # iteration, the sequences likely don't exercise the DUT properly.
        # Re-run Phase 4B with coverage feedback to get better sequences.
        _LOW_COV_THRESHOLD = 50.0
        pre_regen_cov = total_cov  # save for paper instrumentation
        iteration = state.get("iteration", 0)
        seq_regen_done = state.get("_seq_regen_done", False)
        if total_cov < _LOW_COV_THRESHOLD and iteration == 0 and not seq_regen_done:
            log.warning(
                "[Phase 6] Coverage %.1f%% < %.0f%% threshold — "
                "attempting sequence regeneration.",
                total_cov, _LOW_COV_THRESHOLD,
            )
            state["_seq_regen_done"] = True  # prevent infinite loop
            regen_ctx = (
                f"Initial simulation achieved only {total_cov:.1f}% coverage "
                f"(line={summary.get('line',0):.0f}%, cond={summary.get('cond',0):.0f}%, "
                f"toggle={summary.get('toggle',0):.0f}%, branch={summary.get('branch',0):.0f}%). "
                f"The sequences compile and run but do not exercise enough DUT "
                f"functionality. Generate sequences that cover more operational "
                f"modes, edge cases, and register configurations."
            )
            regen_result = try_regenerate_sequences(
                sim_log=sim_result["log"],
                components=components,
                sequences=sequences,
                blueprint=state.get("blueprint", {}),
                structured_spec=state.get("structured_spec", {}),
                config=config,
                module_name=module_name,
                final_dir=final_dir,
                filelist_name=f"{module_name}_filelist.f",
                state=state,
                failure_context=regen_ctx,
            )
            if regen_result is not None:
                regen_components, regen_sequences, regen_log = regen_result
                components.update(regen_components)
                sequences = regen_sequences
                state["components"] = components
                state["sequences"] = sequences
                log.info(
                    "[Phase 6] Sequence regen succeeded — re-running sim with %d sequences.",
                    len(sequences),
                )
                # Re-run URG with new sequences
                urg_output = run_urg(cwd=str(final_dir), config=config, module_name=module_name)
                last_urg_output = urg_output
                coverage = parse_urg_output(urg_output)
                state["coverage_info"] = coverage
                new_cov = coverage.get("total_coverage", 0.0)
                summary = coverage.get("summary", {})
                log.info(
                    "[Phase 6] After seq regen: %.1f%% (was %.1f%%).",
                    new_cov, total_cov,
                )
                total_cov = new_cov
            else:
                log.warning("[Phase 6] Sequence regen failed — continuing with current coverage.")

        # ── Coverage progression tracking ───────────────────
        iteration = state.get("iteration", 0)
        seq_regen_fired = state.get("_seq_regen_done", False) and (pre_regen_cov != total_cov)
        progression = list(state.get("coverage_progression", []))
        entry = {
            "phase": 6,
            "iteration": iteration,
            "total_coverage": total_cov,
            "summary": dict(summary),
            "num_sequences": len(sequences),
            "pre_regen_coverage": pre_regen_cov,
            "seq_regen_fired": seq_regen_fired,
        }
        if seq_regen_fired:
            entry["post_regen_coverage"] = total_cov
        progression.append(entry)
        state["coverage_progression"] = progression

        # ── Best-of-all snapshot ──────────────────────────────
        prev_best = state.get("best_total_coverage", 0.0)
        if total_cov > prev_best:
            state["best_total_coverage"] = total_cov
            state["best_coverage_info"] = dict(coverage)
            state["best_components"] = dict(components)
            state["best_sequences"] = list(sequences)
            if prev_best > 0:
                log.info(
                    "[Phase 6] New best coverage: %.1f%% (was %.1f%%)",
                    total_cov, prev_best,
                )
        elif prev_best > 0 and total_cov < prev_best:
            log.warning(
                "[Phase 6] Coverage %.1f%% is worse than best %.1f%% — "
                "best snapshot preserved.",
                total_cov, prev_best,
            )
        break
    else:
        log.error("[Phase 6] Max retries (%d) exceeded.", retry_limit)
        state["compile_passed"] = compile_passed
        state["simulation_passed"] = sim_passed
        state["components"] = components
        state["sequences"] = sequences

    # Save IR
    if om:
        phase6_ir: dict = {
            "compile_ok": state.get("compile_passed", False),
            "sim_ok": state.get("simulation_passed", False),
            "attempts": total_attempts,
        }
        if scoreboard_results:
            phase6_ir["scoreboard"] = scoreboard_results
        if last_phase6_errors:
            phase6_ir["errors"] = last_phase6_errors
            phase6_ir["error_count"] = len(last_phase6_errors)
        om.save_ir_json("phase6", "sim_result", phase6_ir)
        if last_compile_log:
            om.save_ir_text("phase6", "vcs_compile", last_compile_log, ext=".log")
        if last_urg_output:
            om.save_ir_text("phase6", "urg_output", last_urg_output, ext=".log")
        if state.get("sim_log"):
            om.save_ir_text("phase6", "sim_log", state["sim_log"], ext=".log")
        if state.get("coverage_info"):
            om.save_ir_json("phase6", "coverage", state["coverage_info"])
        if state.get("coverage_progression"):
            om.save_ir_json("metrics", "coverage_progression", state["coverage_progression"])

    _status(state, 6, "completed")
    return state


# ── Phase 7: Coverage Improvement ─────────────────────────────


def node_coverage_improve(state: HAVENState) -> HAVENState:
    """Phase 7: Coverage improvement (LLM + BO + VC Formal)."""
    iteration = state.get("iteration", 0)
    current_cov = state.get("best_total_coverage", 0.0)
    log.info("[Phase 7/7] Improving coverage (iteration %d, current best: %.1f%%)...",
             iteration, current_cov)
    _status(state, 7, "running")
    get_token_tracker().set_phase(7)

    # Snapshot coverage before this iteration (for early-stop comparison in router)
    state["_prev_iteration_coverage"] = state.get("best_total_coverage", 0.0)

    # If Phase 6 failed (no coverage data), skip improvement
    if not state.get("coverage_info"):
        log.warning("[Phase 7] No coverage data — Phase 6 did not produce results. Skipping.")
        state["coverage_met"] = False
        _status(state, 7, "completed")
        return state

    config = state["config"]
    improver = CoverageImprover(config=config)
    task = state["task"]
    root = Path(task["root"])

    # Pre-fix existing sequences (e.g. from a resumed interrupted Phase 7)
    state["sequences"] = _fix_constraint_syntax(state["sequences"])
    # Write fixed sequences to disk so BO compile step sees them
    om = _om(state)
    if om:
        module_name = task.get("module_name", "DUT")
        om.save_final(module_name, state["components"], state["sequences"],
                      bfm_components=state.get("bfm_components"))

    # Read DUT code for gap analysis
    dut_path = task.get("dut", "")
    if dut_path:
        dut_code = (root / dut_path).read_text(errors="replace")
    else:
        # Multi-file DUT: concatenate all RTL files
        rtl_files = task.get("rtl_files", [])
        dut_code = ""
        for f in rtl_files:
            p = Path(f) if Path(f).is_absolute() else root / f
            if p.exists():
                dut_code += f"\n// === {p.name} ===\n" + p.read_text(errors="replace")

    state = improver.improve(state["coverage_info"], dut_code, state)

    # After improve(), state["sequences"] may have new directed tests.
    # Re-render test.sv and pkg.sv to include them.
    rerender_deferred_templates(state)

    # Post-fix newly generated sequences
    state["sequences"] = _fix_constraint_syntax(state["sequences"])

    # Deduplicate sequences by class name (later wins)
    import re as _re
    seen_classes: dict[str, int] = {}
    for i, seq in enumerate(state["sequences"]):
        m = _re.search(r"class\s+(\w+)\s+extends", seq)
        if m:
            cls = m.group(1)
            if cls in seen_classes:
                # Mark earlier duplicate for removal
                seen_classes[cls] = i  # keep the later one
            else:
                seen_classes[cls] = i
    # Build deduped list (keep first occurrence of each class, skip duplicates)
    keep_indices = set(seen_classes.values())
    # Also keep sequences without a class match
    for i, seq in enumerate(state["sequences"]):
        m = _re.search(r"class\s+(\w+)\s+extends", seq)
        if not m:
            keep_indices.add(i)
    if len(keep_indices) < len(state["sequences"]):
        log.info("[Phase 7] Deduped %d duplicate sequences.",
                 len(state["sequences"]) - len(keep_indices))
        state["sequences"] = [s for i, s in enumerate(state["sequences"]) if i in keep_indices]
        rerender_deferred_templates(state)

    # Compile guard: syntax-check after adding Phase 7 sequences
    om = _om(state)
    if om:
        module_name = state["task"].get("module_name", "DUT")
        bfm_comps = state.get("bfm_components")
        om.save_final(module_name, state["components"], state["sequences"],
                      bfm_components=bfm_comps)

        filelist = om.final_dir / f"{module_name}_filelist.f"
        if filelist.exists():
            cr = vcs_syntax_check(str(filelist.resolve()), cwd=str(om.final_dir), config=config)
            if not cr["ok"]:
                prev_count = state.get("_prev_seq_count", 0)
                cur_count = len(state["sequences"])
                if cr.get("errors"):
                    log.warning("[Phase 7] Compile errors: %s", cr["errors"][:3])
                if cur_count > prev_count:
                    log.warning(
                        "[Phase 7] Compile failed after adding sequences — "
                        "rolling back %d new sequences.", cur_count - prev_count,
                    )
                    state["sequences"] = state["sequences"][:prev_count]
                    rerender_deferred_templates(state)
                    om.save_final(module_name, state["components"], state["sequences"],
                                  bfm_components=bfm_comps)

    # Check if target met
    threshold = config.get("simulation", {}).get("cov_threshold", 100.0)
    summary = state.get("coverage_info", {}).get("summary", {})
    avg_cov = sum(summary.values()) / max(len(summary), 1) if summary else 0.0
    state["coverage_met"] = avg_cov >= threshold

    om = _om(state)
    if om:
        iteration = state.get("iteration", 0)
        om.save_ir_json("phase7", f"coverage_iter{iteration}", {
            "avg_coverage": avg_cov,
            "threshold": threshold,
            "coverage_met": state["coverage_met"],
            "summary": summary,
        })
        # Update coverage progression (cumulative, written after each Phase 6 re-sim)
        if state.get("coverage_progression"):
            om.save_ir_json("metrics", "coverage_progression", state["coverage_progression"])

    log.info(
        "[Phase 7] Iteration %d — avg coverage %.1f%% (target %.1f%%)",
        state["iteration"], avg_cov, threshold,
    )
    if state.get("coverage_met"):
        _status(state, 7, "completed")
    return state


# ── Graph builders ─────────────────────────────────────────────


def build_haven_graph():
    """Build and compile the full HAVEN pipeline (Phase 0-7).

    Returns a compiled ``CompiledStateGraph`` ready for ``.invoke(state)``.
    """
    graph = StateGraph(HAVENState)

    graph.add_node("init", node_init)
    graph.add_node("spec_process", node_spec_process)
    graph.add_node("arch_plan", node_arch_plan)
    graph.add_node("protocol_flow", node_protocol_flow)
    graph.add_node("testbench_gen", node_testbench_gen)
    graph.add_node("sequence_gen", node_sequence_gen)
    graph.add_node("compile_check", node_compile_check)
    graph.add_node("simulation", node_simulation)
    graph.add_node("coverage_improve", node_coverage_improve)

    graph.set_entry_point("init")
    graph.add_edge("init", "spec_process")
    graph.add_edge("spec_process", "arch_plan")
    graph.add_edge("arch_plan", "protocol_flow")
    graph.add_edge("protocol_flow", "testbench_gen")
    graph.add_edge("testbench_gen", "sequence_gen")
    graph.add_edge("sequence_gen", "compile_check")
    graph.add_edge("compile_check", "simulation")
    graph.add_conditional_edges("simulation", simulation_gate, {
        "improve": "coverage_improve",
        "done": END,
    })

    graph.add_conditional_edges("coverage_improve", coverage_router_v2, {
        "done": END,
        "retry": "simulation",
    })

    return graph.compile()


def build_generation_graph(
    start_phase: int = 1,
    until_phase: int | None = None,
    ablation: str | None = None,
):
    """Build Stage 1 graph with optional start/stop phase control.

    Parameters
    ----------
    start_phase:
        First phase to execute (1-4). Phases before this are skipped
        (their outputs must be pre-populated in state).
    until_phase:
        Last phase to execute (1-4). ``None`` = run through compile_check.
    ablation:
        Ablation config string. ``"NP"`` replaces Phase 1-2 with a bypass
        node that constructs minimal spec + blueprint without LLM planning.

    Returns a compiled ``CompiledStateGraph`` ready for ``.invoke(state)``.
    """
    # Phase nodes in order: (phase_number, node_name, node_func)
    if ablation == "NP":
        # Replace Phase 1-2 (spec_process + arch_plan) with bypass node
        # Protocol flow still runs (reads structured_spec from bypass)
        _PHASE_NODES = [
            (0, "init", node_init),
            (1, "bypass_planning", node_bypass_planning),  # covers Phase 1+2
            (2, "protocol_flow", node_protocol_flow),      # Phase 2B
            (3, "testbench_gen", node_testbench_gen),
            (4, "sequence_gen", node_sequence_gen),
            (5, "compile_check", node_compile_check),
        ]
    else:
        _PHASE_NODES = [
            (0, "init", node_init),
            (1, "spec_process", node_spec_process),
            (2, "arch_plan", node_arch_plan),
            (2, "protocol_flow", node_protocol_flow),      # Phase 2B (after 2A)
            (3, "testbench_gen", node_testbench_gen),
            (4, "sequence_gen", node_sequence_gen),
            (5, "compile_check", node_compile_check),
        ]

    # Select which nodes to include based on start/until
    nodes = [(pn, name, func) for pn, name, func in _PHASE_NODES
             if pn >= start_phase and (until_phase is None or pn <= until_phase)]

    # Always include init for state setup
    if not any(name == "init" for _, name, _ in nodes):
        nodes = [(0, "init", node_init)] + nodes

    graph = StateGraph(HAVENState)
    for _pn, name, func in nodes:
        graph.add_node(name, func)

    # Chain nodes in order
    graph.set_entry_point(nodes[0][1])
    for i in range(len(nodes) - 1):
        graph.add_edge(nodes[i][1], nodes[i + 1][1])
    graph.add_edge(nodes[-1][1], END)

    return graph.compile()


def build_stage2_graph():
    """Build the Stage 2 graph (Phase 6-7 iteration loop).

    Flow: simulation → coverage_improve → retry → simulation → ...

    Returns a compiled ``CompiledStateGraph`` ready for ``.invoke(state)``.
    """
    graph = StateGraph(HAVENState)

    graph.add_node("simulation", node_simulation)
    graph.add_node("coverage_improve", node_coverage_improve)

    graph.set_entry_point("simulation")
    graph.add_conditional_edges("simulation", simulation_gate, {
        "improve": "coverage_improve",
        "done": END,
    })
    graph.add_conditional_edges("coverage_improve", coverage_router_v2, {
        "done": END,
        "retry": "simulation",
    })

    return graph.compile()
