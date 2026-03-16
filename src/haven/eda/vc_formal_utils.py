"""VC Formal wrapper — FCA dead code proof + bounded witness generation.

Correct FCA flow (verified manually on SPI, 2026-02-28):
  read_file → create_clock → create_reset → sim_run -stable → sim_save_reset
  → compute_cov → save_cov_exclusion → parse .el file
"""

from __future__ import annotations

import logging
import re
import tempfile
from pathlib import Path

from haven.eda import run_eda_command

log = logging.getLogger(__name__)


# ── Shared helpers ─────────────────────────────────────────────


def _detect_format(rtl_files: list[str]) -> str:
    """Auto-detect HDL format from file extensions.

    If ANY file is .sv → use ``sverilog`` (superset).
    All .v → use ``verilog``.
    """
    for f in rtl_files:
        if f.endswith(".sv"):
            return "sverilog"
    return "verilog"


def _write_filelist(work_path: Path, rtl_files: list[str]) -> Path:
    """Write a unified filelist for VC Formal's ``-f`` option.

    Includes ``+incdir`` for every unique RTL source directory so that
    bare ```include`` directives (e.g. ``timescale.v``, ``ethmac_defines.v``)
    resolve correctly even when VC Formal runs in a temp directory.
    """
    filelist = work_path / "rtl.f"
    incdirs = sorted({str(Path(f).parent) for f in rtl_files})
    incdir_lines = [f"+incdir+{d}" for d in incdirs]
    filelist.write_text("\n".join(incdir_lines + rtl_files))
    return filelist


def _parse_exclusion_file(el_path: Path) -> list[dict]:
    """Parse VC Formal ``save_cov_exclusion`` output (``.el`` format).

    Format example::

        INSTANCE: spi_top.u_tx_fifo
        ANNOTATION: "VC_COV_UNR"
        Block 14 "spi_top.v" "cnt <= (cnt + 1'b1);"
        Toggle 1to0 spcr_reg [4] "reg spcr_reg[7:0]"
        CHECKSUM: "..."

    Returns list of dicts with keys: type, instance, detail, raw_line.
    """
    items: list[dict] = []
    if not el_path.exists():
        return items

    text = el_path.read_text()
    current_instance = ""

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue

        # Track current instance
        if stripped.startswith("INSTANCE:"):
            current_instance = stripped.split(":", 1)[1].strip()
            continue

        # Skip non-coverage lines
        if stripped.startswith(("ANNOTATION:", "CHECKSUM:", "//")):
            continue

        # Block (line coverage): Block <id> "<file>" "<code>"
        m = re.match(r'Block\s+(\d+)\s+"([^"]*)"(?:\s+"([^"]*)")?', stripped)
        if m:
            items.append({
                "type": "line",
                "instance": current_instance,
                "block_id": int(m.group(1)),
                "file": m.group(2),
                "code": m.group(3) or "",
                "raw_line": stripped,
            })
            continue

        # Toggle: Toggle <dir> <signal> [<bit>] "<decl>"
        m = re.match(
            r'Toggle\s+(0to1|1to0)\s+([\w.]+)(?:\s+\[(\d+)\])?\s*(?:"([^"]*)")?',
            stripped,
        )
        if m:
            items.append({
                "type": "toggle",
                "instance": current_instance,
                "direction": m.group(1),
                "signal": m.group(2),
                "bit": int(m.group(3)) if m.group(3) else None,
                "decl": m.group(4) or "",
                "raw_line": stripped,
            })
            continue

        # Branch / Condition: Branch <id> ...
        m = re.match(r'(Branch|Cond)\s+(\d+)\s*(.*)', stripped)
        if m:
            items.append({
                "type": m.group(1).lower(),
                "instance": current_instance,
                "item_id": int(m.group(2)),
                "detail": m.group(3).strip(),
                "raw_line": stripped,
            })
            continue

        # FSM: FsmState / FsmTrans
        m = re.match(r'(FsmState|FsmTrans)\s+(.*)', stripped)
        if m:
            items.append({
                "type": "fsm",
                "instance": current_instance,
                "subtype": m.group(1),
                "detail": m.group(2).strip(),
                "raw_line": stripped,
            })
            continue

    return items


# ── Dead code detection ────────────────────────────────────────


