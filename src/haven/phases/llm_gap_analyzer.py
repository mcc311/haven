"""Phase 7 sub-module: LLM-driven coverage gap analysis and directed test gen."""

from __future__ import annotations

import json
import logging
import re

from haven.phases.testbench_generator import ComponentOutput
from haven.utils.llm_client import LLMClient

log = logging.getLogger(__name__)


class LLMGapAnalyzer:
    """Analyze behavioral coverage gaps and generate directed tests.

    Uses DUT code analysis and FSM info (when available) to generate
    targeted tests that exercise specific uncovered state transitions.
    """

    def __init__(self, config: dict | None = None) -> None:
        self.llm = LLMClient.for_coding(config)

    def analyze_and_generate(
        self,
        gaps: list,
        dut_code: str,
        existing_sequences: list[str],
        seq_item_def: str,
        module_name: str = "DUT",
        fsm_info: list[dict] | None = None,
        protocol_raw: str = "",
        component_tasks: dict | None = None,
        driver_code: str = "",
        register_map: list[dict] | None = None,
    ) -> str:
        """Analyze gaps and generate a new directed test sequence.

        Parameters
        ----------
        gaps:
            List of ``CoverageGap`` objects to address.
        dut_code:
            DUT source code for context.
        existing_sequences:
            Already-generated sequence code strings.
        seq_item_def:
            seq_item class definition code.
        module_name:
            Design module name.
        fsm_info:
            FSM information from architecture blueprint (optional).
        protocol_raw:
            Raw protocol description from structured spec.
        component_tasks:
            Component task dict from architecture blueprint.
        driver_code:
            Driver UVM component code (transaction → signal mapping).

        Returns
        -------
        str
            Generated UVM sequence code targeting the gaps.
        """
        prompt = self._build_prompt(
            gaps, dut_code, existing_sequences, seq_item_def,
            module_name, fsm_info, protocol_raw, component_tasks, driver_code,
            register_map,
        )
        result = self.llm.call_structured(prompt, ComponentOutput)
        return result.code

    def _build_prompt(
        self,
        gaps: list,
        dut_code: str,
        existing_sequences: list[str],
        seq_item_def: str,
        module_name: str,
        fsm_info: list[dict] | None,
        protocol_raw: str = "",
        component_tasks: dict | None = None,
        driver_code: str = "",
        register_map: list[dict] | None = None,
    ) -> str:
        """Build the directed test generation prompt."""
        # Try the directed test prompt first (more structured)
        prompt_text = self.llm.load_prompt("gen_directed_test")

        # Extract DUT excerpt around gap lines
        dut_excerpt = self._extract_dut_excerpt(dut_code, gaps)

        if prompt_text:
            # Format gap details
            gap_details = []
            for g in gaps[:20]:  # Limit context size
                detail = g.detail if hasattr(g, "detail") else g
                gap_details.append(str(detail))
            coverage_gaps_json = "\n".join(f"- {d}" for d in gap_details)

            # Extract seq_item fields summary
            seq_item_fields = seq_item_def[:1000] if seq_item_def else "(not available)"

            # Existing sequences summary
            existing_descs = "\n".join(
                seq[:300] for seq in existing_sequences[:5]
            ) if existing_sequences else "(none)"

            # Build register map table
            register_map_table = self._format_register_map(register_map)

            return prompt_text.format(
                module_name=module_name,
                coverage_gaps_json=coverage_gaps_json,
                seq_item_fields_json=seq_item_fields,
                fsm_info_json=str(fsm_info or []),
                existing_sequences=existing_descs,
                dut_code_excerpt=dut_excerpt,
                protocol_raw=protocol_raw or "(none)",
                component_tasks_json=json.dumps(component_tasks or {}, indent=2),
                driver_code=driver_code[:2000] if driver_code else "(none)",
                register_map_table=register_map_table,
            )

        # Fallback: use analyze_coverage_gap prompt
        prompt_text = self.llm.load_prompt("analyze_coverage_gap")

        uncovered_lines = "\n".join(
            f"- {g.detail}" for g in gaps[:20]
        )
        existing_descs = "\n".join(
            seq[:200] for seq in existing_sequences[:10]
        )

        return prompt_text.format(
            uncovered_lines_with_context=uncovered_lines,
            fsm_info_json=str(fsm_info or []),
            existing_sequence_descriptions=existing_descs,
            seq_item_code=seq_item_def,
            proven_dead_lines="(none)",
            dut_code_excerpt=dut_excerpt,
            protocol_raw=protocol_raw or "(none)",
            component_tasks_json=json.dumps(component_tasks or {}, indent=2),
            driver_code=driver_code[:2000] if driver_code else "(none)",
        )

    @staticmethod
    def _format_register_map(register_map: list[dict] | None) -> str:
        """Format register_map as markdown table for LLM context."""
        if not register_map:
            return "(no register map available)"
        lines = [
            "| Addr | Name | Bits | Access | Fields |",
            "|------|------|------|--------|--------|",
        ]
        for reg in register_map:
            addr = reg.get("offset", reg.get("address", reg.get("addr", "?")))
            name = reg.get("name", "?")
            access = reg.get("access", reg.get("rw", "?"))
            fields = reg.get("fields", [])
            field_strs = []
            for f in fields:
                fname = f.get("name", "?")
                fbits = f.get("bits", f.get("bit_width", "?"))
                field_strs.append(f"{fname}[{fbits}]")
            fields_str = ", ".join(field_strs) if field_strs else ""
            lines.append(f"| {addr} | {name} | - | {access} | {fields_str} |")
        return "\n".join(lines)

    @staticmethod
    def _extract_dut_excerpt(dut_code: str, gaps: list, context_lines: int = 20, max_chars: int = 3000) -> str:
        """Extract DUT code around gap lines for prompt context.

        Finds section markers (``// === filename.v ===``) in concatenated DUT
        code, locates gap file/line references, and returns ±context_lines
        around each gap (deduped), capped at *max_chars*.
        """
        if not dut_code:
            return "(DUT code not available)"

        # Build section index: {basename: (start_line, end_line)} in dut_code lines
        dut_lines = dut_code.splitlines()
        sections: dict[str, tuple[int, int]] = {}
        section_re = re.compile(r'^// === (.+?) ===$')
        current_section: str | None = None
        current_start = 0
        for i, line in enumerate(dut_lines):
            m = section_re.match(line)
            if m:
                if current_section is not None:
                    sections[current_section] = (current_start, i - 1)
                current_section = m.group(1)
                current_start = i + 1
        if current_section is not None:
            sections[current_section] = (current_start, len(dut_lines) - 1)

        # Collect target line ranges
        ranges: list[tuple[int, int]] = []
        for g in gaps[:20]:
            detail = g.detail if hasattr(g, "detail") else g
            if not isinstance(detail, dict):
                continue
            gap_file = detail.get("file", "")
            gap_line = detail.get("line", 0)
            if not gap_file or not gap_line:
                continue

            # Find the section offset for this gap file
            section_offset = _find_section_offset(sections, gap_file)
            if section_offset is not None:
                abs_line = section_offset + gap_line - 1  # gap_line is 1-based
                lo = max(0, abs_line - context_lines)
                hi = min(len(dut_lines) - 1, abs_line + context_lines)
                ranges.append((lo, hi))
            else:
                # No section match — try using gap_line directly (best-effort)
                abs_line = gap_line - 1
                if 0 <= abs_line < len(dut_lines):
                    lo = max(0, abs_line - context_lines)
                    hi = min(len(dut_lines) - 1, abs_line + context_lines)
                    ranges.append((lo, hi))

        if not ranges:
            # No specific lines matched — return head of DUT code
            return "\n".join(dut_lines[:60])[:max_chars]

        # Merge overlapping ranges
        ranges.sort()
        merged: list[tuple[int, int]] = [ranges[0]]
        for lo, hi in ranges[1:]:
            if lo <= merged[-1][1] + 1:
                merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
            else:
                merged.append((lo, hi))

        # Build excerpt
        parts: list[str] = []
        total = 0
        for lo, hi in merged:
            chunk = "\n".join(f"{i + 1:>5}: {dut_lines[i]}" for i in range(lo, hi + 1))
            if total + len(chunk) > max_chars:
                remaining = max_chars - total
                if remaining > 100:
                    parts.append(chunk[:remaining] + "\n... (truncated)")
                break
            parts.append(chunk)
            total += len(chunk)

        return "\n...\n".join(parts) if parts else "(no matching DUT lines)"


def _find_section_offset(sections: dict[str, tuple[int, int]], gap_file: str) -> int | None:
    """Find the DUT code section start line for a gap file reference.

    URG gap ``detail["file"]`` may be a basename (``alu_top.v``), relative
    path, or hierarchy path (``u_dut.alu_top``).  Matches against section
    markers (``// === filename.v ===``).
    """
    from pathlib import PurePosixPath

    basename = PurePosixPath(gap_file).name  # e.g. "alu_top.v"

    # Exact basename match
    if basename in sections:
        return sections[basename][0]

    # Stem match (strip .v/.sv extension and hierarchy prefixes)
    stem = PurePosixPath(basename).stem  # e.g. "alu_top"
    # Also handle hierarchy paths like "u_dut.alu_top" → "alu_top"
    if "." in gap_file:
        stem = gap_file.rsplit(".", 1)[-1]

    for sec_name, (start, _end) in sections.items():
        sec_stem = PurePosixPath(sec_name).stem
        if sec_stem == stem:
            return start

    # Fuzzy: check if stem appears anywhere in section name
    for sec_name, (start, _end) in sections.items():
        if stem in sec_name:
            return start

    return None
