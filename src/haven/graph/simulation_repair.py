"""Phase 6 simulation repair helpers."""
from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

from haven.eda.vcs_utils import (
    vcs_compile, vcs_simulate, parse_scoreboard_results, compute_scoreboard_hints, detect_sim_timeout,
)
from haven.graph.compile_utils import (
    build_protected_set, fix_component, parse_error_components,
    write_check_files, get_driver_keys, get_monitor_keys,
    get_primary_agent_name, all_drivers_protected,
)
from haven.graph.rendering import render_templates
from haven.phases.testbench_generator import TestbenchGenerator, ComponentOutput, agent_comp_key
from haven.utils.llm_client import LLMClient

log = logging.getLogger(__name__)

# ── Phase 6: Simulation & Repair ──────────────────────────────

_VCS_ARTIFACT_DIRS = {"simv.daidir", "csrc", "simv.vdb", "AN.DB", "__pycache__"}
_VCS_ARTIFACT_FILES = {"simv", "ucli.key", "vc_hdrs.h", "cm.log", "inter.vpd"}


def clean_vcs_artifacts(directory: Path) -> None:
    """Remove stale VCS compile/sim artifacts to avoid incremental build issues."""
    for name in _VCS_ARTIFACT_DIRS:
        p = directory / name
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
    for name in _VCS_ARTIFACT_FILES:
        p = directory / name
        if p.is_file():
            p.unlink(missing_ok=True)
    # Also clean any urgReport dirs
    for p in directory.iterdir():
        if p.is_dir() and p.name.endswith("urgReport"):
            shutil.rmtree(p, ignore_errors=True)


def extract_protocol_description(blueprint: dict) -> str:
    """Extract protocol/handshake description from blueprint for LLM context."""
    lines: list[str] = []

    # Component tasks (most valuable)
    comp_tasks = blueprint.get("component_tasks", {})
    for role in ("driver", "monitor"):
        task_info = comp_tasks.get(role, {})
        for key in ("driving_strategy", "sampling_strategy", "reset_handling",
                     "transaction_boundary"):
            items = task_info.get(key, [])
            if items:
                lines.append(f"**{role} — {key}:**")
                for item in items:
                    lines.append(f"  - {item}")

    # FSM info (latency info)
    for fsm in blueprint.get("fsm_info", []):
        lines.append(f"**FSM: {fsm.get('name', 'unnamed')}**")
        for t in fsm.get("transitions", [])[:10]:
            lines.append(f"  - {t.get('from')} → {t.get('to')}: {t.get('condition', '')}")

    return "\n".join(lines) if lines else "(No protocol information available in blueprint)"


def format_mismatch_lines(mismatches: list[dict], limit: int = 20) -> str:
    """Format mismatch dicts into readable lines for LLM prompt."""
    if not mismatches:
        return "(No mismatch details captured)"
    lines = []
    for i, mm in enumerate(mismatches[:limit]):
        lines.append(
            f"  [{i}] signal={mm['signal']}: actual=0x{mm['actual']} expected=0x{mm['expected']}"
        )
    if len(mismatches) > limit:
        lines.append(f"  ... and {len(mismatches) - limit} more mismatches")
    return "\n".join(lines)


_SCOREBOARD_REPAIR_MAX_ROUNDS = 3
_SCOREBOARD_FAIL_THRESHOLD = 0.5
_SCOREBOARD_MIN_TRANSACTIONS = 50
_REGEN_COMPILE_MAX_ATTEMPTS = 3


