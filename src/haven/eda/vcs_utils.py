"""VCS wrapper — compile and simulate with coverage instrumentation."""

from __future__ import annotations

import logging
import re

from haven.eda import run_eda_command

log = logging.getLogger(__name__)


def vcs_compile(filelist: str, *, cwd: str, config: dict) -> dict:
    """Run VCS compilation with coverage instrumentation.

    Parameters
    ----------
    filelist:
        Name of the filelist file (relative to *cwd*), e.g. ``"alu_top_filelist.f"``.
    cwd:
        Working directory for VCS.
    config:
        Full HAVEN configuration dict.

    Returns
    -------
    dict
        ``{"ok": bool, "log": str, "errors": list[str]}``
    """
    vcs_cfg = config.get("eda_tools", {}).get("vcs", {})
    eda_env = config.get("eda_env")

    flags = list(vcs_cfg.get("flags", ["-sverilog", "-ntb_opts", "uvm"]))

    # Ensure coverage metrics are present (may already be in flags via haven.json)
    flag_str = " ".join(flags)
    if "-cm " not in flag_str and "-cm\t" not in flag_str:
        flags.append("-cm line+cond+tgl+fsm+branch")

    flags.append("-timescale=1ns/1ps")
    flags.append("+incdir+.")
    # Allow legacy Verilog RTL that uses SV keywords as identifiers (e.g. CAN's .do port)
    flags.append("+verilog2001ext+.v")

    cmd = f"{vcs_cfg.get('bin', 'vcs')} +vcs+lic+wait {' '.join(flags)} +error+100 -f {filelist} -o simv"

    result = run_eda_command("vcs", cmd, cwd=cwd, timeout=300, eda_env=eda_env)
    combined_log = result.stdout + result.stderr
    errors = _extract_error_blocks(combined_log)

    return {
        "ok": result.returncode == 0,
        "log": combined_log,
        "errors": errors,
    }


def vcs_syntax_check(filelist_path: str, cwd: str, *, config: dict | None = None) -> dict:
    """Run VCS compilation with the same flags as Phase 6 (including coverage).

    This ensures Phase 5 catches any errors that Phase 6 would encounter,
    since ``-cm`` coverage instrumentation can trigger additional VCS checks.

    Parameters
    ----------
    filelist_path:
        Path to a filelist (relative to *cwd*).
    cwd:
        Working directory for VCS.
    config:
        Optional HAVEN configuration dict (used for eda_env).

    Returns
    -------
    dict
        ``{"ok": bool, "log": str, "errors": list[str]}``
        ``errors`` contains multi-line error blocks (not just the Error line).
    """
    cfg = config or {}
    eda_env = cfg.get("eda_env")
    vcs_cfg = cfg.get("eda_tools", {}).get("vcs", {})
    flags = list(vcs_cfg.get("flags", ["-sverilog", "-ntb_opts", "uvm"]))

    # Use the same -cm flags as vcs_compile / Phase 6
    flag_str = " ".join(flags)
    if "-cm " not in flag_str and "-cm\t" not in flag_str:
        flags.append("-cm line+cond+tgl+fsm+branch")

    flags.extend(["-timescale=1ns/1ps", "+incdir+.", "+verilog2001ext+.v"])

    cmd = f"{vcs_cfg.get('bin', 'vcs')} +vcs+lic+wait {' '.join(flags)} +error+100 -f {filelist_path}"

    result = run_eda_command("vcs", cmd, cwd=cwd, eda_env=eda_env)
    combined_log = result.stdout + result.stderr
    errors = _extract_error_blocks(combined_log)

    return {
        "ok": result.returncode == 0,
        "log": combined_log,
        "errors": errors,
    }


def _extract_error_blocks(log_text: str) -> list[str]:
    """Extract multi-line VCS error blocks from compile log.

    VCS error format::

        Error-[CODE] Message
        filename.sv, 14               <- no indent
          Detail line 1               <- 2-space indent
          Detail line 2
                                      <- blank line ends block

    Returns each error block as a single string for downstream parsing.
    """
    blocks: list[str] = []
    lines = log_text.splitlines()
    i = 0
    while i < len(lines):
        if lines[i].startswith("Error"):
            block = [lines[i]]
            i += 1
            # Collect all continuation lines until a blank line or next Error/non-continuation
            while i < len(lines) and lines[i] != "":
                block.append(lines[i])
                i += 1
            blocks.append("\n".join(block))
        else:
            i += 1
    return blocks


def vcs_simulate(
    *,
    cwd: str,
    config: dict,
    module_name: str,
    test_name: str | None = None,
) -> dict:
    """Run VCS simulation with coverage collection.

    Parameters
    ----------
    cwd:
        Working directory (where ``simv`` lives).
    config:
        Full HAVEN configuration dict.
    module_name:
        Design module name (for vdb naming and default test name).
    test_name:
        UVM test name.  Defaults to ``{module_name}_test``.

    Returns
    -------
    dict
        ``{"ok": bool, "log": str}``
    """
    timeout = config.get("simulation", {}).get("timeout_seconds", 300)
    eda_env = config.get("eda_env")
    test = test_name or f"{module_name}_test"

    # Use simv.vdb (VCS default) so compile and sim share the same vdb
    cmd = (
        f"./simv"
        f" +vcs+lic+wait"
        f" +UVM_TESTNAME={test}"
        f" +UVM_TIMEOUT=5000000000"
        f" +UVM_VERBOSITY=UVM_MEDIUM"
        f" -cm line+cond+tgl+fsm+branch"
    )

    import subprocess as _subprocess
    try:
        result = run_eda_command("vcs", cmd, cwd=cwd, timeout=timeout, eda_env=eda_env)
    except _subprocess.TimeoutExpired:
        log.warning("VCS simulation timed out after %ds.", timeout)
        return {"ok": False, "log": f"SIMULATION TIMEOUT after {timeout}s\n"}
    combined_log = result.stdout + result.stderr

    return {
        "ok": result.returncode == 0,
        "log": combined_log,
    }


