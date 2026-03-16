"""Phase 4B: DSL Sequence Generation — LLM generates structured DSL sequences.

Takes protocol flows from Phase 2B and seq_item fields from Phase 3 to produce
DSL sequences that are then deterministically converted to SystemVerilog.
"""

from __future__ import annotations

import json
import logging

from haven.dsl.schema import BusFieldMapping, DSLSequenceSet
from haven.phases.protocol_flow_extractor import ProtocolFlows
from haven.utils.llm_client import LLMClient

log = logging.getLogger(__name__)

# BFM action registry — protocol → list of task signatures for prompt
_BFM_ACTION_REGISTRY: dict[str, list[str]] = {
    "mii_phy": [
        "send_frame(dst_mac: 48-bit MAC, eth_type: 16-bit, payload_len: int 46-1500)"
        " — Sends a complete Ethernet frame on the RX path to the DUT.",
    ],
    "wishbone_slave": [
        "backdoor_write(addr: ADDR_WIDTH-bit, data: DATA_WIDTH-bit)"
        " — Direct write to BFM internal memory (no bus cycle).",
    ],
}


def _build_rand_info(seq_item_code: str, bus_mapping: BusFieldMapping | None) -> tuple[str, str, str]:
    """Extract rand/nonrand classification and handshake info from seq_item source.

    Returns (rand_fields_str, nonrand_fields_str, handshake_fields_str).
    """
    if not seq_item_code:
        return ("(unknown)", "(unknown)", "(none)")

    from haven.utils.field_extractor import parse_seq_item_fields
    parsed = parse_seq_item_fields(seq_item_code)

    handshake: set[str] = set()
    if bus_mapping:
        for attr in ("cyc", "stb", "ack"):
            val = getattr(bus_mapping, attr, None)
            if val:
                handshake.add(val)

    rand_names = sorted(parsed.rand_names - handshake)
    nonrand_names = sorted(parsed.nonrand | handshake)

    return (
        ", ".join(rand_names) if rand_names else "(none)",
        ", ".join(nonrand_names) if nonrand_names else "(none)",
        ", ".join(sorted(handshake)) if handshake else "(none)",
    )


def _compute_register_addr_range(protocol_flows: ProtocolFlows) -> str:
    """Compute a compact SV address range from the register map.

    Returns e.g. "[8'h00:8'h50]" or "(no register map)" if unavailable.
    """
    reg_map = getattr(protocol_flows, "register_map", None)
    if not reg_map:
        return "(no register map — skip address constraints)"

    addrs: list[int] = []
    for reg in reg_map:
        raw = reg.get("addr", reg.get("address", "")) if isinstance(reg, dict) else getattr(reg, "addr", getattr(reg, "address", ""))
        raw = str(raw).strip().replace("_", "")
        # Parse SV-style or plain hex/decimal
        import re as _re
        m = _re.match(r"(?:\d+')([hHdDbBoO])([0-9a-fA-F]+)", raw)
        if m:
            base_map = {"h": 16, "d": 10, "b": 2, "o": 8}
            addrs.append(int(m.group(2), base_map[m.group(1).lower()]))
        else:
            # Try plain int (hex with 0x or decimal)
            try:
                addrs.append(int(raw, 0))
            except (ValueError, TypeError):
                continue

    if not addrs:
        return "(no register map — skip address constraints)"

    lo, hi = min(addrs), max(addrs)
    # Determine width from bus_field_mapping addr width hint or default
    if hi <= 0xFF:
        w = 8
    elif hi <= 0xFFFF:
        w = 16
    else:
        w = 32
    hex_digits = w // 4
    return f"[{w}'h{lo:0{hex_digits}X}:{w}'h{hi:0{hex_digits}X}]"