def extract_rtl_context(task: dict, max_lines: int = 150) -> str:
    """Extract DUT port declarations, handshake logic, and related definitions.

    Returns a compact RTL excerpt suitable for injection into repair prompts:
    1. Port declarations (module header)
    2. Lines mentioning handshake signals (done/start/ack/valid/ready/busy)
    3. Definitions of non-port signals referenced in the handshake lines
       (wire/reg/assign/localparam/parameter declarations)
    """
    root = Path(task.get("root", ""))
    rtl_files = task.get("rtl_files", [])
    if not rtl_files:
        dut = task.get("dut", "")
        if dut:
            rtl_files = [str((root / dut).resolve())]

    if not rtl_files:
        return ""

    excerpts: list[str] = []
    budget = max_lines

    for fpath in rtl_files:
        p = Path(fpath)
        if not p.exists():
            continue
        try:
            lines = p.read_text().splitlines()
        except OSError:
            continue

        # 1. Always include module declaration (ports)
        in_module_header = False
        header_lines: list[str] = []
        port_names: set[str] = set()
        for line in lines:
            if re.match(r"\s*module\s+\w+", line):
                in_module_header = True
            if in_module_header:
                header_lines.append(line)
                # Collect port names from header
                m = re.search(r"(?:input|output|inout)\s+(?:wire|reg)?\s*(?:\[.*?\])?\s*(\w+)", line)
                if m:
                    port_names.add(m.group(1))
                if ")" in line and ";" in line:
                    break
        if header_lines:
            excerpts.append(f"// --- {p.name}: port declarations ---")
            excerpts.extend(header_lines)
            budget -= len(header_lines) + 1

        # 2. Extract lines mentioning handshake signals
        #    Use looser pattern to match compound names like int_done_r,
        #    fp2int_done, fp_active, wb_ack_o, etc.
        handshake_re = re.compile(
            r"(?:^|[\s,;()\[\]])(\w*(?:done|start|ack|valid|ready|busy)\w*)",
            re.IGNORECASE,
        )
        handshake_line_indices: set[int] = set()
        context_lines: list[str] = []
        for i, line in enumerate(lines):
            if handshake_re.search(line) and not line.strip().startswith("//"):
                lo = max(0, i - 1)
                hi = min(len(lines), i + 2)
                for j in range(lo, hi):
                    handshake_line_indices.add(j)
                    tag = f"{j + 1:4d}: {lines[j]}"
                    if tag not in context_lines:
                        context_lines.append(tag)

        if context_lines and budget > 0:
            excerpts.append(f"// --- {p.name}: handshake/control logic ---")
            excerpts.extend(context_lines[:budget])
            budget -= min(len(context_lines), budget) + 1

        # 3. Find non-port identifiers used in handshake lines, then
        #    extract their definitions (wire/reg/assign/localparam/parameter)
        ident_re = re.compile(r"\b([a-zA-Z_]\w*)\b")
        # Keywords/constants to skip
        _VERILOG_KW = {
            "if", "else", "begin", "end", "always", "assign", "wire", "reg",
            "input", "output", "inout", "module", "endmodule", "posedge",
            "negedge", "or", "and", "not", "case", "endcase", "default",
            "localparam", "parameter", "integer", "genvar", "for",
        }
        referenced_signals: set[str] = set()
        for i in handshake_line_indices:
            if 0 <= i < len(lines):
                for m in ident_re.finditer(lines[i]):
                    name = m.group(1)
                    if name not in port_names and name not in _VERILOG_KW and not name.startswith("1"):
                        referenced_signals.add(name)

        if referenced_signals and budget > 0:
            # Scan RTL for definition lines of these signals
            def_re = re.compile(
                r"^\s*(?:wire|reg|assign|localparam|parameter)\b"
            )
            def_lines: list[str] = []
            seen_line_nums: set[int] = set()
            for i, line in enumerate(lines):
                if i in handshake_line_indices or i in seen_line_nums:
                    continue
                if not def_re.match(line):
                    continue
                # Check if this line defines any of our referenced signals
                for sig in referenced_signals:
                    if re.search(rf"\b{re.escape(sig)}\b", line):
                        tag = f"{i + 1:4d}: {line}"
                        if tag not in def_lines:
                            def_lines.append(tag)
                            seen_line_nums.add(i)
                        break

            if def_lines:
                excerpts.append(f"// --- {p.name}: signal definitions ---")
                excerpts.extend(def_lines[:budget])
                budget -= min(len(def_lines), budget) + 1

        if budget <= 0:
            break

    return "\n".join(excerpts) if excerpts else ""