def run_vc_formal_deadcode(
    rtl_files: list[str],
    vcf_config: dict,
    *,
    top_module: str = "",
    clock_port: str = "clk",
    reset_name: str = "rst",
    reset_level: str = "high",
    eda_env: dict | None = None,
) -> dict:
    """Run VC Formal FCA to identify unreachable (dead) coverage points.

    Parameters
    ----------
    rtl_files:
        List of absolute RTL file paths.
    vcf_config:
        VC Formal configuration dict from haven.json.
    top_module:
        Top-level module name.
    clock_port:
        Clock port name (e.g. ``"clk"``).
    reset_name:
        Reset signal name (e.g. ``"rst_n"``).
    reset_level:
        ``"high"`` or ``"low"`` — active level of the reset.

    Returns
    -------
    dict
        ``{"proven_unreachable": list[dict], "exclusion_count": int, "log": str}``
    """
    vcf_bin = vcf_config.get("bin", "vcf")
    hdl_format = _detect_format(rtl_files)
    reset_edge = "high" if reset_level == "high" else "low"

    with tempfile.TemporaryDirectory(prefix="haven_vcf_") as work_dir:
        work_path = Path(work_dir)
        filelist = _write_filelist(work_path, rtl_files)
        exclusion_file = work_path / "dead_code.el"

        tcl_content = f"""\
# VC Formal FCA dead code detection (HAVEN auto-generated)
set_app_var fml_mode_on true
set_fml_appmode COV
read_file -top {top_module} -format {hdl_format} \\
    -cov line+cond+tgl+fsm_state+fsm_trans \\
    -vcs {{-f {filelist} +verilog2001ext+.v}}
create_clock {clock_port} -period 100
create_reset {reset_name} -{reset_edge}
sim_run -stable
sim_save_reset
compute_cov
save_cov_exclusion -file {exclusion_file}
quit
"""
        tcl_path = work_path / "run_deadcode.tcl"
        tcl_path.write_text(tcl_content)

        cmd = f"{vcf_bin} -batch -f {tcl_path}"
        timeout = vcf_config.get("timeout", 600)
        result = run_eda_command(
            "vc_formal", cmd, cwd=str(work_path), timeout=timeout,
            eda_env=eda_env,
        )
        combined_log = result.stdout + result.stderr

        if result.returncode != 0:
            log.warning(
                "VC Formal returned non-zero exit code (%d). Log tail:\n%s",
                result.returncode, combined_log[-2000:],
            )

        # Parse .el exclusion file
        proven = _parse_exclusion_file(exclusion_file)
        el_content = ""
        if exclusion_file.exists():
            el_content = exclusion_file.read_text()

        log.info(
            "VC Formal FCA: %d proven-unreachable items (%d line, %d toggle, %d other).",
            len(proven),
            sum(1 for p in proven if p["type"] == "line"),
            sum(1 for p in proven if p["type"] == "toggle"),
            sum(1 for p in proven if p["type"] not in ("line", "toggle")),
        )
        return {
            "proven_unreachable": proven,
            "exclusion_count": len(proven),
            "log": combined_log,
            "el_content": el_content,
        }


# ── Witness generation ─────────────────────────────────────────