def _build_register_map_table(protocol_flows: ProtocolFlows) -> str:
    """Format register_map as a compact Markdown table."""
    reg_map = getattr(protocol_flows, "register_map", None)
    if not reg_map:
        return "(no register map available)"
    lines = ["| Address | Name | Access | Description |", "|---------|------|--------|-------------|"]
    for reg in reg_map:
        if isinstance(reg, dict):
            addr = reg.get("addr", reg.get("address", "?"))
            name = reg.get("name", "?")
            access = reg.get("access", reg.get("rw", "?"))
            desc = reg.get("description", reg.get("desc", ""))
        else:
            addr = getattr(reg, "addr", getattr(reg, "address", "?"))
            name = getattr(reg, "name", "?")
            access = getattr(reg, "access", getattr(reg, "rw", "?"))
            desc = getattr(reg, "description", getattr(reg, "desc", ""))
        lines.append(f"| {addr} | {name} | {access} | {desc} |")
    return "\n".join(lines)


def _build_init_flow_text(protocol_flows: ProtocolFlows) -> str:
    """Format init_flow as numbered steps."""
    init_flow = getattr(protocol_flows, "init_flow", None)
    if not init_flow:
        return "(no init flow available)"
    lines = []
    for i, step in enumerate(init_flow, 1):
        if isinstance(step, dict):
            desc = step.get("description", step.get("desc", str(step)))
        elif isinstance(step, str):
            desc = step
        else:
            desc = str(step)
        lines.append(f"{i}. {desc}")
    return "\n".join(lines)


def _build_bfm_actions_info(bfm_configs: list) -> str:
    """Build BFM action info block for the prompt."""
    if not bfm_configs:
        return "(no BFMs available)"
    lines = []
    for bfm in bfm_configs:
        proto = bfm.get("protocol", "") if isinstance(bfm, dict) else getattr(bfm, "protocol", "")
        actions = _BFM_ACTION_REGISTRY.get(proto, [])
        if actions:
            lines.append(f"- {proto}:")
            for a in actions:
                lines.append(f"  - {a}")
    return "\n".join(lines) if lines else "(no callable BFM actions)"


def _detect_design_category(bus_mapping, bfm_configs: list) -> str:
    """Detect design category for example injection."""
    if not bus_mapping:
        return "register_only"
    has_mem_bfm = any(
        (b.get("protocol", "") if isinstance(b, dict) else getattr(b, "protocol", ""))
        == "wishbone_slave"
        for b in bfm_configs
    )
    if has_mem_bfm:
        return "register_dma"
    return "register_fsm"


_CATEGORY_EXAMPLES = {
    "register_only": """Example (register-only design like ALU/AES):
```json
{"name": "alu_crv_seq", "description": "Random ALU ops", "steps": [
  {"type": "randomize_send", "name": "random_ops", "repeat": 10000, "constraints": []}
]}
```""",
    "register_fsm": """Example (register + FSM design like UART/SPI):
```json
{"name": "uart_tx_seq", "description": "UART TX", "init_steps": [
  {"type": "register_write", "name": "set_baud", "addr": "8'h00", "value": "16'd868"}
], "locals": [{"name": "status", "type": "logic", "width": 8}], "steps": [
  {"type": "register_write", "name": "write_tx_data", "addr": "8'h04", "value": "8'hA5"},
  {"type": "poll", "name": "wait_tx_done", "addr": "8'h08", "store": "status", "condition": "status[0] == 1'b1", "timeout": 5000}
]}
```""",
    "register_dma": """Example (register + DMA design like ETHMAC):
```json
{"name": "ethmac_tx_seq", "description": "TX frame", "init_steps": [
  {"type": "register_write", "name": "set_mac_addr", "addr": "32'h28", "value": "32'h00112233"}
], "locals": [{"name": "status", "type": "logic", "width": 32}], "steps": [
  {"type": "memory_write", "name": "write_tx_bd", "addr": "32'h400", "value": "32'h0000_07FC"},
  {"type": "memory_write", "name": "write_tx_ptr", "addr": "32'h404", "value": "32'h0000_1000"},
  {"type": "memory_write", "name": "write_payload", "addr": "32'h1000", "value": "32'hDEADBEEF"},
  {"type": "register_write", "name": "enable_tx", "addr": "32'h00", "value": "32'h0000_0003"},
  {"type": "poll", "name": "wait_tx_done", "addr": "32'h04", "store": "status", "condition": "status[0] == 1'b1", "timeout": 10000}
]}
```""",
}