def try_regenerate_driver(
    *,
    scoreboard: dict,
    sim_log: str,
    components: dict[str, str],
    sequences: list[str],
    blueprint: dict,
    structured_spec: dict,
    config: dict,
    module_name: str,
    final_dir: Path,
    filelist_name: str,
    task: dict,
    extra_failure_context: str = "",
) -> tuple[dict[str, str], list[str], str] | None:
    """Attempt full regeneration of driver + monitor via Phase 3 prompt.

    Called when scoreboard shows severe failure (0 transactions or >90% fail).
    Unlike patch repair, this rebuilds from scratch using the original Phase 3
    prompt augmented with failure context + DUT RTL excerpts.

    Parameters
    ----------
    extra_failure_context:
        Additional context appended to the failure reason (e.g. escalating
        hints from smoke-test retries).

    Returns (components, sequences, sim_log) on success, or None if
    regeneration didn't produce a working result (caller should fall back
    to patch repair).
    """
    timed_out = detect_sim_timeout(sim_log)

    if scoreboard["total"] == 0:
        if timed_out:
            failure_reason = (
                "UVM PH_TIMEOUT: simulation hit the timeout limit — "
                "scoreboard received 0 transactions. The driver is stuck in an "
                "infinite wait, most likely because it's waiting for a 'done' "
                "signal that the DUT never asserts. Check the DUT's handshake "
                "protocol: which operations require 'start' to be asserted, "
                "which are combinational, and when exactly 'done' pulses."
            )
        else:
            failure_reason = (
                "Scoreboard received 0 transactions. The driver is not driving "
                "any stimulus to the DUT, or the monitor is not capturing any "
                "output. The most common cause is the driver not completing the "
                "bus handshake (e.g., not waiting for ack/done before sending "
                "the next transaction)."
            )
    else:
        hints = compute_scoreboard_hints(scoreboard["mismatches"])
        hints_text = "\n".join(f"- {h}" for h in hints) if hints else ""
        mismatch_sample = format_mismatch_lines(scoreboard["mismatches"], limit=10)
        failure_reason = (
            f"Scoreboard: {scoreboard['fail_count']}/{scoreboard['total']} FAIL "
            f"({scoreboard['fail_ratio'] * 100:.0f}%).\n"
        )
        if hints_text:
            failure_reason += f"\nDiagnostic patterns:\n{hints_text}\n"
        if mismatch_sample:
            failure_reason += f"\nFirst mismatches:\n{mismatch_sample}\n"

    # Append caller-provided extra context (e.g. escalating smoke-test hints)
    if extra_failure_context:
        failure_reason += f"\n\n{extra_failure_context}\n"

    # Inject DUT RTL context so the LLM can see the actual handshake protocol
    rtl_context = extract_rtl_context(task)
    if rtl_context:
        failure_reason += (
            "\n\n## DUT RTL Reference (port declarations + handshake logic)\n"
            "Use this to understand EXACTLY how the DUT expects inputs and "
            "generates outputs. Pay special attention to 'start', 'done', "
            "'ack', 'valid', 'ready' signals.\n\n"
            f"```verilog\n{rtl_context}\n```\n"
        )

    log.warning(
        "[Phase 6] Severe scoreboard failure — regenerating driver + monitor from scratch."
    )
    log.info("[Phase 6] Failure context: %s", failure_reason.split("\n")[0])

    gen = TestbenchGenerator(config)

    # Regenerate driver(s) and monitor(s) — supports multi-agent
    driver_keys = get_driver_keys(components, blueprint)
    monitor_keys = get_monitor_keys(components, blueprint)
    primary = get_primary_agent_name(blueprint)

    for key in driver_keys + monitor_keys:
        if key not in components:
            continue
        # Never overwrite protocol-template-generated components
        if components[key].startswith("// Template-generated"):
            log.info("[Phase 6] Skipping regeneration of template-generated %s.", key)
            continue
        # Extract agent_name and comp_type from key
        if "__" in key:
            agent_name, comp_type = key.split("__", 1)
        else:
            agent_name, comp_type = None, key
        # For multi-agent, only regen primary agent first (cheapest fix)
        if primary and agent_name and agent_name != primary:
            continue
        components[key] = gen.regenerate_with_sim_feedback(
            comp_type, blueprint, structured_spec, components, failure_reason,
            agent_name=agent_name,
        )
        log.info("[Phase 6] Regenerated %s from scratch.", key)

    # ── Mini compile-check loop (P5-style) ────────────────────────
    llm = LLMClient.for_coding(config)
    for attempt in range(1, _REGEN_COMPILE_MAX_ATTEMPTS + 1):
        # Clean build artifacts but preserve simv.vdb (coverage data)
        for name in ("simv.daidir", "csrc", "AN.DB"):
            p = final_dir / name
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
        for name in ("simv", "ucli.key", "vc_hdrs.h"):
            p = final_dir / name
            if p.is_file():
                p.unlink(missing_ok=True)
        write_check_files(final_dir, module_name, components, sequences)
        compile_result = vcs_compile(filelist_name, cwd=str(final_dir), config=config)

        if compile_result["ok"]:
            log.info("[Phase 6] Regenerated components compile OK (attempt %d).", attempt)
            break

        log.warning(
            "[Phase 6] Regeneration compile FAIL (attempt %d/%d): %d errors.",
            attempt, _REGEN_COMPILE_MAX_ATTEMPTS, len(compile_result["errors"]),
        )
        if attempt >= _REGEN_COMPILE_MAX_ATTEMPTS:
            log.warning("[Phase 6] Regeneration compile exhausted — giving up regeneration.")
            return None

        # Fix compile errors (same logic as Phase 5)
        regen_protected = build_protected_set(blueprint, components)
        affected = parse_error_components(
            compile_result["errors"], module_name, components, len(sequences),
            protected=regen_protected,
        )
        if not affected:
            # Fallback: fix primary driver
            fallback_key = agent_comp_key(primary, "driver") if primary else "driver"
            if fallback_key in components:
                affected = [(fallback_key, fallback_key)]
        for comp_type, key in affected:
            if comp_type in components:
                components[comp_type] = fix_component(
                    llm, comp_type, components[comp_type], compile_result["errors"],
                )
    else:
        return None

    # ── Simulate with regenerated components ──────────────────────
    sim_result = vcs_simulate(
        cwd=str(final_dir), config=config, module_name=module_name,
    )
    if not sim_result["ok"]:
        log.warning("[Phase 6] Regenerated components: simulation crashed — giving up regeneration.")
        return None

    new_scoreboard = parse_scoreboard_results(sim_result["log"])
    log.info(
        "[Phase 6] Regeneration result: %d/%d FAIL (%.0f%%) — was %d/%d (%.0f%%)",
        new_scoreboard["fail_count"], new_scoreboard["total"],
        new_scoreboard["fail_ratio"] * 100,
        scoreboard["fail_count"], scoreboard["total"],
        scoreboard["fail_ratio"] * 100,
    )

    # Always return the tuple if simulation ran successfully — even with
    # high fail_ratio, the regenerated components are at least a valid
    # starting point.  The caller decides whether to continue with patch
    # repair based on the returned scoreboard.
    if new_scoreboard["total"] > _SCOREBOARD_MIN_TRANSACTIONS:
        if new_scoreboard["fail_ratio"] <= _SCOREBOARD_FAIL_THRESHOLD:
            log.info("[Phase 6] Regeneration SUCCEEDED — using regenerated driver/monitor.")
        else:
            log.info(
                "[Phase 6] Regeneration partial — has %d transactions but %.0f%% fail. "
                "Caller will attempt patch repair.",
                new_scoreboard["total"], new_scoreboard["fail_ratio"] * 100,
            )
        return components, sequences, sim_result["log"]

    log.info("[Phase 6] Regeneration did not produce enough transactions — giving up.")
    return None


