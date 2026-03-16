"""Phase 7 sub-module: Bayesian Optimization with plusargs — compile once, vdb accumulation."""

from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

from pydantic import BaseModel
from skopt import Optimizer
from skopt.space import Integer

from haven.eda.vcs_utils import vcs_compile
from haven.eda.urg_utils import run_urg, parse_urg_output
from haven.utils.field_extractor import parse_seq_item_fields

log = logging.getLogger(__name__)

# Markers for clean injection/removal of BO blocks
_BO_START = "// === BO_START ==="
_BO_END = "// === BO_END ==="
_BO_MAX_PARAMS = 8


# ── Pydantic schemas ─────────────────────────────────────────


class BOWeightParam(BaseModel):
    """A single BO search-space parameter."""

    name: str  # e.g. "W0"
    low: int  # dist minimum (usually 1)
    high: int  # dist maximum (usually 100)
    initial: int  # LLM-suggested starting value
    description: str  # e.g. "FP_ADD op weight"


class BOConstraintTemplate(BaseModel):
    """LLM-generated constraint template for plusargs-driven BO."""

    declarations: str  # static int w0=1, ...; static bit _bo_loaded=0;
    plusargs_init: str  # if (!_bo_loaded) begin ... end
    constraint_code: str  # constraint bo_coverage_targets { ... }
    params: list[BOWeightParam]  # max 8
    reasoning: str


# ── BOOptimizer ───────────────────────────────────────────────