class DSLGenerator:
    """Generate DSL sequences from protocol flows and seq_item fields.

    Uses the coding LLM to produce structured DSL sequences that will be
    deterministically converted to SystemVerilog by DSLCodegen.
    """

    def __init__(self, config: dict | None = None) -> None:
        self.llm = LLMClient.for_coding(config)

    def run(
        self,
        protocol_flows: ProtocolFlows,
        structured_spec: dict,
        blueprint: dict,
        module_name: str,
        seq_item_code: str = "",
        failure_context: str = "",
    ) -> DSLSequenceSet:
        """Execute Phase 4B (DSL generation).

        Parameters
        ----------
        protocol_flows:
            Phase 2B output.
        structured_spec:
            Phase 1 output.
        blueprint:
            Phase 2 output (needed for seq_item field names).
        module_name:
            Design module name.
        seq_item_code:
            Raw SV source of the seq_item (for rand/nonrand classification).
        failure_context:
            Optional simulation feedback from Phase 6 (appended to prompt when
            regenerating sequences after 0-transaction failure).

        Returns
        -------
        DSLSequenceSet
            Structured DSL sequences ready for codegen.
        """
        seq_item_fields = blueprint.get("data_contracts", {}).get("seq_item_fields", [])
        function_points = structured_spec.get("function_points", [])
        bus_mapping = protocol_flows.bus_field_mapping
        bfm_configs = blueprint.get("bfm_configs", [])

        # Build enriched context
        rand_str, nonrand_str, handshake_str = _build_rand_info(seq_item_code, bus_mapping)
        register_addr_range = _compute_register_addr_range(protocol_flows)
        register_map_table = _build_register_map_table(protocol_flows)
        init_flow_text = _build_init_flow_text(protocol_flows)
        bfm_actions_info = _build_bfm_actions_info(bfm_configs)
        category = _detect_design_category(bus_mapping, bfm_configs)
        category_example = _CATEGORY_EXAMPLES.get(category, "")

        prompt_text = self.llm.load_prompt("gen_sequence_dsl")
        prompt = prompt_text.format(
            module_name=module_name,
            protocol_flows_json=json.dumps(
                protocol_flows.model_dump(exclude_none=True), indent=2,
            ),
            seq_item_fields_json=json.dumps(seq_item_fields, indent=2),
            bus_field_mapping_json=json.dumps(
                bus_mapping.model_dump() if bus_mapping else None, indent=2,
            ),
            function_points_json=json.dumps(function_points, indent=2),
            rand_fields_list=rand_str,
            nonrand_fields_list=nonrand_str,
            handshake_fields=handshake_str,
            register_map_table=register_map_table,
            init_flow_text=init_flow_text,
            bfm_actions_info=bfm_actions_info,
            register_addr_range=register_addr_range,
            category_example=category_example,
        )

        if failure_context:
            prompt += (
                "\n\n## SIMULATION FEEDBACK (Previous sequences failed)\n"
                f"{failure_context}\n\n"
                "Generate COMPLETELY DIFFERENT sequences that address these issues. "
                "Ensure each sequence performs a complete protocol transaction that "
                "will produce observable DUT output."
            )

        result = self.llm.call_structured(prompt, DSLSequenceSet)
        if result is None:
            log.warning("[Phase 4B] LLM returned None — retrying once.")
            result = self.llm.call_structured(prompt, DSLSequenceSet)
        if result is None:
            log.warning("[Phase 4B] LLM returned None after retry — using empty DSLSequenceSet.")
            result = DSLSequenceSet(module_name=module_name, sequences=[])
        log.info(
            "[Phase 4B] Generated %d DSL sequences for %s.",
            len(result.sequences), module_name,
        )
        return result
