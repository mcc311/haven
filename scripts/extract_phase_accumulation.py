#!/usr/bin/env python3
"""Extract Phase accumulation data from existing HAVEN output directories.

Produces the Phase accumulation table for the ablation study:
  Stage 1 Raw (Phase 0-4): first-attempt compile rate
  + CompileCheck (Phase 0-5): compile rate after fix, # fix iterations
  + Simulation (Phase 0-6): Phase 6 coverage, transaction count
  + CoverageImp (Phase 0-7): final coverage, delta from Phase 6

Usage:
    python scripts/extract_phase_accumulation.py
    python scripts/extract_phase_accumulation.py --output paper/phase_accumulation.md
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Best instrumented runs (from paper_results.md)
# Maps design_name -> output directory name
BEST_RUNS = {
    "AES": "20260301_162811_aes_core",
    "ALU": "20260301_155343_alu_top",
    "SHA3": "20260301_164649_keccak",
    "SPI": "20260301_171317_spi_top",
    "UART": "20260302_103812_uart_top",
    "I2C": "20260301_214229_i2c_master_top",  # best with instrumentation
    "ETHMAC": "20260302_012201_ethmac",
    "CAN": "20260302_015117_can_top",
    "SDRAM": "20260302_015117_sdrc_top",
}

OUTPUT_BASE = Path("output")


def _resolve_parent_ir(run_dir: str) -> Path | None:
    """If run was resumed, return the parent IR directory."""
    status_file = OUTPUT_BASE / run_dir / "status.json"
    if not status_file.exists():
        return None
    status = json.loads(status_file.read_text())
    parent = status.get("resumed_from")
    if parent:
        parent_ir = Path(parent) / "ir"
        if parent_ir.exists():
            return parent_ir
    return None


def _read_json(path: Path) -> dict | list | None:
    """Read JSON file, return None if missing."""
    if path.exists():
        return json.loads(path.read_text())
    return None


def extract_design(name: str, run_dir: str) -> dict:
    """Extract all phase accumulation metrics for one design."""
    ir = OUTPUT_BASE / run_dir / "ir"
    parent_ir = _resolve_parent_ir(run_dir)
    result = {"design": name, "run_dir": run_dir}
    if parent_ir:
        result["parent_ir"] = str(parent_ir)

    # ── Phase 5: Compile check (may be in parent for resumed runs) ──
    p5_file = ir / "phase5_compile_check_result.json"
    if not p5_file.exists() and parent_ir:
        p5_file = parent_ir / "phase5_compile_check_result.json"
    if p5_file.exists():
        p5 = json.loads(p5_file.read_text())
        result["compile_passed"] = p5.get("compile_passed", False)
        result["compile_attempts"] = p5.get("attempts", 0)
        result["first_attempt_compile"] = p5.get("attempts", 0) == 1 and p5.get("compile_passed", False)
    else:
        result["compile_passed"] = None
        result["compile_attempts"] = None
        result["first_attempt_compile"] = None

    # ── Phase 6: Simulation coverage ──
    p6_file = ir / "phase6_coverage.json"
    if p6_file.exists():
        p6 = json.loads(p6_file.read_text())
        result["phase6_coverage"] = p6.get("total_coverage")
        result["phase6_summary"] = p6.get("summary", {})
    else:
        result["phase6_coverage"] = None
        result["phase6_summary"] = {}

    # Phase 6 sim result (scoreboard)
    sim_file = ir / "phase6_sim_result.json"
    if sim_file.exists():
        sim = json.loads(sim_file.read_text())
        sb = sim.get("scoreboard", {})
        result["transactions"] = sb.get("total_transactions", 0)
        result["pass_count"] = sb.get("pass_count", 0)
        result["fail_count"] = sb.get("fail_count", 0)
        result["sim_attempts"] = sim.get("attempts", 1)
    else:
        result["transactions"] = None
        result["pass_count"] = None
        result["fail_count"] = None
        result["sim_attempts"] = None

    # ── Coverage progression (Phase 6 initial → Phase 7 iterations) ──
    cp_file = ir / "metrics_coverage_progression.json"
    if cp_file.exists():
        cp = json.loads(cp_file.read_text())
        if cp:
            # First entry = Phase 6 initial coverage
            result["phase6_initial"] = cp[0].get("total_coverage")
            # Last entry = final coverage (after Phase 7)
            result["final_coverage"] = cp[-1].get("total_coverage")
            result["final_summary"] = cp[-1].get("summary", {})
            result["phase7_iterations"] = len([e for e in cp if e.get("phase") == 7 or e.get("iteration", 0) > 0])
            result["coverage_entries"] = cp
        else:
            result["phase6_initial"] = result.get("phase6_coverage")
            result["final_coverage"] = result.get("phase6_coverage")
            result["final_summary"] = result.get("phase6_summary", {})
            result["phase7_iterations"] = 0
            result["coverage_entries"] = []
    else:
        result["phase6_initial"] = result.get("phase6_coverage")
        result["final_coverage"] = result.get("phase6_coverage")
        result["final_summary"] = result.get("phase6_summary", {})
        result["phase7_iterations"] = 0
        result["coverage_entries"] = []

    # Delta
    p6 = result.get("phase6_initial") or result.get("phase6_coverage")
    p7 = result.get("final_coverage")
    if p6 is not None and p7 is not None:
        result["delta_p7_p6"] = round(p7 - p6, 2)
    else:
        result["delta_p7_p6"] = None

    # ── Token usage per phase (merge parent + child for resumed runs) ──
    tokens_per_phase: dict = {}
    total_tokens = 0
    total_calls = 0

    # Load parent tokens first (if resumed)
    if parent_ir:
        parent_token_file = parent_ir / "metrics_token_usage.json"
        if parent_token_file.exists():
            pt = json.loads(parent_token_file.read_text())
            for phase_key, phase_data in pt.get("per_phase", {}).items():
                # Map "unknown" → "0" (Phase 0 bug in older runs)
                key = "0" if phase_key == "unknown" else phase_key
                tokens_per_phase[key] = phase_data
            total_tokens += pt.get("total", {}).get("total_tokens", 0)
            total_calls += pt.get("total", {}).get("calls", 0)

    # Load child tokens (override for phases that ran in this session)
    token_file = ir / "metrics_token_usage.json"
    if token_file.exists():
        ct = json.loads(token_file.read_text())
        for phase_key, phase_data in ct.get("per_phase", {}).items():
            key = "0" if phase_key == "unknown" else phase_key
            tokens_per_phase[key] = phase_data
        total_tokens += ct.get("total", {}).get("total_tokens", 0)
        total_calls += ct.get("total", {}).get("calls", 0)

    result["tokens_per_phase"] = tokens_per_phase
    result["total_tokens"] = total_tokens if total_tokens else None
    result["total_calls"] = total_calls if total_calls else None

    # ── Timing per phase (merge parent + child for resumed runs) ──
    phase_durations: dict = {}

    # Load parent status for Phase 0-5 durations
    if parent_ir:
        parent_status = parent_ir.parent / "status.json"
        if parent_status.exists():
            ps = json.loads(parent_status.read_text())
            for k, v in ps.get("phases", {}).items():
                dur = v.get("duration_seconds", 0)
                if dur:
                    phase_durations[k] = dur

    status_file = OUTPUT_BASE / run_dir / "status.json"
    if status_file.exists():
        status = json.loads(status_file.read_text())
        for k, v in status.get("phases", {}).items():
            dur = v.get("duration_seconds", 0)
            if dur:
                phase_durations[k] = dur

    result["phase_durations"] = phase_durations

    # ── Wall-clock time ──
    timing_file = ir / "metrics_timing.json"
    if timing_file.exists():
        timing = json.loads(timing_file.read_text())
        result["wall_clock"] = timing.get("wall_clock_seconds")
    else:
        result["wall_clock"] = None

    return result


def _fmt_cov(v):
    """Format coverage value."""
    if v is None:
        return "—"
    return f"{v:.1f}%"


def _fmt_int(v):
    """Format integer value."""
    if v is None:
        return "—"
    return str(v)


def _tokens_for_phases(tokens_per_phase: dict, phases: list[str]) -> int:
    """Sum tokens for a list of phase keys."""
    total = 0
    for p in phases:
        ph = tokens_per_phase.get(str(p), {})
        total += ph.get("prompt_tokens", 0) + ph.get("completion_tokens", 0)
    return total


def generate_tables(data: list[dict]) -> str:
    """Generate markdown tables from extracted data."""
    lines = []
    lines.append("# Phase Accumulation Results")
    lines.append("")
    lines.append("Extracted from existing instrumented runs (no new experiments needed).")
    lines.append("")

    # ── Table 1: Phase Accumulation ──
    lines.append("## Table: Pipeline Stage Contribution")
    lines.append("")
    lines.append("| Design | P5 1st-try | P5 Final | P5 Iters | P6 Cov | P7 Cov | Delta (P7-P6) |")
    lines.append("|--------|-----------|----------|----------|--------|--------|---------------|")

    for d in data:
        first = "Y" if d.get("first_attempt_compile") else "N" if d.get("first_attempt_compile") is not None else "—"
        final = "Y" if d.get("compile_passed") else "N" if d.get("compile_passed") is not None else "—"
        iters = _fmt_int(d.get("compile_attempts"))
        p6 = _fmt_cov(d.get("phase6_initial") or d.get("phase6_coverage"))
        p7 = _fmt_cov(d.get("final_coverage"))
        delta = d.get("delta_p7_p6")
        delta_s = f"+{delta:.1f}%" if delta is not None and delta >= 0 else (f"{delta:.1f}%" if delta is not None else "—")
        lines.append(f"| {d['design']:8s} | {first:9s} | {final:8s} | {iters:8s} | {p6:6s} | {p7:6s} | {delta_s:13s} |")

    # Summary row
    designs_with_first = [d for d in data if d.get("first_attempt_compile") is not None]
    first_rate = sum(1 for d in designs_with_first if d["first_attempt_compile"]) / len(designs_with_first) * 100 if designs_with_first else 0
    compile_rate = sum(1 for d in data if d.get("compile_passed")) / len(data) * 100
    p6_covs = [d.get("phase6_initial") or d.get("phase6_coverage") for d in data if (d.get("phase6_initial") or d.get("phase6_coverage")) is not None]
    p7_covs = [d["final_coverage"] for d in data if d.get("final_coverage") is not None]
    avg_p6 = sum(p6_covs) / len(p6_covs) if p6_covs else 0
    avg_p7 = sum(p7_covs) / len(p7_covs) if p7_covs else 0
    deltas = [d["delta_p7_p6"] for d in data if d.get("delta_p7_p6") is not None]
    avg_delta = sum(deltas) / len(deltas) if deltas else 0

    lines.append(f"| **Avg**  | {first_rate:.0f}%       | {compile_rate:.0f}%      |          | {avg_p6:.1f}% | {avg_p7:.1f}% | +{avg_delta:.1f}%         |")
    lines.append("")

    # ── Table 2: Detailed Coverage by Type at Each Phase ──
    lines.append("## Table: Coverage Breakdown by Type")
    lines.append("")
    lines.append("| Design | Phase | Line | Cond | Toggle | FSM | Branch | Total |")
    lines.append("|--------|-------|------|------|--------|-----|--------|-------|")

    for d in data:
        # Phase 6 row
        p6_sum = {}
        entries = d.get("coverage_entries", [])
        if entries:
            p6_sum = entries[0].get("summary", {})
        elif d.get("phase6_summary"):
            p6_sum = d["phase6_summary"]

        p6_cov = d.get("phase6_initial") or d.get("phase6_coverage")
        if p6_sum:
            lines.append(
                f"| {d['design']:8s} | P6    | {p6_sum.get('line', 0):.1f} | "
                f"{p6_sum.get('cond', 0):.1f} | {p6_sum.get('toggle', 0):.1f} | "
                f"{p6_sum.get('fsm', 0):.1f} | {p6_sum.get('branch', 0):.1f} | "
                f"{_fmt_cov(p6_cov)} |"
            )

        # Phase 7 row (final)
        p7_sum = d.get("final_summary", {})
        p7_cov = d.get("final_coverage")
        if p7_sum:
            lines.append(
                f"| {d['design']:8s} | P7    | {p7_sum.get('line', 0):.1f} | "
                f"{p7_sum.get('cond', 0):.1f} | {p7_sum.get('toggle', 0):.1f} | "
                f"{p7_sum.get('fsm', 0):.1f} | {p7_sum.get('branch', 0):.1f} | "
                f"{_fmt_cov(p7_cov)} |"
            )

    lines.append("")

    # ── Table 3: Efficiency (Tokens & Time per Phase) ──
    lines.append("## Table: Efficiency Metrics")
    lines.append("")
    lines.append("| Design | P0-2 Tokens | P3-4 Tokens | P5 Tokens | P6-7 Tokens | Total Tokens | LLM Calls | Wall-Clock (s) |")
    lines.append("|--------|-------------|-------------|-----------|-------------|-------------|-----------|----------------|")

    for d in data:
        tp = d.get("tokens_per_phase", {})
        p02 = _tokens_for_phases(tp, [0, 1, 2])
        p34 = _tokens_for_phases(tp, [3, 4])
        p5 = _tokens_for_phases(tp, [5])
        p67 = _tokens_for_phases(tp, [6, 7])
        total = d.get("total_tokens")
        calls = d.get("total_calls")
        wc = d.get("wall_clock")

        lines.append(
            f"| {d['design']:8s} | {p02:>11,} | {p34:>11,} | {p5:>9,} | {p67:>11,} | "
            f"{_fmt_int(total):>11s} | {_fmt_int(calls):>9s} | {wc or 0:>14.1f} |"
        )

    lines.append("")

    # ── Table 4: Phase Duration ──
    lines.append("## Table: Phase Duration (seconds)")
    lines.append("")
    lines.append("| Design | P0 | P1 | P2 | P3 | P4 | P5 | P6 | P7 | Total |")
    lines.append("|--------|-----|-----|-----|------|------|------|------|------|-------|")

    for d in data:
        pd = d.get("phase_durations", {})
        vals = [pd.get(str(i), 0) for i in range(8)]
        total_dur = sum(vals)
        lines.append(
            f"| {d['design']:8s} | {vals[0]:3.0f} | {vals[1]:3.0f} | {vals[2]:3.0f} | "
            f"{vals[3]:4.0f} | {vals[4]:4.0f} | {vals[5]:4.0f} | {vals[6]:4.0f} | {vals[7]:4.0f} | "
            f"{total_dur:5.0f} |"
        )

    lines.append("")

    # ── Table 5: Simulation Scoreboard ──
    lines.append("## Table: Simulation Results (Phase 6)")
    lines.append("")
    lines.append("| Design | Sim Attempts | Transactions | Pass | Fail | Status |")
    lines.append("|--------|-------------|-------------|------|------|--------|")

    for d in data:
        sa = _fmt_int(d.get("sim_attempts"))
        txn = _fmt_int(d.get("transactions"))
        pc = _fmt_int(d.get("pass_count"))
        fc = _fmt_int(d.get("fail_count"))
        fail = d.get("fail_count")
        status = "PASS" if fail == 0 and d.get("transactions", 0) > 0 else ("FAIL" if fail and fail > 0 else "NO_TXN")
        lines.append(f"| {d['design']:8s} | {sa:11s} | {txn:11s} | {pc:4s} | {fc:4s} | {status:6s} |")

    lines.append("")

    # ── Raw JSON dump ──
    lines.append("## Raw Data (JSON)")
    lines.append("")
    lines.append("```json")
    # Remove coverage_entries to keep it compact
    compact = []
    for d in data:
        dc = {k: v for k, v in d.items() if k != "coverage_entries"}
        compact.append(dc)
    lines.append(json.dumps(compact, indent=2))
    lines.append("```")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Extract Phase accumulation data from HAVEN runs")
    parser.add_argument("--output", "-o", type=Path, default=None,
                        help="Output markdown file (default: stdout)")
    parser.add_argument("--designs", nargs="*", default=None,
                        help="Specific designs to extract (default: all)")
    args = parser.parse_args()

    # Filter designs if specified
    runs = BEST_RUNS
    if args.designs:
        runs = {k: v for k, v in runs.items() if k in [d.upper() for d in args.designs]}

    # Extract data
    data = []
    for name, run_dir in runs.items():
        run_path = OUTPUT_BASE / run_dir
        if not run_path.exists():
            print(f"WARNING: {run_path} does not exist — skipping {name}", file=sys.stderr)
            continue
        d = extract_design(name, run_dir)
        data.append(d)

    if not data:
        print("ERROR: No data extracted.", file=sys.stderr)
        sys.exit(1)

    output = generate_tables(data)

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output)
        print(f"Written to {args.output}", file=sys.stderr)
    else:
        print(output)


if __name__ == "__main__":
    main()
