"""Phase 3: Testbench Generation — Blueprint to UVM components (Template + LLM)."""

from __future__ import annotations

import copy
import json
import logging
import re

from pydantic import BaseModel

from haven.phases.arch_assist import ArchAssist
from haven.utils.llm_client import LLMClient
from haven.utils.protocol_driver_renderer import ProtocolDriverRenderer
from haven.utils.template_engine import TemplateEngine

log = logging.getLogger(__name__)


# ── Clock/reset filtering ─────────────────────────────────────

_RE_PURE_CLK = re.compile(r'^(\w+_)?(a?clk|clock)((_\w+)?_[io])?$', re.IGNORECASE)
_RE_PURE_RST = re.compile(r'^(\w+_)?(a?rst|reset)(_?n)?(_?[io])?$', re.IGNORECASE)


def is_infra_signal(name: str, clock_port: str, reset_name: str) -> bool:
    """Return True if *name* is a clock or reset signal.

    Uses config ground-truth (exact match) plus a tight heuristic that only
    matches pure clock/reset names — NOT config registers like ``clk_div``,
    ``rst_mode``, ``clk_enable``, or ``clkout_o``.
    """
    if name in (clock_port, reset_name):
        return True
    return bool(_RE_PURE_CLK.match(name) or _RE_PURE_RST.match(name))


def filter_infra_signals(blueprint: dict) -> dict:
    """Return a shallow copy of *blueprint* with clk/rst removed from seq_item_fields.

    Clock and reset signals are testbench infrastructure — they must NOT appear
    in the seq_item (which would cause the driver to drive them, creating
    multi-driver conflicts and 0 transactions).
    """
    fields = blueprint.get("data_contracts", {}).get("seq_item_fields", [])
    if not fields:
        return blueprint

    clock_port = blueprint.get("clock", {}).get("port", "clk")
    reset_name = blueprint.get("reset", {}).get("name", "rst_n")

    filtered = []
    removed = []
    for f in fields:
        name = f.get("name", "")
        if is_infra_signal(name, clock_port, reset_name):
            removed.append(name)
        else:
            filtered.append(f)

    if not removed:
        return blueprint

    log.info(
        "Filtered %d infrastructure signal(s) from seq_item_fields: %s",
        len(removed), ", ".join(removed),
    )
    bp = copy.deepcopy(blueprint)
    bp["data_contracts"]["seq_item_fields"] = filtered
    return bp


def ensure_ref_model_fields(blueprint: dict) -> dict:
    """Ensure seq_item_fields includes every field referenced by ref_model.dpi_call.

    The scoreboard template injects the dpi_call verbatim, so any ``txn.<field>``
    reference must exist in the seq_item.  If the LLM omitted a field, add it as
    a non-rand ``logic [31:0]`` placeholder.
    """
    dpi_call = blueprint.get("ref_model", {}).get("dpi_call", "")
    if not dpi_call:
        return blueprint

    required = set(re.findall(r"txn\.(\w+)", dpi_call))
    if not required:
        return blueprint

    fields = blueprint.get("data_contracts", {}).get("seq_item_fields", [])
    existing_names = {f.get("name", "") for f in fields}
    missing = required - existing_names

    if not missing:
        return blueprint

    log.info(
        "Adding %d missing ref_model field(s) to seq_item_fields: %s",
        len(missing), ", ".join(sorted(missing)),
    )
    bp = copy.deepcopy(blueprint)
    for name in sorted(missing):
        bp["data_contracts"]["seq_item_fields"].append({
            "name": name,
            "type": "logic",
            "width": 32,
            "direction": "internal",
            "is_rand": False,
            "constraints": [],
        })
    return bp


class ComponentOutput(BaseModel):
    """Structured output schema for a single UVM component."""
    code: str  # Pure SystemVerilog: starts with class/module, ends with endclass/endmodule


# Standard component names used by templates and prompts.
# LLM blueprints may prefix these with the design name (e.g. alu_driver).
STANDARD_COMPONENTS = {
    "interface", "seq_item", "sequencer", "driver", "monitor",
    "agent", "subscriber", "scoreboard", "env", "test", "pkg", "top", "filelist",
}

# Canonical assignment — the LLM blueprint *should* return this, but we
# enforce it as a fallback if the LLM deviates.
DEFAULT_TEMPLATE_COMPONENTS = {
    "interface", "sequencer", "agent", "scoreboard",
    "env", "test", "pkg", "top", "filelist",
}
DEFAULT_LLM_COMPONENTS = {"seq_item", "driver", "monitor", "subscriber"}

# pkg and filelist are rendered after Phase 4 (need sequence file list),
# but are included here so they appear in the final component dict.
DEFAULT_GENERATION_ORDER = [
    "interface", "seq_item", "sequencer", "driver", "monitor",
    "agent", "subscriber", "scoreboard", "env", "test", "pkg", "top", "filelist",
]


def _fix_seq_item_net_types(code: str) -> str:
    """Replace Verilog net types (tri, wire, wand, wor) with logic in seq_item.

    LLMs sometimes use ``tri`` for inout ports, which is invalid inside a
    class definition.
    """
    return re.sub(
        r"^(\s*(?:rand\s+)?)(tri|wire|wand|wor)(\s)",
        r"\1logic\3",
        code,
        flags=re.MULTILINE,
    )


