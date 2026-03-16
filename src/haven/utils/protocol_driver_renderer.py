"""Render protocol-aware UVM driver and monitor from Jinja2 templates.

Replaces LLM-generated driver/monitor for known bus protocols (Wishbone, direct).
The LLM's role is protocol detection + signal mapping (Phase 2B); the template
handles deterministic code generation.
"""

from __future__ import annotations

import logging
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

log = logging.getLogger(__name__)

_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


def _detect_protocol(blueprint: dict) -> str | None:
    """Detect which protocol template to use from the blueprint.

    Returns "axi4lite" if bus_field_mapping has awvalid/arvalid/wvalid,
    "wishbone" if bus_field_mapping has cyc/stb/ack,
    "direct" for all other designs, or None if no protocol flows.
    """
    pf = blueprint.get("protocol_flows") or {}
    bfm = pf.get("bus_field_mapping")
    if bfm and bfm.get("awvalid") and bfm.get("arvalid") and bfm.get("wvalid"):
        return "axi4lite"
    if bfm and bfm.get("cyc") and bfm.get("stb") and bfm.get("ack"):
        return "wishbone"
    return "direct"


def _build_bus_context(blueprint: dict) -> dict:
    """Build the 'bus' context dict from bus_field_mapping (Wishbone)."""
    pf = blueprint.get("protocol_flows") or {}
    bfm = pf.get("bus_field_mapping") or {}

    # Determine data width from IO spec
    io_spec = blueprint.get("io_specification", {})
    inputs = io_spec.get("inputs", [])
    outputs = io_spec.get("outputs", [])
    all_sigs = {s["name"]: s for s in inputs + outputs}

    data_field = bfm.get("data", "")
    addr_field = bfm.get("addr", "")
    data_width = all_sigs.get(data_field, {}).get("width", 8)
    addr_width = all_sigs.get(addr_field, {}).get("width", 8)

    return {
        "addr": bfm.get("addr", ""),
        "data": bfm.get("data", ""),
        "we": bfm.get("we", ""),
        "read_data": bfm.get("read_data", ""),
        "sel": bfm.get("sel"),
        "cyc": bfm.get("cyc", ""),
        "stb": bfm.get("stb", ""),
        "ack": bfm.get("ack", ""),
        "data_width": data_width,
        "addr_width": addr_width,
    }


def _build_axi4lite_bus_context(blueprint: dict) -> dict:
    """Build the 'bus' context dict from bus_field_mapping (AXI4-Lite)."""
    pf = blueprint.get("protocol_flows") or {}
    bfm = pf.get("bus_field_mapping") or {}

    io_spec = blueprint.get("io_specification", {})
    inputs = io_spec.get("inputs", [])
    outputs = io_spec.get("outputs", [])
    all_sigs = {s["name"]: s for s in inputs + outputs}

    # Determine widths from wdata/awaddr
    wdata_field = bfm.get("wdata", "")
    awaddr_field = bfm.get("awaddr", "")
    data_width = all_sigs.get(wdata_field, {}).get("width", 32)
    addr_width = all_sigs.get(awaddr_field, {}).get("width", 32)

    return {
        # Generic seq_item fields (shared with Wishbone for DSL compatibility)
        "addr": bfm.get("addr", awaddr_field),
        "data": bfm.get("data", wdata_field),
        "we": bfm.get("we", ""),
        "read_data": bfm.get("read_data", bfm.get("rdata", "")),
        # Write Address channel
        "awaddr": bfm.get("awaddr", ""),
        "awvalid": bfm.get("awvalid", ""),
        "awready": bfm.get("awready", ""),
        "awprot": bfm.get("awprot"),
        # Write Data channel
        "wdata": bfm.get("wdata", ""),
        "wvalid": bfm.get("wvalid", ""),
        "wready": bfm.get("wready", ""),
        "wstrb": bfm.get("wstrb", ""),
        # Write Response channel
        "bresp": bfm.get("bresp", ""),
        "bvalid": bfm.get("bvalid", ""),
        "bready": bfm.get("bready", ""),
        # Read Address channel
        "araddr": bfm.get("araddr", ""),
        "arvalid": bfm.get("arvalid", ""),
        "arready": bfm.get("arready", ""),
        "arprot": bfm.get("arprot"),
        # Read Data channel
        "rdata": bfm.get("rdata", ""),
        "rvalid": bfm.get("rvalid", ""),
        "rready": bfm.get("rready", ""),
        "rresp": bfm.get("rresp", ""),
        # Dimensions
        "data_width": data_width,
        "addr_width": addr_width,
    }


