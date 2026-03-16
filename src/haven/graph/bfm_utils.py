"""BFM config derivation, conflict resolution, and reactive agent injection."""

from __future__ import annotations

import logging
import re

from haven.graph.state import HAVENState

log = logging.getLogger(__name__)


# Logical port names for each BFM template — used for deterministic signal matching.
_BFM_LOGICAL_PORTS: dict[str, list[str]] = {
    "sdram_model": ["clk", "cs_n", "ras_n", "cas_n", "we_n", "ba", "addr", "dq", "dqm", "cke"],
    "mii_phy": ["txd", "tx_en", "tx_er", "rxd", "rx_dv", "rx_er", "rx_clk", "tx_clk", "col", "crs"],
    "spi_slave": ["sclk", "mosi", "miso", "ss_n"],
    "i2c_slave": ["scl", "sda"],
    "uart_serial": ["tx", "rx"],
    "gpio": ["gpio_in", "gpio_out", "gpio_oe"],
}

# Default constant values for BFM ports that have no DUT equivalent.
# Used in top.sv.j2 to tie off unconnected ports.
_BFM_PORT_DEFAULTS: dict[str, dict[str, str]] = {
    "spi_slave": {"ss_n": "1'b0"},  # always selected (many SPI masters lack CS)
}

# Aliases: logical BFM port name → alternative names to try during matching.
# Handles common naming variations (ss_n ↔ cs, sclk ↔ sck/spi_clk, etc.)
_BFM_PORT_ALIASES: dict[str, list[str]] = {
    "ss_n": ["cs", "csn", "cs_n", "nss", "ssel", "ss"],
    "sclk": ["sck", "spi_clk", "spiclk"],
    "scl": ["i2c_scl", "scl_pad"],
    "sda": ["i2c_sda", "sda_pad"],
    "col": ["coll", "collision"],
    "tx": ["txd", "uart_tx", "tx_o", "utx"],
    "rx": ["rxd", "uart_rx", "rx_i", "urx"],
    "gpio_in": ["gpio_input_i", "gpio_input", "gpio_dat_i", "gpio_i"],
    "gpio_out": ["gpio_output_o", "gpio_output", "gpio_dat_o", "gpio_o"],
    "gpio_oe": ["gpio_output_enable_o", "gpio_output_enable", "gpio_oe_o", "gpio_dir"],
}

# Keywords in agent_needs.interface → BFM protocol name
_INTERFACE_TO_PROTOCOL: list[tuple[list[str], str]] = [
    (["sdram", "sdr", "dram"], "sdram_model"),
    (["mii", "ethernet", "phy", "eth"], "mii_phy"),
    (["uart", "serial", "rs232"], "uart_serial"),
    (["gpio", "pio"], "gpio"),
    (["spi"], "spi_slave"),
    (["i2c", "iic"], "i2c_slave"),
]


