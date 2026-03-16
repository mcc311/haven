"""EDA tool wrappers — tcsh subprocess interface for Synopsys tools."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)

# Legacy CIC defaults — used when config["eda_env"] is absent.
_DEFAULT_CSHRC: dict[str, str] = {
    "vcs": "/usr/cad/synopsys/CIC/vcs.cshrc",
    "vc_formal": "/usr/cad/synopsys/CIC/vc_formal.cshrc",
    "dc_shell": "/usr/cad/synopsys/CIC/synthesis.cshrc",
}


def _resolve_cshrc(tool: str, eda_env: dict | None = None) -> str | None:
    """Look up cshrc path for *tool*, consulting eda_env overrides first."""
    if eda_env:
        per_tool = eda_env.get("tools", {}).get(tool, {})
        if per_tool.get("cshrc"):
            return per_tool["cshrc"]
        # Fall through to defaults if not overridden
    return _DEFAULT_CSHRC.get(tool)


def _resolve_shell(eda_env: dict | None = None) -> str:
    """Return the shell binary to use (default: tcsh)."""
    if eda_env:
        return eda_env.get("shell", "tcsh")
    return "tcsh"


def run_eda_command(
    tool: str,
    cmd: str,
    *,
    cwd: str | Path | None = None,
    timeout: int = 600,
    eda_env: dict | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run an EDA command inside a shell with the tool's setup sourced.

    Parameters
    ----------
    tool:
        Tool name (key into cshrc lookup).
    cmd:
        Shell command to execute after sourcing the setup script.
    cwd:
        Working directory for the subprocess.
    timeout:
        Timeout in seconds.
    eda_env:
        Optional ``config["eda_env"]`` dict with ``shell``, ``tools``
        overrides.  Falls back to legacy CIC defaults when absent.

    Returns
    -------
    subprocess.CompletedProcess
        Captured stdout/stderr.
    """
    shell = _resolve_shell(eda_env)
    cshrc = _resolve_cshrc(tool, eda_env)

    if cshrc and Path(cshrc).exists():
        full_cmd = f"source {cshrc} && {cmd}"
    else:
        if cshrc:
            log.warning("cshrc not found for %s (%s) — running command directly.", tool, cshrc)
        full_cmd = cmd

    log.info("EDA [%s]: %s", tool, cmd)
    return subprocess.run(
        [shell, "-c", full_cmd],
        capture_output=True,
        text=True,
        cwd=str(cwd) if cwd else None,
        timeout=timeout,
    )
