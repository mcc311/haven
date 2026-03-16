"""Phase 2: Architecture Planning — structured spec to UVM Blueprint (LLM only).

Testbench architecture is planned purely from the structured spec.
FSM information comes from what the LLM extracted from the SPEC in Phase 1
(``structured_spec["circuit_behavior"]["state_machines"]``).

Verdi FSM extraction is reserved for **evaluation** (comparing LLM accuracy
against EDA ground truth) and Phase 5 debug, not generation.
"""

from __future__ import annotations

import logging

from haven.utils.llm_client import LLMClient

log = logging.getLogger(__name__)


class ArchPlanner:
    """Generate UVM Blueprint JSON from structured spec.

    Purely spec-driven — no DUT or EDA tool access during generation.
    """

    def __init__(self, config: dict | None = None) -> None:
        self.llm = LLMClient.for_planning(config)

    def run(self, structured_spec: dict, ref_model_config: dict, config: dict) -> dict:
        """Execute Phase 2.

        Parameters
        ----------
        structured_spec:
            Output of Phase 1 (LLM-extracted from SPEC).
        ref_model_config:
            Task-level ``ref_model`` configuration.
        config:
            Full HAVEN configuration dict.

        Returns
        -------
        dict
            UVM Blueprint JSON with topology, data_contracts, tlm_mapping,
            component_tasks, component_assignment, generation_order.
        """
        # FSM info comes from SPEC extraction (Phase 1), not Verdi
        fsm_info = (
            structured_spec
            .get("circuit_behavior", {})
            .get("state_machines", [])
        )
        if fsm_info:
            log.info("Using %d FSM(s) from SPEC extraction.", len(fsm_info))
        else:
            log.info("No FSM found in SPEC — design may be purely combinational.")

        # LLM generates Blueprint from structured spec
        prompt = self._build_prompt(structured_spec, ref_model_config, fsm_info)
        blueprint = self.llm.call(prompt, response_format="json")

        # Carry forward FSM info and IO spec into blueprint
        if fsm_info:
            blueprint["fsm_info"] = fsm_info
        blueprint["io_specification"] = structured_spec.get("io_specification", {})
        blueprint["reset"] = structured_spec.get("reset", {})
        blueprint["clock"] = structured_spec.get("clock", {})

        blueprint = self._inject_ref_model_config(blueprint, ref_model_config)
        return blueprint

    def _build_prompt(
        self,
        structured_spec: dict,
        ref_model_config: dict,
        fsm_info: list[dict],
    ) -> str:
        """Build the architecture-planning LLM prompt."""
        prompt_text = self.llm.load_prompt("gen_blueprint")
        return prompt_text.format(
            structured_spec_json=str(structured_spec),
            ref_model_config_json=str(ref_model_config),
            fsm_info_json=str(fsm_info),
        )

    @staticmethod
    def _inject_ref_model_config(blueprint: dict, ref_model_config: dict) -> dict:
        """Ensure ref model config is embedded in the blueprint."""
        if ref_model_config:
            blueprint["ref_model"] = ref_model_config
        return blueprint