def derive_bfm_configs(protocol_flows, blueprint: dict) -> None:
    """Derive BFM configs from agent_needs when the LLM didn't fill bfm_configs.

    For each ``agent_needs`` entry with ``type=protocol_bfm``, matches the
    interface name to a known BFM template, then maps DUT port names to
    logical BFM port names by suffix matching.
    """
    from haven.dsl.schema import BFMConfig

    existing_protocols = {b.protocol for b in protocol_flows.bfm_configs}
    needs = [n for n in protocol_flows.agent_needs if n.type == "protocol_bfm"]
    if not needs:
        return

    io_spec = blueprint.get("io_specification", {})
    all_ports = io_spec.get("inputs", []) + io_spec.get("outputs", []) + io_spec.get("inouts", [])
    port_names = {p["name"] for p in all_ports}
    # Also include clock/reset (agent_needs.signals may reference them)
    clock_port = blueprint.get("clock", {}).get("port", "clk")
    reset_name = blueprint.get("reset", {}).get("name", "rst_n")
    port_names |= {clock_port, reset_name}

    for need in needs:
        # Match interface name to BFM protocol
        iface_lower = need.interface.lower()
        protocol = None
        for keywords, proto in _INTERFACE_TO_PROTOCOL:
            if any(kw in iface_lower for kw in keywords):
                protocol = proto
                break
        if not protocol or protocol in existing_protocols:
            continue

        logical_ports = _BFM_LOGICAL_PORTS.get(protocol, [])
        if not logical_ports:
            continue

        # Match logical → actual port names.
        # Strategy: suffix match first, then normalized match (strip
        # Verilog pad suffixes like _pad_o/_pad_i and common prefixes).
        signals: dict[str, str] = {}
        candidate_ports = set(need.signals) & port_names if need.signals else port_names
        for logical in logical_ports:
            best = None
            for actual in candidate_ports:
                actual_lower = actual.lower()
                # Exact match or suffix match (with _ or start-of-string)
                if actual_lower == logical:
                    best = actual
                    break
                if actual_lower.endswith(logical) or actual_lower.endswith("_" + logical):
                    best = actual
            if not best:
                # Normalized match: strip _pad_o/_pad_i/_o/_i suffixes,
                # then strip single-char prefixes (e.g. 'm' for MII),
                # then compare without underscores.
                logical_norm = logical.replace("_", "")
                for actual in candidate_ports:
                    stripped = actual.lower()
                    for sfx in ("_pad_o", "_pad_i", "_o", "_i"):
                        if stripped.endswith(sfx):
                            stripped = stripped[: -len(sfx)]
                            break
                    # Strip single-char prefix (e.g. 'm' in mtxd)
                    stripped_alt = stripped
                    if len(stripped) > 2 and stripped[0] != "_":
                        after = stripped[1:].lstrip("_")  # e.g. "mtxd" → "txd"
                        if after:
                            stripped_alt = after
                    stripped_norm = stripped.replace("_", "")
                    stripped_alt_norm = stripped_alt.replace("_", "")
                    # Match if normalized forms are equal, or one contains
                    # the other (handles coll↔col, txerr↔tx_er)
                    if logical_norm in (stripped_norm, stripped_alt_norm):
                        best = actual
                        break
                    if logical_norm in stripped_alt_norm or stripped_alt_norm in logical_norm:
                        best = actual
            if best:
                signals[logical] = best

        # Require at least 50% of logical ports matched
        if len(signals) < len(logical_ports) / 2:
            log.warning(
                "[Phase 2B] BFM %s: only matched %d/%d signals — skipping.",
                protocol, len(signals), len(logical_ports),
            )
            continue

        # Auto-detect clock domain: if the BFM's "clk" logical port maps to
        # a secondary clock (not primary), the BFM operates on that domain.
        # Remove "clk" from signals — top.sv handles .clk(clk/clk2) separately.
        params: dict[str, int | str] = {}
        if "clk" in signals:
            matched_clk = signals["clk"]
            if matched_clk != clock_port and "clk" in matched_clk.lower():
                params["clock_domain"] = "secondary"
            del signals["clk"]

        bfm = BFMConfig(protocol=protocol, signals=signals, params=params)
        protocol_flows.bfm_configs.append(bfm)
        existing_protocols.add(protocol)
        log.info(
            "[Phase 2B] Derived BFM config: %s (%d/%d signals matched: %s)",
            protocol, len(signals), len(logical_ports),
            ", ".join(f"{k}={v}" for k, v in signals.items()),
        )


