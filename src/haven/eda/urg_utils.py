"""URG wrapper — structured coverage report generation and parsing."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from haven.eda import run_eda_command

log = logging.getLogger(__name__)


def run_urg(*, cwd: str, config: dict, module_name: str, elfile: str | None = None) -> str:
    """Run URG to generate a structured coverage report.

    Parameters
    ----------
    cwd:
        Working directory (where the vdb lives).
    config:
        Full HAVEN configuration dict.
    module_name:
        Design module name.
    elfile:
        Optional path to a VC Formal ``.el`` exclusion file.  If provided,
        URG will exclude proven-unreachable coverage items from the report.

    Returns
    -------
    str
        Raw URG text output.
    """
    urg_cfg = config.get("eda_tools", {}).get("urg", {})
    raw_metrics = urg_cfg.get("metrics", ["line", "branch", "tgl", "fsm", "cond"])
    # URG uses "tgl" not "toggle"
    metrics = "+".join(m if m != "toggle" else "tgl" for m in raw_metrics)
    fmt = urg_cfg.get("format", "text")

    # Use simv.vdb (VCS default — shared between compile and sim)
    vdb_dir = "simv.vdb"
    report_dir = f"{module_name}_urgReport"

    # Auto-detect exclusion file if not explicitly passed
    if elfile is None:
        candidate = Path(cwd) / "dead_code.el"
        if candidate.exists():
            elfile = str(candidate.resolve())

    eda_env = config.get("eda_env")
    cmd = (
        f"{urg_cfg.get('bin', 'urg')}"
        f" -dir {vdb_dir}"
        f" -metric {metrics}"
        f" -format {fmt}"
        f" -report {report_dir}"
    )
    if elfile:
        cmd += f" -elfile {elfile}"
        log.info("URG: applying exclusion file %s", elfile)
    result = run_eda_command("vcs", cmd, cwd=cwd, eda_env=eda_env)
    urg_output = result.stdout + result.stderr

    # Also try to read the generated hierarchy report for detailed data
    report_path = Path(cwd) / report_dir
    hierarchy_text = _read_report_file(report_path / "hierarchy.txt")
    modinfo_text = _read_report_file(report_path / "modinfo.txt")
    dashboard_text = _read_report_file(report_path / "dashboard.txt")

    # Concatenate all available data for parsing
    all_text = urg_output
    if hierarchy_text:
        all_text += "\n=== HIERARCHY REPORT ===\n" + hierarchy_text
    if modinfo_text:
        all_text += "\n=== MODULE INFO ===\n" + modinfo_text
    if dashboard_text:
        all_text += "\n=== DASHBOARD ===\n" + dashboard_text

    return all_text


def _read_report_file(path: Path) -> str:
    """Read a report file if it exists, return empty string otherwise."""
    if path.exists():
        try:
            return path.read_text()
        except Exception:
            return ""
    return ""


# ── Columnar header parser ────────────────────────────────────

# Canonical metric names used in our output (lowercase)
_METRIC_ALIASES = {
    "LINE": "line",
    "COND": "cond",
    "TOGGLE": "toggle",
    "TGL": "toggle",
    "FSM": "fsm",
    "BRANCH": "branch",
    "SCORE": "score",
}


def _parse_columnar_row(header_line: str, data_line: str) -> dict[str, float]:
    """Parse a URG columnar header + data row into {metric: value}.

    URG format::

        SCORE  LINE   COND   TOGGLE FSM    BRANCH
         92.37  94.18  90.09  95.97 --      89.23

    Columns are whitespace-delimited.  ``--`` means no data.
    """
    headers = header_line.split()
    values = data_line.split()

    result: dict[str, float] = {}
    for i, hdr in enumerate(headers):
        canon = _METRIC_ALIASES.get(hdr.upper(), hdr.lower())
        if canon == "score":
            continue  # Skip SCORE, we compute our own
        if canon == "name":
            break  # NAME column is last, not a metric
        if i < len(values):
            val = values[i]
            if val != "--":
                try:
                    result[canon] = float(val)
                except ValueError:
                    pass
    return result


def _find_summary_from_dashboard(text: str) -> dict[str, float]:
    """Extract the Total Coverage Summary from dashboard.txt section."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if "Total Coverage Summary" in line:
            # Next non-blank, non-dashed line is header, then data
            j = i + 1
            while j < len(lines) and (not lines[j].strip() or lines[j].strip().startswith("-")):
                j += 1
            if j < len(lines) - 1:
                header_line = lines[j]
                data_line = lines[j + 1]
                return _parse_columnar_row(header_line, data_line)
    return {}


def _find_hierarchy_modules(text: str) -> dict[str, dict[str, float]]:
    """Extract per-module coverage from hierarchy section."""
    per_module: dict[str, dict[str, float]] = {}
    lines = text.splitlines()

    # Look for columnar rows with a NAME column at end
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("SCORE") and "NAME" in stripped:
            # This is a header line; subsequent lines are data rows
            header = stripped
            j = i + 1
            while j < len(lines):
                data = lines[j].strip()
                if not data or data.startswith("-") or data.startswith("="):
                    break
                # Last token is the module/instance name
                parts = data.split()
                if len(parts) >= 2:
                    name = parts[-1]
                    metrics = _parse_columnar_row(header, data)
                    if metrics:
                        per_module[name] = metrics
                j += 1

    return per_module