class BOOptimizer:
    """Optimize constraint weights via plusargs — compile once, sweep with BO.

    Flow:
    1. Inject plusargs-driven constraint into seq_item
    2. Compile ONCE
    3. BO loop: ./simv +W0=val ... → copy vdb → URG score
    4. Merge all trial vdbs → accumulated coverage
    5. Return best params + accumulated coverage
    """

    def __init__(self, config: dict | None = None) -> None:
        bo_cfg = (config or {}).get("bayesian_opt", {})
        self.max_iter: int = bo_cfg.get("max_iterations", 10)
        self.acq_func: str = bo_cfg.get("acquisition_function", "EI")
        self.n_initial: int = bo_cfg.get("initial_random_points", 2)
        self._config = config or {}

    def optimize(
        self,
        template: BOConstraintTemplate,
        state: dict,
    ) -> dict:
        """Run BO to find optimal constraint weights.

        Parameters
        ----------
        template:
            LLM-generated constraint template with params.
        state:
            Current HAVENState (used to access OutputManager, config, etc.).

        Returns
        -------
        dict
            ``{"best_params": dict, "best_coverage": float,
              "accumulated_coverage": float, "best_constraint_code": str | None,
              "all_scores": list[float]}``
        """
        om = state.get("output_manager")
        if not om:
            log.warning("No OutputManager — cannot run BO.")
            return _empty_result()

        config = state.get("config", self._config)
        module_name = state["task"]["module_name"]
        final_dir = om.final_dir

        # Truncate params to max 8
        params = template.params[:_BO_MAX_PARAMS]

        # ── 1. Set up workspace (copy final/) ────────────────────
        workspace = om.run_dir / "bo_workspace"
        if workspace.exists():
            shutil.rmtree(workspace)
        workspace.mkdir(parents=True)

        for f in final_dir.iterdir():
            if f.is_file():
                shutil.copy2(f, workspace / f.name)

        # ── 2. Inject plusargs constraint into seq_item ──────────
        seq_item_path = workspace / f"{module_name}_seq_item.sv"
        if not seq_item_path.exists():
            log.warning("seq_item not found at %s — BO skipped.", seq_item_path)
            return _empty_result()

        original_code = seq_item_path.read_text()
        injected_code = _inject_plusargs_constraint(original_code, template)
        seq_item_path.write_text(injected_code)

        # ── 3. Compile ONCE ──────────────────────────────────────
        filelist_name = f"{module_name}_filelist.f"
        compile_result = vcs_compile(filelist_name, cwd=str(workspace), config=config)
        if not compile_result["ok"]:
            log.warning(
                "BO compile FAIL: %s",
                compile_result["errors"][:2] if compile_result["errors"] else "(no error detail)",
            )
            return _empty_result()

        log.info("[Phase 7] BO compile OK (once)")

        # ── 4. Save clean vdb (compile-time model, zero hits) ────
        clean_vdb = workspace / "simv_clean.vdb"
        simv_vdb = workspace / "simv.vdb"
        if simv_vdb.exists():
            shutil.copytree(simv_vdb, clean_vdb)
        else:
            log.warning("simv.vdb not found after compile — vdb accumulation disabled.")
            clean_vdb = None

        # ── 5. BO loop (with early stop on target) ─────────────
        trial_vdbs: list[Path] = []
        all_scores: list[float] = []
        best_score = 0.0
        best_weights: list[int] = [p.initial for p in params]

        cov_threshold = config.get("simulation", {}).get("cov_threshold", 100.0)

        dimensions = [Integer(p.low, p.high, name=p.name) for p in params]
        optimizer = Optimizer(
            dimensions=dimensions,
            n_initial_points=self.n_initial,
            acq_func=self.acq_func,
        )

        # Seed with LLM-suggested initial point
        x0 = [p.initial for p in params]

        stale_count = 0  # consecutive trials with no improvement
        _BO_STALE_LIMIT = 5  # stop after this many identical-score trials

        for trial_idx in range(self.max_iter):
            # First trial uses LLM x0, rest from optimizer
            if trial_idx == 0:
                weights = x0
            else:
                weights = optimizer.ask()

            score = self._run_trial(
                workspace, config, module_name, params, weights,
                trial_idx, clean_vdb, trial_vdbs,
            )
            all_scores.append(score)
            optimizer.tell(weights, -score)  # minimize negative coverage

            desc = ", ".join(f"{p.name}={w}" for p, w in zip(params, weights))
            log.info("[Phase 7] BO trial %d: coverage=%.1f%% (%s)", trial_idx, score, desc)

            if score > best_score:
                best_score = score
                best_weights = list(weights)
                stale_count = 0
            else:
                stale_count += 1

            # Early stop: target met
            if score >= cov_threshold:
                log.info(
                    "[Phase 7] BO early stop — trial %d hit %.1f%% (target %.1f%%)",
                    trial_idx, score, cov_threshold,
                )
                break

            # Early stop: no improvement for _BO_STALE_LIMIT consecutive trials
            if stale_count >= _BO_STALE_LIMIT:
                log.info(
                    "[Phase 7] BO early stop — %d consecutive trials with no improvement "
                    "(best=%.1f%%)", _BO_STALE_LIMIT, best_score,
                )
                break

        # ── 6. Merge all trial vdbs → accumulated coverage ───────
        accumulated_coverage = 0.0
        if trial_vdbs:
            accumulated_coverage = self._merge_and_report(
                workspace, config, module_name, trial_vdbs,
            )
            log.info(
                "[Phase 7] BO accumulated (merged %d trials): %.1f%%",
                len(trial_vdbs), accumulated_coverage,
            )

        log.info("[Phase 7] BO best single: %.1f%%", best_score)

        best_params = {p.name: int(w) for p, w in zip(params, best_weights)}

        return {
            "best_params": best_params,
            "best_coverage": best_score,
            "accumulated_coverage": accumulated_coverage,
            "best_constraint_code": _build_hardcoded_constraint(template, best_weights),
            "all_scores": all_scores,
        }

    def _run_trial(
        self,
        workspace: Path,
        config: dict,
        module_name: str,
        params: list[BOWeightParam],
        weights: list[int],
        trial_idx: int,
        clean_vdb: Path | None,
        trial_vdbs: list[Path],
    ) -> float:
        """Execute a single BO trial: restore vdb → sim → copy vdb → URG score."""
        # Restore clean vdb before each trial
        simv_vdb = workspace / "simv.vdb"
        if clean_vdb and clean_vdb.exists():
            if simv_vdb.exists():
                shutil.rmtree(simv_vdb)
            shutil.copytree(clean_vdb, simv_vdb)

        # Build plusargs
        plusargs = " ".join(f"+{p.name}={w}" for p, w in zip(params, weights))

        # Simulate
        sim_result = _simulate_with_plusargs(
            workspace, config, module_name, plusargs,
        )
        if not sim_result["ok"]:
            log.debug("BO trial %d: simulation failed.", trial_idx)
            return 0.0

        # Copy simv.vdb → trial_N.vdb
        trial_vdb = workspace / f"trial_{trial_idx}.vdb"
        if simv_vdb.exists():
            if trial_vdb.exists():
                shutil.rmtree(trial_vdb)
            shutil.copytree(simv_vdb, trial_vdb)
            trial_vdbs.append(trial_vdb)

        # URG on individual trial
        urg_output = run_urg(cwd=str(workspace), config=config, module_name=module_name)
        coverage = parse_urg_output(urg_output)
        return coverage.get("total_coverage", 0.0)

    @staticmethod
    def _merge_and_report(
        workspace: Path,
        config: dict,
        module_name: str,
        trial_vdbs: list[Path],
    ) -> float:
        """Merge all trial vdbs and return accumulated coverage."""
        from haven.eda import run_eda_command

        urg_cfg = config.get("eda_tools", {}).get("urg", {})
        eda_env = config.get("eda_env")
        raw_metrics = urg_cfg.get("metrics", ["line", "branch", "tgl", "fsm", "cond"])
        metrics = "+".join(m if m != "toggle" else "tgl" for m in raw_metrics)
        fmt = urg_cfg.get("format", "text")

        dir_args = " ".join(f"-dir {vdb.name}" for vdb in trial_vdbs)
        report_dir = f"{module_name}_bo_merged_urgReport"

        cmd = (
            f"{urg_cfg.get('bin', 'urg')}"
            f" {dir_args}"
            f" -metric {metrics}"
            f" -format {fmt}"
            f" -report {report_dir}"
        )
        result = run_eda_command("vcs", cmd, cwd=str(workspace), eda_env=eda_env)
        urg_text = result.stdout + result.stderr

        # Read merged report files
        report_path = workspace / report_dir
        for fname in ("hierarchy.txt", "modinfo.txt", "dashboard.txt"):
            fpath = report_path / fname
            if fpath.exists():
                try:
                    section = fpath.read_text()
                    tag = fname.replace(".txt", "").upper().replace(".", "_")
                    urg_text += f"\n=== {tag} ===\n{section}"
                except Exception:
                    pass

        coverage = parse_urg_output(urg_text)
        return coverage.get("total_coverage", 0.0)