# ── Sequence regeneration (Phase 4B re-run with sim feedback) ─────

_SEQ_REGEN_MAX_ATTEMPTS = 2  # Max sequence regen attempts per smoke-test cycle


def try_regenerate_sequences(
    *,
    sim_log: str,
    components: dict[str, str],
    sequences: list[str],
    blueprint: dict,
    structured_spec: dict,
    config: dict,
    module_name: str,
    final_dir: Path,
    filelist_name: str,
    state: dict,
    failure_context: str = "",
) -> tuple[dict[str, str], list[str], str] | None:
    """Re-run Phase 4B DSL sequence generation with simulation feedback.

    Called when driver/monitor are template-protected (correct) but sequences
    don't exercise the DUT properly (0 transactions).  This is the generic
    fallback — no design-specific code.

    Returns (components, sequences, sim_log) on success, None on failure.
    """
    from haven.phases.dsl_generator import DSLGenerator
    from haven.phases.protocol_flow_extractor import ProtocolFlows
    from haven.dsl.codegen import DSLCodegen
    from haven.utils.sv_fixups import qualify_bare_enums

    # Load protocol flows from state
    pf_dict = state.get("protocol_flows", {})
    protocol_flows = ProtocolFlows(**pf_dict) if pf_dict else ProtocolFlows()
    seq_item_code = components.get("seq_item", "")
    bfm_configs = blueprint.get("bfm_configs", [])
    seq_item_fields = blueprint.get("data_contracts", {}).get("seq_item_fields", [])

    # Save original sequences for rollback
    saved_sequences = list(sequences)

    for attempt in range(1, _SEQ_REGEN_MAX_ATTEMPTS + 1):
        log.info(
            "[Seq Regen] Attempt %d/%d — re-running Phase 4B with failure feedback.",
            attempt, _SEQ_REGEN_MAX_ATTEMPTS,
        )

        # Phase 4B: LLM generates new DSL sequences with feedback
        dsl_gen = DSLGenerator(config=config)
        dsl_set = dsl_gen.run(
            protocol_flows=protocol_flows,
            structured_spec=structured_spec,
            blueprint=blueprint,
            module_name=module_name,
            seq_item_code=seq_item_code,
            failure_context=failure_context,
        )

        if not dsl_set.sequences:
            log.warning("[Seq Regen] LLM returned 0 sequences — skipping attempt.")
            continue

        # Phase 4C: DSL → SV codegen
        codegen = DSLCodegen()
        bus_mapping = protocol_flows.bus_field_mapping
        new_sequences = codegen.generate(
            dsl_set, bus_mapping, seq_item_fields,
            seq_item_code=seq_item_code,
            bfm_configs=bfm_configs,
        )

        if not new_sequences:
            log.warning("[Seq Regen] Codegen produced 0 SV sequences — skipping attempt.")
            continue

        # Qualify bare enums
        if seq_item_code:
            new_sequences = qualify_bare_enums(new_sequences, seq_item_code, module_name)

        log.info("[Seq Regen] Generated %d new sequences — compile-checking.", len(new_sequences))

        # Update state for re-rendering deferred templates
        state["sequences"] = new_sequences
        state["dsl_sequences"] = dsl_set.model_dump()
        render_templates(state)
        components = dict(state.get("components", {}))

        # Clean old sequence files and write new ones
        import glob as _glob
        for old_seq in _glob.glob(str(final_dir / "sequence_*.sv")):
            Path(old_seq).unlink(missing_ok=True)
        # Clean build artifacts but preserve simv.vdb (coverage data)
        for name in ("simv.daidir", "csrc", "AN.DB"):
            p = final_dir / name
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
        for name in ("simv", "ucli.key", "vc_hdrs.h"):
            p = final_dir / name
            if p.is_file():
                p.unlink(missing_ok=True)
        write_check_files(final_dir, module_name, components, new_sequences)

        # Write BFM files (may be needed by sequences)
        bfm_components = state.get("bfm_components", {})
        for name, code in bfm_components.items():
            (final_dir / f"{name}.sv").write_text(code)

        # Compile check
        compile_result = vcs_compile(filelist_name, cwd=str(final_dir), config=config)
        if not compile_result["ok"]:
            log.warning(
                "[Seq Regen] Compile failed (%d errors) — trying next attempt.",
                len(compile_result["errors"]),
            )
            continue

        # Smoke test
        smoke_sb, smoke_log = run_smoke_test(str(final_dir), config, module_name)
        if smoke_sb["total"] > 0:
            log.info(
                "[Seq Regen] SUCCESS — %d transactions from regenerated sequences.",
                smoke_sb["total"],
            )
            return components, new_sequences, smoke_log

        log.warning(
            "[Seq Regen] Attempt %d still 0 transactions — %s",
            attempt,
            "trying again." if attempt < _SEQ_REGEN_MAX_ATTEMPTS else "giving up.",
        )
        # Escalate failure context for next attempt
        failure_context += (
            "\nPrevious regeneration also produced 0 transactions. "
            "Try a fundamentally different approach to exercising the DUT."
        )

    # Restore original sequences
    log.warning("[Seq Regen] All attempts failed — restoring original sequences.")
    state["sequences"] = saved_sequences
    render_templates(state)
    components = dict(state.get("components", {}))
    write_check_files(final_dir, module_name, components, saved_sequences)
    return None