def _fix_rand_qualifiers(code: str, blueprint: dict) -> str:
    """Enforce rand/non-rand on seq_item fields according to the blueprint.

    LLMs sometimes omit ``rand`` on input fields (reducing stimulus diversity)
    or add ``rand`` on output fields (wasting solver effort on DUT-driven signals).
    This fixup uses ``data_contracts.seq_item_fields[].is_rand`` as ground truth.
    """
    fields = blueprint.get("data_contracts", {}).get("seq_item_fields", [])
    if not fields:
        return code

    should_rand: set[str] = set()
    should_not_rand: set[str] = set()
    for f in fields:
        name = f.get("name", "")
        if not name:
            continue
        if f.get("is_rand", False):
            should_rand.add(name)
        else:
            should_not_rand.add(name)

    if not should_rand and not should_not_rand:
        return code

    # Match field declarations:  [optional rand]  type  [optional width]  name  [optional array] ;
    _FIELD_RE = re.compile(
        r"^(\s*)(rand\s+)?"
        r"((?:logic|bit|int|integer|reg|byte|shortint|longint|int\s+unsigned|\w+_t)"
        r"(?:\s+unsigned)?)"
        r"(\s*(?:\[.*?\])?)"
        r"\s+(\w+)"
        r"(\s*(?:\[.*?\])?)\s*;",
        re.MULTILINE,
    )

    added_rand = []
    removed_rand = []

    def _replace(m: re.Match) -> str:
        indent = m.group(1)
        has_rand = m.group(2) is not None
        type_str = m.group(3)
        width = m.group(4)
        name = m.group(5)
        array = m.group(6)

        if name in should_rand and not has_rand:
            added_rand.append(name)
            return f"{indent}rand {type_str}{width} {name}{array};"
        if name in should_not_rand and has_rand:
            removed_rand.append(name)
            return f"{indent}{type_str}{width} {name}{array};"
        return m.group(0)

    code = _FIELD_RE.sub(_replace, code)

    if added_rand:
        log.info("Added missing 'rand' to input fields: %s", added_rand)
    if removed_rand:
        log.info("Removed spurious 'rand' from output fields: %s", removed_rand)

    return code


def _fix_class_name(code: str, expected: str, comp_type: str) -> str:
    """Rename an LLM-generated class if it doesn't match the expected name.

    The agent template instantiates components by ``{module}_{agent}__{type}``
    but LLMs sometimes use shorter names like ``{module}_{type}``.
    """
    import re as _re
    pattern = _re.compile(
        r'\bclass\s+(\w+)\s+extends\s+uvm_' + _re.escape(comp_type),
    )
    m = pattern.search(code)
    if m and m.group(1) != expected:
        old_name = m.group(1)
        code = code.replace(old_name, expected)
        log.info("Renamed LLM class %s → %s", old_name, expected)
    return code


def _fix_nonrand_constraints(code: str) -> str:
    """Remove constraints that reference non-rand fields in a seq_item.

    LLMs sometimes add constraints on DUT output signals (non-rand), which
    causes VCS ``Error-[CNST-XZSVE]`` at simulation time.  This function
    parses the field declarations, identifies which are ``rand``, and strips
    any ``constraint`` block whose body *only* references non-rand fields.
    """
    # Collect rand field names
    rand_fields: set[str] = set()
    nonrand_fields: set[str] = set()
    for m in re.finditer(
        r"^\s*(rand\s+)?(?:logic|bit|int|integer|reg|byte|shortint|longint|"
        r"\w+_t)\s*(?:\[.*?\])?\s*(\w+)\s*(?:\[.*?\])?\s*;",
        code, re.MULTILINE,
    ):
        name = m.group(2)
        if m.group(1):  # has "rand" prefix
            rand_fields.add(name)
        else:
            nonrand_fields.add(name)

    if not nonrand_fields:
        return code

    # Find and remove constraint blocks that reference ANY non-rand field.
    # Even mixed constraints like "constraint c { rand_a < nonrand_b; }" will
    # crash with CNST-XZSVE because nonrand_b is X/Z at solve time.
    # Pattern: constraint <name> { <body> }
    removed = []
    def _check_constraint(m: re.Match) -> str:
        cname = m.group(1)
        body = m.group(2)
        # Extract identifiers referenced in the constraint body
        ids_in_body = set(re.findall(r"\b([a-zA-Z_]\w*)\b", body))
        # Filter out SV keywords that look like identifiers
        ids_in_body -= _SV_CONSTRAINT_KEYWORDS
        # Remove if it references ANY non-rand field
        touched_nonrand = ids_in_body & nonrand_fields
        if touched_nonrand:
            removed.append((cname, touched_nonrand))
            return ""
        # Keep if it only references rand fields or unknowns
        return m.group(0)

    fixed = re.sub(
        r"^\s*constraint\s+(\w+)\s*\{([^}]*)\}\s*$",
        _check_constraint, code, flags=re.MULTILINE,
    )

    for cname, fields in removed:
        log.warning(
            "Removed constraint '%s' referencing non-rand fields: %s",
            cname, ", ".join(sorted(fields)),
        )

    return fixed


# SystemVerilog keywords that appear in constraint bodies but aren't field names
_SV_CONSTRAINT_KEYWORDS = frozenset({
    "inside", "dist", "if", "else", "foreach", "with", "solve", "before",
    "soft", "unique", "rand", "randc", "constraint", "return",
    "begin", "end", "int", "bit", "logic", "reg", "byte",
    "shortint", "longint", "integer", "this", "null", "new", "super",
})