# ── Injection helpers ─────────────────────────────────────────


def _inject_plusargs_constraint(code: str, template: BOConstraintTemplate) -> str:
    """Insert BO declarations, plusargs init, and constraint into seq_item code.

    Uses marker comments for clean removal on subsequent calls.
    Removes any existing ``bo_coverage_targets`` constraint.
    """
    # Step 1: Remove any existing BO blocks (from previous iteration)
    code = _remove_bo_blocks(code)

    # Step 2: Remove existing bo_coverage_targets constraint (brace-depth counting)
    code = _remove_constraint_by_name(code, "bo_coverage_targets")

    # Step 3: Inject declarations before first `function new`
    decl_block = (
        f"\n  {_BO_START}\n"
        f"  {template.declarations}\n"
        f"  {_BO_END}\n"
    )

    # Find `function new` and inject plusargs_init inside it
    init_block = (
        f"    {_BO_START}\n"
        f"    {template.plusargs_init}\n"
        f"    {_BO_END}\n"
    )

    # Step 3a: Insert declarations after class opening (before first function/constraint/rand)
    # Find first `rand `, `function `, or `constraint ` after `class ... extends`
    class_match = re.search(r'(class\s+\w+\s+extends\s+\w+\s*;)', code)
    if class_match:
        insert_pos = class_match.end()
        code = code[:insert_pos] + decl_block + code[insert_pos:]
    else:
        # Fallback: insert before endclass
        code = re.sub(r'(\n\s*endclass)', decl_block + r'\1', code, count=1)

    # Step 3b: Insert plusargs_init inside constructor (after `function new` opening)
    # Look for: function new(...);  or  function new(...);\n  super.new(...);
    new_match = re.search(
        r'(function\s+new\s*\([^)]*\)\s*;\s*\n(?:\s*super\.new\s*\([^)]*\)\s*;\s*\n)?)',
        code,
    )
    if new_match:
        insert_pos = new_match.end()
        code = code[:insert_pos] + init_block + code[insert_pos:]
    else:
        log.warning("Could not find `function new` in seq_item — plusargs init not injected.")

    # Step 4: Insert constraint before endclass
    constraint_block = (
        f"\n  {_BO_START}\n"
        f"  {template.constraint_code}\n"
        f"  {_BO_END}\n"
    )
    code = re.sub(r'(\n\s*endclass)', constraint_block + r'\1', code, count=1)

    return code