def fill_empty_bfm_signals(protocol_flows, blueprint: dict) -> None:
    """Auto-fill BFM configs that have empty signals using port suffix matching.

    Called after _validate_bfm_signals preserves empty-signal BFMs and after
    derive_bfm_configs handles agent_needs.  Re-uses the same matching logic.
    """
    io_spec = blueprint.get("io_specification", {})
    all_ports = io_spec.get("inputs", []) + io_spec.get("outputs", []) + io_spec.get("inouts", [])
    port_names = {p["name"] for p in all_ports}
    clock_port = blueprint.get("clock", {}).get("port", "clk")

    filled: list = []
    for bfm in protocol_flows.bfm_configs:
        if bfm.signals:
            filled.append(bfm)
            continue
        logical_ports = _BFM_LOGICAL_PORTS.get(bfm.protocol, [])
        if not logical_ports:
            filled.append(bfm)
            continue
        # Run the same suffix/normalized matching as derive_bfm_configs
        signals: dict[str, str] = {}
        for logical in logical_ports:
            best = _match_port(logical, port_names)
            if best:
                signals[logical] = best
        if len(signals) < len(logical_ports) / 2:
            log.warning(
                "[Phase 2B] Auto-fill BFM %s: only matched %d/%d — dropping.",
                bfm.protocol, len(signals), len(logical_ports),
            )
            continue
        params: dict = dict(bfm.params) if bfm.params else {}
        if "clk" in signals:
            if signals["clk"] != clock_port and "clk" in signals["clk"].lower():
                params["clock_domain"] = "secondary"
            del signals["clk"]
        filled.append(bfm.model_copy(update={"signals": signals, "params": params}))
        log.info(
            "[Phase 2B] Auto-filled BFM %s: %d/%d signals (%s)",
            bfm.protocol, len(signals), len(logical_ports),
            ", ".join(f"{k}={v}" for k, v in signals.items()),
        )
    protocol_flows.bfm_configs = filled


def drop_conflicting_bfms(protocol_flows, blueprint: dict) -> None:
    """Drop BFMs whose output signals conflict with DUT output ports.

    A slave BFM (e.g. wishbone_slave) drives output signals (dat_o, ack_o).
    If those signals are already DUT outputs, the DUT is the slave and no
    BFM is needed — connecting both would cause a multi-driver VCS error.
    """
    if not protocol_flows.bfm_configs:
        return

    io_spec = blueprint.get("io_specification", {})
    dut_outputs = {p["name"] for p in io_spec.get("outputs", [])}

    # BFM output ports (logical names ending in _o or known output patterns)
    _BFM_OUTPUT_LOGICALS = {"dat_o", "ack_o", "err_o", "miso", "sda"}

    kept = []
    for bfm in protocol_flows.bfm_configs:
        conflicting = []
        for logical, actual in bfm.signals.items():
            if logical in _BFM_OUTPUT_LOGICALS and actual in dut_outputs:
                conflicting.append(f"{logical}={actual}")
        if conflicting:
            log.warning(
                "[Phase 2B] Dropping BFM %s — output signals %s conflict with DUT outputs "
                "(DUT is already the %s).",
                bfm.protocol, ", ".join(conflicting),
                bfm.protocol.replace("_", " "),
            )
        else:
            kept.append(bfm)

    if len(kept) < len(protocol_flows.bfm_configs):
        protocol_flows.bfm_configs = kept