def scoreboard_repair(
    *,
    sim_log: str,
    components: dict[str, str],
    sequences: list[str],
    blueprint: dict,
    structured_spec: dict,
    config: dict,
    module_name: str,
    final_dir: Path,
    filelist_name: str,
    task: dict,
    state: dict | None = None,
) -> tuple[dict[str, str], list[str], str]:
    """Run scoreboard-driven repair loop for driver/monitor timing bugs.

    Two repair strategies:
    1. **Regenerate** (severe: 0 transactions, PH_TIMEOUT, or >90% fail) —
       rebuild driver/monitor from scratch using Phase 3 prompt + failure
       context + DUT RTL excerpts.
    2. **Patch** (moderate: 50-90% fail) — LLM edits existing code guided by
       scoreboard hints.

    Returns updated (components, sequences, sim_log).
    """
    timed_out = detect_sim_timeout(sim_log)
    scoreboard = parse_scoreboard_results(sim_log)

    # ── Regeneration path: severe failure ─────────────────────────
    # PH_TIMEOUT = driver stuck, 0 transactions = driver not driving,
    # >90% fail = fundamental protocol/timing mismatch.
    severe = (
        timed_out
        or scoreboard["total"] <= _SCOREBOARD_MIN_TRANSACTIONS
        or scoreboard["fail_ratio"] > 0.9
    )
    if severe:
        if timed_out:
            log.warning("[Phase 6] PH_TIMEOUT detected in sim log — forcing regeneration.")
        # Save original driver/monitor components before regeneration
        # (supports both single-agent and per-agent keys)
        driver_keys = get_driver_keys(components, blueprint)
        monitor_keys = get_monitor_keys(components, blueprint)
        saved = {k: components.get(k, "") for k in driver_keys + monitor_keys if k in components}
        regen_result = try_regenerate_driver(
            scoreboard=scoreboard,
            sim_log=sim_log,
            components=components,
            sequences=sequences,
            blueprint=blueprint,
            structured_spec=structured_spec,
            config=config,
            module_name=module_name,
            final_dir=final_dir,
            filelist_name=filelist_name,
            task=task,
        )
        if regen_result is not None:
            regen_comps, regen_seqs, regen_sim_log = regen_result
            regen_sb = parse_scoreboard_results(regen_sim_log)
            if regen_sb["fail_ratio"] <= _SCOREBOARD_FAIL_THRESHOLD:
                return regen_result  # Fully fixed
            # Partial fix — update local vars and fall through to patch repair
            sim_log = regen_sim_log
            scoreboard = regen_sb
            log.info(
                "[Phase 6] Regeneration partial (%.0f%% fail) — continuing with patch repair.",
                regen_sb["fail_ratio"] * 100,
            )
        else:
            # Regeneration failed — restore original driver/monitor so the
            # caller (and Phase 7 BO) don't use the broken regenerated code.
            for k, v in saved.items():
                components[k] = v
            write_check_files(final_dir, module_name, components, sequences)
            log.info("[Phase 6] Regeneration failed — restored original driver/monitor.")
            scoreboard = parse_scoreboard_results(sim_log)

    if scoreboard["total"] <= _SCOREBOARD_MIN_TRANSACTIONS:
        # Try sequence regen if drivers are template-protected and state available
        if state is not None and all_drivers_protected(components, blueprint):
            log.info(
                "[Phase 6] Only %d transactions, all drivers template-protected "
                "— trying sequence regeneration.",
                scoreboard["total"],
            )
            seq_result = try_regenerate_sequences(
                sim_log=sim_log,
                components=components,
                sequences=sequences,
                blueprint=blueprint,
                structured_spec=structured_spec,
                config=config,
                module_name=module_name,
                final_dir=final_dir,
                filelist_name=filelist_name,
                state=state,
                failure_context=(
                    f"Scoreboard received only {scoreboard['total']} transactions "
                    f"(minimum needed: {_SCOREBOARD_MIN_TRANSACTIONS}). "
                    "The driver and monitor are correct (template-generated). "
                    "Generate sequences that perform complete DUT operations."
                ),
            )
            if seq_result is not None:
                return seq_result

        log.info(
            "[Phase 6] Scoreboard: only %d transactions — too few for repair diagnosis.",
            scoreboard["total"],
        )
        return components, sequences, sim_log

    if scoreboard["fail_ratio"] <= _SCOREBOARD_FAIL_THRESHOLD:
        if scoreboard["fail_count"] > 0:
            log.info(
                "[Phase 6] Scoreboard: %d/%d FAIL (%.0f%%) — below threshold, not triggering repair.",
                scoreboard["fail_count"], scoreboard["total"],
                scoreboard["fail_ratio"] * 100,
            )
        else:
            log.info(
                "[Phase 6] Scoreboard: %d/%d PASS — all correct.",
                scoreboard["pass_count"], scoreboard["total"],
            )
        return components, sequences, sim_log

    log.warning(
        "[Phase 6] Scoreboard: %d/%d FAIL (%.0f%%) — triggering scoreboard-driven repair.",
        scoreboard["fail_count"], scoreboard["total"],
        scoreboard["fail_ratio"] * 100,
    )

    # Extract protocol info and diagnostic hints
    protocol_desc = extract_protocol_description(blueprint)
    hints = compute_scoreboard_hints(scoreboard["mismatches"])

    # Blueprint ground truth for prompt
    reset_cfg = blueprint.get("reset", {})
    clock_cfg = blueprint.get("clock", {})
    clock_port = clock_cfg.get("port", "clk")
    reset_name = reset_cfg.get("name", "rst_n")
    reset_level = reset_cfg.get("level", "low")
    reset_polarity = "active-low" if reset_level == "low" else "active-high"

    # Read DUT RTL excerpts (ports + handshake logic only, ~120 lines)
    dut_rtl = extract_rtl_context(task) or "(DUT RTL not available)"

    llm = LLMClient.for_coding(config)
    prompt_template = llm.load_prompt("fix_scoreboard")

    # Resolve actual component keys (supports multi-agent: wb__monitor, spi__driver)
    monitor_keys = get_monitor_keys(components, blueprint)
    driver_keys = get_driver_keys(components, blueprint)

    # Round schedule: monitors first, drivers second, both third
    repair_schedule = [
        monitor_keys,
        driver_keys,
        monitor_keys + driver_keys,
    ]

    previous_context = ""

    for round_num, targets in enumerate(repair_schedule, 1):
        if round_num > _SCOREBOARD_REPAIR_MAX_ROUNDS:
            break
        if not targets:
            continue

        log.info(
            "[Phase 6] Scoreboard repair round %d/%d — fixing: %s",
            round_num, _SCOREBOARD_REPAIR_MAX_ROUNDS, ", ".join(targets),
        )

        # Save components before this round so we can revert on compile-fail
        saved_round = {t: components[t] for t in targets if t in components}

        for target in targets:
            if target not in components:
                log.warning("[Phase 6] Component '%s' not found — skipping.", target)
                continue

            mismatch_text = format_mismatch_lines(scoreboard["mismatches"])
            hints_text = "\n".join(f"- {h}" for h in hints) if hints else "(No patterns detected)"

            prompt = prompt_template.format(
                component_name=target,
                clock_port=clock_port,
                reset_name=reset_name,
                reset_polarity=reset_polarity,
                protocol_description=protocol_desc,
                fail_count=scoreboard["fail_count"],
                total=scoreboard["total"],
                fail_pct=f"{scoreboard['fail_ratio'] * 100:.0f}",
                pass_count=scoreboard["pass_count"],
                hints=hints_text,
                mismatch_lines=mismatch_text,
                dut_rtl=dut_rtl,
                current_code=components[target],
                previous_context=previous_context,
            )

            result = llm.call_structured(prompt, ComponentOutput)
            components[target] = result.code
            log.info("[Phase 6] Scoreboard repair: rewrote %s.", target)

        # Recompile + resim to check if fix worked
        # NOTE: do NOT clean simv.vdb — preserve coverage from initial good sim
        for name in ("simv.daidir", "csrc", "AN.DB"):
            p = final_dir / name
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
        for name in ("simv", "ucli.key", "vc_hdrs.h"):
            p = final_dir / name
            if p.is_file():
                p.unlink(missing_ok=True)
        write_check_files(final_dir, module_name, components, sequences)

        compile_result = vcs_compile(filelist_name, cwd=str(final_dir), config=config)
        if not compile_result["ok"]:
            log.warning(
                "[Phase 6] Scoreboard repair round %d: compile failed after fix — reverting.",
                round_num,
            )
            # Revert components to pre-round state
            for k, v in saved_round.items():
                components[k] = v
            write_check_files(final_dir, module_name, components, sequences)
            # Fall through to next round (LLM will see the failure context)
            previous_context = (
                f"## Previous Attempt (Round {round_num})\n"
                f"Fixed {', '.join(targets)} but it caused compile errors:\n"
                f"{chr(10).join(compile_result['errors'][:10])}\n"
            )
            continue

        sim_result = vcs_simulate(
            cwd=str(final_dir), config=config, module_name=module_name,
        )
        if not sim_result["ok"]:
            log.warning(
                "[Phase 6] Scoreboard repair round %d: simulation crashed after fix.",
                round_num,
            )
            previous_context = (
                f"## Previous Attempt (Round {round_num})\n"
                f"Fixed {', '.join(targets)} but simulation crashed.\n"
            )
            continue

        # Check new scoreboard results
        sim_log = sim_result["log"]
        new_scoreboard = parse_scoreboard_results(sim_log)

        log.info(
            "[Phase 6] Scoreboard repair round %d result: %d/%d FAIL (%.0f%%) — was %d/%d (%.0f%%)",
            round_num,
            new_scoreboard["fail_count"], new_scoreboard["total"],
            new_scoreboard["fail_ratio"] * 100,
            scoreboard["fail_count"], scoreboard["total"],
            scoreboard["fail_ratio"] * 100,
        )

        if new_scoreboard["fail_ratio"] < 0.1:
            log.info("[Phase 6] Scoreboard repair SUCCEEDED in round %d.", round_num)
            return components, sequences, sim_log

        # Update for next round
        previous_context = (
            f"## Previous Attempt (Round {round_num})\n"
            f"Fixed {', '.join(targets)}, fail rate went from "
            f"{scoreboard['fail_ratio'] * 100:.0f}% to {new_scoreboard['fail_ratio'] * 100:.0f}%.\n"
            f"First 10 NEW mismatches:\n"
            f"{format_mismatch_lines(new_scoreboard['mismatches'], limit=10)}\n"
        )
        scoreboard = new_scoreboard
        hints = compute_scoreboard_hints(new_scoreboard["mismatches"])

    log.warning(
        "[Phase 6] Scoreboard repair exhausted %d rounds — %d/%d FAIL remaining. Continuing anyway.",
        _SCOREBOARD_REPAIR_MAX_ROUNDS,
        scoreboard["fail_count"], scoreboard["total"],
    )
    return components, sequences, sim_log


