#!/usr/bin/env python3
"""Run mutation testing using the hand-crafted mutation catalog.

For each mutation: applies the single-line change to the RTL, runs VCS
compile+sim using the testbench from a HAVEN output dir, checks whether
the scoreboard detects the mutation, and restores the original.

Usage:
    # Run all mutations for a design
    python scripts/run_mutations.py output/20260301_162811_aes_core --design aes

    # Run specific categories
    python scripts/run_mutations.py output/20260301_162811_aes_core --design aes --category M1 M2

    # Run specific mutations
    python scripts/run_mutations.py output/20260301_162811_aes_core --design aes --ids AES_M1_01 AES_M2_03

    # Parallel execution
    python scripts/run_mutations.py output/20260301_162811_aes_core --design aes -j 4

    # Run ALL designs (provide output dirs for each)
    python scripts/run_mutations.py --batch batch_config.json

Requires:
    - A completed HAVEN output directory (with final/ containing the testbench)
    - VCS available (tcsh + vcs.cshrc)
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, asdict, field
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, as_completed

# Import catalog
sys.path.insert(0, str(Path(__file__).parent))
from mutation_catalog import get_mutations, MUTATIONS

_VCS_CSHRC = "/usr/cad/synopsys/CIC/vcs.cshrc"
_REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class MutationResult:
    """Result of a single mutation test."""
    id: str
    design: str
    category: str
    description: str
    file: str
    status: str  # "killed" | "survived" | "apply_failed" | "compile_error" | "sim_timeout" | "sim_crash" | "no_transactions"
    kill_reason: str = ""  # More detail on how it was killed
    pass_count: int = 0
    fail_count: int = 0
    total_txn: int = 0
    duration_s: float = 0.0


def _run_tcsh(cmd: str, cwd: str, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    """Run a command in tcsh with VCS environment."""
    if Path(_VCS_CSHRC).exists():
        full_cmd = f"source {_VCS_CSHRC} && {cmd}"
    else:
        full_cmd = cmd
    return subprocess.run(
        ["tcsh", "-c", full_cmd],
        capture_output=True, text=True, cwd=cwd, timeout=timeout,
    )


def _parse_scoreboard(log: str) -> dict:
    """Parse scoreboard summary from simulation log."""
    m = re.search(
        r"\[SCOREBOARD\].*Results:\s*(\d+)\s*PASS,\s*(\d+)\s*FAIL\s+out\s+of\s+(\d+)",
        log,
    )
    if m:
        return {"pass": int(m.group(1)), "fail": int(m.group(2)), "total": int(m.group(3))}
    return {"pass": 0, "fail": 0, "total": 0}


def _apply_mutation(rtl_path: Path, original: str, mutated: str) -> bool:
    """Apply a mutation to an RTL file. Returns True if successful."""
    content = rtl_path.read_text(encoding="utf-8", errors="surrogateescape")
    if original not in content:
        return False
    # Replace only the FIRST occurrence
    new_content = content.replace(original, mutated, 1)
    rtl_path.write_text(new_content, encoding="utf-8", errors="surrogateescape")
    return True


def _restore_file(rtl_path: Path, backup_path: Path) -> None:
    """Restore RTL file from backup."""
    shutil.copy2(backup_path, rtl_path)


def run_single_mutation(
    mutation: dict,
    output_dir: Path,
    timeout: int = 300,
) -> MutationResult:
    """Run one mutation test.

    1. Backup the original RTL file
    2. Apply the mutation (string replacement)
    3. Copy testbench to temp dir, compile with VCS
    4. Simulate and check scoreboard
    5. Restore original RTL
    """
    t0 = time.time()
    design = mutation["design"]
    rtl_dir = _REPO_ROOT / "hdl" / design / "rtl"
    rtl_path = rtl_dir / mutation["file"]

    if not rtl_path.exists():
        return MutationResult(
            id=mutation["id"], design=design, category=mutation["category"],
            description=mutation["description"], file=mutation["file"],
            status="apply_failed", kill_reason="file_not_found",
            duration_s=time.time() - t0,
        )

    # Backup original
    backup_path = rtl_path.with_suffix(rtl_path.suffix + ".bak")
    shutil.copy2(rtl_path, backup_path)

    final_dir = output_dir / "final"

    try:
        # Apply mutation
        if not _apply_mutation(rtl_path, mutation["original"], mutation["mutated"]):
            return MutationResult(
                id=mutation["id"], design=design, category=mutation["category"],
                description=mutation["description"], file=mutation["file"],
                status="apply_failed", kill_reason="string_not_found",
                duration_s=time.time() - t0,
            )

        # Find filelist in output dir
        filelist_files = list(final_dir.glob("*_filelist.f")) or list(final_dir.glob("*.f"))
        if not filelist_files:
            return MutationResult(
                id=mutation["id"], design=design, category=mutation["category"],
                description=mutation["description"], file=mutation["file"],
                status="apply_failed", kill_reason="no_filelist",
                duration_s=time.time() - t0,
            )

        filelist_path = filelist_files[0]
        module_name = filelist_path.stem.replace("_filelist", "")
        test_name = f"{module_name}_test"

        # Compile in the final/ directory (RTL paths in filelist.f are absolute)
        compile_cmd = (
            f"vcs -sverilog -ntb_opts uvm"
            f" -cm line+cond+tgl+fsm+branch"
            f" -timescale=1ns/1ps +incdir+. +verilog2001ext+.v"
            f" +error+100 -f {filelist_path.resolve()} -o simv_{mutation['id']}"
        )
        try:
            cr = _run_tcsh(compile_cmd, str(final_dir), timeout=timeout)
        except subprocess.TimeoutExpired:
            return MutationResult(
                id=mutation["id"], design=design, category=mutation["category"],
                description=mutation["description"], file=mutation["file"],
                status="killed", kill_reason="compile_timeout",
                duration_s=time.time() - t0,
            )

        if cr.returncode != 0:
            return MutationResult(
                id=mutation["id"], design=design, category=mutation["category"],
                description=mutation["description"], file=mutation["file"],
                status="compile_error", kill_reason="compile_error",
                duration_s=time.time() - t0,
            )

        # Simulate
        sim_cmd = (
            f"./simv_{mutation['id']}"
            f" +UVM_TESTNAME={test_name}"
            f" +UVM_TIMEOUT=2000000"
            f" +UVM_VERBOSITY=UVM_LOW"
            f" -cm line+cond+tgl+fsm+branch"
        )
        try:
            sr = _run_tcsh(sim_cmd, str(final_dir), timeout=timeout)
        except subprocess.TimeoutExpired:
            return MutationResult(
                id=mutation["id"], design=design, category=mutation["category"],
                description=mutation["description"], file=mutation["file"],
                status="killed", kill_reason="sim_timeout",
                duration_s=time.time() - t0,
            )

        sim_log = sr.stdout + sr.stderr

        if sr.returncode != 0:
            return MutationResult(
                id=mutation["id"], design=design, category=mutation["category"],
                description=mutation["description"], file=mutation["file"],
                status="killed", kill_reason="sim_crash",
                duration_s=time.time() - t0,
            )

        # Parse scoreboard
        sb = _parse_scoreboard(sim_log)

        # Check for BFM self-checking assertion failures ($error from BFM)
        # VCS $error() wraps the message in an "Error:" line containing the format string.
        # Match lines with both "Error" and a BFM tag like [BFM_SPI].
        bfm_errors = len(re.findall(r"(?i)error.*\[BFM_\w+\]|\[BFM_\w+\].*error", sim_log))

        if sb["total"] == 0:
            return MutationResult(
                id=mutation["id"], design=design, category=mutation["category"],
                description=mutation["description"], file=mutation["file"],
                status="killed", kill_reason="bfm_assertion" if bfm_errors else "no_transactions",
                pass_count=0, fail_count=0, total_txn=0,
                duration_s=time.time() - t0,
            )

        killed = sb["fail"] > 0 or bfm_errors > 0
        kill_reason = ""
        if sb["fail"] > 0 and bfm_errors > 0:
            kill_reason = "scoreboard_fail+bfm_assertion"
        elif sb["fail"] > 0:
            kill_reason = "scoreboard_fail"
        elif bfm_errors > 0:
            kill_reason = "bfm_assertion"
        return MutationResult(
            id=mutation["id"], design=design, category=mutation["category"],
            description=mutation["description"], file=mutation["file"],
            status="killed" if killed else "survived",
            kill_reason=kill_reason,
            pass_count=sb["pass"], fail_count=sb["fail"], total_txn=sb["total"],
            duration_s=time.time() - t0,
        )

    finally:
        # Always restore original RTL
        _restore_file(rtl_path, backup_path)
        backup_path.unlink(missing_ok=True)
        # Clean up simv binary
        simv_bin = final_dir / f"simv_{mutation['id']}"
        if simv_bin.exists():
            simv_bin.unlink()
        simv_daidir = final_dir / f"simv_{mutation['id']}.daidir"
        if simv_daidir.exists():
            shutil.rmtree(simv_daidir, ignore_errors=True)


def run_mutation_testing(
    output_dir: Path,
    design: str,
    categories: list[str] | None = None,
    mutation_ids: list[str] | None = None,
    parallel: int = 1,
    timeout: int = 300,
) -> dict:
    """Run mutation testing for a design."""
    output_dir = output_dir.resolve()

    # Get mutations
    mutations = get_mutations(design=design)
    if categories:
        mutations = [m for m in mutations if m["category"] in categories]
    if mutation_ids:
        mutations = [m for m in mutations if m["id"] in mutation_ids]

    if not mutations:
        print(f"No mutations found for design={design}", file=sys.stderr)
        sys.exit(1)

    print(f"{'='*60}")
    print(f"Mutation Testing: {design.upper()}")
    print(f"  Output dir: {output_dir}")
    print(f"  Mutations:  {len(mutations)}")
    print(f"  Parallel:   {parallel}")
    print(f"  Timeout:    {timeout}s")
    print(f"{'='*60}")

    results: list[MutationResult] = []

    if parallel <= 1:
        for i, mut in enumerate(mutations):
            print(f"  [{i+1:3d}/{len(mutations)}] {mut['id']:15s} {mut['category']} ", end="", flush=True)
            result = run_single_mutation(mut, output_dir, timeout)
            symbol = {"killed": "✗ KILLED", "survived": "✓ SURVIVED",
                      "compile_error": "⚠ COMPILE_ERR", "apply_failed": "? APPLY_FAIL"}
            status_str = symbol.get(result.status, f"  {result.status.upper()}")
            detail = f"({result.kill_reason})" if result.kill_reason else ""
            if result.total_txn > 0:
                detail = f"({result.pass_count}P/{result.fail_count}F/{result.total_txn}T)"
            print(f"{status_str:20s} {detail}  [{result.duration_s:.1f}s]")
            results.append(result)
    else:
        # For parallel, mutations must not touch the same RTL file simultaneously
        # Group by file and run groups sequentially, mutations within groups in parallel
        # Simple approach: just run sequentially if same design (RTL files shared)
        print("  WARNING: Parallel mode modifies RTL files in-place. Running sequentially.")
        for i, mut in enumerate(mutations):
            print(f"  [{i+1:3d}/{len(mutations)}] {mut['id']:15s} {mut['category']} ", end="", flush=True)
            result = run_single_mutation(mut, output_dir, timeout)
            status_str = "KILLED" if result.status == "killed" else result.status.upper()
            detail = f"({result.kill_reason})" if result.kill_reason else ""
            print(f"{status_str:20s} {detail}  [{result.duration_s:.1f}s]")
            results.append(result)

    # Summary
    print(f"\n{'='*60}")
    print(f"Results Summary: {design.upper()}")
    print(f"{'='*60}")

    total = len(results)
    killed = sum(1 for r in results if r.status == "killed")
    survived = sum(1 for r in results if r.status == "survived")
    compile_err = sum(1 for r in results if r.status == "compile_error")
    apply_fail = sum(1 for r in results if r.status == "apply_failed")

    valid = killed + survived  # Exclude compile errors and apply failures
    kill_rate = killed / valid if valid > 0 else 0.0

    print(f"  Total:          {total}")
    print(f"  Killed:         {killed}")
    print(f"  Survived:       {survived}")
    print(f"  Compile Error:  {compile_err}")
    print(f"  Apply Failed:   {apply_fail}")
    print(f"  Kill Rate:      {kill_rate:.1%} ({killed}/{valid} valid)")

    # By category
    print(f"\nBy category:")
    print(f"  {'Category':10s} {'Killed':>8s} {'Survived':>10s} {'CompErr':>9s} {'ApplyFail':>11s} {'Rate':>8s}")
    for cat in ["M1", "M2", "M3", "M4", "M5"]:
        cat_results = [r for r in results if r.category == cat]
        ck = sum(1 for r in cat_results if r.status == "killed")
        cs = sum(1 for r in cat_results if r.status == "survived")
        cc = sum(1 for r in cat_results if r.status == "compile_error")
        ca = sum(1 for r in cat_results if r.status == "apply_failed")
        cv = ck + cs
        cr = ck / cv if cv > 0 else 0.0
        print(f"  {cat:10s} {ck:8d} {cs:10d} {cc:9d} {ca:11d} {cr:7.0%}")

    # By kill reason
    print(f"\nBy kill reason:")
    reasons: dict[str, int] = {}
    for r in results:
        key = r.kill_reason or r.status
        reasons[key] = reasons.get(key, 0) + 1
    for reason, count in sorted(reasons.items(), key=lambda x: -x[1]):
        print(f"  {reason:25s}: {count}")

    # Save results
    results_data = {
        "design": design,
        "output_dir": str(output_dir),
        "timestamp": time.strftime("%Y%m%d_%H%M%S"),
        "total": total,
        "killed": killed,
        "survived": survived,
        "compile_error": compile_err,
        "apply_failed": apply_fail,
        "kill_rate": kill_rate,
        "results": [asdict(r) for r in results],
    }

    # Save to output dir IR
    ir_dir = output_dir / "ir"
    if ir_dir.exists():
        ir_path = ir_dir / "mutation_results.json"
        ir_path.write_text(json.dumps(results_data, indent=2))
        print(f"\nResults saved to {ir_path}")

    # Also save to results dir
    results_dir = _REPO_ROOT / "results" / "mutation"
    results_dir.mkdir(parents=True, exist_ok=True)
    results_path = results_dir / f"mutation_{design}.json"
    results_path.write_text(json.dumps(results_data, indent=2))
    print(f"Results saved to {results_path}")

    return results_data


def main() -> None:
    parser = argparse.ArgumentParser(description="Run hand-crafted mutation testing")
    parser.add_argument("output_dir", type=Path,
                        help="HAVEN output directory with final/ testbench")
    parser.add_argument("--design", "-d", required=True,
                        help="Design name (aes, alu, sha3, spi, uart, i2c, ethmac, sdram, can)")
    parser.add_argument("--category", "-c", nargs="*", default=None,
                        help="Filter by category (M1 M2 M3 M4 M5)")
    parser.add_argument("--ids", nargs="*", default=None,
                        help="Specific mutation IDs to test")
    parser.add_argument("--parallel", "-j", type=int, default=1,
                        help="Parallel workers (currently sequential for safety)")
    parser.add_argument("--timeout", "-t", type=int, default=300,
                        help="Timeout per mutation in seconds (default: 300)")

    args = parser.parse_args()

    if not args.output_dir.exists():
        print(f"ERROR: Output directory not found: {args.output_dir}", file=sys.stderr)
        sys.exit(1)

    run_mutation_testing(
        args.output_dir,
        design=args.design,
        categories=args.category,
        mutation_ids=args.ids,
        parallel=args.parallel,
        timeout=args.timeout,
    )


if __name__ == "__main__":
    main()