def fill_missing_bfm_signals(protocol_flows, blueprint: dict) -> None:
    """Fill missing BFM signal mappings by matching DUT port names.

    When the LLM provides partial BFM configs (e.g. only mosi/miso for SPI
    but missing sclk/ss_n), this fills in the gaps using the same suffix/
    normalized matching logic as derive_bfm_configs.

    Ports with no DUT match are stored in ``bfm.params['port_defaults']``
    so that top.sv.j2 can tie them to constant values.
    """
    io_spec = blueprint.get("io_specification", {})
    all_ports = (
        io_spec.get("inputs", [])
        + io_spec.get("outputs", [])
        + io_spec.get("inouts", [])
    )
    port_names = {p["name"] for p in all_ports}

    # Exclude clock/reset from matching — prevents false matches like sclk→clk_i
    clock_port = blueprint.get("clock", {}).get("port", "")
    reset_name = blueprint.get("reset", {}).get("name", "")
    excluded = {clock_port, reset_name} - {""}

    for bfm in protocol_flows.bfm_configs:
        logical_ports = _BFM_LOGICAL_PORTS.get(bfm.protocol, [])
        if not logical_ports:
            continue

        # Skip clk (handled by top.sv template) and already-mapped ports
        missing = [
            lp for lp in logical_ports
            if lp != "clk" and lp not in bfm.signals
        ]
        if not missing:
            continue

        # Also exclude ports already mapped to avoid double-matching
        already_mapped = set(bfm.signals.values())
        candidate_ports = port_names - excluded - already_mapped

        for logical in missing:
            best = _match_port(logical, candidate_ports)
            if best:
                bfm.signals[logical] = best
                already_mapped.add(best)
                log.info(
                    "[BFM fill] %s: auto-matched %s → %s",
                    bfm.protocol, logical, best,
                )
            else:
                # Check protocol-specific defaults
                defaults = _BFM_PORT_DEFAULTS.get(bfm.protocol, {})
                if logical in defaults:
                    bfm.params.setdefault("port_defaults", {})[logical] = defaults[logical]
                    log.info(
                        "[BFM fill] %s: no DUT port for %s, using default %s",
                        bfm.protocol, logical, defaults[logical],
                    )


def _match_port(logical: str, port_names: set[str]) -> str | None:
    """Match a BFM logical port name to a DUT port name.

    Uses exact/suffix matching first, then normalized matching with
    Verilog suffix stripping, then alias-based matching.  Containment
    matching requires the shorter string to be at least 3 chars to
    prevent false positives (e.g. ``sclk`` matching ``clk``).
    """
    logical_norm = logical.replace("_", "")
    for actual in port_names:
        actual_lower = actual.lower()
        # Exact or suffix match
        if actual_lower == logical or actual_lower.endswith("_" + logical):
            return actual
    # Normalized match: strip Verilog suffixes and single-char prefixes.
    # Collect candidates and prefer exact normalized match over containment,
    # and shorter (more specific) containment matches over longer ones.
    exact_matches: list[tuple[str, int]] = []     # (actual, stripped_len)
    containment_matches: list[tuple[str, int]] = []
    for actual in port_names:
        stripped = actual.lower()
        for sfx in ("_pad_o", "_pad_i", "_o", "_i"):
            if stripped.endswith(sfx):
                stripped = stripped[: -len(sfx)]
                break
        stripped_norm = stripped.replace("_", "")
        # Also try stripping single-char prefix (e.g. 'm' in mtxd → txd)
        stripped_alt_norm = stripped_norm
        if len(stripped) > 2 and stripped[0] != "_":
            after = stripped[1:].lstrip("_")
            if after:
                stripped_alt_norm = after.replace("_", "")
        if logical_norm in (stripped_norm, stripped_alt_norm):
            exact_matches.append((actual, len(stripped_norm)))
        else:
            # Containment: require min 4 chars on shorter side
            for norm in (stripped_norm, stripped_alt_norm):
                shorter = min(len(logical_norm), len(norm))
                if shorter >= 4 and (logical_norm in norm or norm in logical_norm):
                    containment_matches.append((actual, len(norm)))
                    break
    # Prefer exact, then shortest containment (most specific)
    if exact_matches:
        exact_matches.sort(key=lambda x: x[1])
        return exact_matches[0][0]
    if containment_matches:
        containment_matches.sort(key=lambda x: x[1])
        return containment_matches[0][0]
    # Alias-based matching: try known alternative names.
    # Two passes: exact/suffix first (precise), then containment (fuzzy).
    aliases = _BFM_PORT_ALIASES.get(logical, [])
    if not aliases:
        return None
    # Build stripped cache for port names
    _port_stripped: list[tuple[str, str, str]] = []  # (actual, stripped_norm, alt_norm)
    for actual in port_names:
        stripped = actual.lower()
        for sfx in ("_pad_o", "_pad_i", "_o", "_i"):
            if stripped.endswith(sfx):
                stripped = stripped[: -len(sfx)]
                break
        stripped_norm = stripped.replace("_", "")
        stripped_alt_norm = stripped_norm
        if len(stripped) > 2 and stripped[0] != "_":
            after = stripped[1:].lstrip("_")
            if after:
                stripped_alt_norm = after.replace("_", "")
        _port_stripped.append((actual, stripped_norm, stripped_alt_norm))
    # Pass 1: exact/suffix alias match (most precise)
    for alias in aliases:
        alias_norm = alias.replace("_", "")
        for actual, stripped_norm, stripped_alt_norm in _port_stripped:
            if alias_norm in (stripped_norm, stripped_alt_norm):
                return actual
            if stripped_norm.endswith(alias_norm) and len(alias_norm) >= 2:
                return actual
    # Pass 2: containment alias match (fuzzy, min 4 chars)
    for alias in aliases:
        alias_norm = alias.replace("_", "")
        for actual, stripped_norm, stripped_alt_norm in _port_stripped:
            shorter = min(len(alias_norm), len(stripped_norm))
            if shorter >= 4:
                if alias_norm in stripped_norm or stripped_norm in alias_norm:
                    return actual
    return None


