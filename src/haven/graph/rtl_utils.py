"""RTL parsing, port extraction, and width expression resolution."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from haven.graph.state import HAVENState

log = logging.getLogger(__name__)


_param_cache: dict[str, int] = {}


def collect_defines(rtl_files: list[str]) -> set[str]:
    """Collect all `define names from RTL source files (excludes commented-out defines)."""
    defines: set[str] = set()
    define_re = re.compile(r"^\s*`define\s+(\w+)")
    for f in rtl_files:
        try:
            for line in Path(f).read_text(errors="ignore").splitlines():
                stripped = line.lstrip()
                # Skip comments (// or lines starting with //)
                if stripped.startswith("//"):
                    continue
                m = define_re.match(line)
                if m:
                    defines.add(m.group(1))
        except OSError:
            continue
    return defines


def preprocess_ifdefs(code: str, defines: set[str]) -> str:
    """Resolve `ifdef/`ifndef/`else/`endif blocks using known defines.

    Only handles single-level and nested ifdef/ifndef. Strips inactive
    branches so that port extraction sees only the active code.
    """
    lines = code.splitlines(keepends=True)
    result: list[str] = []
    # Stack of (active, seen_active) — active=True means we're in a live branch
    stack: list[tuple[bool, bool]] = []

    ifdef_re = re.compile(r"^\s*`ifdef\s+(\w+)")
    ifndef_re = re.compile(r"^\s*`ifndef\s+(\w+)")
    else_re = re.compile(r"^\s*`else\b")
    endif_re = re.compile(r"^\s*`endif\b")

    for line in lines:
        m_ifdef = ifdef_re.match(line)
        m_ifndef = ifndef_re.match(line)
        m_else = else_re.match(line)
        m_endif = endif_re.match(line)

        if m_ifdef:
            name = m_ifdef.group(1)
            parent_active = all(a for a, _ in stack) if stack else True
            branch_active = parent_active and (name in defines)
            stack.append((branch_active, branch_active))
            continue
        elif m_ifndef:
            name = m_ifndef.group(1)
            parent_active = all(a for a, _ in stack) if stack else True
            branch_active = parent_active and (name not in defines)
            stack.append((branch_active, branch_active))
            continue
        elif m_else:
            if stack:
                active, seen_active = stack[-1]
                parent_active = all(a for a, _ in stack[:-1]) if len(stack) > 1 else True
                new_active = parent_active and not seen_active
                stack[-1] = (new_active, seen_active or new_active)
            continue
        elif m_endif:
            if stack:
                stack.pop()
            continue

        # Include line only if all stack levels are active
        if all(a for a, _ in stack) if stack else True:
            result.append(line)

    return "".join(result)


def extract_rtl_ports(dut_code: str, module_name: str) -> list[dict]:
    """Extract port declarations from RTL source code.

    Handles both ANSI-style (ports in header) and old-style Verilog
    (ports declared in module body). Handles parameterized widths by
    defaulting to width=32 when expression can't be parsed.
    """
    # Strip comments to avoid false matches (e.g. "/* output from can_bsp */")
    dut_code = re.sub(r"/\*.*?\*/", " ", dut_code, flags=re.DOTALL)
    dut_code = re.sub(r"//[^\n]*", "", dut_code)

    # Populate parameter cache for width resolution
    _param_cache.clear()
    for pm in re.finditer(r"\bparameter\s+(?:\w+\s+)?(\w+)\s*=\s*(\d+)", dut_code):
        _param_cache[pm.group(1)] = int(pm.group(2))

    m = re.search(rf"\bmodule\s+{re.escape(module_name)}\b", dut_code)
    if not m:
        return []

    semi = dut_code.find(");", m.start())
    if semi == -1:
        return []

    # Try ANSI-style first (ports in header)
    header = dut_code[m.start():semi + 2]
    port_re = re.compile(
        r"(input|output|inout)\s+"
        r"(?:wire|reg|logic)?\s*"
        r"(?:\[([^\]]+)\])?\s*"  # flexible width expression
        r"(\w+)",
    )

    ports = []
    for match in port_re.finditer(header):
        direction, width_expr, name = match.groups()
        width, high_bit, low_bit = _parse_width_expr_full(width_expr) if width_expr else (1, 0, 0)
        port: dict = {"name": name, "width": width, "direction": direction}
        if low_bit > 0:
            port["high_bit"] = high_bit
            port["low_bit"] = low_bit
        ports.append(port)

    # Old-style: port directions in module body
    if not ports:
        body_end = dut_code.find("endmodule", semi)
        if body_end == -1:
            body_end = len(dut_code)
        body = dut_code[semi + 2:body_end]
        # Old-style Verilog allows comma-separated names:
        #   input  [31:0]  in;
        #   input           in_ready, is_last;
        # The simple port_re only captures the first name. Use a more
        # comprehensive regex that grabs the entire declaration up to ';'.
        old_port_re = re.compile(
            r"(input|output|inout)\s+"
            r"(?:wire|reg|logic)?\s*"
            r"(?:\[([^\]]+)\])?\s*"   # optional width
            r"([^;]+)",               # all port names until semicolon
        )
        for match in old_port_re.finditer(body):
            direction, width_expr, names_str = match.groups()
            width, high_bit, low_bit = _parse_width_expr_full(width_expr) if width_expr else (1, 0, 0)
            for raw_name in names_str.split(","):
                name = raw_name.strip()
                if not name or not re.match(r"^\w+$", name):
                    continue
                port: dict = {"name": name, "width": width, "direction": direction}
                if low_bit > 0:
                    port["high_bit"] = high_bit
                    port["low_bit"] = low_bit
                ports.append(port)

    return ports