# ── Uncovered item parsers ────────────────────────────────────

def _parse_uncovered_lines(text: str) -> list[dict]:
    """Parse uncovered lines from modinfo.txt.

    Format:  ``280        0/1     ==>     fp_result <= 32'h0;``
    Also:    ``280        0/1             fp_result <= 32'h0;`` (no ==>)
    """
    uncovered = []
    # Match: line_number  0/N  optional_==>  code
    for m in re.finditer(r'^(\d+)\s+0/\d+\s+(?:=+>)?\s*(.*)$', text, re.MULTILINE):
        line_no = int(m.group(1))
        context = m.group(2).strip()
        uncovered.append({
            "type": "line",
            "line": line_no,
            "context": context,
            "hit_rate": 0,
        })
    return uncovered


def _parse_uncovered_toggles(text: str) -> list[dict]:
    """Parse uncovered toggle signals from modinfo.txt.

    Port/Signal Details format::

        Signal Details
                                Toggle Toggle 1->0 Toggle 0->1
        is_int_op               Yes    Yes         Yes
        rst_n                   No     No          Yes
        fp_flags[2:1]           No     No          No
    """
    uncovered = []
    # Match lines in signal/port details tables: signal_name  toggle  1->0  0->1
    # A signal is uncovered if either direction is "No"
    in_details = False
    for line in text.splitlines():
        stripped = line.strip()
        if re.match(r'(Port|Signal)\s+Details', stripped):
            in_details = True
            continue
        if in_details and (not stripped or stripped.startswith("-") or stripped.startswith("=")):
            if not stripped:
                # Blank line may separate sections
                continue
            in_details = False
            continue
        if in_details and "Toggle" in stripped and ("1->0" in stripped or "0->1" in stripped):
            # This is the sub-header row, skip
            continue
        if in_details and stripped:
            parts = stripped.split()
            if len(parts) >= 4:
                signal = parts[0]
                # Parts: signal, Toggle, Toggle1->0, Toggle0->1 [, Direction]
                _ = parts[1]  # toggle_all (unused; we check per-direction)
                toggle_10 = parts[2]
                toggle_01 = parts[3]
                if toggle_10 == "No":
                    uncovered.append({
                        "type": "toggle",
                        "signal": signal,
                        "direction": "1->0",
                        "hit_rate": 0,
                    })
                if toggle_01 == "No":
                    uncovered.append({
                        "type": "toggle",
                        "signal": signal,
                        "direction": "0->1",
                        "hit_rate": 0,
                    })

    return uncovered


def _parse_uncovered_branches(text: str) -> list[dict]:
    """Parse uncovered branches from modinfo.txt.

    Format::

        Branches:
        -1- -2- Status
        1   -   Not Covered
        0   1   Covered
    """
    uncovered = []
    # Find Branch Coverage sections with line references
    # Pattern: "IF  179  26  21  80.77" → line 179, IF branch
    branch_sections = re.finditer(
        r'(IF|CASE|TERNARY)\s+(\d+)\s+\d+\s+\d+\s+[\d.]+',
        text,
    )
    lines_with_uncovered_branches: dict[int, str] = {}

    for m in branch_sections:
        branch_type = m.group(1)
        line_no = int(m.group(2))
        lines_with_uncovered_branches[line_no] = branch_type

    # Now find "Not Covered" in Branches sections
    # These appear after source code lines with line numbers
    current_line = 0
    for line in text.splitlines():
        stripped = line.strip()
        # Detect source code line: starts with a number
        m = re.match(r'^(\d+)\s+', stripped)
        if m and not stripped.startswith("Branches") and "Status" not in stripped:
            try:
                current_line = int(m.group(1))
            except ValueError:
                pass
        if "Not Covered" in stripped:
            # Extract the condition values
            parts = stripped.replace("Not Covered", "").strip()
            uncovered.append({
                "type": "branch",
                "line": current_line,
                "condition": parts.strip(),
                "hit_rate": 0,
            })

    return uncovered


def _parse_uncovered_conditions(text: str) -> list[dict]:
    """Parse uncovered conditions from modinfo.txt.

    Format::

        LINE       202
        EXPRESSION (a_is_inf || b_is_inf)
                    ----1---    ----2---
        -1- -2- Status
         0   1  Not Covered
    """
    uncovered = []
    current_cond_line = 0
    current_expression = ""

    for line in text.splitlines():
        stripped = line.strip()

        # Detect LINE number for condition
        m = re.match(r'LINE\s+(\d+)', stripped)
        if m:
            current_cond_line = int(m.group(1))
            continue

        # Detect EXPRESSION
        m = re.match(r'EXPRESSION\s+(.+)', stripped)
        if m:
            current_expression = m.group(1).strip()
            continue

        # Detect "Not Covered" rows in condition truth tables
        if "Not Covered" in stripped and current_cond_line > 0:
            values = stripped.replace("Not Covered", "").strip()
            uncovered.append({
                "type": "cond",
                "line": current_cond_line,
                "expression": current_expression,
                "condition_values": values,
                "hit_rate": 0,
            })

    return uncovered