def auto_select_bus_clock(state: HAVENState, protocol_flows) -> None:
    """If a Wishbone bus mapping exists, ensure the primary clock matches the bus clock domain.

    Detects the bus signal prefix (e.g. ``wb_`` from ``wb_cyc_i``, ``wb_stb_i``)
    and looks for a clock input with the same prefix (e.g. ``wb_clk_i``).  If
    found and it differs from the current primary clock, swaps them so that the
    driver/monitor template operates synchronous to the bus clock.  The old
    primary clock is demoted to a regular input (will become an extra_clock_port
    in template_engine).
    """
    bus_mapping = protocol_flows.bus_field_mapping
    if not bus_mapping or not bus_mapping.cyc:
        return  # No Wishbone bus detected

    blueprint = state["blueprint"]
    clock_cfg = blueprint.get("clock", {})
    current_clock = clock_cfg.get("port", "clk")

    # Extract common prefix from bus signal names (cyc, stb, ack)
    bus_signals = [s for s in [bus_mapping.cyc, bus_mapping.stb, bus_mapping.ack] if s]
    if not bus_signals:
        return

    # Find longest common prefix of bus signal names
    prefix = bus_signals[0]
    for s in bus_signals[1:]:
        while not s.startswith(prefix):
            prefix = prefix[:-1]
            if not prefix:
                break
    if not prefix:
        return

    # Look for a clock input matching the prefix (e.g. "wb_clk_i")
    io_spec = blueprint.get("io_specification", {})
    all_inputs = io_spec.get("inputs", [])
    bus_clock = None
    for sig in all_inputs:
        name = sig["name"]
        if name.startswith(prefix) and "clk" in name.lower() and name != current_clock:
            bus_clock = name
            break

    # Also check if the current clock already matches the prefix
    if not bus_clock:
        if current_clock.startswith(prefix):
            return  # Already using bus clock as primary — nothing to do
        # Check all ports including those excluded as infra (clock/reset)
        # The bus clock might be the current primary already
        return

    # Swap: bus clock becomes primary, old primary becomes regular input
    log.info(
        "[Phase 2B] Auto-detected bus clock: %s (prefix %r). "
        "Swapping primary clock %s → %s.",
        bus_clock, prefix, current_clock, bus_clock,
    )

    # Update clock config
    blueprint["clock"]["port"] = bus_clock

    # Remove bus clock from inputs (it's now infra), add old clock back
    new_inputs = [s for s in all_inputs if s["name"] != bus_clock]
    # Add old primary clock as a regular input (if not already there)
    if not any(s["name"] == current_clock for s in new_inputs):
        new_inputs.insert(0, {"name": current_clock, "width": 1, "direction": "input"})
    blueprint["io_specification"]["inputs"] = new_inputs

    # Update task config too so downstream phases see the correct clock
    state["task"]["clock"] = {"port": bus_clock}


