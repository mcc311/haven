"""Phase 0 — Auto-generate task config from spec + RTL (LLM-driven)."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from haven.utils.llm_client import LLMClient

log = logging.getLogger(__name__)


class ConfigGenerator:
    """Auto-generate a HAVEN task config from the hardware specification.

    The LLM reads the spec + RTL port list and extracts module_name, clock,
    reset, static_signals, extra_resets, and bfm_configs.
    Per-design ``haven.json`` overrides take highest priority.
    """

    def __init__(self, config: dict | None = None) -> None:
        self._global_config = config or {}

    def run(self, design_root: Path, override: dict | None = None) -> dict:
        """Auto-generate task config from a design directory.

        Parameters
        ----------
        design_root:
            Path to design directory (e.g. ``hdl/aes``).  Must contain
            ``rtl/`` and ``spec/spec.md``.
        override:
            Manual overrides (from per-design ``haven.json``).

        Returns
        -------
        dict
            Complete task config ready for Phase 1+.
        """
        design_root = Path(design_root).resolve()
        rtl_dir = design_root / "rtl"

        if not rtl_dir.exists():
            raise FileNotFoundError(f"No rtl/ directory in {design_root}")

        # 1. Collect RTL files (absolute paths for filelist.f)
        rtl_files = sorted(rtl_dir.glob("*.v"))
        if not rtl_files:
            raise FileNotFoundError(f"No .v files in {rtl_dir}")
        rtl_paths = [str(f.resolve()) for f in rtl_files]

        # 2. LLM reads spec + RTL ports → extract config
        spec_path = design_root / "spec" / "spec.md"
        if not spec_path.exists():
            raise FileNotFoundError(
                f"No spec found at {spec_path} — Phase 0 requires a spec."
            )

        spec_text = spec_path.read_text()
        rtl_ports = _extract_rtl_ports(rtl_files)

        llm = LLMClient.for_planning(self._global_config)
        llm_result = self._llm_extract(llm, spec_text, rtl_ports)
        log.info("[Phase 0] LLM extraction: %s", llm_result)

        # 3. Extract fields from LLM result
        module_name = llm_result.get("module_name", design_root.name)
        clock_port = llm_result.get("clock_port", "clk")
        reset_name = llm_result.get("reset_name", "rst_n")
        reset_level = llm_result.get("reset_level", "low")

        # 4. Validate module_name against RTL — specs often use high-level names
        #    (e.g., "ALU") while the actual Verilog module is "alu_top".
        rtl_modules = _scan_module_names(rtl_files)
        module_name, dut_file = _resolve_module(
            module_name, rtl_files, rtl_modules, design_root.name,
        )
        log.info("[Phase 0] DUT file: %s (module=%s)", dut_file.name, module_name)

        # 5. Build task config
        task_config = {
            "module_name": module_name,
            "root": str(design_root),
            "dut": f"rtl/{dut_file.name}",
            "spec": "spec/spec.md",
            "rtl_files": rtl_paths,
            "clock": {"port": clock_port},
            "reset": {"name": reset_name, "level": reset_level},
            "ref_model": {
                "type": "sv_function",
                "description": "Inline SV reference function",
            },
        }

        # 5b. Add optional LLM-extracted fields
        static_signals = llm_result.get("static_signals")
        if static_signals and isinstance(static_signals, dict):
            task_config["static_signals"] = static_signals
            log.info("[Phase 0] Static signals: %d ports", len(static_signals))

        extra_resets = llm_result.get("extra_resets")
        if extra_resets and isinstance(extra_resets, list):
            task_config["extra_resets"] = extra_resets
            log.info("[Phase 0] Extra resets: %s", [r.get("signal") for r in extra_resets])

        bfm_configs = llm_result.get("bfm_configs")
        if bfm_configs and isinstance(bfm_configs, list):
            task_config["bfm_configs"] = bfm_configs
            log.info("[Phase 0] BFM configs: %s", [b.get("protocol") for b in bfm_configs])

        # 6. Apply per-design haven.json overrides (highest priority)
        if override:
            task_config = _deep_merge(task_config, override)

        log.info(
            "[Phase 0] Config: module=%s, clock=%s, reset=%s (%s), %d RTL files",
            task_config["module_name"],
            task_config["clock"]["port"],
            task_config["reset"]["name"],
            task_config["reset"]["level"],
            len(rtl_paths),
        )
        return task_config

    @staticmethod
    def _llm_extract(llm: LLMClient, spec_text: str, rtl_ports: str) -> dict:
        """Use LLM to extract config from spec + RTL port list."""
        prompt_template = llm.load_prompt("gen_config")
        if not prompt_template:
            return {}

        # Truncate spec if very long
        if len(spec_text) > 12000:
            spec_text = spec_text[:12000] + "\n\n[... truncated ...]"

        # Truncate RTL ports if very long
        if len(rtl_ports) > 8000:
            rtl_ports = rtl_ports[:8000] + "\n\n[... truncated ...]"

        prompt = prompt_template.format(spec_text=spec_text, rtl_ports=rtl_ports)
        result = llm.call(prompt, response_format="json")

        if isinstance(result, dict):
            return result
        return {}


def _extract_rtl_ports(rtl_files: list[Path]) -> str:
    """Extract the first 150 lines of each RTL file (port declarations)."""
    parts: list[str] = []
    for f in rtl_files:
        lines = f.read_text(errors="replace").splitlines()[:150]
        parts.append(f"// === {f.name} ===\n" + "\n".join(lines))
    return "\n\n".join(parts)


_MODULE_RE = re.compile(r"^\s*module\s+(\w+)", re.MULTILINE)


def _scan_module_names(rtl_files: list[Path]) -> dict[str, Path]:
    """Scan RTL files and return {module_name: file_path} mapping."""
    modules: dict[str, Path] = {}
    for f in rtl_files:
        for m in _MODULE_RE.finditer(f.read_text(errors="replace")):
            modules[m.group(1)] = f
    return modules


def _resolve_module(
    llm_name: str,
    rtl_files: list[Path],
    rtl_modules: dict[str, Path],
    design_name: str = "",
) -> tuple[str, Path]:
    """Resolve LLM-extracted module name to an actual Verilog module.

    Returns (validated_module_name, dut_file_path).

    If the LLM name exactly matches a Verilog module, use it.
    Otherwise try case-insensitive match, partial match, or *_top heuristic.
    """
    # Exact match
    if llm_name in rtl_modules:
        return llm_name, rtl_modules[llm_name]

    # Case-insensitive match
    lower_map = {k.lower(): (k, v) for k, v in rtl_modules.items()}
    if llm_name.lower() in lower_map:
        real_name, f = lower_map[llm_name.lower()]
        log.info("[Phase 0] Corrected module name: %s → %s", llm_name, real_name)
        return real_name, f

    # LLM name is a substring of a module name (e.g., "ALU" → "alu_top")
    for mod_name, f in rtl_modules.items():
        if llm_name.lower() in mod_name.lower():
            log.info("[Phase 0] Matched module name: %s → %s", llm_name, mod_name)
            return mod_name, f

    # *_top modules
    tops = {k: v for k, v in rtl_modules.items() if k.endswith("_top")}
    if len(tops) == 1:
        mod_name, f = next(iter(tops.items()))
        log.info("[Phase 0] Using *_top module: %s", mod_name)
        return mod_name, f

    # Design directory name matches a module (e.g., dir "ethmac" → module "ethmac")
    if design_name:
        if design_name in rtl_modules:
            log.info("[Phase 0] Using design-name module: %s", design_name)
            return design_name, rtl_modules[design_name]
        if design_name.lower() in lower_map:
            real_name, f = lower_map[design_name.lower()]
            log.info("[Phase 0] Using design-name module: %s", real_name)
            return real_name, f

    # Fallback: first module in first file
    if rtl_modules:
        mod_name, f = next(iter(rtl_modules.items()))
        log.warning("[Phase 0] Could not match '%s' — falling back to %s", llm_name, mod_name)
        return mod_name, f

    # Last resort: use LLM name, first file
    return llm_name, rtl_files[0]


def _deep_merge(base: dict, override: dict) -> dict:
    """Recursively merge *override* into *base* (override wins)."""
    result = base.copy()
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result