# ── Source file enrichment ─────────────────────────────────────


def _extract_module_source_files(text: str) -> dict[str, str]:
    """Map module names to their primary source file path from modinfo."""
    mapping: dict[str, str] = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        # Match "Module : <name>" but NOT "Module Instance :"
        m = re.match(r'^Module\s*:\s*(\S+)$', line)
        if m:
            module_name = m.group(1)
            for j in range(i + 1, min(i + 30, len(lines))):
                # Stop at next Module header (but skip separator lines)
                sj = lines[j].strip()
                if re.match(r'^Module\s', sj) and "Coverage" not in sj:
                    break
                if "Source File(s)" in sj:
                    for k in range(j + 1, min(j + 5, len(lines))):
                        path = lines[k].strip()
                        if path and not path.startswith(('-', '=')):
                            mapping[module_name] = path
                            break
                    break
        i += 1
    return mapping


def _parse_modinfo_with_files(modinfo_text: str) -> list[dict]:
    """Parse modinfo into uncovered items with source file enrichment.

    Splits modinfo by per-module coverage sections (e.g.
    ``Line Coverage for Module : alu_top``) and attaches the source file
    path to every uncovered item.
    """
    source_map = _extract_module_source_files(modinfo_text)
    uncovered: list[dict] = []

    section_re = re.compile(
        r'((?:Line|Toggle|Branch|Cond(?:ition)?)'
        r'\s+Coverage for Module\s*:\s*(\S+))',
    )
    parts = section_re.split(modinfo_text)

    # parts: [pre, header, module, body, header, module, body, ...]
    i = 1
    while i < len(parts) - 2:
        header = parts[i]
        module = parts[i + 1]
        body = parts[i + 2]
        source_file = source_map.get(module, "")

        items: list[dict] = []
        header_lower = header.lower()
        if header_lower.startswith("line"):
            items = _parse_uncovered_lines(body)
        elif header_lower.startswith("toggle"):
            items = _parse_uncovered_toggles(body)
        elif header_lower.startswith("branch"):
            items = _parse_uncovered_branches(body)
        elif header_lower.startswith("cond"):
            items = _parse_uncovered_conditions(body)

        for item in items:
            item["file"] = source_file
            item["module"] = module
        uncovered.extend(items)

        i += 3

    return uncovered


# ── Main parser ───────────────────────────────────────────────

def parse_urg_output(output: str) -> dict:
    """Parse URG text output into structured coverage data.

    Parameters
    ----------
    output:
        Raw URG output text (may include hierarchy/modinfo/dashboard reports).

    Returns
    -------
    dict
        Structured coverage data::

            {
                "summary": {"line": float, "cond": float, "toggle": float, ...},
                "total_coverage": float,
                "uncovered": [...],
                "per_module": {"module_name": {"line": float, ...}},
            }
    """
    summary: dict[str, float] = {}
    uncovered: list[dict] = []
    per_module: dict[str, dict[str, float]] = {}

    # ── Parse summary from dashboard section ──────────────────
    summary = _find_summary_from_dashboard(output)

    # If dashboard didn't work, try parsing any "Total Coverage Summary" in the text
    if not summary:
        summary = _find_summary_from_dashboard(output)

    # ── Fallback: parse columnar rows from anywhere in the text ──
    if not summary:
        lines = output.splitlines()
        for i, line in enumerate(lines):
            stripped = line.strip()
            if stripped.startswith("SCORE") and "LINE" in stripped and "NAME" not in stripped:
                if i + 1 < len(lines):
                    data = lines[i + 1].strip()
                    if data and not data.startswith("-"):
                        summary = _parse_columnar_row(stripped, data)
                        if summary:
                            break

    # ── Compute total (weighted average of available metrics) ──
    coverage_metrics = {k: v for k, v in summary.items() if k != "score"}
    if coverage_metrics:
        total = sum(coverage_metrics.values()) / len(coverage_metrics)
    else:
        total = 0.0

    # ── Parse per-module from hierarchy section ───────────────
    per_module = _find_hierarchy_modules(output)

    # ── Parse uncovered items from modinfo section ────────────
    modinfo_marker = "=== MODULE INFO ==="
    modinfo_start = output.find(modinfo_marker)
    modinfo_text = output[modinfo_start:] if modinfo_start >= 0 else output

    uncovered = _parse_modinfo_with_files(modinfo_text)
    if not uncovered:
        # Fallback: parse without file enrichment (original behavior)
        uncovered.extend(_parse_uncovered_lines(modinfo_text))
        uncovered.extend(_parse_uncovered_toggles(modinfo_text))
        uncovered.extend(_parse_uncovered_branches(modinfo_text))
        uncovered.extend(_parse_uncovered_conditions(modinfo_text))

    return {
        "summary": summary,
        "total_coverage": total,
        "uncovered": uncovered,
        "per_module": per_module,
    }