def _get_bus_signal_names(bus_ctx: dict) -> set[str]:
    """Get all bus signal names to exclude from extra signals."""
    names = set()
    for key in ("addr", "data", "we", "read_data", "sel", "cyc", "stb", "ack"):
        val = bus_ctx.get(key)
        if val:
            names.add(val)
    return names


def _get_axi4lite_signal_names(bus_ctx: dict) -> set[str]:
    """Get all AXI4-Lite signal names to exclude from extra signals."""
    names = set()
    for key in ("addr", "data", "we", "read_data",
                "awaddr", "awvalid", "awready", "awprot",
                "wdata", "wvalid", "wready", "wstrb",
                "bresp", "bvalid", "bready",
                "araddr", "arvalid", "arready", "arprot",
                "rdata", "rvalid", "rready", "rresp"):
        val = bus_ctx.get(key)
        if val:
            names.add(val)
    return names


def _handshake_from_blueprint(blueprint: dict) -> dict | None:
    """Detect handshake signals for direct protocol designs.

    Returns a dict describing the driver-side handshake (what to wait for
    after each transaction).  ``out_ready`` is treated as an output-side
    result signal and used for monitor sampling, not driver blocking — to
    avoid 500-cycle waits on hash-style DUTs that only assert ``out_ready``
    after a full computation.
    """
    io_spec = blueprint.get("io_specification", {})
    outputs = io_spec.get("outputs", [])
    output_names = {s["name"] for s in outputs}

    # Common handshake output signals (input-side acknowledgment)
    for name in ("ready", "ready_o"):
        if name in output_names:
            return {"type": "ready", "ready": name}
    for name in ("done", "done_o", "out_done"):
        if name in output_names:
            return {"type": "done", "done": name}
    # Backpressure: wait while buffer_full is high (inverted ready)
    for name in ("buffer_full", "busy", "full"):
        if name in output_names:
            return {"type": "busy", "busy": name}

    return None


def _monitor_trigger_from_blueprint(blueprint: dict) -> dict | None:
    """Detect the output-side trigger signal for the monitor.

    Separate from driver handshake — the monitor samples when the DUT
    signals that output data is valid.
    """
    io_spec = blueprint.get("io_specification", {})
    outputs = io_spec.get("outputs", [])
    output_names = {s["name"] for s in outputs}

    # Output-side readiness / completion
    for name in ("out_ready", "result_valid", "valid", "valid_o"):
        if name in output_names:
            return {"type": "ready", "ready": name}
    for name in ("ready", "ready_o"):
        if name in output_names:
            return {"type": "ready", "ready": name}
    for name in ("done", "done_o", "out_done"):
        if name in output_names:
            return {"type": "done", "done": name}

    return None


