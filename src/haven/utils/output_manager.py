"""Output manager — timestamped run directories with IR logging."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)


class OutputManager:
    """Manages a timestamped output directory for a single pipeline run.

    Directory layout::

        output/20260226_131500_alu_top/
        ├── status.json
        ├── ir/
        │   ├── phase0_config.json
        │   ├── phase1_structured_spec.json
        │   ├── phase2_blueprint.json
        │   ├── phase3_components/
        │   │   ├── interface.sv
        │   │   ├── driver.sv
        │   │   └── ...
        │   └── phase4_sequences/
        │       ├── sequence_0.sv
        │       └── ...
        ├── final/
        │   ├── alu_top_interface.sv
        │   ├── alu_top_driver.sv
        │   └── ...
        └── run.log
    """

    def __init__(self, base_dir: str | Path, module_name: str) -> None:
        self._timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.module_name = module_name
        self.run_dir = Path(base_dir) / f"{self._timestamp}_{module_name}"
        self.ir_dir = self.run_dir / "ir"
        self.final_dir = self.run_dir / "final"

        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.ir_dir.mkdir(exist_ok=True)
        self.final_dir.mkdir(exist_ok=True)

        log.info("Output directory: %s", self.run_dir)

    @classmethod
    def from_existing(cls, run_dir: Path) -> OutputManager:
        """Wrap an existing output directory (for resume).

        Does NOT create a new timestamped dir — reuses *run_dir* as-is.
        """
        run_dir = Path(run_dir).resolve()
        if not run_dir.exists():
            raise FileNotFoundError(f"Output directory not found: {run_dir}")

        # Infer module_name from dir name: YYYYMMDD_HHMMSS_{module}
        parts = run_dir.name.split("_", 2)
        module_name = parts[2] if len(parts) >= 3 else "unknown"

        obj = cls.__new__(cls)
        obj._timestamp = f"{parts[0]}_{parts[1]}" if len(parts) >= 2 else "unknown"
        obj.module_name = module_name
        obj.run_dir = run_dir
        obj.ir_dir = run_dir / "ir"
        obj.final_dir = run_dir / "final"
        obj.ir_dir.mkdir(exist_ok=True)
        obj.final_dir.mkdir(exist_ok=True)
        return obj

    def save_ir_json(self, phase: str, name: str, data: dict | list) -> Path:
        """Save an intermediate representation as JSON.

        Parameters
        ----------
        phase:
            Phase identifier (e.g. ``"phase1"``, ``"phase2"``).
        name:
            File stem (e.g. ``"structured_spec"``).
        data:
            JSON-serializable data.

        Returns
        -------
        Path to the saved file.
        """
        path = self.ir_dir / f"{phase}_{name}.json"
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False))
        log.info("Saved IR: %s", path.relative_to(self.run_dir))
        return path

    def save_ir_text(self, phase: str, name: str, text: str, ext: str = ".sv") -> Path:
        """Save an IR text artifact (e.g. a generated SV component)."""
        subdir = self.ir_dir / f"{phase}"
        subdir.mkdir(exist_ok=True)
        path = subdir / f"{name}{ext}"
        path.write_text(text)
        return path

    def save_components(self, phase: str, components: dict[str, str]) -> None:
        """Save all generated components to an IR subdirectory."""
        subdir = self.ir_dir / phase
        subdir.mkdir(exist_ok=True)
        for name, code in components.items():
            (subdir / f"{name}.sv").write_text(code)
        log.info("Saved %d components → %s/", len(components), phase)

    def save_sequences(self, phase: str, sequences: list[str]) -> None:
        """Save all generated sequences to an IR subdirectory (1-indexed)."""
        subdir = self.ir_dir / phase
        subdir.mkdir(exist_ok=True)
        for i, code in enumerate(sequences):
            (subdir / f"sequence_{i + 1}.sv").write_text(code)
        log.info("Saved %d sequences → %s/", len(sequences), phase)

    def save_final(
        self,
        module_name: str,
        components: dict[str, str],
        sequences: list[str],
        bfm_components: dict[str, str] | None = None,
    ) -> None:
        """Write final output files (the deliverable UVM testbench)."""
        for name, code in components.items():
            if name == "filelist":
                ext = ".f"
            else:
                ext = ".sv"
            (self.final_dir / f"{module_name}_{name}{ext}").write_text(code)
        # Sequences are 1-indexed (no sequence_0)
        for i, code in enumerate(sequences):
            (self.final_dir / f"sequence_{i + 1}.sv").write_text(code)
        # BFM modules (no module_name prefix — referenced by bare name in filelist)
        if bfm_components:
            for name, code in bfm_components.items():
                (self.final_dir / f"{name}.sv").write_text(code)
        log.info(
            "Final output: %d components + %d sequences → %s",
            len(components), len(sequences), self.final_dir,
        )

    def save_log(self, text: str) -> None:
        """Append text to the run log."""
        with (self.run_dir / "run.log").open("a") as f:
            f.write(text + "\n")

    # ── Status tracking ───────────────────────────────────────

    def update_status(self, phase: int, status: str, **extra) -> None:
        """Update status.json for a given phase.

        Parameters
        ----------
        phase:
            Phase number (0-6).
        status:
            One of ``"pending"``, ``"running"``, ``"completed"``, ``"failed"``.
        **extra:
            Additional fields (e.g. ``started_at``, ``completed_at``).
        """
        status_path = self.run_dir / "status.json"
        if status_path.exists():
            data = json.loads(status_path.read_text())
        else:
            data = {
                "module_name": self.module_name,
                "created_at": self._timestamp,
                "resumed_from": None,
                "phases": {},
            }

        phase_key = str(phase)
        now = datetime.now().isoformat()

        if phase_key not in data["phases"]:
            data["phases"][phase_key] = {}

        phase_data = data["phases"][phase_key]
        phase_data["status"] = status

        if status == "running":
            phase_data["started_at"] = now
        elif status in ("completed", "failed"):
            phase_data["completed_at"] = now
            # Compute duration if started_at exists
            started = phase_data.get("started_at")
            if started:
                try:
                    t_start = datetime.fromisoformat(started)
                    t_end = datetime.fromisoformat(now)
                    phase_data["duration_seconds"] = round(
                        (t_end - t_start).total_seconds(), 1,
                    )
                except (ValueError, TypeError):
                    pass

        phase_data.update(extra)
        status_path.write_text(json.dumps(data, indent=2))

    def get_status(self) -> dict:
        """Read and return the current status.json contents."""
        status_path = self.run_dir / "status.json"
        if status_path.exists():
            return json.loads(status_path.read_text())
        return {}

    def last_completed_phase(self) -> int | None:
        """Return the highest phase number with status 'completed', or None."""
        data = self.get_status()
        phases = data.get("phases", {})
        completed = [
            int(k) for k, v in phases.items()
            if v.get("status") == "completed"
        ]
        return max(completed) if completed else None

    def save_config(self, config: dict) -> Path:
        """Save Phase 0 config output to IR."""
        return self.save_ir_json("phase0", "config", config)

    # ── Cross-run best-snapshot tracking ──────────────────────────

    @staticmethod
    def save_best_record(design_root: Path, coverage: float, summary: dict,
                         output_dir: str) -> None:
        """Write .haven_best.json to the design directory."""
        record = {
            "output_dir": output_dir,
            "coverage": coverage,
            "summary": summary,
            "timestamp": datetime.now().isoformat(),
        }
        path = design_root / ".haven_best.json"
        path.write_text(json.dumps(record, indent=2))
        log.info("Updated best snapshot: %.1f%% → %s", coverage, path)

    @staticmethod
    def load_best_record(design_root: Path) -> dict | None:
        """Load .haven_best.json if it exists and output dir is still valid."""
        path = design_root / ".haven_best.json"
        if not path.exists():
            return None
        try:
            record = json.loads(path.read_text())
            # Verify output dir still exists
            if not Path(record.get("output_dir", "")).exists():
                log.warning("Best snapshot %s points to missing dir — ignoring.", path)
                return None
            return record
        except (json.JSONDecodeError, KeyError):
            return None