def _remove_bo_blocks(code: str) -> str:
    """Remove all BO_START...BO_END blocks from code."""
    result: list[str] = []
    in_block = False
    for line in code.splitlines():
        if _BO_START in line:
            in_block = True
            continue
        if _BO_END in line:
            in_block = False
            continue
        if not in_block:
            result.append(line)
    return "\n".join(result)


def _remove_constraint_by_name(code: str, constraint_name: str) -> str:
    """Remove a named constraint block using brace-depth counting."""
    pattern = re.compile(rf'\bconstraint\s+{constraint_name}\s*\{{')
    match = pattern.search(code)
    if not match:
        return code

    start = match.start()
    # Find matching closing brace
    depth = 0
    i = match.end() - 1  # position of the opening brace
    while i < len(code):
        if code[i] == '{':
            depth += 1
        elif code[i] == '}':
            depth -= 1
            if depth == 0:
                # Remove from start to end (inclusive) + trailing newline
                end = i + 1
                while end < len(code) and code[end] in ('\n', '\r'):
                    end += 1
                code = code[:start] + code[end:]
                return code
        i += 1

    return code  # fallback: no matching brace found


def _simulate_with_plusargs(
    workspace: Path,
    config: dict,
    module_name: str,
    plusargs: str,
) -> dict:
    """Run simulation with plusargs (no recompile)."""
    from haven.eda import run_eda_command

    timeout = config.get("simulation", {}).get("timeout_seconds", 300)
    eda_env = config.get("eda_env")
    test = f"{module_name}_test"

    cmd = (
        f"./simv"
        f" +vcs+lic+wait"
        f" +UVM_TESTNAME={test}"
        f" +UVM_TIMEOUT=5000000000"
        f" +UVM_VERBOSITY=UVM_LOW"
        f" -cm line+cond+tgl+fsm+branch"
        f" {plusargs}"
    )

    result = run_eda_command("vcs", cmd, cwd=str(workspace), timeout=timeout, eda_env=eda_env)
    combined_log = result.stdout + result.stderr

    return {
        "ok": result.returncode == 0,
        "log": combined_log,
    }


def _build_hardcoded_constraint(
    template: BOConstraintTemplate,
    best_weights: list[int],
) -> str:
    """Convert plusargs template to hardcoded constraint with optimal weights.

    Replaces w0, w1, ... references in the constraint_code with literal values.
    """
    code = template.constraint_code
    for param, weight in zip(template.params[:_BO_MAX_PARAMS], best_weights):
        # Replace the variable name with the literal value in the constraint
        # Match: w0 (as whole word) → 50
        code = re.sub(rf'\b{param.name.lower()}\b', str(weight), code, flags=re.IGNORECASE)
    return code