_SMOKE_TEST_TIMEOUT = 90  # seconds — enough for slow DUTs (keccak, SDRAM init)
_SMOKE_TEST_REGEN_ATTEMPTS = 3

# Escalating hints for smoke-test regeneration attempts
_SMOKE_TEST_ESCALATION = [
    "",  # Attempt 1: standard regen (PH_TIMEOUT reason + RTL context)
    (
        "## IMPORTANT: Previous regeneration ALSO failed (0 transactions).\n"
        "Try a COMPLETELY DIFFERENT architecture. Key insight for combinational "
        "DUTs: do NOT wait for a 'done' signal — combinational operations produce "
        "output within the same clock cycle. Drive inputs, wait 1 clock cycle, "
        "then sample outputs."
    ),
    (
        "## CRITICAL: Two regeneration attempts have BOTH failed (0 transactions).\n"
        "Use the SIMPLEST POSSIBLE driver: drive inputs, ``@(posedge vif.clk);``, "
        "finish item. No handshake, no done-wait, no state machine. "
        "The monitor should sample on every clock edge after reset."
    ),
]


def run_smoke_test(
    cwd: str, config: dict, module_name: str,
) -> tuple[dict, str]:
    """Run a quick simulation to check if the driver produces transactions.

    Uses a short timeout to detect stuck drivers early.

    Returns (scoreboard_results, sim_log).
    """
    smoke_config = dict(config)
    smoke_sim = dict(smoke_config.get("simulation", {}))
    smoke_sim["timeout_seconds"] = _SMOKE_TEST_TIMEOUT
    smoke_config["simulation"] = smoke_sim

    sim_result = vcs_simulate(
        cwd=cwd, config=smoke_config, module_name=module_name,
    )
    sim_log = sim_result["log"]

    # PH_TIMEOUT with short timeout is expected for stuck drivers
    timed_out = detect_sim_timeout(sim_log)
    scoreboard = parse_scoreboard_results(sim_log)

    if timed_out:
        log.info(
            "[Smoke Test] PH_TIMEOUT (driver stuck — 0 transactions in %ds).",
            _SMOKE_TEST_TIMEOUT,
        )
    else:
        log.info(
            "[Smoke Test] %d transactions in %ds.",
            scoreboard["total"], _SMOKE_TEST_TIMEOUT,
        )

    return scoreboard, sim_log