def _fix_wide_array_bins(code: str, max_bins: int = 65535) -> str:
    """Replace open array bins on wide ranges that would crash VCS (FCABEL).

    VCS limits array bins to 65535 entries.  An open array bin like
    ``bins data[] = {[32'h1:32'hFFFF_FFFF]};`` expands to ~4 billion bins.
    This function detects such patterns and replaces them with a small set
    of named range bins.
    """
    def _parse_value(s: str) -> int | None:
        """Parse a Verilog numeric literal to int."""
        s = s.strip().replace("_", "")
        m = re.match(r"(\d+)'([hHdDbBoO])([0-9a-fA-F]+)", s)
        if m:
            base_map = {"h": 16, "d": 10, "b": 2, "o": 8}
            return int(m.group(3), base_map[m.group(2).lower()])
        try:
            return int(s, 0)
        except (ValueError, TypeError):
            return None

    def _replace_wide_bin(m: re.Match) -> str:
        indent = m.group(1)
        lo_str, hi_str = m.group(2), m.group(3)
        _ = m.group(4)  # trailing ranges/values after the first range
        lo = _parse_value(lo_str)
        hi = _parse_value(hi_str)
        if lo is None or hi is None:
            return m.group(0)
        span = hi - lo + 1
        if span <= max_bins:
            return m.group(0)
        # Split into 4 named range bins
        q1 = lo + span // 4
        q2 = lo + span // 2
        q3 = lo + 3 * span // 4
        # Determine width prefix from original literal
        width_m = re.match(r"(\d+)'", lo_str.strip().replace("_", ""))
        w = int(width_m.group(1)) if width_m else 32
        fmt = f"{w}'h{{:0{w // 4}X}}"
        return (
            f"{indent}bins range_lo  = {{[{fmt.format(lo)}:{fmt.format(q1)}]}};\n"
            f"{indent}bins range_mid = {{[{fmt.format(q1 + 1)}:{fmt.format(q2)}]}};\n"
            f"{indent}bins range_hi  = {{[{fmt.format(q2 + 1)}:{fmt.format(q3)}]}};\n"
            f"{indent}bins range_top = {{[{fmt.format(q3 + 1)}:{fmt.format(hi)}]}};"
        )

    # Match: bins name[] = {[lo:hi], ...};
    pattern = re.compile(
        r"^(\s*)bins\s+\w+\s*\[\s*\]\s*=\s*\{\s*"
        r"\[\s*([^:\]]+?)\s*:\s*([^:\]]+?)\s*\]"
        r"((?:\s*,\s*\[[^\]]*\])*)"  # optional extra ranges
        r"\s*\}\s*;",
        re.MULTILINE,
    )
    fixed = pattern.sub(_replace_wide_bin, code)
    if fixed != code:
        log.info("Fixed wide array bins in subscriber covergroup (FCABEL prevention).")
    return fixed


def _normalize_component_name(raw_name: str) -> str:
    """Map LLM-generated component names to standard template names.

    Examples:
        ``alu_driver``  → ``driver``
        ``alu_if``      → ``interface``
        ``aes_seq_item`` → ``seq_item``
        ``driver``      → ``driver`` (already standard)
    """
    lower = raw_name.lower()

    # Direct match
    if lower in STANDARD_COMPONENTS:
        return lower

    # Check suffixes: alu_driver → driver, aes_seq_item → seq_item
    for std in STANDARD_COMPONENTS:
        if lower.endswith(f"_{std}"):
            return std

    # Special: *_if → interface
    if lower.endswith("_if"):
        return "interface"

    # ref_model / coverage are not standard template components — pass through
    return lower


# ── Multi-agent helpers ───────────────────────────────────────

# Per-agent component types — each agent gets its own instance of these.
PER_AGENT_COMPONENTS = {"driver", "monitor", "sequencer", "agent", "subscriber"}


def _is_multi_agent(blueprint: dict) -> bool:
    """Return True if the blueprint specifies more than one agent."""
    return blueprint.get("topology", {}).get("num_agents", 1) > 1


def _get_agents(blueprint: dict) -> list[dict]:
    """Return the agent list from topology, or empty list."""
    return blueprint.get("topology", {}).get("agents", [])


def agent_comp_key(agent_name: str, comp_type: str) -> str:
    """Build component dict key for a per-agent component.

    Uses ``__`` (double underscore) as delimiter to avoid collision
    with module names that may contain single underscores.
    """
    return f"{agent_name}__{comp_type}"


