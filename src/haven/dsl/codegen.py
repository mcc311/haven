"""Deterministic DSL → SystemVerilog codegen.

Converts DSLSequenceSet into UVM sequence classes. No LLM involved —
correct-by-construction from structured DSL definitions.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from haven.dsl.schema import (
    BFMActionStep,
    BusFieldMapping,
    DSLSequence,
    DSLSequenceSet,
    DelayStep,
    MemoryWriteStep,
    PollStep,
    RandomizeSendStep,
    RegisterReadStep,
    RegisterWriteStep,
)

log = logging.getLogger(__name__)

_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


# ── DSL safety filter counters (paper instrumentation) ─────────────────
# Accumulated per-generate() call; caller should read & reset after use.
class DSLFilterStats:
    """Tracks how many constraints the DSL safety filter drops, by reason."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.illegal_call: int = 0       # $urandom etc. in constraint
        self.nonrand_field: int = 0      # constraint on non-rand / handshake
        self.bitselect_expr: int = 0     # (expr)[N:M] in constraint
        self.local_bitselect: int = 0    # local_var[N:M] not a field
        self.total_kept: int = 0         # constraints that passed filter
        self.total_input: int = 0        # total constraints seen

    def to_dict(self) -> dict:
        return {
            "total_input": self.total_input,
            "total_kept": self.total_kept,
            "dropped_illegal_call": self.illegal_call,
            "dropped_nonrand_field": self.nonrand_field,
            "dropped_bitselect_expr": self.bitselect_expr,
            "dropped_local_bitselect": self.local_bitselect,
        }


# Module-level singleton — read by task_graph after generate()
dsl_filter_stats = DSLFilterStats()


def _fix_bus_mapping(
    bus_mapping: BusFieldMapping,
    seq_item_fields: list[dict],
    seq_item_code: str = "",
) -> BusFieldMapping:
    """Validate bus_field_mapping against actual seq_item fields.

    Only overrides fields that are NOT found in the seq_item. Preserves
    valid fields from the original mapping (especially important for
    AXI4-Lite where we vs axil_we naming matters).
    """
    field_names = {f["name"] for f in seq_item_fields}

    # Also extract field names from actual seq_item code (more reliable)
    # This catches fields added by LLM that aren't in blueprint
    if seq_item_code:
        for m in re.finditer(r'\b(?:rand\s+)?(?:bit|logic|reg)\s+(?:\[\d+:\d+\]\s+)?(\w+)\s*;', seq_item_code):
            field_names.add(m.group(1))

    # Check if current mapping is already valid
    needed = [bus_mapping.addr, bus_mapping.data, bus_mapping.we, bus_mapping.read_data]
    if all(n in field_names for n in needed):
        return bus_mapping

    log.warning(
        "Bus field mapping has invalid names (%s). Applying heuristic.",
        needed,
    )

    input_fields = {f["name"] for f in seq_item_fields if f.get("direction") == "input"}
    output_fields = {f["name"] for f in seq_item_fields if f.get("direction") == "output"}
    all_rand = {f["name"] for f in seq_item_fields if f.get("is_rand", True)}
    all_names = input_fields | output_fields | all_rand | field_names

    def _find(candidates: set[str], *patterns: str) -> str | None:
        for pat in patterns:
            for name in candidates:
                if pat in name.lower():
                    return name
        return None

    def _keep_or_find(current: str | None, candidates: set[str], *patterns: str) -> str | None:
        """Keep current value if it exists in seq_item fields, else heuristic."""
        if current and current in all_names:
            return current
        return _find(candidates, *patterns)

    # Fix each field individually — preserve valid ones
    awaddr = _keep_or_find(bus_mapping.awaddr, input_fields, "awaddr")
    araddr = _keep_or_find(bus_mapping.araddr, input_fields, "araddr")
    wdata = _keep_or_find(bus_mapping.wdata, input_fields, "wdata")
    wstrb = _keep_or_find(bus_mapping.wstrb, input_fields, "wstrb")
    # Generic fields: prefer AXI4-Lite specific if available
    addr = awaddr or _keep_or_find(bus_mapping.addr, input_fields, "adr", "addr")
    data = wdata or _keep_or_find(bus_mapping.data, input_fields, "dat", "data")
    we = _keep_or_find(bus_mapping.we, input_fields, "we", "write")
    read_data = _keep_or_find(bus_mapping.read_data, output_fields, "rdata", "dat", "data")
    sel = wstrb or _keep_or_find(bus_mapping.sel, input_fields, "sel")

    if addr and data and we and read_data:
        fixed = BusFieldMapping(
            addr=addr,
            data=data,
            we=we,
            read_data=read_data,
            sel=sel,
            nop_addr=bus_mapping.nop_addr,
            awaddr=awaddr,
            araddr=araddr,
            wdata=wdata,
            wstrb=wstrb,
        )
        log.info("Fixed bus_field_mapping: %s", fixed.model_dump())
        return fixed

    log.warning("Heuristic failed — returning original mapping.")
    return bus_mapping