class ProtocolDriverRenderer:
    """Render protocol-aware UVM driver and monitor templates."""

    def __init__(self, templates_dir: Path | None = None) -> None:
        tdir = templates_dir or _TEMPLATES_DIR
        self.env = Environment(
            loader=FileSystemLoader(str(tdir)),
            keep_trailing_newline=True,
            trim_blocks=True,
            lstrip_blocks=True,
        )

    def can_render(self, blueprint: dict, comp_type: str) -> bool:
        """Check if we have a template for this component type."""
        if comp_type not in ("driver", "monitor"):
            return False
        protocol = _detect_protocol(blueprint)
        return protocol is not None

    def render_agent_monitor(
        self,
        blueprint: dict,
        agent: dict,
        *,
        class_name: str | None = None,
    ) -> str:
        """Render a generic per-agent monitor that samples only matching signals.

        For non-primary agents (MII, MDIO, DMA, etc.), generates a simple
        monitor that samples the agent's signals from the shared interface.
        Only includes signals present in both the agent and the seq_item fields.
        """
        module_name = blueprint.get("module_name", "DUT")
        agent_name = agent.get("name", "")

        if class_name is None:
            class_name = f"{module_name}_{agent_name}__monitor"

        clock_cfg = blueprint.get("clock", {"port": "clk"})
        reset_cfg = blueprint.get("reset", {"name": "rst_n", "level": "low"})

        # Get seq_item field names
        seq_fields = {
            f["name"]
            for f in blueprint.get("data_contracts", {}).get("seq_item_fields", [])
        }

        # Get agent signals (both input and output from agent's perspective)
        agent_sigs = (
            agent.get("input_signals", []) + agent.get("output_signals", [])
        )
        # Only sample signals that exist in the seq_item
        valid_sigs = [s for s in agent_sigs if s in seq_fields]

        # Detect handshake for Wishbone-like agents
        handshake = None
        sig_set = set(agent_sigs)
        # Check for Wishbone master handshake (m_wb_stb_o && m_wb_cyc_o && m_wb_ack_i)
        for prefix in ("m_wb_", "wb_", ""):
            stb = f"{prefix}stb_o" if prefix else "stb_o"
            cyc = f"{prefix}cyc_o" if prefix else "cyc_o"
            ack = f"{prefix}ack_i" if prefix else "ack_i"
            if stb in sig_set and cyc in sig_set and ack in sig_set:
                handshake = f"vif.{stb} && vif.{cyc} && vif.{ack}"
                break
            stb_i = f"{prefix}stb_i" if prefix else "stb_i"
            cyc_i = f"{prefix}cyc_i" if prefix else "cyc_i"
            ack_o = f"{prefix}ack_o" if prefix else "ack_o"
            if stb_i in sig_set and cyc_i in sig_set and ack_o in sig_set:
                handshake = f"vif.{stb_i} && vif.{cyc_i} && vif.{ack_o}"
                break

        template = self.env.get_template("monitors/monitor_agent_generic.sv.j2")
        return template.render(
            module_name=module_name,
            class_name=class_name,
            clock=clock_cfg,
            reset=reset_cfg,
            agent_signals=valid_sigs,
            handshake_condition=handshake,
        )

    def render_driver(
        self,
        blueprint: dict,
        *,
        class_name: str | None = None,
        agent_name: str | None = None,
    ) -> str:
        """Render a protocol-aware driver template."""
        module_name = blueprint.get("module_name", "DUT")
        protocol = _detect_protocol(blueprint)

        if class_name is None:
            if agent_name:
                class_name = f"{module_name}_{agent_name}__driver"
            else:
                class_name = f"{module_name}_driver"

        clock_cfg = blueprint.get("clock", {"port": "clk"})
        reset_cfg = blueprint.get("reset", {"name": "rst_n", "level": "low"})

        if protocol == "axi4lite":
            return self._render_axi4lite_driver(
                blueprint, module_name, class_name, clock_cfg, reset_cfg,
            )
        elif protocol == "wishbone":
            return self._render_wishbone_driver(
                blueprint, module_name, class_name, clock_cfg, reset_cfg,
            )
        else:
            result = self._render_direct_driver(
                blueprint, module_name, class_name, clock_cfg, reset_cfg,
            )
            return result  # None triggers LLM fallback

    def render_monitor(
        self,
        blueprint: dict,
        *,
        class_name: str | None = None,
        agent_name: str | None = None,
    ) -> str:
        """Render a protocol-aware monitor template."""
        module_name = blueprint.get("module_name", "DUT")
        protocol = _detect_protocol(blueprint)

        if class_name is None:
            if agent_name:
                class_name = f"{module_name}_{agent_name}__monitor"
            else:
                class_name = f"{module_name}_monitor"

        clock_cfg = blueprint.get("clock", {"port": "clk"})
        reset_cfg = blueprint.get("reset", {"name": "rst_n", "level": "low"})

        if protocol == "axi4lite":
            return self._render_axi4lite_monitor(
                blueprint, module_name, class_name, clock_cfg, reset_cfg,
            )
        elif protocol == "wishbone":
            return self._render_wishbone_monitor(
                blueprint, module_name, class_name, clock_cfg, reset_cfg,
            )
        else:
            return self._render_direct_monitor(
                blueprint, module_name, class_name, clock_cfg, reset_cfg,
            )

    def _render_wishbone_driver(
        self, blueprint, module_name, class_name, clock_cfg, reset_cfg,
    ) -> str:
        bus_ctx = _build_bus_context(blueprint)
        bus_sigs = _get_bus_signal_names(bus_ctx)

        # Extra input signals to drive (non-bus, non-clock/reset)
        io_spec = blueprint.get("io_specification", {})
        clock_port = clock_cfg.get("port", "clk")
        reset_name = reset_cfg.get("name", "rst_n")
        exclude = bus_sigs | {clock_port, reset_name}
        # Also exclude extra clock ports
        for s in io_spec.get("inputs", []):
            if "clk" in s["name"].lower() and s["name"] != clock_port:
                exclude.add(s["name"])

        extra_drive = [
            s for s in io_spec.get("inputs", [])
            if s["name"] not in exclude
        ]

        template = self.env.get_template("drivers/driver_wishbone_master.sv.j2")
        return template.render(
            module_name=module_name,
            class_name=class_name,
            clock=clock_cfg,
            reset=reset_cfg,
            bus=bus_ctx,
            extra_drive_signals=extra_drive,
        )

    def _render_wishbone_monitor(
        self, blueprint, module_name, class_name, clock_cfg, reset_cfg,
    ) -> str:
        bus_ctx = _build_bus_context(blueprint)
        bus_sigs = _get_bus_signal_names(bus_ctx)

        io_spec = blueprint.get("io_specification", {})
        clock_port = clock_cfg.get("port", "clk")
        reset_name = reset_cfg.get("name", "rst_n")
        exclude = bus_sigs | {clock_port, reset_name}
        for s in io_spec.get("inputs", []):
            if "clk" in s["name"].lower() and s["name"] != clock_port:
                exclude.add(s["name"])

        # Extra signals to monitor (non-bus outputs + non-bus inputs)
        all_sigs = io_spec.get("inputs", []) + io_spec.get("outputs", [])
        extra_monitor = [s for s in all_sigs if s["name"] not in exclude]

        template = self.env.get_template("monitors/monitor_wishbone.sv.j2")
        return template.render(
            module_name=module_name,
            class_name=class_name,
            clock=clock_cfg,
            reset=reset_cfg,
            bus=bus_ctx,
            extra_monitor_signals=extra_monitor,
        )

    def _render_axi4lite_driver(
        self, blueprint, module_name, class_name, clock_cfg, reset_cfg,
    ) -> str:
        bus_ctx = _build_axi4lite_bus_context(blueprint)
        template = self.env.get_template("drivers/driver_axi4lite_master.sv.j2")
        return template.render(
            module_name=module_name,
            class_name=class_name,
            clock=clock_cfg,
            reset=reset_cfg,
            bus=bus_ctx,
        )

    def _render_axi4lite_monitor(
        self, blueprint, module_name, class_name, clock_cfg, reset_cfg,
    ) -> str:
        bus_ctx = _build_axi4lite_bus_context(blueprint)
        bus_sigs = _get_axi4lite_signal_names(bus_ctx)

        io_spec = blueprint.get("io_specification", {})
        clock_port = clock_cfg.get("port", "clk")
        reset_name = reset_cfg.get("name", "rst_n")
        exclude = bus_sigs | {clock_port, reset_name}
        for s in io_spec.get("inputs", []):
            if "clk" in s["name"].lower() and s["name"] != clock_port:
                exclude.add(s["name"])

        all_sigs = io_spec.get("inputs", []) + io_spec.get("outputs", [])
        extra_monitor = [s for s in all_sigs if s["name"] not in exclude]

        template = self.env.get_template("monitors/monitor_axi4lite.sv.j2")
        return template.render(
            module_name=module_name,
            class_name=class_name,
            clock=clock_cfg,
            reset=reset_cfg,
            bus=bus_ctx,
            extra_monitor_signals=extra_monitor,
        )

    def _render_direct_driver(
        self, blueprint, module_name, class_name, clock_cfg, reset_cfg,
    ) -> str | None:
        io_spec = blueprint.get("io_specification", {})
        clock_port = clock_cfg.get("port", "clk")
        reset_name = reset_cfg.get("name", "rst_n")
        exclude = {clock_port, reset_name}
        for s in io_spec.get("inputs", []):
            if "clk" in s["name"].lower() and s["name"] != clock_port:
                exclude.add(s["name"])

        drive_signals = [
            s for s in io_spec.get("inputs", [])
            if s["name"] not in exclude
        ]
        handshake = _handshake_from_blueprint(blueprint)

        template = self.env.get_template("drivers/driver_direct.sv.j2")
        return template.render(
            module_name=module_name,
            class_name=class_name,
            clock=clock_cfg,
            reset=reset_cfg,
            drive_signals=drive_signals,
            handshake=handshake,
        )

    def _render_direct_monitor(
        self, blueprint, module_name, class_name, clock_cfg, reset_cfg,
    ) -> str:
        io_spec = blueprint.get("io_specification", {})
        clock_port = clock_cfg.get("port", "clk")
        reset_name = reset_cfg.get("name", "rst_n")
        exclude = {clock_port, reset_name}
        for s in io_spec.get("inputs", []):
            if "clk" in s["name"].lower() and s["name"] != clock_port:
                exclude.add(s["name"])

        all_signals = [
            s for s in io_spec.get("inputs", []) + io_spec.get("outputs", [])
            if s["name"] not in exclude
        ]
        handshake = _monitor_trigger_from_blueprint(blueprint)

        template = self.env.get_template("monitors/monitor_direct.sv.j2")
        return template.render(
            module_name=module_name,
            class_name=class_name,
            clock=clock_cfg,
            reset=reset_cfg,
            all_signals=all_signals,
            handshake=handshake,
        )