def _empty_result() -> dict:
    """Return a result dict indicating BO failure/skip."""
    return {
        "best_params": {},
        "best_coverage": 0.0,
        "accumulated_coverage": 0.0,
        "best_constraint_code": None,
        "all_scores": [],
    }


# ── DSL Param BO ─────────────────────────────────────────────


class DSLParamBOOptimizer:
    """BO that tunes DSL params via plusargs — compile once, sweep params.

    Unlike the seq_item constraint BO, this tunes structural sequence
    parameters (loop counts, ID values, timing values) that control
    which FSM paths get exercised.

    DSL codegen already generates ``$value$plusargs("PARAM_NAME=%d", param)``
    in each sequence class, so no code injection is needed — just pass
    plusargs to simv.
    """

    def __init__(self, config: dict | None = None) -> None:
        bo_cfg = (config or {}).get("bayesian_opt", {})
        self.max_iter: int = bo_cfg.get("max_iterations", 10)
        self.acq_func: str = bo_cfg.get("acquisition_function", "EI")
        self.n_initial: int = bo_cfg.get("initial_random_points", 2)
        self._config = config or {}

    def optimize(self, dsl_sequences: dict, state: dict) -> dict:
        """Run BO over all numeric DSL params across all sequences.

        Parameters
        ----------
        dsl_sequences:
            DSLSequenceSet as dict (from state["dsl_sequences"]).
        state:
            Current HAVENState dict.

        Returns
        -------
        dict
            Same format as BOOptimizer.optimize result.
        """
        om = state.get("output_manager")
        if not om:
            log.warning("No OutputManager — cannot run DSL param BO.")
            return _empty_result()

        # Extract all int-type params with ranges from DSL sequences
        params = _extract_dsl_params(dsl_sequences)
        if not params:
            log.info("[Phase 7] No tunable DSL params found — skipping DSL BO.")
            return _empty_result()

        log.info("[Phase 7] DSL param BO: %d tunable params.", len(params))

        config = state.get("config", self._config)
        module_name = state["task"]["module_name"]
        final_dir = om.final_dir

        # Set up workspace
        workspace = om.run_dir / "dsl_bo_workspace"
        if workspace.exists():
            shutil.rmtree(workspace)
        workspace.mkdir(parents=True)
        for f in final_dir.iterdir():
            if f.is_file():
                shutil.copy2(f, workspace / f.name)

        # Compile once (no code injection needed)
        filelist_name = f"{module_name}_filelist.f"
        compile_result = vcs_compile(filelist_name, cwd=str(workspace), config=config)
        if not compile_result["ok"]:
            log.warning("DSL param BO compile FAIL.")
            return _empty_result()
        log.info("[Phase 7] DSL param BO compile OK (once)")

        # Save clean vdb
        clean_vdb = workspace / "simv_clean.vdb"
        simv_vdb = workspace / "simv.vdb"
        if simv_vdb.exists():
            shutil.copytree(simv_vdb, clean_vdb)
        else:
            clean_vdb = None

        # BO loop
        trial_vdbs: list[Path] = []
        all_scores: list[float] = []
        best_score = 0.0
        best_values: list[int] = [p.initial for p in params]

        dimensions = [Integer(p.low, p.high, name=p.name) for p in params]
        optimizer = Optimizer(
            dimensions=dimensions,
            n_initial_points=self.n_initial,
            acq_func=self.acq_func,
        )

        x0 = [p.initial for p in params]
        stale_count = 0
        _STALE_LIMIT = 5

        for trial_idx in range(self.max_iter):
            if trial_idx == 0:
                values = x0
            else:
                values = optimizer.ask()

            # Restore clean vdb
            if clean_vdb and clean_vdb.exists():
                if simv_vdb.exists():
                    shutil.rmtree(simv_vdb)
                shutil.copytree(clean_vdb, simv_vdb)

            # Build plusargs (uppercase param names, matching codegen)
            plusargs = " ".join(
                f"+{p.name.upper()}={v}" for p, v in zip(params, values)
            )

            sim_result = _simulate_with_plusargs(workspace, config, module_name, plusargs)
            if not sim_result["ok"]:
                all_scores.append(0.0)
                optimizer.tell(values, 0.0)
                continue

            # Copy vdb
            trial_vdb = workspace / f"trial_{trial_idx}.vdb"
            if simv_vdb.exists():
                if trial_vdb.exists():
                    shutil.rmtree(trial_vdb)
                shutil.copytree(simv_vdb, trial_vdb)
                trial_vdbs.append(trial_vdb)

            urg_output = run_urg(cwd=str(workspace), config=config, module_name=module_name)
            coverage = parse_urg_output(urg_output)
            score = coverage.get("total_coverage", 0.0)
            all_scores.append(score)
            optimizer.tell(values, -score)

            desc = ", ".join(f"{p.name}={v}" for p, v in zip(params, values))
            log.info("[Phase 7] DSL BO trial %d: coverage=%.1f%% (%s)", trial_idx, score, desc)

            if score > best_score:
                best_score = score
                best_values = list(values)
                stale_count = 0
            else:
                stale_count += 1

            if stale_count >= _STALE_LIMIT:
                log.info("[Phase 7] DSL BO early stop — %d stale trials (best=%.1f%%)",
                         _STALE_LIMIT, best_score)
                break

        # Merge all trial vdbs
        accumulated_coverage = 0.0
        if trial_vdbs:
            accumulated_coverage = BOOptimizer._merge_and_report(
                workspace, config, module_name, trial_vdbs,
            )
            log.info("[Phase 7] DSL BO accumulated (merged %d trials): %.1f%%",
                     len(trial_vdbs), accumulated_coverage)

        log.info("[Phase 7] DSL BO best single: %.1f%%", best_score)

        best_params = {p.name: int(v) for p, v in zip(params, best_values)}
        return {
            "best_params": best_params,
            "best_coverage": best_score,
            "accumulated_coverage": accumulated_coverage,
            "best_constraint_code": None,
            "all_scores": all_scores,
        }


