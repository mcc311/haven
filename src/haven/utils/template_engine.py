"""Jinja2 template engine for deterministic UVM component generation."""

from __future__ import annotations

import logging
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

log = logging.getLogger(__name__)

_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


class TemplateEngine:
    """Render UVM components from Jinja2 templates using Blueprint data.

    Handles the 8 deterministic components: interface, sequencer, agent,
    scoreboard, env, test, top, filelist.
    """

    def __init__(self, templates_dir: Path | None = None) -> None:
        tdir = templates_dir or _TEMPLATES_DIR
        self.env = Environment(
            loader=FileSystemLoader(str(tdir)),
            keep_trailing_newline=True,
            trim_blocks=True,
            lstrip_blocks=True,
        )

    def render(self, component_name: str, blueprint: dict, **extra_context) -> str:
        """Render a single UVM component from its template.

        Parameters
        ----------
        component_name:
            One of ``interface``, ``sequencer``, ``agent``, ``scoreboard``,
            ``env``, ``test``, ``pkg``, ``top``, ``filelist``.
        blueprint:
            UVM Blueprint JSON from Phase 2.
        **extra_context:
            Additional Jinja2 variables (e.g. ``sequence_files``, ``dut_file``).

        Returns
        -------
        str
            Rendered SystemVerilog (or filelist) code.
        """
        ext = "f" if component_name == "filelist" else "sv"
        template_file = f"core/{component_name}.{ext}.j2"

        template = self.env.get_template(template_file)
        context = self._build_context(blueprint)
        # Merge set-valued keys (extra_clock_ports) rather than overwrite
        if "extra_clock_ports" in extra_context and "extra_clock_ports" in context:
            context["extra_clock_ports"] = (
                context["extra_clock_ports"] | extra_context.pop("extra_clock_ports")
            )
        context.update(extra_context)

        # Exclude BFM-driven ports from extra_clock_ports — BFMs that
        # generate clock outputs (e.g. MII PHY rx_clk/tx_clk) must feed
        # the DUT via vif, not be overridden by clk2.
        if context.get("extra_clock_ports"):
            bfm_driven: set[str] = set()
            for bfm in context.get("bfm_configs", []):
                sigs = bfm.get("signals", {}) if isinstance(bfm, dict) else getattr(bfm, "signals", {}) or {}
                if isinstance(sigs, dict):
                    for actual in sigs.values():
                        bfm_driven.add(actual)
            removed = context["extra_clock_ports"] & bfm_driven
            if removed:
                log.info("extra_clock_ports: excluding BFM-driven ports %s", removed)
            context["extra_clock_ports"] -= bfm_driven

        rendered = template.render(**context)
        log.info("Rendered template: %s", template_file)
        return rendered

    @staticmethod
    def _build_context(blueprint: dict) -> dict:
        """Extract template variables from the blueprint.

        Flattens the blueprint into a dict suitable for Jinja2 rendering:
        ``module_name``, ``io``, ``reset``, ``ref_model``, ``all_signals``, etc.
        """
        module_name = blueprint.get("module_name", "DUT")
        io_spec = blueprint.get("io_specification", {})
        reset_cfg = blueprint.get("reset", {})
        clock_cfg = blueprint.get("clock", {})
        # Default clock DUT port to "clk" if not specified
        if "port" not in clock_cfg:
            clock_cfg["port"] = "clk"
        ref_model = blueprint.get("ref_model", {})

        inputs = io_spec.get("inputs", [])
        outputs = io_spec.get("outputs", [])

        # Filter out clock/reset signals — they are already declared as
        # interface ports in the template and must not appear in signal
        # lists / modports (causes IPD / SV-MPDM compile errors).
        clock_port = clock_cfg.get("port", "clk")
        reset_name = reset_cfg.get("name", "rst_n")
        _exclude = {clock_port, reset_name}
        inputs = [s for s in inputs if s["name"] not in _exclude]
        outputs = [s for s in outputs if s["name"] not in _exclude]
        inouts = [s for s in io_spec.get("inouts", []) if s["name"] not in _exclude]

        all_signals = inputs + outputs + inouts

        # Determine which outputs have matching exp_* fields in data_contracts.
        # Use name-based matching (exp_<output>) instead of relying on LLM
        # direction tags, which are inconsistent across runs.
        seq_item_fields = blueprint.get("data_contracts", {}).get("seq_item_fields", [])
        exp_field_names = {f["name"] for f in seq_item_fields if f["name"].startswith("exp_")}
        check_outputs = [sig for sig in outputs if f"exp_{sig['name']}" in exp_field_names]

        # Multi-agent topology — only passed for multi-agent designs
        topology = blueprint.get("topology", {})
        agents = topology.get("agents", [])
        primary_agent_name = next(
            (a["name"] for a in agents if a.get("mode", "active") == "active"),
            agents[0]["name"] if agents else "",
        )

        # Detect extra clock ports: input signals with "clk" in name
        # that aren't the primary clock — connect to clk2 in top.sv.
        # Exclude BFM-driven ports here so they stay in inputs/all_signals
        # (BFMs drive them via vif).  render() also filters post-merge to
        # catch LLM-added ports that weren't in the blueprint.
        bfm_driven_ports: set[str] = set()
        for bfm in blueprint.get("bfm_configs", []):
            sigs = bfm.get("signals", {})
            if isinstance(sigs, dict):
                for actual in sigs.values():
                    bfm_driven_ports.add(actual)
        extra_clock_ports = set()
        for sig in inputs:
            name_lower = sig["name"].lower()
            if "clk" in name_lower and sig["name"] != clock_port:
                if sig["name"] not in bfm_driven_ports:
                    extra_clock_ports.add(sig["name"])

        # Extra clock ports are connected directly to clk in top.sv.
        # Keep them in dut_inputs for the DUT instantiation, but remove
        # from interface signals (agents/monitors can't meaningfully use them).
        dut_inputs = list(inputs)  # full list for top.sv DUT instantiation
        if extra_clock_ports:
            inputs = [s for s in inputs if s["name"] not in extra_clock_ports]
            all_signals = [s for s in all_signals if s["name"] not in extra_clock_ports]

        return {
            "module_name": module_name,
            "io": {"inputs": inputs, "outputs": outputs, "inouts": inouts},
            "dut_inputs": dut_inputs,
            "all_signals": all_signals,
            "check_outputs": check_outputs,
            "clock": clock_cfg,
            "reset": reset_cfg,
            "ref_model": ref_model,
            "blueprint": blueprint,
            "agents": agents if len(agents) > 1 else [],
            "primary_agent_name": primary_agent_name if len(agents) > 1 else "",
            "extra_clock_ports": extra_clock_ports,
            "loopback_connections": [],
            "loopback_targets": set(),
            "bfm_configs": blueprint.get("bfm_configs", []),
            "static_signals": blueprint.get("static_signals", {}),
            "extra_resets": blueprint.get("extra_resets", []),
        }