class DSLCodegen:
    """Deterministic DSL → SystemVerilog converter.

    Uses Jinja2 template to produce correct-by-construction UVM
    sequence code from structured DSL definitions.
    """

    def __init__(self, templates_dir: Path | None = None) -> None:
        tdir = templates_dir or _TEMPLATES_DIR
        self.env = Environment(
            loader=FileSystemLoader(str(tdir)),
            keep_trailing_newline=True,
            trim_blocks=True,
            lstrip_blocks=True,
        )

    def generate(
        self,
        dsl: DSLSequenceSet,
        bus_mapping: BusFieldMapping | None = None,
        seq_item_fields: list[dict] | None = None,
        seq_item_code: str = "",
        bfm_configs: list[dict] | None = None,
    ) -> list[str]:
        """Convert all DSL sequences to SystemVerilog code strings.

        Parameters
        ----------
        dsl:
            Complete DSL sequence set.
        bus_mapping:
            Bus field mapping for register operations.
            None for simple designs (only randomize_send supported).
        seq_item_fields:
            Seq_item field definitions from blueprint. Used to validate
            and fix bus_field_mapping if LLM returned generic names.
        seq_item_code:
            Raw SystemVerilog source of the seq_item class. Used to
            extract rand/nonrand fields for constraint safety filtering.
        bfm_configs:
            BFM configurations (list of dicts with protocol, signals, params).
            Used for memory_write and bfm_action step rendering.

        Returns
        -------
        list[str]
            One SV code string per sequence.
        """
        if bus_mapping and seq_item_fields:
            bus_mapping = _fix_bus_mapping(bus_mapping, seq_item_fields, seq_item_code)

        # Build field sets for constraint safety filtering
        all_fields: set[str] = set()
        exclude_fields: set[str] = set()
        if seq_item_code:
            from haven.utils.field_extractor import parse_seq_item_fields
            parsed = parse_seq_item_fields(seq_item_code)
            all_fields = parsed.all_names
            exclude_fields = set(parsed.nonrand)

        # Bus handshake signals are ALWAYS non-rand (driven by template driver)
        if bus_mapping:
            for attr in ("cyc", "stb", "ack"):
                val = getattr(bus_mapping, attr, None)
                if val:
                    exclude_fields.add(val)

        # Build BFM hierpath lookup for memory_write / bfm_action steps
        # Use $root prefix so hierarchical references work from package-included sequences
        bfm_hierpath: dict[str, str] = {}  # protocol → hierpath
        module_name = dsl.module_name
        for bfm in (bfm_configs or []):
            proto = bfm.get("protocol", "") if isinstance(bfm, dict) else getattr(bfm, "protocol", "")
            hierpath = f"$root.{module_name}_top.u_{proto}_bfm"
            bfm_hierpath[proto] = hierpath

        results = []
        for seq in dsl.sequences:
            sv = self.generate_single(
                seq, module_name, bus_mapping,
                all_fields=all_fields,
                exclude_fields=exclude_fields,
                bfm_hierpath=bfm_hierpath,
            )
            results.append(sv)
        return results

    def generate_single(
        self,
        seq: DSLSequence,
        module_name: str,
        bus_mapping: BusFieldMapping | None = None,
        all_fields: set[str] | None = None,
        exclude_fields: set[str] | None = None,
        bfm_hierpath: dict[str, str] | None = None,
    ) -> str:
        """Convert a single DSL sequence to SystemVerilog."""
        rendered_steps = self._render_steps(
            seq, module_name, bus_mapping,
            all_fields=all_fields or set(),
            exclude_fields=exclude_fields or set(),
            bfm_hierpath=bfm_hierpath or {},
        )

        # Detect BFM protocols used by bfm_action steps in this sequence
        bfm_protocols: list[str] = []
        all_steps = list(seq.init_steps or []) + list(seq.steps)
        for step in all_steps:
            if isinstance(step, BFMActionStep) and step.bfm not in bfm_protocols:
                bfm_protocols.append(step.bfm)

        template = self.env.get_template("sequences/dsl_sequence.sv.j2")
        return template.render(
            module_name=module_name,
            seq=seq,
            rendered_steps=rendered_steps,
            bfm_protocols=bfm_protocols,
        )

    def _render_steps(
        self,
        seq: DSLSequence,
        module_name: str,
        bus_mapping: BusFieldMapping | None,
        all_fields: set[str] = frozenset(),
        exclude_fields: set[str] = frozenset(),
        bfm_hierpath: dict[str, str] | None = None,
    ) -> str:
        """Render all steps in a sequence to SV code lines.

        init_steps are prepended before main steps so each sequence
        is self-contained (can run independently).
        """
        _bfm = bfm_hierpath or {}
        lines: list[str] = []
        # Init steps first (self-containment)
        if seq.init_steps:
            lines.append("    // === Initialization ===")
            for step in seq.init_steps:
                step_lines = self._render_step(
                    step, module_name, bus_mapping,
                    all_fields, exclude_fields, _bfm,
                )
                lines.extend(step_lines)
            lines.append("")
        # Main steps
        for step in seq.steps:
            step_lines = self._render_step(
                step, module_name, bus_mapping,
                all_fields, exclude_fields, _bfm,
            )
            lines.extend(step_lines)
        return "\n".join(lines)

    def _render_step(
        self,
        step,
        module_name: str,
        bus_mapping: BusFieldMapping | None,
        all_fields: set[str] = frozenset(),
        exclude_fields: set[str] = frozenset(),
        bfm_hierpath: dict[str, str] | None = None,
    ) -> list[str]:
        """Render a single step to SV lines."""
        indent = "    "

        if isinstance(step, RegisterWriteStep):
            if bus_mapping is None:
                log.warning(
                    "Skipping register_write step '%s' — no bus_field_mapping.",
                    step.name,
                )
                return [f"{indent}// Skipped register_write '{step.name}' (no bus mapping)"]
            return self._render_register_write(step, module_name, bus_mapping, indent)

        if isinstance(step, RegisterReadStep):
            if bus_mapping is None:
                log.warning(
                    "Skipping register_read step '%s' — no bus_field_mapping.",
                    step.name,
                )
                return [f"{indent}// Skipped register_read '{step.name}' (no bus mapping)"]
            return self._render_register_read(step, module_name, bus_mapping, indent)

        if isinstance(step, PollStep):
            if bus_mapping is None:
                log.warning(
                    "Skipping poll step '%s' — no bus_field_mapping.",
                    step.name,
                )
                return [f"{indent}// Skipped poll '{step.name}' (no bus mapping)"]
            return self._render_poll(step, module_name, bus_mapping, indent)

        if isinstance(step, RandomizeSendStep):
            return self._render_randomize_send(
                step, module_name, indent,
                all_fields=all_fields, exclude_fields=exclude_fields,
            )

        if isinstance(step, DelayStep):
            if bus_mapping is None:
                log.warning(
                    "Skipping delay step '%s' — no bus_field_mapping.",
                    step.name,
                )
                return [f"{indent}// Skipped delay '{step.name}' (no bus mapping)"]
            return self._render_delay(step, module_name, bus_mapping, indent)

        if isinstance(step, MemoryWriteStep):
            _bfm = bfm_hierpath or {}
            mem_hierpath = _bfm.get("wishbone_slave", "")
            return self._render_memory_write(step, module_name, bus_mapping, indent, mem_hierpath)

        if isinstance(step, BFMActionStep):
            _bfm = bfm_hierpath or {}
            hierpath = _bfm.get(step.bfm, "")
            if not hierpath:
                log.warning("Skipping bfm_action '%s' — no hierpath for BFM '%s'.", step.name, step.bfm)
                return [f"{indent}// Skipped bfm_action '{step.name}' (no BFM hierpath for '{step.bfm}')"]
            return self._render_bfm_action(step, indent, hierpath)

        log.warning("Unknown step type: %s", type(step).__name__)
        return [f"{indent}// Unknown step type"]

    def _render_register_write(
        self,
        step: RegisterWriteStep,
        module_name: str,
        bm: BusFieldMapping,
        indent: str,
    ) -> list[str]:
        # AXI4-Lite has separate write address channel (awaddr)
        write_addr_field = bm.awaddr if bm.awaddr else bm.addr
        write_data_field = bm.wdata if bm.wdata else bm.data
        lines = [
            f"{indent}// {step.name}",
            f"{indent}txn = {module_name}_seq_item::type_id::create(\"txn\");",
            f"{indent}start_item(txn);",
            f"{indent}txn.{write_addr_field} = {step.addr};",
            f"{indent}txn.{write_data_field} = {step.value};",
            f"{indent}txn.{bm.we} = 1'b1;",
        ]
        if bm.sel:
            lines.append(f"{indent}txn.{bm.sel} = 4'hF;")
        lines.append(f"{indent}finish_item(txn);")
        return lines

    def _render_register_read(
        self,
        step: RegisterReadStep,
        module_name: str,
        bm: BusFieldMapping,
        indent: str,
    ) -> list[str]:
        # AXI4-Lite has separate read address channel
        read_addr_field = bm.araddr if bm.araddr else bm.addr
        return [
            f"{indent}// {step.name}",
            f"{indent}txn = {module_name}_seq_item::type_id::create(\"txn\");",
            f"{indent}start_item(txn);",
            f"{indent}txn.{read_addr_field} = {step.addr};",
            f"{indent}txn.{bm.we} = 1'b0;",
            f"{indent}finish_item(txn);",
            f"{indent}{step.store} = txn.{bm.read_data};",
        ]

    def _render_poll(
        self,
        step: PollStep,
        module_name: str,
        bm: BusFieldMapping,
        indent: str,
    ) -> list[str]:
        i2 = indent + "  "
        # AXI4-Lite has separate read address channel
        read_addr_field = bm.araddr if bm.araddr else bm.addr
        return [
            f"{indent}// {step.name} (poll until {step.condition})",
            f"{indent}begin",
            f"{i2}int _poll_n = 0;",
            f"{i2}do begin",
            f"{i2}  txn = {module_name}_seq_item::type_id::create(\"txn\");",
            f"{i2}  start_item(txn);",
            f"{i2}  txn.{read_addr_field} = {step.addr};",
            f"{i2}  txn.{bm.we} = 1'b0;",
            f"{i2}  finish_item(txn);",
            f"{i2}  {step.store} = txn.{bm.read_data};",
            f"{i2}  _poll_n++;",
            f"{i2}end while (!({step.condition}) && _poll_n < {step.timeout});",
            f"{i2}if (_poll_n >= {step.timeout})",
            f"{i2}  `uvm_error(\"{step.name}\", \"Poll timeout\")",
            f"{indent}end",
        ]

    def _render_randomize_send(
        self,
        step: RandomizeSendStep,
        module_name: str,
        indent: str,
        all_fields: set[str] = frozenset(),
        exclude_fields: set[str] = frozenset(),
    ) -> list[str]:
        lines = [
            f"{indent}// {step.name}",
            f"{indent}repeat ({step.repeat}) begin",
        ]
        i2 = indent + "  "
        lines.append(f"{i2}txn = {module_name}_seq_item::type_id::create(\"txn\");")
        lines.append(f"{i2}start_item(txn);")

        # Safety filter: drop constraints that reference non-rand or handshake fields,
        # or contain procedural calls ($urandom, $random, etc.) invalid in constraints.
        _ILLEGAL_IN_CONSTRAINT = re.compile(
            r'\$(?:urandom|random|urandom_range|clog2|bits|sformatf|display|write)\b'
        )
        safe_constraints = step.constraints
        if step.constraints:
            dsl_filter_stats.total_input += len(step.constraints)
            safe_constraints = []
            for c in step.constraints:
                # Drop constraints with procedural/system calls
                if _ILLEGAL_IN_CONSTRAINT.search(c):
                    log.warning("Dropping constraint with illegal system call: %s", c)
                    dsl_filter_stats.illegal_call += 1
                    continue
                # Drop constraints on non-rand or handshake fields
                if exclude_fields:
                    ids = set(re.findall(r'\b([a-zA-Z_]\w*)\b', c))
                    field_refs = ids & all_fields if all_fields else ids
                    bad = field_refs & exclude_fields
                    if bad:
                        log.warning("Dropping constraint on non-rand/handshake fields %s: %s", bad, c)
                        dsl_filter_stats.nonrand_field += 1
                        continue
                # Drop constraints with bit-select on expressions — invalid in
                # randomize-with blocks (e.g. "(expr)[N:M]" or "local_var[N:M]")
                if re.search(r'\)\s*\[\d+:\d+\]', c):
                    log.warning("Dropping constraint with bit-select on expression: %s", c)
                    dsl_filter_stats.bitselect_expr += 1
                    continue
                # Also strip simple local[N:M] references that aren't seq_item fields
                if all_fields:
                    local_bitsel = re.findall(r'\b(\w+)\s*\[\d+:\d+\]', c)
                    if local_bitsel and not any(v in all_fields for v in local_bitsel):
                        log.warning("Dropping constraint with local bit-select: %s", c)
                        dsl_filter_stats.local_bitselect += 1
                        continue
                safe_constraints.append(c)
            dsl_filter_stats.total_kept += len(safe_constraints)

        if safe_constraints:
            constraint_body = "; ".join(c.rstrip(";").strip() for c in safe_constraints) + " ;"
            lines.append(f"{i2}assert(txn.randomize() with {{ {constraint_body} }});")
        else:
            lines.append(f"{i2}assert(txn.randomize());")
        lines.append(f"{i2}finish_item(txn);")
        lines.append(f"{indent}end")
        return lines

    def _render_delay(
        self,
        step: DelayStep,
        module_name: str,
        bm: BusFieldMapping,
        indent: str,
    ) -> list[str]:
        return [
            f"{indent}// {step.name} ({step.cycles} cycle delay)",
            f"{indent}repeat ({step.cycles}) begin",
            f"{indent}  txn = {module_name}_seq_item::type_id::create(\"txn\");",
            f"{indent}  start_item(txn);",
            f"{indent}  txn.{bm.addr} = {bm.nop_addr};",
            f"{indent}  txn.{bm.we} = 1'b0;",
            f"{indent}  finish_item(txn);",
            f"{indent}end",
        ]

    def _render_memory_write(
        self,
        step: MemoryWriteStep,
        module_name: str,
        bus_mapping: BusFieldMapping | None,
        indent: str,
        mem_bfm_hierpath: str,
    ) -> list[str]:
        if mem_bfm_hierpath:
            return [
                f"{indent}// {step.name} (backdoor memory write)",
                f"{indent}{mem_bfm_hierpath}.backdoor_write({step.addr}, {step.value});",
            ]
        # Fallback: emit as a regular bus write (addr is WB-accessible)
        if bus_mapping is None:
            log.warning("Skipping memory_write '%s' — no BFM and no bus mapping.", step.name)
            return [f"{indent}// Skipped memory_write '{step.name}' (no BFM or bus mapping)"]
        bm = bus_mapping
        lines = [
            f"{indent}// {step.name} (bus-write fallback, not backdoor)",
            f"{indent}txn = {module_name}_seq_item::type_id::create(\"txn\");",
            f"{indent}start_item(txn);",
            f"{indent}txn.{bm.addr} = {step.addr};",
            f"{indent}txn.{bm.data} = {step.value};",
            f"{indent}txn.{bm.we} = 1'b1;",
        ]
        if bm.sel:
            lines.append(f"{indent}txn.{bm.sel} = 4'hF;")
        lines.append(f"{indent}finish_item(txn);")
        return lines

    def _render_bfm_action(
        self,
        step: BFMActionStep,
        indent: str,
        hierpath: str,
    ) -> list[str]:
        # Use virtual interface handle (set up by template via uvm_config_db)
        handle = f"{step.bfm}_bfm_h"
        if step.params:
            param_str = ", ".join(step.params.values())
            call = f"{handle}.{step.action}({param_str})"
        else:
            call = f"{handle}.{step.action}()"
        return [
            f"{indent}// {step.name} (BFM action: {step.bfm}.{step.action})",
            f"{indent}{call};",
        ]