def parse_width_expr(expr: str) -> int:
    """Parse a Verilog width expression like '31:0', 'APP_AW-1:0', etc.

    Returns bit width. Falls back to 32 for unparseable expressions.
    Uses ``_param_cache`` (populated by ``extract_rtl_ports``) to resolve
    parameterized widths.
    """
    w, _, _ = _parse_width_expr_full(expr)
    return w


def _parse_width_expr_full(expr: str) -> tuple[int, int, int]:
    """Parse a Verilog width expression and return (width, high_bit, low_bit).

    For ``[11:2]`` returns ``(10, 11, 2)``.
    For ``[31:0]`` returns ``(32, 31, 0)``.
    When *low_bit* > 0 the RTL port is word-addressed (common in Wishbone).
    """
    if not expr:
        return (1, 0, 0)
    parts = expr.split(":")
    if len(parts) != 2:
        return (32, 31, 0)  # can't parse, assume 32
    msb_str, lsb_str = parts[0].strip(), parts[1].strip()
    try:
        msb = int(msb_str)
        lsb = int(lsb_str)
        return (abs(msb - lsb) + 1, max(msb, lsb), min(msb, lsb))
    except ValueError:
        pass
    # Try resolving parameterized width (e.g. "SDR_DW-1")
    try:
        resolved = _resolve_param_expr(msb_str)
        lsb = int(lsb_str)
        return (abs(resolved - lsb) + 1, max(resolved, lsb), min(resolved, lsb))
    except (ValueError, KeyError):
        return (32, 31, 0)


def _resolve_param_expr(expr: str) -> int:
    """Resolve a simple parameter expression like 'SDR_DW-1' using _param_cache."""
    expr = expr.strip()
    # Direct integer
    try:
        return int(expr)
    except ValueError:
        pass
    # PARAM-N or PARAM+N
    m = re.match(r"(\w+)\s*([+-])\s*(\d+)$", expr)
    if m:
        param, op, val = m.group(1), m.group(2), int(m.group(3))
        if param in _param_cache:
            return _param_cache[param] + val if op == "+" else _param_cache[param] - val
    # Bare parameter
    if expr in _param_cache:
        return _param_cache[expr]
    raise ValueError(f"Cannot resolve: {expr}")