class TestbenchGenerator:
    """Generate UVM testbench components from a UVM Blueprint.

    Template engine handles deterministic components (interface, sequencer,
    agent, scoreboard, env, test, top, filelist).  LLM handles semantic
    components (seq_item, driver, monitor, subscriber).

    For multi-agent designs (topology.num_agents > 1), per-agent components
    (driver, monitor, sequencer, agent, subscriber) are generated per-agent
    with keys like ``wb__driver``, ``spi__monitor``.  Shared components
    (interface, seq_item, scoreboard, env) remain single-instance.
    """

    def __init__(self, config: dict | None = None) -> None:
        self._config = config or {}
        self.template_engine = TemplateEngine()
        self.protocol_renderer = ProtocolDriverRenderer()
        self.llm = LLMClient.for_coding(config)
        self.arch_assist = ArchAssist()
        # Ablation Config A: ALL components go to LLM (no templates)
        self._ablation = self._config.get("ablation")
        if self._ablation == "A":
            self._template_components: set[str] = set()
            self._llm_components = STANDARD_COMPONENTS - {"pkg", "filelist", "test"}
            log.info("[Ablation A] All components assigned to LLM (no templates).")
        else:
            self._template_components = DEFAULT_TEMPLATE_COMPONENTS
            self._llm_components = DEFAULT_LLM_COMPONENTS
        # Track which components were generated by protocol templates
        self.protocol_template_keys: set[str] = set()

    def _try_protocol_template(
        self, comp_type: str, blueprint: dict,
        *, agent_name: str | None = None,
    ) -> str | None:
        """Try to render driver/monitor from protocol template.

        Returns rendered code if a protocol template matches, None otherwise.
        Ablation mode A skips protocol templates (all LLM).

        For multi-agent designs, only applies the Wishbone template to agents
        whose signals overlap with bus_field_mapping (cyc/stb/ack signals).
        Non-Wishbone agents (MII, MDIO, SPI slave, etc.) fall back to LLM.
        """
        if self._ablation == "A":
            return None
        if comp_type not in ("driver", "monitor"):
            return None
        if not self.protocol_renderer.can_render(blueprint, comp_type):
            return None

        # For multi-agent designs, check if this agent's signals match the bus
        if agent_name is not None:
            agents = blueprint.get("topology", {}).get("agents", [])
            agent_def = next((a for a in agents if a["name"] == agent_name), None)
            if agent_def:
                agent_sigs = set(
                    agent_def.get("input_signals", [])
                    + agent_def.get("output_signals", [])
                )
                pf = blueprint.get("protocol_flows") or {}
                bfm = pf.get("bus_field_mapping") or {}
                bus_sigs = {
                    bfm.get("cyc", ""), bfm.get("stb", ""),
                    bfm.get("ack", ""), bfm.get("addr", ""),
                } - {""}
                if bus_sigs and not (agent_sigs & bus_sigs):
                    # Non-bus agent: use generic monitor template (deterministic)
                    # instead of LLM to avoid hallucinated field names
                    if comp_type == "monitor":
                        try:
                            code = self.protocol_renderer.render_agent_monitor(
                                blueprint, agent_def,
                            )
                            log.info(
                                "Generic-template-generated: monitor (agent=%s)",
                                agent_name,
                            )
                            return code
                        except Exception:
                            log.warning(
                                "Generic monitor template failed for agent=%s — falling back to LLM.",
                                agent_name, exc_info=True,
                            )
                    return None
        try:
            if comp_type == "driver":
                code = self.protocol_renderer.render_driver(
                    blueprint, agent_name=agent_name,
                )
            else:
                code = self.protocol_renderer.render_monitor(
                    blueprint, agent_name=agent_name,
                )
            if code is not None:
                log.info("Protocol-template-generated: %s (agent=%s)", comp_type, agent_name or "primary")
            return code
        except Exception:
            log.warning("Protocol template failed for %s — falling back to LLM.", comp_type, exc_info=True)
            return None

    def run(
        self,
        blueprint: dict,
        structured_spec: dict,
        protocol_flows: dict | None = None,
        *,
        defer_subscriber: bool = False,
    ) -> dict[str, str]:
        """Execute Phase 3.

        Parameters
        ----------
        blueprint:
            UVM Blueprint JSON from Phase 2.
        structured_spec:
            Structured spec JSON from Phase 1.
        protocol_flows:
            Protocol flows from Phase 2B (loopback connections, etc.).
        defer_subscriber:
            If True, skip subscriber generation (caller will generate it
            separately via :meth:`generate_subscriber`, e.g. in parallel
            with sequence generation).

        Returns
        -------
        dict[str, str]
            Mapping of component_name -> generated SystemVerilog code.
            For multi-agent designs, per-agent keys use ``agent__comp``
            format (e.g. ``wb__driver``, ``spi__monitor``).
        """
        self._protocol_flows = protocol_flows or {}
        components: dict[str, str] = {}
        multi = _is_multi_agent(blueprint)
        agents = _get_agents(blueprint)

        # Components that depend on Phase 4 output (sequence file list / class names)
        DEFERRED_COMPONENTS = {"pkg", "filelist", "test"}

        # ── 1. Shared components first ────────────────────────────
        for comp_name in ("interface", "seq_item"):
            if comp_name in DEFERRED_COMPONENTS:
                continue
            if comp_name in self._template_components:
                code = self.template_engine.render(comp_name, blueprint)
                log.info("Template-generated: %s", comp_name)
            elif comp_name in self._llm_components:
                code = self._llm_generate(comp_name, blueprint, structured_spec, components)
                result = self.arch_assist.validate(code, comp_name, blueprint, components)
                if not result.ok:
                    log.warning("Validation failed for %s: %s — regenerating.", comp_name, result.errors)
                    code = self._llm_regenerate(
                        comp_name, blueprint, structured_spec, components, result.errors,
                    )
                if comp_name == "seq_item":
                    code = _fix_seq_item_net_types(code)
                    code = _fix_rand_qualifiers(code, blueprint)
                    code = _fix_nonrand_constraints(code)
                log.info("LLM-generated: %s", comp_name)
            else:
                continue
            components[comp_name] = code

        # ── 2. Per-agent components ───────────────────────────────
        module_name = blueprint.get("module_name", "DUT")
        if multi:
            for agent in agents:
                name = agent["name"]
                mode = agent.get("mode", "active")
                agent_comps = ["sequencer", "driver", "monitor"]
                if not defer_subscriber:
                    agent_comps.append("subscriber")
                for comp_type in agent_comps:
                    if mode == "passive" and comp_type in ("driver", "sequencer"):
                        continue
                    if mode == "reactive" and comp_type == "sequencer":
                        continue
                    key = agent_comp_key(name, comp_type)
                    # Reactive agents use a special driver prompt
                    if mode == "reactive" and comp_type == "driver":
                        code = self._llm_generate_reactive_driver(
                            agent, blueprint, structured_spec, components,
                        )
                        log.info("LLM-generated: reactive driver (agent=%s)", name)
                    elif comp_type in self._template_components:
                        code = self.template_engine.render(
                            comp_type, blueprint,
                            agent_name=name, agent_mode=mode,
                        )
                        log.info("Template-generated: %s (agent=%s)", comp_type, name)
                    elif comp_type in self._llm_components:
                        # Try protocol template first for driver/monitor
                        proto_code = self._try_protocol_template(
                            comp_type, blueprint, agent_name=name,
                        )
                        if proto_code is not None:
                            code = proto_code
                        else:
                            code = self._llm_generate_for_agent(
                                comp_type, agent, blueprint, structured_spec, components,
                            )
                            log.info("LLM-generated: %s (agent=%s)", comp_type, name)
                        if comp_type == "subscriber":
                            code = _fix_nonrand_constraints(code)
                            code = _fix_wide_array_bins(code)
                    else:
                        continue
                    # Fix LLM class name mismatches: the agent template
                    # expects {module}_{agent}__{comp_type} but LLM may
                    # use a shorter name like {module}_{comp_type}.
                    if comp_type in ("driver", "monitor", "subscriber"):
                        expected_class = f"{module_name}_{name}__{comp_type}"
                        code = _fix_class_name(code, expected_class, comp_type)
                    components[key] = code

                # Agent wrapper (template — always generated)
                key = agent_comp_key(name, "agent")
                code = self.template_engine.render(
                    "agent", blueprint,
                    agent_name=name, agent_mode=mode,
                )
                components[key] = code
                log.info("Template-generated: agent (agent=%s)", name)

            # ── 3. Shared cross-agent subscriber ──────────────────
            if not defer_subscriber:
                code = self._llm_generate_shared_subscriber(
                    blueprint, structured_spec, components, agents,
                )
                code = _fix_wide_array_bins(code)
                components["subscriber"] = code
                log.info("LLM-generated: subscriber (shared cross-agent)")
        else:
            # ── Single-agent path (unchanged behavior) ────────────
            generation_order = self._normalize_order(
                blueprint.get("generation_order", DEFAULT_GENERATION_ORDER),
            )
            for comp_name in generation_order:
                if comp_name == "sequence":
                    continue
                if comp_name in DEFERRED_COMPONENTS:
                    continue
                if defer_subscriber and comp_name == "subscriber":
                    continue
                if comp_name not in STANDARD_COMPONENTS:
                    log.warning("Skipping non-standard component: %s", comp_name)
                    continue
                # Already generated above
                if comp_name in components:
                    continue

                if comp_name in self._template_components:
                    code = self.template_engine.render(comp_name, blueprint)
                    log.info("Template-generated: %s", comp_name)
                elif comp_name in self._llm_components:
                    # Try protocol template first for driver/monitor
                    proto_code = self._try_protocol_template(comp_name, blueprint)
                    if proto_code is not None:
                        components[comp_name] = proto_code
                        continue
                    code = self._llm_generate(comp_name, blueprint, structured_spec, components)
                    result = self.arch_assist.validate(code, comp_name, blueprint, components)
                    if not result.ok:
                        log.warning("Validation failed for %s: %s — regenerating.", comp_name, result.errors)
                        code = self._llm_regenerate(
                            comp_name, blueprint, structured_spec, components, result.errors,
                        )
                    if comp_name == "seq_item":
                        code = _fix_seq_item_net_types(code)
                        code = _fix_rand_qualifiers(code, blueprint)
                        code = _fix_nonrand_constraints(code)
                    if comp_name == "subscriber":
                        code = _fix_wide_array_bins(code)
                    log.info("LLM-generated: %s", comp_name)
                else:
                    log.warning("Unknown component type: %s — skipping.", comp_name)
                    continue
                components[comp_name] = code

        # ── 4. Shared remaining (scoreboard, env, top) ─────────────
        for comp_name in ("scoreboard", "env", "top"):
            if comp_name in components:
                continue
            if comp_name in self._template_components:
                extra = {}
                if comp_name == "top":
                    # Pass loopback connections from protocol_flows,
                    # excluding signals driven by BFMs (avoid multi-driver)
                    pf = self._protocol_flows
                    bfm_driven = set()
                    for bfm in blueprint.get("bfm_configs", []):
                        for actual in bfm.get("signals", {}).values():
                            bfm_driven.add(actual)
                    lb_conns = [
                        c for c in pf.get("loopback_connections", [])
                        if c["to_signal"] not in bfm_driven
                    ]
                    extra["loopback_connections"] = lb_conns
                    extra["loopback_targets"] = {
                        c["to_signal"] for c in lb_conns
                    }
                    # Pass extra clock ports from protocol_flows
                    # (merged with heuristic in template_engine)
                    pf_clocks = set(pf.get("extra_clock_ports", []))
                    if pf_clocks:
                        extra["extra_clock_ports"] = pf_clocks
                code = self.template_engine.render(comp_name, blueprint, **extra)
                log.info("Template-generated: %s", comp_name)
                components[comp_name] = code

        return components

    def generate_subscriber(
        self,
        blueprint: dict,
        structured_spec: dict,
        components: dict[str, str],
    ) -> dict[str, str]:
        """Generate subscriber component(s) separately.

        Called when ``run(defer_subscriber=True)`` was used — typically to
        run subscriber generation in parallel with sequence generation.

        Returns a dict of component key → code (e.g. ``{"subscriber": ...}``
        or per-agent subscriber keys for multi-agent designs).
        """
        result: dict[str, str] = {}
        multi = _is_multi_agent(blueprint)
        agents = _get_agents(blueprint)

        if multi:
            # Per-agent subscribers (including passive — they have monitors
            # that produce transactions, so coverage collection is valid)
            for agent in agents:
                name = agent["name"]
                key = agent_comp_key(name, "subscriber")
                code = self._llm_generate_for_agent(
                    "subscriber", agent, blueprint, structured_spec, components,
                )
                code = _fix_wide_array_bins(code)
                result[key] = code
                log.info("LLM-generated (deferred): subscriber (agent=%s)", name)
            # Shared cross-agent subscriber
            code = self._llm_generate_shared_subscriber(
                blueprint, structured_spec, components, agents,
            )
            code = _fix_wide_array_bins(code)
            result["subscriber"] = code
            log.info("LLM-generated (deferred): subscriber (shared cross-agent)")
        else:
            code = self._llm_generate(
                "subscriber", blueprint, structured_spec, components,
            )
            res = self.arch_assist.validate(code, "subscriber", blueprint, components)
            if not res.ok:
                log.warning("Validation failed for subscriber: %s — regenerating.", res.errors)
                code = self._llm_regenerate(
                    "subscriber", blueprint, structured_spec, components, res.errors,
                )
            code = _fix_wide_array_bins(code)
            result["subscriber"] = code
            log.info("LLM-generated (deferred): subscriber")

        return result

    def _normalize_order(self, raw_order: list[str]) -> list[str]:
        """Normalize the generation order from LLM blueprint to standard names."""
        seen: set[str] = set()
        normalized: list[str] = []
        for name in raw_order:
            std_name = _normalize_component_name(name)
            if std_name not in seen and std_name in STANDARD_COMPONENTS:
                normalized.append(std_name)
                seen.add(std_name)

        # Ensure all standard components are included
        for name in DEFAULT_GENERATION_ORDER:
            if name not in seen:
                normalized.append(name)
                seen.add(name)

        return normalized

    def _llm_generate(
        self,
        comp_name: str,
        blueprint: dict,
        structured_spec: dict,
        existing: dict[str, str],
    ) -> str:
        """Generate a single component via LLM."""
        prompt = self._build_component_prompt(comp_name, blueprint, structured_spec, existing)
        result = self.llm.call_structured(prompt, ComponentOutput)
        return result.code

    def _llm_regenerate(
        self,
        comp_name: str,
        blueprint: dict,
        structured_spec: dict,
        existing: dict[str, str],
        errors: list[str],
    ) -> str:
        """Regenerate a component with validation error feedback."""
        prompt = self._build_component_prompt(comp_name, blueprint, structured_spec, existing)
        error_feedback = "\n".join(f"- {e}" for e in errors)
        prompt += f"\n\n## VALIDATION ERRORS (fix these):\n{error_feedback}"
        result = self.llm.call_structured(prompt, ComponentOutput)
        return result.code

    def regenerate_with_sim_feedback(
        self,
        comp_name: str,
        blueprint: dict,
        structured_spec: dict,
        existing: dict[str, str],
        sim_feedback: str,
        *,
        agent_name: str | None = None,
    ) -> str:
        """Regenerate a component from scratch with simulation failure context.

        Unlike patch-based repair (which edits a few lines), this rebuilds
        from the original Phase 3 prompt and appends failure analysis so the
        LLM avoids the same mistakes.

        Parameters
        ----------
        agent_name:
            If set, builds a per-agent prompt instead of a shared one.
        """
        if agent_name:
            agents = _get_agents(blueprint)
            agent = next((a for a in agents if a["name"] == agent_name), None)
            if agent:
                prompt = self._build_agent_component_prompt(
                    comp_name, agent, blueprint, structured_spec, existing,
                )
            else:
                prompt = self._build_component_prompt(
                    comp_name, blueprint, structured_spec, existing,
                )
        else:
            prompt = self._build_component_prompt(
                comp_name, blueprint, structured_spec, existing,
            )
        prompt += (
            "\n\n## CRITICAL: Previous version of this component FAILED in simulation\n"
            f"{sim_feedback}\n\n"
            "Generate a COMPLETELY NEW implementation that avoids these issues. "
            "Do NOT just patch — write from scratch with correct protocol handling."
        )
        result = self.llm.call_structured(prompt, ComponentOutput)
        return result.code

    # ── Multi-agent generation ────────────────────────────────

    def _llm_generate_for_agent(
        self,
        comp_type: str,
        agent: dict,
        blueprint: dict,
        structured_spec: dict,
        existing: dict[str, str],
    ) -> str:
        """Generate a per-agent component via LLM."""
        prompt = self._build_agent_component_prompt(
            comp_type, agent, blueprint, structured_spec, existing,
        )
        result = self.llm.call_structured(prompt, ComponentOutput)
        return result.code

    def _llm_generate_reactive_driver(
        self,
        agent: dict,
        blueprint: dict,
        structured_spec: dict,
        existing: dict[str, str],
    ) -> str:
        """Generate a reactive (self-running) driver for an agent.

        Reactive drivers don't use sequences — they autonomously monitor
        DUT outputs and respond according to the protocol.
        """
        module_name = blueprint.get("module_name", "DUT")
        agent_name = agent.get("name", "")
        agent_inputs = agent.get("input_signals", [])
        agent_outputs = agent.get("output_signals", [])
        agent_need = agent.get("agent_need", {})

        clock_cfg = blueprint.get("clock", {})
        reset_cfg = blueprint.get("reset", {})
        clock_port = clock_cfg.get("port", "clk")
        reset_name = reset_cfg.get("name", "rst_n")
        reset_level = reset_cfg.get("level", "high")
        reset_polarity = f"active-{reset_level}"
        reset_inactive = "1'b0" if reset_level == "high" else "1'b1"

        class_name = f"{module_name}_{agent_name}__driver"

        interface_code = existing.get("interface", "")

        prompt_text = self.llm.load_prompt("gen_reactive_driver")
        prompt = prompt_text.format(
            module_name=module_name,
            agent_name=agent_name,
            class_name=class_name,
            blueprint_json=json.dumps(blueprint, indent=2)[:3000],
            structured_spec_json=json.dumps(structured_spec, indent=2)[:3000],
            agent_need_json=json.dumps(agent_need, indent=2),
            interface_code=interface_code,
            signal_list=json.dumps(agent_inputs),
            monitor_signal_list=json.dumps(agent_outputs),
            clock_port=clock_port,
            reset_name=reset_name,
            reset_polarity=reset_polarity,
            reset_inactive_value=reset_inactive,
        )

        result = self.llm.call_structured(prompt, ComponentOutput)
        return result.code

    def _llm_generate_shared_subscriber(
        self,
        blueprint: dict,
        structured_spec: dict,
        existing: dict[str, str],
        agents: list[dict],
    ) -> str:
        """Generate the shared cross-agent subscriber via LLM.

        Receives transactions from the primary (first active) agent only.
        """
        primary = next(
            (a for a in agents if a.get("mode", "active") != "passive"),
            agents[0] if agents else {},
        )
        primary_name = primary.get("name", "")
        primary_signals = {
            "inputs": primary.get("input_signals", []),
            "outputs": primary.get("output_signals", []),
        }

        # Build the base subscriber prompt
        prompt = self._build_component_prompt(
            "subscriber", blueprint, structured_spec, existing,
        )
        # Append multi-agent context
        prompt += (
            f"\n\n## MULTI-AGENT CONTEXT\n"
            f"This is a SHARED cross-agent subscriber for a multi-agent testbench.\n"
            f"You receive transactions ONLY from the primary agent '{primary_name}'.\n"
            f"Primary agent signals: {json.dumps(primary_signals)}\n"
            f"Only create coverpoints for signals that the primary agent monitors.\n"
        )
        result = self.llm.call_structured(prompt, ComponentOutput)
        return result.code

    def _build_agent_component_prompt(
        self,
        comp_type: str,
        agent: dict,
        blueprint: dict,
        structured_spec: dict,
        existing: dict[str, str],
    ) -> str:
        """Build an LLM prompt for a per-agent component.

        Wraps the base prompt with agent-specific context: agent name, mode,
        filtered signal list, and driving/sampling strategy.
        """
        agent_name = agent.get("name", "")
        agent_mode = agent.get("mode", "active")
        agent_inputs = agent.get("input_signals", [])
        agent_outputs = agent.get("output_signals", [])

        module_name = blueprint.get("module_name", "DUT")

        # Build the base prompt for this component type
        base_prompt = self._build_component_prompt(
            comp_type, blueprint, structured_spec, existing,
        )

        # Extract per-agent driving/sampling strategy from component_tasks
        comp_tasks = blueprint.get("component_tasks", {})
        if comp_type == "driver":
            strategy = comp_tasks.get("driver", {}).get("driving_strategy", {})
            agent_strategy = strategy.get(agent_name, "") if isinstance(strategy, dict) else str(strategy)
        elif comp_type == "monitor":
            strategy = comp_tasks.get("monitor", {}).get("sampling_strategy", {})
            agent_strategy = strategy.get(agent_name, "") if isinstance(strategy, dict) else str(strategy)
        else:
            agent_strategy = ""

        # Format signal checklist for this agent
        signal_list = ", ".join(agent_inputs + agent_outputs) if (agent_inputs or agent_outputs) else "(all signals)"

        agent_context = (
            f"\n\n## AGENT CONTEXT\n"
            f"Agent: {agent_name} (mode: {agent_mode})\n"
            f"Class name: {module_name}_{agent_name}__{comp_type}\n"
            f"This agent handles ONLY these signals: {signal_list}\n"
        )
        if agent_strategy:
            agent_context += f"Strategy: {agent_strategy}\n"
        agent_context += (
            f"\nIMPORTANT: The class name MUST be `{module_name}_{agent_name}__{comp_type}`.\n"
            f"The interface is shared: use `virtual {module_name}_if vif;`\n"
        )
        if comp_type == "subscriber":
            agent_context += (
                f"\nCRITICAL: The transaction type is `{module_name}_seq_item` (the SHARED seq_item class).\n"
                f"Do NOT invent a per-agent seq_item type like `{module_name}_{agent_name}_seq_item`.\n"
                f"Extend `uvm_subscriber #({module_name}_seq_item)` and use `{module_name}_seq_item` for write().\n"
            )

        return base_prompt + agent_context

    def _build_focused_context(
        self, comp_name: str, blueprint: dict, structured_spec: dict,
    ) -> dict:
        """Extract only the fields relevant to a specific component."""
        module_name = blueprint.get("module_name", "DUT")
        seq_item_fields = blueprint.get("data_contracts", {}).get("seq_item_fields", [])
        clock = blueprint.get("clock", {})
        reset = blueprint.get("reset", {})

        if comp_name == "seq_item":
            return {
                "module_name": module_name,
                "seq_item_fields": seq_item_fields,
                "clock": clock,
                "reset": reset,
                "ref_model": blueprint.get("ref_model", {}),
                "bus_protocol": blueprint.get("bus_protocol", ""),
                "io_summary": structured_spec.get("io_summary", ""),
            }
        elif comp_name == "subscriber":
            return {
                "module_name": module_name,
                "seq_item_fields": seq_item_fields,
                "function_points": blueprint.get("function_points", []),
            }
        elif comp_name in ("driver", "monitor"):
            return {
                "module_name": module_name,
                "seq_item_fields": seq_item_fields,
                "clock": clock,
                "reset": reset,
                "bus_protocol": blueprint.get("bus_protocol", ""),
            }
        else:
            return {
                "module_name": module_name,
                "seq_item_fields": seq_item_fields,
            }

    def _build_component_prompt(
        self,
        comp_name: str,
        blueprint: dict,
        structured_spec: dict,
        existing: dict[str, str],
    ) -> str:
        """Build the LLM prompt for a specific component."""
        prompt_name = f"gen_{comp_name}"
        prompt_text = self.llm.load_prompt(prompt_name)
        if not prompt_text:
            # Fallback: generic component prompt (used in ablation Config A)
            prompt_text = self.llm.load_prompt("gen_component_generic")
            prompt_text = prompt_text.replace("{component_name}", comp_name)

        module_name = blueprint.get("module_name", "DUT")

        # Per-component targeted context for driver/monitor
        if comp_name in ("driver", "monitor"):
            component_tasks = json.dumps(
                blueprint.get("component_tasks", {}).get(comp_name, {}),
                indent=2,
            )
            protocol_spec = structured_spec.get("protocol_raw", "")
        else:
            component_tasks = ""
            protocol_spec = ""

        # Signal checklist from blueprint data_contracts
        seq_item_fields = blueprint.get("data_contracts", {}).get("seq_item_fields", [])
        if comp_name == "driver":
            signals = [f for f in seq_item_fields if f.get("direction") == "input"]
            signal_checklist = ", ".join(
                f"{f['name']}[{f['width']}-1:0]" if f.get("width", 1) > 1 else f["name"]
                for f in signals
            )
        elif comp_name == "monitor":
            signal_checklist = ", ".join(
                f"{f['name']}[{f['width']}-1:0]" if f.get("width", 1) > 1 else f["name"]
                for f in seq_item_fields
            )
        else:
            signal_checklist = ""

        # Ref-model field requirements: extract txn.field names from dpi_call
        # so seq_item LLM knows which fields the scoreboard template expects.
        ref_model_fields = ""
        if comp_name == "seq_item":
            dpi_call = blueprint.get("ref_model", {}).get("dpi_call", "")
            if dpi_call:
                txn_fields = re.findall(r"txn\.(\w+)", dpi_call)
                if txn_fields:
                    ref_model_fields = (
                        "The scoreboard template will call: `" + dpi_call + "`\n"
                        "You MUST declare these fields in the seq_item: "
                        + ", ".join(f"`{f}`" for f in txn_fields)
                        + ". Use the exact names shown."
                    )

        # Reset/clock context — ground truth from config, not LLM-inferred
        reset_cfg = blueprint.get("reset", {})
        clock_cfg = blueprint.get("clock", {})
        reset_name = reset_cfg.get("name", "rst_n")
        reset_level = reset_cfg.get("level", "low")
        reset_polarity = "active-high" if reset_level == "high" else "active-low"
        reset_inactive_value = "1'b0" if reset_level == "high" else "1'b1"
        clock_port = clock_cfg.get("port", "clk")

        focused = self._build_focused_context(comp_name, blueprint, structured_spec)
        return prompt_text.format(
            module_name=module_name,
            blueprint_json=json.dumps(focused, indent=2),
            structured_spec_json="",  # relevant data already in focused context
            existing_components=str(list(existing.keys())),
            seq_item_code=existing.get("seq_item", ""),
            interface_code=existing.get("interface", ""),
            component_tasks_json=component_tasks,
            protocol_spec=protocol_spec,
            reset_name=reset_name,
            reset_polarity=reset_polarity,
            reset_inactive_value=reset_inactive_value,
            clock_port=clock_port,
            signal_checklist=signal_checklist,
            ref_model_fields=ref_model_fields,
        )