def _extract_dsl_params(dsl_sequences: dict) -> list[BOWeightParam]:
    """Extract tunable int params from DSLSequenceSet dict.

    Only includes params with type="int" and a valid range.
    """
    params: list[BOWeightParam] = []
    seen_names: set[str] = set()

    for seq in dsl_sequences.get("sequences", []):
        for p in seq.get("params", []):
            if p.get("type") != "int":
                continue
            rng = p.get("range")
            if not rng:
                continue
            # Handle both dict {"low": x, "high": y} and list [x, y]
            if isinstance(rng, dict):
                low, high = rng.get("low", 0), rng.get("high", 100)
            elif isinstance(rng, (list, tuple)) and len(rng) >= 2:
                low, high = rng[0], rng[1]
            else:
                continue
            if low >= high:
                continue

            name = p.get("name", "")
            if not name or name in seen_names:
                continue
            seen_names.add(name)

            default = p.get("default", (low + high) // 2)
            if isinstance(default, str):
                try:
                    default = int(default)
                except ValueError:
                    default = (low + high) // 2

            params.append(BOWeightParam(
                name=name,
                low=low,
                high=high,
                initial=max(low, min(high, default)),
                description="DSL param from sequence",
            ))

    return params[:_BO_MAX_PARAMS]


# ── Utility (kept from old module) ───────────────────────────


def _extract_rand_fields(seq_item_code: str) -> dict[str, int]:
    """Extract ``rand`` field names and their bit widths from seq_item code.

    Returns {field_name: width_in_bits}.
    """
    return parse_seq_item_fields(seq_item_code).rand