def smoke_test_regen(
    *,
    sim_log: str,
    components: dict[str, str],
    sequences: list[str],
    blueprint: dict,
    structured_spec: dict,
    config: dict,
    module_name: str,
    final_dir: Path,
    filelist_name: str,
    task: dict,
    state: dict,
) -> tuple[dict[str, str], list[str], bool]:
    """Multi-attempt regeneration with escalating strategy.

    Called when smoke test detects 0 transactions.  Strategy:
    1. If driver/monitor are NOT template-protected -> try driver regen (up to 3x)
    2. If driver regen fails or was skipped -> try sequence regen (Phase 4B re-run)

    Returns (components, sequences, success).
    """
    scoreboard = parse_scoreboard_results(sim_log)
    drivers_protected = all_drivers_protected(components, blueprint)

    # ── Strategy 1: Driver/monitor regeneration ──────────────────
    if not drivers_protected:
        for attempt in range(_SMOKE_TEST_REGEN_ATTEMPTS):
            extra_ctx = _SMOKE_TEST_ESCALATION[min(attempt, len(_SMOKE_TEST_ESCALATION) - 1)]
            log.info(
                "[Smoke Test] Driver regen attempt %d/%d%s",
                attempt + 1, _SMOKE_TEST_REGEN_ATTEMPTS,
                " (escalated)" if extra_ctx else "",
            )

            regen_result = try_regenerate_driver(
                scoreboard=scoreboard,
                sim_log=sim_log,
                components=components,
                sequences=sequences,
                blueprint=blueprint,
                structured_spec=structured_spec,
                config=config,
                module_name=module_name,
                final_dir=final_dir,
                filelist_name=filelist_name,
                task=task,
                extra_failure_context=extra_ctx,
            )

            if regen_result is None:
                log.warning("[Smoke Test] Driver regen attempt %d failed to compile/sim.", attempt + 1)
                continue

            regen_comps, regen_seqs, regen_sim_log = regen_result
            regen_sb = parse_scoreboard_results(regen_sim_log)

            if regen_sb["total"] > 0:
                log.info(
                    "[Smoke Test] Driver regen attempt %d SUCCEEDED — %d transactions.",
                    attempt + 1, regen_sb["total"],
                )
                return regen_comps, regen_seqs, True

            components = regen_comps
            sequences = regen_seqs
            sim_log = regen_sim_log
            scoreboard = regen_sb

        log.warning(
            "[Smoke Test] All %d driver regen attempts produced 0 transactions.",
            _SMOKE_TEST_REGEN_ATTEMPTS,
        )
    else:
        log.info(
            "[Smoke Test] All drivers/monitors are template-protected — "
            "skipping driver regen, trying sequence regen."
        )

    # ── Strategy 2: Sequence regeneration (Phase 4B re-run) ──────
    log.info("[Smoke Test] Attempting sequence regeneration fallback.")
    failure_ctx = (
        "Scoreboard received 0 transactions after simulation. "
        "The driver and monitor are correct (template-generated), but the "
        "test sequences do not produce any observable DUT output. "
        "The DUT needs complete, valid protocol transactions to produce results. "
        "Generate sequences that perform full operations the DUT can complete."
    )

    seq_result = try_regenerate_sequences(
        sim_log=sim_log,
        components=components,
        sequences=sequences,
        blueprint=blueprint,
        structured_spec=structured_spec,
        config=config,
        module_name=module_name,
        final_dir=final_dir,
        filelist_name=filelist_name,
        state=state,
        failure_context=failure_ctx,
    )

    if seq_result is not None:
        regen_comps, regen_seqs, regen_sim_log = seq_result
        log.info("[Smoke Test] Sequence regen SUCCEEDED.")
        return regen_comps, regen_seqs, True

    log.warning("[Smoke Test] Both driver and sequence regen exhausted — giving up.")
    return components, sequences, False
