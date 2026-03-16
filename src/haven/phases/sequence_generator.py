"""Phase 4: Sequence Generation — function points + FSM to directed tests."""

from __future__ import annotations

import logging
import re

from pydantic import BaseModel

from haven.utils.field_extractor import parse_seq_item_fields
from haven.utils.llm_client import LLMClient

log = logging.getLogger(__name__)


def _extract_nonrand_fields(seq_item_code: str) -> set[str]:
    """Extract non-rand field names from seq_item source code."""
    return parse_seq_item_fields(seq_item_code).nonrand


def _extract_rand_field_names(seq_item_code: str) -> set[str]:
    """Extract rand field names from seq_item source code."""
    return parse_seq_item_fields(seq_item_code).rand_names


def _fix_function_call_assignments(code: str, all_fields: set[str]) -> str:
    """Fix ``txn.field(value)`` → ``txn.field = value`` for known seq_item fields.

    LLMs sometimes generate function-call syntax instead of assignment for
    seq_item fields, causing VCS ``Error-[TMAFTC]``.  Only rewrites calls
    whose name matches a known field (won't touch ``txn.randomize()``, etc.).
    """
    if not all_fields:
        return code
    # Sort longest-first to prevent partial matches
    sorted_fields = sorted(all_fields, key=len, reverse=True)
    field_alt = "|".join(re.escape(f) for f in sorted_fields)
    pattern = re.compile(
        r"\b(\w+)\.(" + field_alt + r")\s*\(([^)]+)\)",
    )
    fixed = code
    count = 0

    def _replace(m: re.Match) -> str:
        nonlocal count
        count += 1
        return f"{m.group(1)}.{m.group(2)} = {m.group(3)}"

    fixed = pattern.sub(_replace, fixed)
    if count:
        log.info("Fixed %d function-call assignments → field assignments.", count)
    return fixed


def _fix_inline_constraints(seq_code: str, nonrand_fields: set[str]) -> str:
    """Remove non-rand field references from inline randomize() with { } blocks.

    When a sequence does ``txn.randomize() with { scl_pad_o == 0; }``, and
    ``scl_pad_o`` is non-rand, VCS throws CNST-XZSVE.  This strips such lines.
    """
    def _clean_with_block(m: re.Match) -> str:
        prefix = m.group(1)  # "txn.randomize() with {"
        body = m.group(2)
        suffix = m.group(3)  # "}"

        # Split body into constraint lines and filter out non-rand references
        lines = body.split(";")
        kept = []
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            ids_in_line = set(re.findall(r"\b([a-zA-Z_]\w*)\b", stripped))
            # Exclude SV literal fragments like b0, b1, d0, h0, hff from
            # tick-prefixed values (e.g. 1'b1 → tokenises as "1", "b1")
            sv_literal_frags = {
                i for i in ids_in_line
                if re.match(r'^[bdho][0-9a-fA-F_]+$', i)
            }
            clean_ids = ids_in_line - _SV_KEYWORDS - sv_literal_frags
            if clean_ids & nonrand_fields:
                log.warning("Removed inline constraint on non-rand field: %s", stripped)
                continue
            kept.append(line)

        if not kept:
            # All constraints removed — just randomize without constraints
            return prefix.replace(" with {", ")").rstrip(") ") + ")" + suffix.lstrip("}")
        return prefix + ";".join(kept) + suffix

    return re.sub(
        r"(\.randomize\(\)\s*with\s*\{)(.*?)(\})",
        _clean_with_block, seq_code, flags=re.DOTALL,
    )


# SystemVerilog keywords that appear in constraints but aren't field names
_SV_KEYWORDS = frozenset({
    "inside", "dist", "if", "else", "foreach", "with", "solve", "before",
    "soft", "unique", "rand", "randc", "constraint", "return",
    "begin", "end", "int", "bit", "logic", "reg", "byte",
})


class SequenceItem(BaseModel):
    """A single sequence class from the LLM output."""
    class_name: str  # e.g. "alu_fp001_and_seq"
    code: str        # Pure SystemVerilog for one sequence class


class SequencesOutput(BaseModel):
    """Structured output schema for Phase 4 sequence generation."""
    sequences: list[SequenceItem]


class SequenceGenerator:
    """Generate UVM test sequences from function points and FSM info.

    This is where LLM is truly irreplaceable — only LLM can read the spec
    and reason about what needs testing.  Produces both directed tests and
    constrained random sequences.
    """

    def __init__(self, config: dict | None = None) -> None:
        self.llm = LLMClient.for_coding(config)

    def run(
        self,
        structured_spec: dict,
        blueprint: dict,
        components: dict[str, str],
    ) -> list[str]:
        """Execute Phase 4.

        Parameters
        ----------
        structured_spec:
            Structured spec JSON from Phase 1 (includes function_points,
            circuit_behavior, protocol).
        blueprint:
            UVM Blueprint JSON from Phase 2 (includes FSM info if Verdi ran).
        components:
            Generated components from Phase 3 (needs seq_item definition).

        Returns
        -------
        list[str]
            List of generated UVM sequence code strings.
        """
        module_name = blueprint.get("module_name", "DUT")
        function_points = structured_spec.get("function_points", [])
        circuit_behavior = structured_spec.get("circuit_behavior", {})
        protocol = structured_spec.get("protocol", {})
        protocol_raw = structured_spec.get("protocol_raw", "")
        seq_item_fields = blueprint.get("data_contracts", {}).get("seq_item_fields", [])

        prompt = self._build_prompt(
            module_name, function_points, circuit_behavior,
            seq_item_fields, protocol, protocol_raw,
        )
        result = self.llm.call_structured(prompt, SequencesOutput)

        # Extract field names from seq_item for post-processing fixes
        seq_item_code = components.get("seq_item", "")
        nonrand_fields = _extract_nonrand_fields(seq_item_code)
        rand_fields = _extract_rand_field_names(seq_item_code)
        all_fields = rand_fields | nonrand_fields

        sequences = []
        for s in result.sequences:
            code = s.code
            # Fix txn.field(value) → txn.field = value (TMAFTC)
            code = _fix_function_call_assignments(code, all_fields)
            # Remove inline constraints on non-rand fields (CNST-XZSVE)
            code = _fix_inline_constraints(code, nonrand_fields) if nonrand_fields else code
            sequences.append(code)

        log.info("Generated %d sequences for %s.", len(sequences), module_name)
        return sequences

    def _build_prompt(
        self,
        module_name: str,
        function_points: list[dict],
        circuit_behavior: dict,
        seq_item_fields: list[dict],
        protocol: dict,
        protocol_raw: str = "",
    ) -> str:
        """Build the sequence-generation LLM prompt."""
        prompt_text = self.llm.load_prompt("gen_sequence")
        return prompt_text.format(
            module_name=module_name,
            function_points_json=str(function_points),
            circuit_behavior_json=str(circuit_behavior),
            seq_item_fields_json=str(seq_item_fields),
            protocol_json=str(protocol),
            protocol_raw=protocol_raw or "(not available)",
        )

