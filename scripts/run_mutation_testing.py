#!/usr/bin/env python3
"""Run mutation testing: swap DUT with mutant, run VCS sim, check scoreboard.

For each mutation in hdl/{design}/mutations/, swaps the mutated RTL file
into the testbench's filelist.f, runs VCS compile+simulate, and checks
whether the scoreboard detected the mutation (FAIL = mutation killed).

Usage:
    python scripts/run_mutation_testing.py output/20260228_001234_alu_top
    python scripts/run_mutation_testing.py output/20260228_001234_alu_top --mutations M000 M001 M005
    python scripts/run_mutation_testing.py output/20260228_001234_alu_top --parallel 4

Requires:
    - A completed HAVEN output directory (with final/ containing the testbench)
    - Mutations generated via generate_mutations.py
    - VCS available (tcsh + vcs.cshrc)
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, asdict
from pathlib import Path

# VCS setup
_VCS_CSHRC = "/usr/cad/synopsys/CIC/vcs.cshrc"


@dataclass
class MutationResult:
    """Result of running a single mutation test."""
    mutation_id: str
    mutation_type: str
    description: str
    file: str
    line: int
    compile_ok: bool
    sim_ok: bool
    killed: bool  # True if scoreboard detected the bug
    kill_reason: str  # "scoreboard_fail" | "compile_error" | "sim_crash" | "timeout" | "survived"
    pass_count: int = 0
    fail_count: int = 0
    total: int = 0


def _run_tcsh(cmd: str, cwd: str, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    """Run a command in tcsh with VCS environment."""
    if Path(_VCS_CSHRC).exists():
        full_cmd = f"source {_VCS_CSHRC} && {cmd}"
    else:
        full_cmd = cmd

    return subprocess.run(
        ["tcsh", "-c", full_cmd],
        capture_output=True,
        text=True,
        cwd=cwd,
        timeout=timeout,
    )


def _parse_scoreboard(sim_log: str) -> dict:
    """Parse scoreboard results from sim log."""
    m = re.search(
        r"\[SCOREBOARD\].*Results:\s*(\d+)\s*PASS,\s*(\d+)\s*FAIL\s+out\s+of\s+(\d+)\s+transactions",
        sim_log,
    )
    if m:
        return {
            "pass_count": int(m.group(1)),
            "fail_count": int(m.group(2)),
            "total": int(m.group(3)),
        }
    return {"pass_count": 0, "fail_count": 0, "total": 0}


def run_single_mutation(
    mutation: dict,
    output_dir: Path,
    design_dir: Path,
    timeout: int = 300,
) -> MutationResult:
    """Run one mutation test in a temporary directory.

    1. Copy final/ testbench to temp dir
    2. Replace the original RTL file with the mutated version in filelist.f
    3. Compile with VCS
    4. Simulate
    5. Check scoreboard for FAIL (mutation killed)
    """
    mutation_id = mutation["id"]
    mutations_dir = design_dir / "mutations"
    rtl_dir = design_dir / "rtl"

    # Find mutated file
    mutated_file = mutations_dir / f"{mutation_id}_{mutation['file']}"
    if not mutated_file.exists():
        return MutationResult(
            mutation_id=mutation_id,
            mutation_type=mutation["type"],
            description=mutation["description"],
            file=mutation["file"],
            line=mutation["line"],
            compile_ok=False, sim_ok=False, killed=False,
            kill_reason="mutated_file_not_found",
        )

    # Create temp directory and copy testbench
    with tempfile.TemporaryDirectory(prefix=f"haven_mut_{mutation_id}_") as tmpdir:
        tmp = Path(tmpdir)

        # Copy final/ contents to temp dir
        final_dir = output_dir / "final"
        for f in final_dir.iterdir():
            if f.is_file():
                shutil.copy2(f, tmp / f.name)

        # Copy mutated RTL file to temp dir
        mutated_dst = tmp / mutation["file"]
        shutil.copy2(mutated_file, mutated_dst)

        # Modify filelist.f to point to mutated RTL
        filelist_files = list(tmp.glob("*_filelist.f"))
        if not filelist_files:
            filelist_files = list(tmp.glob("*.f"))
        if not filelist_files:
            return MutationResult(
                mutation_id=mutation_id,
                mutation_type=mutation["type"],
                description=mutation["description"],
                file=mutation["file"],
                line=mutation["line"],
                compile_ok=False, sim_ok=False, killed=False,
                kill_reason="no_filelist",
            )

        filelist_path = filelist_files[0]
        filelist_content = filelist_path.read_text()

        # Replace absolute path to original RTL file with mutated copy
        original_rtl = str((rtl_dir / mutation["file"]).resolve())
        filelist_content = filelist_content.replace(
            original_rtl,
            str(mutated_dst.resolve()),
        )
        filelist_path.write_text(filelist_content)

        # Compile
        compile_cmd = (
            f"vcs -sverilog -ntb_opts uvm"
            f" -cm line+cond+tgl+fsm+branch"
            f" -timescale=1ns/1ps +incdir+. +verilog2001ext+.v"
            f" +error+100 -f {filelist_path.name} -o simv"
        )
        try:
            compile_result = _run_tcsh(compile_cmd, str(tmp), timeout=timeout)
        except subprocess.TimeoutExpired:
            return MutationResult(
                mutation_id=mutation_id,
                mutation_type=mutation["type"],
                description=mutation["description"],
                file=mutation["file"],
                line=mutation["line"],
                compile_ok=False, sim_ok=False, killed=True,
                kill_reason="compile_timeout",
            )

        if compile_result.returncode != 0:
            # Compile error = mutation killed (broken code)
            return MutationResult(
                mutation_id=mutation_id,
                mutation_type=mutation["type"],
                description=mutation["description"],
                file=mutation["file"],
                line=mutation["line"],
                compile_ok=False, sim_ok=False, killed=True,
                kill_reason="compile_error",
            )

        # Infer module name and test name from filelist name
        module_name = filelist_path.stem.replace("_filelist", "")
        test_name = f"{module_name}_test"

        # Simulate
        sim_cmd = (
            f"./simv"
            f" +UVM_TESTNAME={test_name}"
            f" +UVM_TIMEOUT=2000000"
            f" +UVM_VERBOSITY=UVM_LOW"
            f" -cm line+cond+tgl+fsm+branch"
        )
        try:
            sim_result = _run_tcsh(sim_cmd, str(tmp), timeout=timeout)
        except subprocess.TimeoutExpired:
            return MutationResult(
                mutation_id=mutation_id,
                mutation_type=mutation["type"],
                description=mutation["description"],
                file=mutation["file"],
                line=mutation["line"],
                compile_ok=True, sim_ok=False, killed=True,
                kill_reason="sim_timeout",
            )

        sim_log = sim_result.stdout + sim_result.stderr

        if sim_result.returncode != 0:
            # Sim crash = mutation killed
            return MutationResult(
                mutation_id=mutation_id,
                mutation_type=mutation["type"],
                description=mutation["description"],
                file=mutation["file"],
                line=mutation["line"],
                compile_ok=True, sim_ok=False, killed=True,
                kill_reason="sim_crash",
            )

        # Check scoreboard
        sb = _parse_scoreboard(sim_log)

        if sb["total"] == 0:
            # No transactions = something wrong, but mutation effectively killed
            return MutationResult(
                mutation_id=mutation_id,
                mutation_type=mutation["type"],
                description=mutation["description"],
                file=mutation["file"],
                line=mutation["line"],
                compile_ok=True, sim_ok=True, killed=True,
                kill_reason="no_transactions",
                **sb,
            )

        killed = sb["fail_count"] > 0
        return MutationResult(
            mutation_id=mutation_id,
            mutation_type=mutation["type"],
            description=mutation["description"],
            file=mutation["file"],
            line=mutation["line"],
            compile_ok=True, sim_ok=True,
            killed=killed,
            kill_reason="scoreboard_fail" if killed else "survived",
            **sb,
        )


def run_mutation_testing(
    output_dir: Path,
    design_dir: Path | None = None,
    mutation_ids: list[str] | None = None,
    parallel: int = 1,
    timeout: int = 300,
) -> dict:
    """Run mutation testing for a HAVEN output directory.

    Parameters
    ----------
    output_dir:
        HAVEN output directory (e.g., output/20260228_001234_alu_top/).
    design_dir:
        Design directory (e.g., hdl/alu/). Auto-detected from output if None.
    mutation_ids:
        Specific mutation IDs to run. None = all.
    parallel:
        Number of parallel workers.
    timeout:
        Timeout per mutation in seconds.
    """
    output_dir = output_dir.resolve()

    # Auto-detect design dir from phase0_config.json
    if design_dir is None:
        config_path = output_dir / "ir" / "phase0_config.json"
        if config_path.exists():
            config = json.loads(config_path.read_text())
            root = config.get("root", "")
            if root:
                design_dir = Path(root)

    if design_dir is None or not design_dir.exists():
        print("ERROR: Cannot determine design directory. Use --design.", file=sys.stderr)
        sys.exit(1)

    # Load manifest
    manifest_path = design_dir / "mutations" / "manifest.json"
    if not manifest_path.exists():
        print("ERROR: No mutations found. Run generate_mutations.py first.", file=sys.stderr)
        sys.exit(1)

    manifest = json.loads(manifest_path.read_text())
    mutations = manifest["mutations"]

    if mutation_ids:
        mutations = [m for m in mutations if m["id"] in mutation_ids]

    if not mutations:
        print("No mutations to test.", file=sys.stderr)
        sys.exit(1)

    print(f"Running {len(mutations)} mutations for {design_dir.name}")
    print(f"  Output: {output_dir}")
    print(f"  Parallel: {parallel}")
    print()

    results: list[MutationResult] = []

    if parallel <= 1:
        for i, mut in enumerate(mutations):
            print(f"  [{i+1}/{len(mutations)}] {mut['id']}: {mut['description']} (line {mut['line']})...", end=" ", flush=True)
            result = run_single_mutation(mut, output_dir, design_dir, timeout)
            status = "KILLED" if result.killed else "SURVIVED"
            detail = f"({result.kill_reason})"
            if result.sim_ok and result.total > 0:
                detail = f"({result.pass_count}P/{result.fail_count}F/{result.total}T)"
            print(f"{status} {detail}")
            results.append(result)
    else:
        with ProcessPoolExecutor(max_workers=parallel) as executor:
            future_to_mut = {
                executor.submit(run_single_mutation, mut, output_dir, design_dir, timeout): mut
                for mut in mutations
            }
            for i, future in enumerate(as_completed(future_to_mut)):
                mut = future_to_mut[future]
                try:
                    result = future.result()
                except Exception as e:
                    result = MutationResult(
                        mutation_id=mut["id"],
                        mutation_type=mut["type"],
                        description=mut["description"],
                        file=mut["file"],
                        line=mut["line"],
                        compile_ok=False, sim_ok=False,
                        killed=False, kill_reason=f"exception: {e}",
                    )
                status = "KILLED" if result.killed else "SURVIVED"
                print(f"  [{i+1}/{len(mutations)}] {mut['id']}: {status} ({result.kill_reason})")
                results.append(result)

    # Compute summary
    killed = sum(1 for r in results if r.killed)
    survived = sum(1 for r in results if not r.killed)
    total = len(results)
    detection_rate = killed / total if total > 0 else 0.0

    by_type: dict[str, dict[str, int]] = {}
    for r in results:
        if r.mutation_type not in by_type:
            by_type[r.mutation_type] = {"killed": 0, "survived": 0}
        if r.killed:
            by_type[r.mutation_type]["killed"] += 1
        else:
            by_type[r.mutation_type]["survived"] += 1

    by_reason: dict[str, int] = {}
    for r in results:
        by_reason[r.kill_reason] = by_reason.get(r.kill_reason, 0) + 1

    # Print summary
    print()
    print("=" * 60)
    print(f"Mutation Testing Results: {design_dir.name}")
    print(f"  Total:     {total}")
    print(f"  Killed:    {killed}")
    print(f"  Survived:  {survived}")
    print(f"  Detection Rate: {detection_rate:.1%}")
    print()
    print("By type:")
    for typ, counts in sorted(by_type.items()):
        typ_total = counts["killed"] + counts["survived"]
        typ_rate = counts["killed"] / typ_total if typ_total > 0 else 0.0
        print(f"  {typ:12s}: {counts['killed']}/{typ_total} ({typ_rate:.0%})")
    print()
    print("By kill reason:")
    for reason, count in sorted(by_reason.items(), key=lambda x: -x[1]):
        print(f"  {reason:25s}: {count}")

    # Save results
    results_data = {
        "design": design_dir.name,
        "output_dir": str(output_dir),
        "total_mutations": total,
        "killed": killed,
        "survived": survived,
        "detection_rate": detection_rate,
        "by_type": by_type,
        "by_reason": by_reason,
        "results": [asdict(r) for r in results],
    }

    results_path = design_dir / "mutations" / "results.json"
    results_path.write_text(json.dumps(results_data, indent=2))
    print(f"\nResults saved to {results_path}")

    # Also save to output dir IR
    ir_dir = output_dir / "ir"
    if ir_dir.exists():
        ir_path = ir_dir / "mutation_testing_results.json"
        ir_path.write_text(json.dumps(results_data, indent=2))
        print(f"Results also saved to {ir_path}")

    return results_data


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run mutation testing for a HAVEN output directory",
    )
    parser.add_argument(
        "output_dir", type=Path,
        help="HAVEN output directory (e.g., output/20260228_001234_alu_top/)",
    )
    parser.add_argument(
        "--design", type=Path, default=None,
        help="Design directory (e.g., hdl/alu/). Auto-detected if omitted.",
    )
    parser.add_argument(
        "--mutations", nargs="*", default=None,
        help="Specific mutation IDs to test (e.g., M000 M001). Default: all.",
    )
    parser.add_argument(
        "--parallel", "-j", type=int, default=1,
        help="Number of parallel workers (default: 1)",
    )
    parser.add_argument(
        "--timeout", type=int, default=300,
        help="Timeout per mutation in seconds (default: 300)",
    )

    args = parser.parse_args()

    if not args.output_dir.exists():
        print(f"ERROR: Output directory not found: {args.output_dir}", file=sys.stderr)
        sys.exit(1)

    run_mutation_testing(
        args.output_dir,
        design_dir=args.design,
        mutation_ids=args.mutations,
        parallel=args.parallel,
        timeout=args.timeout,
    )


if __name__ == "__main__":
    main()
