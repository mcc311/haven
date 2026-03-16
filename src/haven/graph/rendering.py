"""Template rendering helpers shared across pipeline nodes."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from haven.graph.state import HAVENState
from haven.utils.template_engine import TemplateEngine

log = logging.getLogger(__name__)


def render_templates(state: HAVENState, *, deduplicate: bool = False) -> None:
    """Render deferred templates (test, pkg, filelist) from current state.

    Shared logic for both post-Phase-4 initial render and Phase 6/7 re-renders.
    When *deduplicate* is True, renames duplicate sequence classes.
    """
    sequences = state.get("sequences", [])
    components = state.get("components", {})
    blueprint = state.get("blueprint", {})
    task = state.get("task", {})

    sequence_files = [f"sequence_{i + 1}.sv" for i in range(len(sequences))]

    rtl_files = task.get("rtl_files", [])
    if not rtl_files:
        rtl_files = [str((Path(task["root"]) / task["dut"]).resolve())]

    # Extract sequence class names
    sequence_classes = []
    for seq_code in sequences:
        m = re.search(r"class\s+(\w+)\s+extends", seq_code)
        if m:
            sequence_classes.append(m.group(1))

    # Deduplicate class names (needed for Phase 7 re-renders)
    if deduplicate:
        seen: dict[str, int] = {}
        for i, cls_name in enumerate(sequence_classes):
            if cls_name in seen:
                seen[cls_name] += 1
                new_name = f"{cls_name}_{seen[cls_name]}"
                sequences[i] = sequences[i].replace(cls_name, new_name)
                sequence_classes[i] = new_name
                log.warning("[Render] Renamed duplicate class %s → %s", cls_name, new_name)
            else:
                seen[cls_name] = 0
        state["sequences"] = sequences

    te = TemplateEngine()
    rtl_dirs = sorted({str(Path(f).parent) for f in rtl_files})
    extra = {
        "sequence_files": sequence_files,
        "sequence_classes": sequence_classes,
        "rtl_files": rtl_files,
        "rtl_dirs": rtl_dirs,
    }

    components["test"] = te.render("test", blueprint, **extra)
    components["pkg"] = te.render("pkg", blueprint, **extra)
    components["filelist"] = te.render("filelist", blueprint, **extra)
    state["components"] = components
    log.info("Rendered deferred templates: test, pkg, filelist (%d sequences)", len(sequence_files))


def rerender_deferred_templates(state: HAVENState) -> None:
    """Re-render test.sv and pkg.sv to include any new sequences from Phase 7."""
    render_templates(state, deduplicate=True)