def validate_blueprint_ports(state: HAVENState) -> None:
    """Cross-check blueprint IO against actual RTL ports and fix mismatches.

    The LLM sometimes extracts port names from the spec that don't exist
    on the actual RTL top module (e.g. config ports from a wrapper spec
    applied to an inner module). This function reads the RTL to get ground
    truth ports and reconciles the blueprint.
    """
    task = state.get("task", {})
    rtl_files = task.get("rtl_files", [])
    module_name = task.get("module_name", "")
    blueprint = state.get("blueprint", {})

    if not rtl_files or not module_name:
        return

    # Find the RTL file containing the top module
    dut_code = None
    for f in rtl_files:
        try:
            content = Path(f).read_text(errors="ignore")
            if re.search(rf"\bmodule\s+{re.escape(module_name)}\b", content):
                dut_code = content
                break
        except OSError:
            continue

    if not dut_code:
        return

    # Preprocess: resolve ifdef/ifndef blocks using defines from all RTL files
    defines = collect_defines(rtl_files)
    dut_code = preprocess_ifdefs(dut_code, defines)

    # Parse actual RTL ports (handles both ANSI and old-style Verilog)
    rtl_ports = extract_rtl_ports(dut_code, module_name)
    if not rtl_ports:
        return

    rtl_port_names = {p["name"] for p in rtl_ports}
    rtl_inputs = {p["name"] for p in rtl_ports if p["direction"] == "input"}
    rtl_outputs = {p["name"] for p in rtl_ports if p["direction"] == "output"}
    rtl_inouts = {p["name"] for p in rtl_ports if p["direction"] == "inout"}

    # Exclude clock/reset from missing detection — they're handled separately
    clock_port = blueprint.get("clock", {}).get("port", "clk")
    reset_name = blueprint.get("reset", {}).get("name", "rst_n")
    infra_ports = {clock_port, reset_name}
    rtl_inputs -= infra_ports
    rtl_outputs -= infra_ports

    io_spec = blueprint.get("io_specification", {})
    bp_inputs = io_spec.get("inputs", [])
    bp_outputs = io_spec.get("outputs", [])
    bp_inouts = io_spec.get("inouts", [])

    bp_input_names = {s["name"] for s in bp_inputs}
    bp_output_names = {s["name"] for s in bp_outputs}
    bp_inout_names = {s["name"] for s in bp_inouts}
    bp_all_names = bp_input_names | bp_output_names | bp_inout_names

    # Detect mismatches
    phantom_inputs = bp_input_names - rtl_port_names
    phantom_outputs = bp_output_names - rtl_port_names
    missing_inputs = rtl_inputs - bp_all_names
    missing_outputs = rtl_outputs - bp_all_names
    missing_inouts = rtl_inouts - bp_all_names
    # Move ports that LLM put in wrong category (e.g. inout listed as output)
    miscat_to_inout = (bp_output_names | bp_input_names) & rtl_inouts

    has_mismatches = any([phantom_inputs, phantom_outputs, missing_inputs,
                          missing_outputs, missing_inouts, miscat_to_inout])

    if phantom_inputs:
        log.warning(
            "[Phase 2 RTL validation] Removing %d phantom input ports not in RTL: %s",
            len(phantom_inputs), phantom_inputs,
        )
    if phantom_outputs:
        log.warning(
            "[Phase 2 RTL validation] Removing %d phantom output ports not in RTL: %s",
            len(phantom_outputs), phantom_outputs,
        )

    # Remove phantom ports from blueprint
    bp_inputs = [s for s in bp_inputs if s["name"] not in phantom_inputs]
    bp_outputs = [s for s in bp_outputs if s["name"] not in phantom_outputs]

    # Move miscategorized ports to inout
    if miscat_to_inout:
        rtl_port_map_tmp = {p["name"]: p for p in rtl_ports}
        for name in sorted(miscat_to_inout):
            bp_inputs = [s for s in bp_inputs if s["name"] != name]
            bp_outputs = [s for s in bp_outputs if s["name"] != name]
            p = rtl_port_map_tmp[name]
            bp_inouts.append({"name": name, "width": p["width"], "direction": "inout"})
            log.info("[Phase 2 RTL validation] Moved port to inout: %s (width %d)", name, p["width"])

    # Add missing RTL ports to blueprint
    rtl_port_map = {p["name"]: p for p in rtl_ports}
    for name in sorted(missing_inputs):
        p = rtl_port_map[name]
        entry: dict = {"name": name, "width": p["width"], "direction": "input"}
        if "high_bit" in p:
            entry["high_bit"] = p["high_bit"]
            entry["low_bit"] = p["low_bit"]
        bp_inputs.append(entry)
        log.info("[Phase 2 RTL validation] Added missing input port: %s (width %d)", name, p["width"])
    for name in sorted(missing_outputs):
        p = rtl_port_map[name]
        entry = {"name": name, "width": p["width"], "direction": "output"}
        if "high_bit" in p:
            entry["high_bit"] = p["high_bit"]
            entry["low_bit"] = p["low_bit"]
        bp_outputs.append(entry)
        log.info("[Phase 2 RTL validation] Added missing output port: %s (width %d)", name, p["width"])
    for name in sorted(missing_inouts):
        p = rtl_port_map[name]
        entry = {"name": name, "width": p["width"], "direction": "inout"}
        if "high_bit" in p:
            entry["high_bit"] = p["high_bit"]
            entry["low_bit"] = p["low_bit"]
        bp_inouts.append(entry)
        log.info("[Phase 2 RTL validation] Added missing inout port: %s (width %d)", name, p["width"])

    # ── Open-drain pad detection (I2C pattern) ─────────────────────
    # If an input *_pad_i has matching *_pad_o and *_padoen_o outputs,
    # the physical wire is bidirectional → reclassify as inout so the
    # interface declares it as `wire` (required for BFM inout connection).
    bp_output_names_updated = {s["name"] for s in bp_outputs}
    promote_to_inout: list[dict] = []
    for sig in list(bp_inputs):
        if sig["name"].endswith("_pad_i"):
            stem = sig["name"][: -len("_pad_i")]  # e.g. "sda"
            pad_o = f"{stem}_pad_o"
            padoen_o = f"{stem}_padoen_o"
            if pad_o in bp_output_names_updated and padoen_o in bp_output_names_updated:
                bp_inputs.remove(sig)
                inout_entry = {**sig, "direction": "inout"}
                bp_inouts.append(inout_entry)
                promote_to_inout.append(inout_entry)
                log.info(
                    "[Phase 2 RTL validation] Promoted open-drain pad %s to inout "
                    "(matching %s + %s found)",
                    sig["name"], pad_o, padoen_o,
                )

    io_spec["inputs"] = bp_inputs
    io_spec["outputs"] = bp_outputs
    io_spec["inouts"] = bp_inouts

    # Propagate RTL port range (high_bit/low_bit) and width to ALL blueprint ports.
    # LLM-extracted ports only have 'width' (from spec); the RTL may have non-zero
    # low_bit (e.g. [11:2] for word-addressed Wishbone).
    for port_list in (bp_inputs, bp_outputs, bp_inouts):
        for sig in port_list:
            rtl_p = rtl_port_map.get(sig["name"])
            if rtl_p:
                sig["width"] = rtl_p["width"]
                if "high_bit" in rtl_p:
                    sig["high_bit"] = rtl_p["high_bit"]
                    sig["low_bit"] = rtl_p["low_bit"]
                else:
                    sig.pop("high_bit", None)
                    sig.pop("low_bit", None)

    # Also update agent signal lists — remove signals that don't exist in RTL
    for agent in blueprint.get("topology", {}).get("agents", []):
        for key in ("input_signals", "output_signals"):
            if key in agent:
                orig = agent[key]
                agent[key] = [s for s in orig if s in rtl_port_names]
                removed = set(orig) - set(agent[key])
                if removed:
                    log.info(
                        "[Phase 2 RTL validation] Removed phantom signals from agent '%s': %s",
                        agent.get("name", "?"), removed,
                    )

    # ── Reconcile seq_item_fields with io_specification ─────────────
    # The LLM sometimes excludes essential input ports from seq_item_fields
    # (e.g. marking them as "handshake/control"), or marks them non-rand.
    # Ensure every input port (except clock/reset) has a corresponding
    # rand seq_item_field, so the driver can drive them.
    data_contracts = blueprint.get("data_contracts", {})
    seq_fields: list[dict] = data_contracts.get("seq_item_fields", [])
    seq_field_names = {f["name"] for f in seq_fields}
    input_names = {s["name"] for s in bp_inputs}

    added_fields = []
    for sig in bp_inputs:
        name = sig["name"]
        if name in infra_ports:
            continue
        if name not in seq_field_names:
            # Missing entirely — add as rand input
            new_field = {
                "name": name,
                "type": "bit",
                "width": sig["width"],
                "direction": "input",
                "is_rand": True,
                "constraints": [],
            }
            seq_fields.append(new_field)
            added_fields.append(name)
        else:
            # Present but maybe non-rand — force rand for input signals
            for f in seq_fields:
                if f["name"] == name and f.get("direction") == "input" and not f.get("is_rand"):
                    f["is_rand"] = True
                    log.info(
                        "[Phase 2 RTL validation] Forced is_rand=True for input field: %s",
                        name,
                    )

    if added_fields:
        log.info(
            "[Phase 2 RTL validation] Added %d missing input fields to seq_item_fields: %s",
            len(added_fields), added_fields,
        )
    data_contracts["seq_item_fields"] = seq_fields

    log.info(
        "[Phase 2 RTL validation] Blueprint IO reconciled: %d inputs, %d outputs (RTL has %d ports)",
        len(bp_inputs), len(bp_outputs), len(rtl_ports),
    )