def inject_reactive_agents(state: HAVENState) -> None:
    """Add reactive agents to the blueprint based on Phase 2B agent_needs.

    Scans protocol_flows.agent_needs for reactive_memory/protocol_bfm entries
    and adds them as reactive agents in the blueprint topology, if not already
    present. This enables Phase 3 to generate reactive drivers.

    Skips interfaces already covered by BFM templates (bfm_configs).
    """
    pf = state.get("protocol_flows", {})
    agent_needs = pf.get("agent_needs", [])
    if not agent_needs:
        return

    # Collect signal sets covered by BFM templates
    bfm_signals: set[str] = set()
    for bfm in pf.get("bfm_configs", []):
        bfm_signals.update(bfm.get("signals", {}).values())

    blueprint = state["blueprint"]
    topology = blueprint.setdefault("topology", {})
    agents = topology.setdefault("agents", [])
    io_spec = blueprint.get("io_specification", {})
    all_inputs = io_spec.get("inputs", [])
    all_outputs = io_spec.get("outputs", [])

    existing_agent_names = {a["name"] for a in agents}

    # Identify the primary (first active) agent — never upgrade it to reactive
    # because sequences need to run on it.
    primary_agent = next(
        (a["name"] for a in agents if a.get("mode", "active") == "active"),
        None,
    )

    for need in agent_needs:
        need_type = need.get("type", "")
        interface = need.get("interface", "")
        signals = need.get("signals", [])

        # Skip if a BFM template already covers these signals
        if bfm_signals and set(signals) & bfm_signals:
            log.info(
                "[Phase 2B] Skipping reactive agent for '%s' — covered by BFM template",
                interface,
            )
            continue

        # Generate agent name from interface — sanitize to valid SV identifier
        agent_name = re.sub(r'[^a-zA-Z0-9]', '_', interface)
        agent_name = re.sub(r'_+', '_', agent_name).strip('_').lower()
        if not agent_name or agent_name in existing_agent_names:
            continue

        # Skip if an existing agent already covers these signals
        signal_set = set(signals)
        log.info("[Phase 3 prep] Checking need '%s' (%s), %d signals", interface, need_type, len(signals))
        already_covered = False
        for existing_agent in agents:
            existing_sigs = set(
                existing_agent.get("input_signals", [])
                + existing_agent.get("output_signals", [])
            )
            if signal_set & existing_sigs:
                # Upgrade existing agent to reactive — but NEVER the primary agent
                # (sequences need to run on the primary agent's sequencer)
                if existing_agent.get("mode") == "active" and existing_agent["name"] != primary_agent:
                    existing_agent["mode"] = "reactive"
                    existing_agent["agent_need"] = need
                    log.info(
                        "[Phase 3 prep] Upgraded agent '%s' to reactive",
                        existing_agent["name"],
                    )
                already_covered = True
                break
        if already_covered:
            continue

        # Determine which signals this reactive agent controls (inputs to DUT)
        # and which it monitors (outputs from DUT)
        input_names = {s["name"] for s in all_inputs}
        output_names = {s["name"] for s in all_outputs}

        agent_input_signals = [s for s in signals if s in input_names]
        agent_output_signals = [s for s in signals if s in output_names]

        reactive_agent = {
            "name": agent_name,
            "mode": "reactive",
            "input_signals": agent_input_signals,
            "output_signals": agent_output_signals,
            "agent_need": need,
        }
        agents.append(reactive_agent)
        existing_agent_names.add(agent_name)
        log.info(
            "[Phase 3 prep] Added reactive agent '%s' (%s) with %d signals",
            agent_name, need_type, len(signals),
        )