def run_vc_formal_witness(
    rtl_files: list[str],
    vcf_config: dict,
    target_lines: list[tuple[str, int]] | None = None,
    *,
    top_module: str = "",
    clock_port: str = "clk",
    reset_name: str = "rst",
    reset_level: str = "high",
    max_bound: int = 200,
    timeout: int = 300,
    eda_env: dict | None = None,
) -> dict:
    """Run VC Formal bounded coverage to generate witness traces.

    Uses ``compute_bounded_cov`` with a depth limit so deep sequential
    circuits (e.g. SDRAM init >500 cycles) don't run forever.

    Parameters
    ----------
    rtl_files:
        List of absolute RTL file paths.
    vcf_config:
        VC Formal configuration dict.
    target_lines:
        Optional ``(filename, line_number)`` focus list.
    top_module:
        Top-level module name.
    clock_port / reset_name / reset_level:
        Clock/reset configuration.
    max_bound:
        Maximum trace depth for bounded check (default 200 cycles).
    timeout:
        Wall-clock time limit in seconds (default 300).

    Returns
    -------
    dict
        ``{"witnesses": list[dict], "proven_uncoverable": list[dict],
          "inconclusive": list[tuple], "log": str}``
    """
    vcf_bin = vcf_config.get("bin", "vcf")
    hdl_format = _detect_format(rtl_files)
    reset_edge = "high" if reset_level == "high" else "low"

    with tempfile.TemporaryDirectory(prefix="haven_vcf_witness_") as work_dir:
        work_path = Path(work_dir)
        filelist = _write_filelist(work_path, rtl_files)
        exclusion_file = work_path / "witness_excl.el"

        tcl_content = f"""\
# VC Formal bounded witness generation (HAVEN auto-generated)
set_app_var fml_mode_on true
set_fml_appmode COV
set fml_cov_gen_trace on
read_file -top {top_module} -format {hdl_format} \\
    -cov line+cond+tgl+fsm_state+fsm_trans \\
    -vcs {{-f {filelist} +verilog2001ext+.v}}
create_clock {clock_port} -period 100
create_reset {reset_name} -{reset_edge}
sim_run -stable
sim_save_reset
compute_bounded_cov -max_bound {max_bound}
save_cov_exclusion -file {exclusion_file}
quit
"""
        tcl_path = work_path / "run_witness.tcl"
        tcl_path.write_text(tcl_content)

        cmd = f"{vcf_bin} -batch -f {tcl_path}"
        result = run_eda_command(
            "vc_formal", cmd, cwd=str(work_path), timeout=timeout + 60,
            eda_env=eda_env,
        )
        combined_log = result.stdout + result.stderr

        if result.returncode != 0:
            log.warning(
                "VC Formal witness returned non-zero (%d). Log tail:\n%s",
                result.returncode, combined_log[-2000:],
            )

        # Parse exclusion file for proven-uncoverable items
        proven = _parse_exclusion_file(exclusion_file)

        # Parse witness traces from log (VC Formal prints them to stdout)
        witnesses = _parse_witness_traces_from_log(combined_log)

        # Filter to target lines if specified
        if target_lines:
            target_set = set(target_lines)
            witnesses = [
                w for w in witnesses
                if (w["file"], w["line"]) in target_set
            ]

        # Identify inconclusive targets
        inconclusive: list[tuple[str, int]] = []
        if target_lines:
            witnessed = {(w["file"], w["line"]) for w in witnesses}
            uncoverable = {
                (p.get("file", ""), p.get("block_id", 0)) for p in proven
            }
            inconclusive = [
                t for t in target_lines
                if t not in witnessed and t not in uncoverable
            ]

        log.info(
            "VC Formal witness: %d witnesses, %d proven-uncoverable, %d inconclusive.",
            len(witnesses), len(proven), len(inconclusive),
        )
        return {
            "witnesses": witnesses,
            "proven_uncoverable": proven,
            "inconclusive": inconclusive,
            "log": combined_log,
        }


def _parse_witness_traces_from_log(log_text: str) -> list[dict]:
    """Extract witness traces from VC Formal stdout/log.

    VC Formal prints coverage trace info like::

        Coverage target: line spi_top.v:42
        Witness found at cycle 15
        ...signal trace data...

    Returns list of dicts with file, line, trace, cycle_count.
    """
    witnesses: list[dict] = []

    # Pattern: look for coverage target + witness blocks
    # This is a best-effort parse — VC Formal output format varies
    blocks = re.split(
        r'(?=Coverage\s+target:|Witness\s+for\s+)',
        log_text,
        flags=re.IGNORECASE,
    )

    for block in blocks:
        block = block.strip()
        if not block:
            continue

        # Try to extract file:line
        m = re.search(
            r'(?:Coverage\s+target:.*?|Witness\s+for\s+)(\S+?):(\d+)',
            block, re.IGNORECASE,
        )
        if not m:
            m = re.search(r'Target:\s*(\S+?)\s+line\s+(\d+)', block)
        if not m:
            continue

        filename = m.group(1)
        line_num = int(m.group(2))

        # Count cycles
        cycle_matches = re.findall(r'[Cc]ycle\s+(\d+)', block)
        cycle_count = max(int(c) for c in cycle_matches) + 1 if cycle_matches else 1

        witnesses.append({
            "file": filename,
            "line": line_num,
            "trace": block[:3000],
            "cycle_count": cycle_count,
        })

    return witnesses
