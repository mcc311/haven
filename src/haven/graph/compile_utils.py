"""Compile-check shared utilities (used by Phase 5 and Phase 6)."""

from __future__ import annotations

import logging
import re
import shutil
import tempfile
from pathlib import Path

from haven.dsl.codegen import DSLCodegen
from haven.dsl.schema import DSLSequenceSet
from haven.eda.vcs_utils import vcs_syntax_check
from haven.graph.state import HAVENState
from haven.phases.testbench_generator import ComponentOutput, agent_comp_key
from haven.utils.llm_client import LLMClient
from haven.utils.sv_fixups import qualify_bare_enums

log = logging.getLogger(__name__)


# Template-generated components — NEVER modify via LLM.
# These are deterministic and correct by construction.  Errors
# referencing them are caused by LLM-generated components.
_TEMPLATE_COMPONENTS = frozenset({
    "interface", "sequencer", "agent", "scoreboard",
    "env", "test", "top", "pkg", "filelist",
})

# Fix in dependency order — fixing a foundation component may resolve
# downstream errors.
_FIX_PRIORITY: dict[str, int] = {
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


def get_fix_priority(name: str) -> int:
    """Get fix priority for a component key, including per-agent keys."""
    if name in _FIX_PRIORITY:
        return _FIX_PRIORITY[name]
    # Per-agent: extract comp_type from "agent_name__comp_type"
    if "__" in name:
        comp_type = name.split("__", 1)[1]
        return _FIX_PRIORITY.get(comp_type, 99)
    return 99


def build_protected_set(blueprint: dict, components: dict | None = None) -> frozenset[str]:
    """Build the set of template-generated (protected) component keys.

    Includes both the standard single-agent templates, per-agent
    template components (sequencer, agent), and protocol-template-generated
    driver/monitor components for multi-agent designs.
    """
    base = set(_TEMPLATE_COMPONENTS)
    agents = blueprint.get("topology", {}).get("agents", [])
    if len(agents) > 1:
        for a in agents:
            base.add(agent_comp_key(a["name"], "sequencer"))
            base.add(agent_comp_key(a["name"], "agent"))
    # Detect protocol-template-generated components by their comment header
    if components:
        for key, code in components.items():
            if code.startswith("// Template-generated"):
                base.add(key)
    return frozenset(base)


def get_driver_keys(components: dict, blueprint: dict) -> list[str]:
    """Return all driver component keys (single-agent or per-agent)."""
    agents = blueprint.get("topology", {}).get("agents", [])
    if len(agents) > 1:
        return [
            agent_comp_key(a["name"], "driver")
            for a in agents
            if a.get("mode") != "passive"
            and agent_comp_key(a["name"], "driver") in components
        ]
    return ["driver"] if "driver" in components else []


def get_monitor_keys(components: dict, blueprint: dict) -> list[str]:
    """Return all monitor component keys (single-agent or per-agent)."""
    agents = blueprint.get("topology", {}).get("agents", [])
    if len(agents) > 1:
        return [
            agent_comp_key(a["name"], "monitor")
            for a in agents
            if agent_comp_key(a["name"], "monitor") in components
        ]
    return ["monitor"] if "monitor" in components else []


def get_primary_agent_name(blueprint: dict) -> str:
    """Return the name of the primary (first active) agent, or empty string."""
    agents = blueprint.get("topology", {}).get("agents", [])
    if len(agents) <= 1:
        return ""
    return next(
        (a["name"] for a in agents if a.get("mode", "active") != "passive"),
        agents[0]["name"] if agents else "",
    )


def all_drivers_protected(components: dict[str, str], blueprint: dict) -> bool:
    """Return True if ALL driver+monitor components are template-protected.

    When all drivers/monitors are template-generated, driver/monitor regeneration
    is a no-op.  The system should instead try regenerating *sequences*.
    """
    driver_keys = get_driver_keys(components, blueprint)
    monitor_keys = get_monitor_keys(components, blueprint)
    targets = driver_keys + monitor_keys
    if not targets:
        return True
    return all(
        components.get(k, "").startswith("// Template-generated")
        for k in targets
    )


def write_check_files(
    final_dir: Path,
    module_name: str,
    components: dict[str, str],
    sequences: list[str],
    bfm_components: dict[str, str] | None = None,
) -> None:
    """Write all generated files to *final_dir*."""
    for name, code in components.items():
        ext = ".f" if name == "filelist" else ".sv"
        (final_dir / f"{module_name}_{name}{ext}").write_text(code)
    for i, code in enumerate(sequences):
        (final_dir / f"sequence_{i + 1}.sv").write_text(code)
    # Write BFM modules
    if bfm_components:
        for name, code in bfm_components.items():
            (final_dir / f"{name}.sv").write_text(code)


def write_check_filelist(
    final_dir: Path, module_name: str, *, filelist_content: str | None = None,
) -> str:
    """Write a filelist for syntax checking and return its name.

    When *filelist_content* is provided (the real filelist with RTL paths),
    uses it directly so Phase 5 catches port mismatches against RTL.
    Falls back to DUT-less filelist for backward compatibility.
    """
    if filelist_content:
        filelist = filelist_content
    else:
        filelist = f"+incdir+.\n\n{module_name}_interface.sv\n{module_name}_pkg.sv\n"
    fname = "_check_filelist.f"
    (final_dir / fname).write_text(filelist)
    return fname


def parse_error_components(
    errors: list[str],
    module_name: str,
    components: dict[str, str],
    num_sequences: int,
    protected: frozenset[str] | None = None,
) -> list[tuple[str, str]]:
    """Parse VCS errors to identify affected components.

    Returns a priority-sorted list of ``(component_type, key)`` tuples where:
    - component_type is e.g. ``"driver"``, ``"sequence"``
    - key is the dict key in *components* or ``"seq:3"`` for sequence index

    Extracts ALL filenames referenced in each error block, maps them to
    components, and sorts by dependency priority so foundation components
    (interface, seq_item) are fixed before downstream ones (scoreboard, test).
    """
    prefix = f"{module_name}_"

    seq_indices: set[int] = set()
    comp_names: set[str] = set()

    for err in errors:
        # Find all .sv filenames referenced in this error block
        for match in re.finditer(r'(\w+)\.sv', err):
            fname = match.group(1)

            # sequence_N → collect index
            seq_match = re.match(r'sequence_(\d+)', fname)
            if seq_match:
                idx = int(seq_match.group(1))
                if 1 <= idx <= num_sequences:
                    seq_indices.add(idx)
                continue

            # {module}_driver → driver
            comp_name = fname
            if comp_name.startswith(prefix):
                comp_name = comp_name[len(prefix):]

            _protected = protected if protected is not None else _TEMPLATE_COMPONENTS
            if comp_name in components and comp_name not in _protected:
                comp_names.add(comp_name)

    # Build result: components first (sorted by priority), then sequences
    result: list[tuple[str, str]] = []
    for name in sorted(comp_names, key=get_fix_priority):
        result.append((name, name))
    for idx in sorted(seq_indices):
        result.append(("sequence", f"seq:{idx}"))

    return result


def fix_component(
    llm: LLMClient,
    comp_name: str,
    code: str,
    errors: list[str],
) -> str:
    """Use LLM to fix compile errors in a single component."""
    prompt_text = llm.load_prompt("fix_component")
    # Filter errors to those referencing this component
    relevant = [e for e in errors if comp_name in e.lower() or True]
    prompt = prompt_text.format(
        component_name=comp_name,
        current_code=code,
        error_messages="\n".join(relevant[:30]),  # cap to avoid prompt overflow
    )
    result = llm.call_structured(prompt, ComponentOutput)
    return result.code


def broadcast_sequence_fix(
    original: str,
    fixed: str,
    sequences: list[str],
    fixed_idx: int,
) -> list[str]:
    """Apply a structural fix from one sequence to all similar sequences.

    Uses the original->fixed diff to learn the fix pattern, then applies
    a Python-based structural fix (declaration hoisting) to all sequences
    that show the same issue.
    """
    # Detect if the fix was "move declarations to top of task body"
    orig_has_late_decl = has_late_declarations(original)
    fixed_has_late_decl = has_late_declarations(fixed)

    if orig_has_late_decl and not fixed_has_late_decl:
        # The fix was declaration hoisting — apply to all sequences
        count = 0
        for i, seq in enumerate(sequences):
            if i == fixed_idx:
                continue
            if has_late_declarations(seq):
                sequences[i] = hoist_declarations(seq)
                count += 1
        if count:
            log.info("[Compile Check] Hoisted declarations in %d additional sequences.", count)

    return sequences


def has_late_declarations(code: str) -> bool:
    """Check if a SV task body has variable declarations after statements."""
    in_body = False
    seen_statement = False
    for line in code.splitlines():
        stripped = line.strip()
        if re.match(r'task\s+body\s*\(', stripped):
            in_body = True
            seen_statement = False
            continue
        if stripped == "endtask":
            in_body = False
            continue
        if not in_body or not stripped or stripped.startswith("//"):
            continue
        # Declaration patterns: type followed by identifier
        is_decl = bool(re.match(
            r'(logic|bit|int|reg|wire|string|real|time|'
            r'\w+_seq_item|virtual\s+\w+)\s+\w+',
            stripped,
        ))
        if is_decl and seen_statement:
            return True
        if not is_decl:
            seen_statement = True
    return False


def hoist_declarations(code: str) -> str:
    """Move local variable declarations to the top of task body()."""
    lines = code.splitlines()
    result: list[str] = []
    body_decls: list[str] = []
    body_stmts: list[str] = []
    in_body = False

    for i, line in enumerate(lines):
        stripped = line.strip()
        if re.match(r'task\s+body\s*\(', stripped):
            in_body = True
            result.append(line)
            continue
        if stripped == "endtask" and in_body:
            # Flush: declarations first, then statements
            result.extend(body_decls)
            result.extend(body_stmts)
            result.append(line)
            in_body = False
            body_decls = []
            body_stmts = []
            continue
        if not in_body:
            result.append(line)
            continue

        # Inside body: classify as declaration or statement
        is_decl = bool(re.match(
            r'\s*(logic|bit|int|reg|wire|string|real|time|'
            r'\w+_seq_item|virtual\s+\w+)\s+\w+',
            line,
        ))
        if is_decl:
            body_decls.append(line)
        else:
            body_stmts.append(line)

    return "\n".join(result)


def compile_check_seq_item(
    state: HAVENState,
    components: dict[str, str],
    max_attempts: int = 3,
) -> dict[str, str]:
    """Compile-check interface + seq_item in isolation before Phase 4 codegen.

    Ensures seq_item is syntactically valid before DSL codegen consumes its
    field names.  Fixes are scoped to seq_item only (interface is template-
    protected).

    NOTE: assumes template drivers; LLM drivers may need re-gen if seq_item
    changes here.

    Returns updated *components* dict with a verified seq_item.
    """
    config = state.get("config", {})
    module_name = state.get("task", {}).get("module_name", "DUT")
    interface_code = components.get("interface", "")
    seq_item_code = components.get("seq_item", "")

    if not seq_item_code:
        return components

    tmp_dir = Path(tempfile.mkdtemp(prefix="haven_seqitem_"))
    try:
        # Write interface (seq_item may reference interface typedefs)
        (tmp_dir / f"{module_name}_interface.sv").write_text(interface_code)
        # Write seq_item
        (tmp_dir / f"{module_name}_seq_item.sv").write_text(seq_item_code)
        # Write minimal package that includes only seq_item
        pkg_code = (
            f"package {module_name}_pkg;\n"
            f"  import uvm_pkg::*;\n"
            f"  `include \"uvm_macros.svh\"\n"
            f"  `include \"{module_name}_seq_item.sv\"\n"
            f"endpackage\n"
        )
        (tmp_dir / f"{module_name}_pkg.sv").write_text(pkg_code)
        # Write minimal filelist
        filelist = (
            f"+incdir+.\n\n"
            f"{module_name}_interface.sv\n"
            f"{module_name}_pkg.sv\n"
        )
        filelist_name = "_seqitem_check.f"
        (tmp_dir / filelist_name).write_text(filelist)

        llm: LLMClient | None = None

        for attempt in range(max_attempts):
            result = vcs_syntax_check(filelist_name, str(tmp_dir), config=config)
            if result["ok"]:
                log.info(
                    "[Phase 3.5] seq_item compile check PASS (attempt %d/%d).",
                    attempt + 1, max_attempts,
                )
                return components

            log.warning(
                "[Phase 3.5] seq_item compile check FAIL (attempt %d/%d): %d errors.",
                attempt + 1, max_attempts, len(result["errors"]),
            )

            if attempt + 1 >= max_attempts:
                log.error("[Phase 3.5] seq_item compile check exhausted — proceeding with best-effort.")
                break

            # LLM fix seq_item
            if llm is None:
                llm = LLMClient.for_coding(config)
            components["seq_item"] = fix_component(
                llm, "seq_item", components["seq_item"], result["errors"],
            )
            # Re-apply rand qualifier fixup (LLM fix may have altered rand/non-rand)
            blueprint = state.get("blueprint", {})
            if blueprint:
                from haven.phases.testbench_generator import _fix_rand_qualifiers
                components["seq_item"] = _fix_rand_qualifiers(
                    components["seq_item"], blueprint,
                )
            # Re-write fixed seq_item for next attempt
            (tmp_dir / f"{module_name}_seq_item.sv").write_text(components["seq_item"])

        return components
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def resync_sequences(state: HAVENState, components: dict[str, str]) -> list[str]:
    """Re-run DSL codegen with the current (fixed) seq_item.

    Pure Python -- no LLM call. Uses stored DSL definitions from state
    to regenerate SystemVerilog sequences that match the current seq_item
    field names.

    Returns new sequence list, or the original sequences if re-sync
    cannot be performed (e.g. no stored DSL definitions).
    """
    dsl_raw = state.get("dsl_sequences")
    if not dsl_raw:
        log.warning("[Re-sync] No stored dsl_sequences -- skipping re-sync.")
        return list(state.get("sequences", []))

    module_name = state.get("task", {}).get("module_name", "DUT")
    seq_item_code = components.get("seq_item", "")
    blueprint = state.get("blueprint", {})

    # Reconstruct DSL definitions
    dsl_set = DSLSequenceSet(**dsl_raw)

    # Reconstruct bus mapping from protocol_flows
    from haven.phases.protocol_flow_extractor import ProtocolFlows
    pf_dict = state.get("protocol_flows", {})
    protocol_flows = ProtocolFlows(**pf_dict) if pf_dict else ProtocolFlows()
    bus_mapping = protocol_flows.bus_field_mapping

    seq_item_fields = blueprint.get("data_contracts", {}).get("seq_item_fields", [])
    bfm_configs = blueprint.get("bfm_configs", [])

    # Re-run deterministic codegen
    codegen = DSLCodegen()
    sequences = codegen.generate(
        dsl_set, bus_mapping, seq_item_fields,
        seq_item_code=seq_item_code,
        bfm_configs=bfm_configs,
    )

    # Post-processing: qualify bare enums (same as Phase 4C)
    if seq_item_code:
        sequences = qualify_bare_enums(sequences, seq_item_code, module_name)

    log.info("[Re-sync] Regenerated %d sequences from stored DSL definitions.", len(sequences))
    return sequences
