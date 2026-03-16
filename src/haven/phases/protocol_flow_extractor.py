"""Phase 2B: Protocol Flow Extraction — extract protocol flows from structured spec.

Runs in parallel with Phase 2A (arch planning). Reads Phase 1 output only.
Produces structured protocol flows that inform DSL sequence generation.
"""

from __future__ import annotations

import json
import logging
from typing import Literal

from pydantic import BaseModel

from haven.dsl.schema import BFMConfig, BusFieldMapping
from haven.utils.llm_client import LLMClient

log = logging.getLogger(__name__)


class RegisterField(BaseModel):
    name: str
    bits: str
    access: str = "rw"


class RegisterDef(BaseModel):
    name: str
    addr: str
    fields: list[RegisterField] = []


class OperationFlow(BaseModel):
    name: str
    precondition: str = ""
    steps: list[str] = []
    postcondition: str = ""


class FSMRegisterAction(BaseModel):
    addr: str
    value: str
    description: str = ""


class FSMPath(BaseModel):
    from_state: str
    to_state: str
    via_registers: list[FSMRegisterAction] = []


class AgentNeed(BaseModel):
    type: Literal["reactive_memory", "protocol_bfm"]
    interface: str
    signals: list[str] = []


class LoopbackConnection(BaseModel):
    """Signal loopback in top module (e.g., tx_o → rx_i for CAN self-test)."""
    from_signal: str
    to_signal: str


class ProtocolFlows(BaseModel):
    """Complete protocol flow extraction output."""

    bus_field_mapping: BusFieldMapping | None = None
    register_map: list[RegisterDef] = []
    init_flow: list[str] = []
    operation_flows: list[OperationFlow] = []
    fsm_walk_targets: list[FSMPath] = []
    agent_needs: list[AgentNeed] = []
    loopback_mode: str | None = None
    loopback_connections: list[LoopbackConnection] = []
    extra_clock_ports: list[str] = []
    bfm_configs: list[BFMConfig] = []


class ProtocolFlowExtractor:
    """Extract protocol flows from Phase 1 structured spec.

    Uses the planning LLM to analyze the specification and extract
    register maps, initialization sequences, operation flows, and
    FSM walk targets.
    """

    def __init__(self, config: dict | None = None) -> None:
        self.llm = LLMClient.for_planning(config)

    def run(
        self,
        structured_spec: dict,
        module_name: str,
        rtl_port_names: set[str] | None = None,
    ) -> ProtocolFlows:
        """Execute Phase 2B.

        Parameters
        ----------
        structured_spec:
            Phase 1 output (structured specification JSON).
        module_name:
            Design module name.
        rtl_port_names:
            Optional set of actual RTL port names for BFM signal validation.

        Returns
        -------
        ProtocolFlows
            Extracted protocol flows.
        """
        prompt_text = self.llm.load_prompt("extract_protocol_flows")
        prompt = prompt_text.format(
            module_name=module_name,
            structured_spec_json=json.dumps(structured_spec, indent=2),
        )

        result = self.llm.call_structured(prompt, ProtocolFlows)
        if result is None:
            log.warning("[Phase 2B] LLM returned None — using empty ProtocolFlows.")
            result = ProtocolFlows()

        # Validate BFM signal mappings against RTL ports
        if rtl_port_names and result.bfm_configs:
            result = self._validate_bfm_signals(result, rtl_port_names)

        # Deduplicate BFMs by protocol (keep first, which has more signals)
        if result.bfm_configs:
            seen: set[str] = set()
            deduped: list[BFMConfig] = []
            for bfm in result.bfm_configs:
                if bfm.protocol not in seen:
                    seen.add(bfm.protocol)
                    deduped.append(bfm)
                else:
                    log.info("[Phase 2B] Deduplicating BFM %s (keeping first)", bfm.protocol)
            result = result.model_copy(update={"bfm_configs": deduped})

        log.info(
            "[Phase 2B] Extracted protocol flows for %s: "
            "%d registers, %d operation flows, bus_mapping=%s, %d BFMs",
            module_name,
            len(result.register_map),
            len(result.operation_flows),
            "yes" if result.bus_field_mapping else "no",
            len(result.bfm_configs),
        )
        return result

    @staticmethod
    def _validate_bfm_signals(
        flows: ProtocolFlows, rtl_port_names: set[str],
    ) -> ProtocolFlows:
        """Cross-check BFM signal mappings against actual RTL ports.

        Drops any BFM config whose required signals are mostly missing
        (hallucinated by LLM). Individual missing signals are logged as
        warnings and removed.
        """
        validated: list[BFMConfig] = []
        for bfm in flows.bfm_configs:
            if not bfm.signals:
                # Keep empty-signal BFMs — derive_bfm_configs will auto-fill
                log.info("[Phase 2B] BFM %s has empty signals — will attempt auto-fill", bfm.protocol)
                validated.append(bfm)
                continue
            valid_signals = {}
            missing = []
            for logical, actual in bfm.signals.items():
                if actual in rtl_port_names:
                    valid_signals[logical] = actual
                else:
                    missing.append(f"{logical}={actual}")
            if missing:
                log.warning(
                    "[Phase 2B] BFM %s: missing RTL ports: %s",
                    bfm.protocol, ", ".join(missing),
                )
            # Keep BFM only if >50% of signals are valid
            if len(valid_signals) > len(bfm.signals) / 2:
                validated.append(bfm.model_copy(update={"signals": valid_signals}))
            else:
                log.warning(
                    "[Phase 2B] Dropping BFM %s — too many invalid signals (%d/%d)",
                    bfm.protocol, len(missing), len(bfm.signals),
                )
        flows = flows.model_copy(update={"bfm_configs": validated})
        return flows