def extract_sim_errors(sim_log: str) -> list[str]:
    """Extract error/fatal lines from a simulation log."""
    errors = []
    for line in sim_log.splitlines():
        lower = line.lower()
        if "uvm_fatal" in lower or "uvm_error" in lower or "error" in lower:
            errors.append(line)
    return errors


_RE_PH_TIMEOUT = re.compile(r"UVM_FATAL.*\[PH_TIMEOUT\]")


def detect_sim_timeout(sim_log: str) -> bool:
    """Detect UVM PH_TIMEOUT in sim log.

    PH_TIMEOUT is UVM_FATAL but VCS exits with code 0 (via $finish),
    so vcs_simulate() reports ok=True.  This function catches it.
    """
    return bool(_RE_PH_TIMEOUT.search(sim_log))


# ── Scoreboard result parsing ──────────────────────────────────

# Matches: Results: 10055 PASS, 0 FAIL out of 10055 transactions
_RE_SCOREBOARD_RESULTS = re.compile(
    r"\[SCOREBOARD\].*Results:\s*(\d+)\s*PASS,\s*(\d+)\s*FAIL\s+out\s+of\s+(\d+)\s+transactions"
)

# Matches: MISMATCH on result: actual=0x12345678 expected=0xabcdef00
_RE_MISMATCH = re.compile(
    r"\[SCOREBOARD\].*MISMATCH\s+on\s+(\w+):\s*actual=0x([0-9a-fA-F]+)\s+expected=0x([0-9a-fA-F]+)"
)


def parse_scoreboard_results(sim_log: str) -> dict:
    """Parse scoreboard PASS/FAIL from sim log, extract mismatches.

    Returns
    -------
    dict
        ``{"pass_count": int, "fail_count": int, "total": int,
          "fail_ratio": float, "mismatches": list[dict]}``

        Each mismatch dict: ``{"signal": str, "actual": str, "expected": str}``
        where actual/expected are hex strings (without 0x prefix).
    """
    pass_count = 0
    fail_count = 0
    total = 0
    mismatches: list[dict] = []

    for line in sim_log.splitlines():
        m = _RE_SCOREBOARD_RESULTS.search(line)
        if m:
            pass_count = int(m.group(1))
            fail_count = int(m.group(2))
            total = int(m.group(3))

        m = _RE_MISMATCH.search(line)
        if m:
            mismatches.append({
                "signal": m.group(1),
                "actual": m.group(2),
                "expected": m.group(3),
            })

    fail_ratio = fail_count / total if total > 0 else 0.0

    return {
        "pass_count": pass_count,
        "fail_count": fail_count,
        "total": total,
        "fail_ratio": fail_ratio,
        "mismatches": mismatches,
    }


def compute_scoreboard_hints(mismatches: list[dict]) -> list[str]:
    """Compute diagnostic hints from mismatch patterns.

    Detects shifted-by-N (driver timing), constant actual (monitor stuck),
    and all-zero (monitor not connected) patterns.  Returns human-readable
    hint strings for LLM prompt injection.
    """
    if len(mismatches) < 5:
        return []

    hints: list[str] = []

    # Group mismatches by signal for per-signal analysis
    by_signal: dict[str, list[dict]] = {}
    for mm in mismatches:
        by_signal.setdefault(mm["signal"], []).append(mm)

    for sig, items in by_signal.items():
        actuals = [m["actual"] for m in items]
        expecteds = [m["expected"] for m in items]

        # Check shifted-by-1: actual[N] matches expected[N-1]
        shifted_1 = _check_shifted(actuals, expecteds, offset=1)
        if shifted_1 > 0.6:
            hints.append(
                f"Signal '{sig}': {shifted_1:.0%} of actual values match the PREVIOUS expected "
                f"→ driver likely doesn't wait for operation completion before sending next stimulus"
            )

        # Check shifted-by-2
        shifted_2 = _check_shifted(actuals, expecteds, offset=2)
        if shifted_2 > 0.6 and shifted_1 <= 0.6:
            hints.append(
                f"Signal '{sig}': {shifted_2:.0%} shifted-by-2 match "
                f"→ 2-cycle latency mismatch between driver and DUT"
            )

        # Check constant actual (monitor stuck reading same value)
        if len(set(actuals)) == 1 and len(items) > 5:
            hints.append(
                f"Signal '{sig}': all actual values are 0x{actuals[0]} "
                f"→ monitor may be stuck reading the same value (not sampling at the right time)"
            )

        # Check all-zero actual (monitor not connected)
        if all(int(a, 16) == 0 for a in actuals) and any(int(e, 16) != 0 for e in expecteds):
            hints.append(
                f"Signal '{sig}': all actual values are zero but expected values are non-zero "
                f"→ monitor may not be sampling the output signal at all"
            )

    return hints


def _check_shifted(actuals: list[str], expecteds: list[str], offset: int) -> float:
    """Check if actual[N] == expected[N-offset] for a majority of entries."""
    if len(actuals) <= offset:
        return 0.0
    matches = 0
    comparisons = 0
    for i in range(offset, len(actuals)):
        if i - offset < len(expecteds):
            comparisons += 1
            if actuals[i].lower() == expecteds[i - offset].lower():
                matches += 1
    return matches / comparisons if comparisons > 0 else 0.0
