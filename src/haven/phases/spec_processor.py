"""Phase 1: SPEC Processing — raw spec to structured JSON (LLM only).

Testbench generation is purely spec-driven.  The LLM extracts all
verification-relevant information (IO, function points, protocol, FSM,
behavior) from the natural-language specification alone.

DUT code is **not** used during generation.  EDA-tool cross-validation
(SpyGlass / dc_shell) lives in the separate ``Evaluator`` class.
"""

from __future__ import annotations

import logging
import re

from haven.utils.llm_client import LLMClient

log = logging.getLogger(__name__)


class SpecProcessor:
    """Transform raw natural-language spec into structured JSON.

    Purely spec-driven — no DUT code is read during generation.
    """

    def __init__(self, config: dict | None = None) -> None:
        self.llm = LLMClient.for_planning(config)

    def run(self, raw_spec: str, config: dict) -> dict:
        """Execute Phase 1.

        Parameters
        ----------
        raw_spec:
            Raw natural-language design specification text.
        config:
            Full HAVEN configuration dict.

        Returns
        -------
        dict
            Structured spec JSON with io_specification, function_points,
            protocol, operational_flow, circuit_behavior.
        """
        task = config.get("task", {})

        # LLM extracts verification-relevant info from SPEC alone
        prompt = self._build_prompt(raw_spec, task)
        llm_result = self.llm.call(prompt, response_format="json")

        # Inject task-level config (reset polarity, module name) as ground truth
        llm_result.setdefault("module_name", task.get("module_name", "DUT"))

        reset_cfg = task.get("reset", {})
        if reset_cfg:
            llm_result.setdefault("reset", reset_cfg)

        clock_cfg = task.get("clock", {})
        if clock_cfg:
            llm_result.setdefault("clock", clock_cfg)

        # Extract raw protocol section verbatim — passed to driver/monitor prompts
        llm_result["protocol_raw"] = self._extract_protocol_section(raw_spec)

        log.info("Phase 1 complete — structured spec extracted from SPEC only.")
        return llm_result

    @staticmethod
    def _extract_protocol_section(spec_text: str) -> str:
        """Extract Protocol/Interface/Communication sections verbatim.

        Finds all markdown headings containing 'protocol', 'bus interface',
        'communication', or 'handshake' and returns each section's content
        up to the next level-2 heading.
        """
        sections: list[str] = []
        for match in re.finditer(
            r"(^#{2,4}\s+[^\n]*"
            r"(?:[Pp]rotocol|[Bb]us\s+[Ii]nterface|[Cc]ommunication|[Hh]andshake)"
            r"[^\n]*$)"
            r"(.*?)(?=^##\s|\Z)",
            spec_text,
            re.MULTILINE | re.DOTALL,
        ):
            sections.append(match.group(0).strip())
        return "\n\n".join(sections)

    def _build_prompt(self, raw_spec: str, task: dict) -> str:
        """Build the spec-preprocessing LLM prompt."""
        prompt_text = self.llm.load_prompt("spec_preprocess")
        return prompt_text.format(
            raw_spec=raw_spec,
            module_name=task.get("module_name", "DUT"),
            schema="{}",
        )
