#!/usr/bin/env python3
"""Set up UVM² baseline for HAVEN's 9 benchmark designs.

Copies UVM² from /tmp/uvmm-machine, applies minimal patches, and prepares
per-design directory structures so `initial_tb.sh` / `increase_seq.sh` work.

Minimal changes to UVM² code (all automated):
  1. NEW  llm_api.py            — OpenAI-compatible get_request() wrapper
  2. PATCH 22 auto_*.py files   — replace inline get_request() with import
  3. PATCH auto_top.py          — extend clock/reset patterns for Wishbone names,
                                  remove $fsdbDumpfile (requires Verdi)
  4. PATCH auto_interface.py    — extend clock patterns for Wishbone names
  5. PATCH generate_filelist.py — list all *.v in ../rtl/ (multi-file RTL)
  6. FIX   broken gpt4o_*_old references — symlinks to actual files
  7. FIX   auto_function_coverage.sh — hardcoded python path
  8. NEW   module/{design}/      — rtl/ testbench/ sim/ per design
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

# ── Paths ────────────────────────────────────────────────────────────────

PROJECT_ROOT = Path(__file__).resolve().parent.parent
UVMM_SRC = Path("/tmp/uvmm-machine")
UVMM_DST = PROJECT_ROOT / "results" / "uvm2_baseline"
HDL_DIR = PROJECT_ROOT / "hdl"

# ── Design configurations ────────────────────────────────────────────────
# key → (module_name, top_module_in_rtl, clock_port, reset_port, reset_level)

DESIGNS: dict[str, tuple[str, str, str, str, str]] = {
    "aes":    ("aes_core",         "aes_core",         "clk",      "rst_n",    "low"),
    "alu":    ("alu_top",          "alu_top",          "clk",      "rst_n",    "low"),
    "sha3":   ("keccak",           "keccak",           "clk",      "reset",    "high"),
    "spi":    ("spi_top",          "spi_top",          "clk_i",    "rst_i",    "high"),
    "uart":   ("uart_top",         "uart_top",         "wb_clk_i", "wb_rst_i", "high"),
    "i2c":    ("i2c_master_top",   "i2c_master_top",   "wb_clk_i", "wb_rst_i", "high"),
    "can":    ("can_top",          "can_top",          "clk_i",    "wb_rst_i", "high"),
    "ethmac": ("ethmac",           "ethmac",           "wb_clk_i", "wb_rst_i", "high"),
    "sdram":  ("sdrc_top",         "sdrc_top",         "wb_clk_i", "wb_rst_i", "high"),
}

# Python files containing inline get_request() definitions
GET_REQUEST_FILES = [
    "auto_function/auto_function.py",
    "auto_testcase/auto_testcase.py",
    "auto_seq_item/auto_seq_item.py",
    "auto_seq_item/check_seq_item.py",
    "auto_driver/auto_driver.py",
    "auto_driver/fix_driver.py",
    "auto_monitor/auto_monitor.py",
    "auto_monitor/fix_monitor.py",
    "auto_seq/auto_seq.py",
    "auto_seq/check_seq.py",
    "auto_agent/auto_agent.py",
    "auto_scb/auto_scb.py",
    "auto_env/auto_env.py",
    "auto_test/check_test.py",
    "auto_test/auto_add_test.py",
    "auto_add_seq/code/line/add_line_code_seq.py",
    "auto_add_seq/code/cond/add_cond_code_seq.py",
    "auto_add_seq/code/branch/add_branch_code_seq.py",
    "auto_add_seq/code/fsm/add_fsm_code_seq.py",
    "auto_add_seq/code/toggle/add_toggle_code_seq.py",
    "auto_add_seq/function/add_func_seq.py",
    "auto_add_seq/check_add_seq/check_add_seq.py",
]

# ── Step 1: Copy UVM² codebase ──────────────────────────────────────────


def copy_uvmm() -> None:
    """Copy /tmp/uvmm-machine → results/uvm2_baseline/."""
    if UVMM_DST.exists():
        print(f"  Removing existing {UVMM_DST}")
        shutil.rmtree(UVMM_DST)
    print(f"  Copying {UVMM_SRC} → {UVMM_DST}")
    shutil.copytree(UVMM_SRC, UVMM_DST, symlinks=True)

    # Remove original example module dirs (we create our own)
    for d in ["AES_Encrypt", "ALU"]:
        p = UVMM_DST / "module" / d
        if p.exists():
            shutil.rmtree(p)
            print(f"  Removed example module: {d}")


# ── Step 2: Write llm_api.py ────────────────────────────────────────────


def write_llm_api() -> None:
    """Write llm_api.py — OpenAI-compatible get_request() drop-in with token tracking."""
    content = '''\
"""OpenAI-compatible LLM API wrapper for UVM2 pipeline.

Replaces UVM2's original self-hosted DeepSeek endpoint with OpenAI API.
Tracks token usage across all calls and writes to token_usage.json.

Uses Responses API (/v1/responses) for codex models (reasoning models),
/v1/chat/completions for chat models.
"""

import json
import os
import threading
import time
import requests

model = os.environ.get("UVM2_MODEL", "gpt-5.2-codex")

# ── Token tracking ───────────────────────────────────────────────────
_lock = threading.Lock()
_USAGE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "token_usage.json")

def _load_usage():
    """Load existing token usage from disk (survives across processes)."""
    try:
        with open(_USAGE_FILE, "r") as f:
            data = json.load(f)
        if "total_calls" in data:
            return data
    except (OSError, json.JSONDecodeError, KeyError):
        pass
    return {
        "total_prompt_tokens": 0,
        "total_completion_tokens": 0,
        "total_tokens": 0,
        "total_calls": 0,
        "calls": [],
    }

_usage = _load_usage()


def _save_usage():
    """Write accumulated token usage to disk."""
    try:
        with open(_USAGE_FILE, "w") as f:
            json.dump(_usage, f, indent=2)
    except OSError:
        pass


def get_token_usage():
    """Return current token usage summary."""
    with _lock:
        return dict(_usage)


def _is_responses_model(m):
    """Check if model requires the Responses API (reasoning/codex models)."""
    return "codex" in m.lower()


def get_request(prompt, temperature=0.2, max_new_tokens=4096, model=model):
    """Send prompt to OpenAI API with token tracking.

    Automatically selects Responses API or Chat Completions API
    based on model name. Codex models use Responses API (reasoning
    models that don\'t support temperature).
    """
    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY environment variable not set")

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    use_responses = _is_responses_model(model)

    if use_responses:
        effective_max = max(max_new_tokens, 16384)
        url = "https://api.openai.com/v1/responses"
        body = {
            "model": model,
            "input": prompt,
            "max_output_tokens": effective_max,
            "instructions": (
                "When generating code, ALWAYS wrap it in a markdown code "
                "block with the language tag. For SystemVerilog use "
                "```systemverilog\\n...code...\\n```. "
                "For other languages use the appropriate tag."
            ),
        }
    else:
        url = "https://api.openai.com/v1/chat/completions"
        body = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_new_tokens,
            "temperature": temperature,
        }

    t0 = time.time()
    resp = requests.post(url, headers=headers, json=body, timeout=600)
    elapsed = time.time() - t0
    resp.raise_for_status()
    data = resp.json()

    if use_responses:
        # Responses API: extract text from output messages
        content = ""
        for item in data.get("output", []):
            if item.get("type") == "message":
                for block in item.get("content", []):
                    if block.get("type") == "output_text":
                        content += block.get("text", "")
        # Usage: input_tokens / output_tokens (different from chat API)
        usage = data.get("usage", {})
        prompt_tokens = usage.get("input_tokens", 0)
        completion_tokens = usage.get("output_tokens", 0)
        total = usage.get("total_tokens", prompt_tokens + completion_tokens)
    else:
        content = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})
        prompt_tokens = usage.get("prompt_tokens", 0)
        completion_tokens = usage.get("completion_tokens", 0)
        total = usage.get("total_tokens", prompt_tokens + completion_tokens)

    with _lock:
        _usage["total_prompt_tokens"] += prompt_tokens
        _usage["total_completion_tokens"] += completion_tokens
        _usage["total_tokens"] += total
        _usage["total_calls"] += 1
        _usage["calls"].append({
            "call_number": _usage["total_calls"],
            "model": model,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total,
            "elapsed_seconds": round(elapsed, 1),
            "temperature": temperature if not use_responses else None,
            "max_tokens": max_new_tokens,
            "prompt_length_chars": len(prompt),
            "response_length_chars": len(content),
        })
        _save_usage()

    return content
'''
    path = UVMM_DST / "llm_api.py"
    path.write_text(content)
    print(f"  Written: llm_api.py")


# ── Step 3: Patch get_request() in all 22 files ─────────────────────────


def _remove_get_request_block(text: str) -> str:
    """Remove the inline get_request() function definition from source text.

    Handles both top-level defs and the one inside auto_scb.py (line ~205).
    """
    lines = text.split("\n")
    result: list[str] = []
    skip = False
    func_indent = -1

    for line in lines:
        stripped = line.lstrip()

        # Remove os.environ["OPENAI_API_BASE"] / ["OPENAI_API_KEY"]
        if re.match(r'^os\.environ\["OPENAI_API_(BASE|KEY)"\]', stripped):
            continue

        # Remove model = "deepseek-..." line
        if re.match(r'^model\s*=\s*"deepseek', stripped):
            continue

        # Detect start of get_request function
        if stripped.startswith("def get_request("):
            skip = True
            func_indent = len(line) - len(stripped)
            continue

        # While skipping, check if we've left the function body
        if skip:
            if stripped == "" or stripped.startswith("#"):
                # Blank or comment lines inside function — skip
                result.append("")  # preserve blank line
                continue
            current_indent = len(line) - len(stripped)
            if current_indent > func_indent:
                # Still inside function body
                continue
            else:
                # Left the function
                skip = False

        result.append(line)

    return "\n".join(result)


def _add_llm_api_import(text: str, rel_path: str) -> str:
    """Add 'from llm_api import get_request' with correct sys.path."""
    depth = len(Path(rel_path).parts) - 1
    rel = "/".join([".."] * depth) if depth > 0 else "."

    import_block = (
        f'import sys as _sys, os as _os\n'
        f'_sys.path.insert(0, _os.path.join(_os.path.dirname('
        f'_os.path.abspath(__file__)), "{rel}"))\n'
        f'from llm_api import get_request  # patched by setup_uvm2.py\n'
    )

    lines = text.split("\n")
    # Find last top-level import line
    insert_idx = 0
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("import ") or stripped.startswith("from "):
            insert_idx = i + 1

    lines.insert(insert_idx, import_block)
    return "\n".join(lines)


def patch_get_request_files() -> None:
    """Replace inline get_request() in all auto_*.py files with import."""
    for rel_path in GET_REQUEST_FILES:
        fpath = UVMM_DST / rel_path
        if not fpath.exists():
            print(f"  WARNING: {rel_path} not found, skipping")
            continue

        text = fpath.read_text()
        text = _remove_get_request_block(text)
        text = _add_llm_api_import(text, rel_path)
        fpath.write_text(text)

    print(f"  Patched {len(GET_REQUEST_FILES)} files → import from llm_api")


# ── Step 4: Patch auto_top.py — clock patterns + remove Verdi ───────────


def patch_auto_top() -> None:
    """Extend clock/reset patterns for Wishbone and remove $fsdbDump."""
    fpath = UVMM_DST / "auto_top" / "auto_top.py"
    text = fpath.read_text()

    # Extend clock patterns to match wb_clk_i etc.
    text = text.replace(
        'CLOCK_PATTERNS = [r"clk", r"clk_[\\w]+", r"clock", r"CLK"]',
        'CLOCK_PATTERNS = [r"clk", r"clk_[\\w]+", r"clock", r"CLK", r"wb_clk_[\\w]+"]',
    )
    text = text.replace(
        'RESET_PATTERNS = [r"rst", r"rst_n", r"reset", r"reset_n", r"rst_[\\w]+"]',
        'RESET_PATTERNS = [r"rst", r"rst_n", r"reset", r"reset_n", r"rst_[\\w]+", r"wb_rst_[\\w]+"]',
    )

    # Remove Verdi waveform recording block from Top template
    text = text.replace(
        """    // Waveform recording
    initial begin
        $fsdbDumpfile("sim.fsdb");
        $fsdbDumpvars();
    end""",
        "    // Waveform recording removed (Verdi not available)",
    )

    fpath.write_text(text)
    print("  Patched: auto_top/auto_top.py (clock patterns + remove Verdi)")


def patch_auto_interface() -> None:
    """Extend clock patterns in auto_interface.py for Wishbone naming."""
    fpath = UVMM_DST / "auto_interface" / "auto_interface.py"
    text = fpath.read_text()

    text = text.replace(
        'CLOCK_PATTERNS = [r"clk", r"clk_[\\w]+", r"clock", r"CLK"]',
        'CLOCK_PATTERNS = [r"clk", r"clk_[\\w]+", r"clock", r"CLK", r"wb_clk_[\\w]+"]',
    )

    fpath.write_text(text)
    print("  Patched: auto_interface/auto_interface.py (clock patterns)")


# ── Step 5: Patch generate_filelist.py — multi-file RTL ─────────────────


def patch_generate_filelist() -> None:
    """Replace hardcoded single-file RTL with dynamic ../rtl/*.v scan."""
    fpath = UVMM_DST / "auto_top" / "generate_filelist.py"
    text = fpath.read_text()

    # Replace the hardcoded template that references only {module_name}.v
    old_rtl_line = "../rtl/{module_name}.v"
    # We'll replace the entire template with a dynamic version
    new_content = '''\
import json
import os
import glob


def _get_rtl_files(module_name):
    """List all .v files in ../rtl/ relative to the sim directory."""
    # Resolve relative to where the filelist will be used (module/{name}/sim/)
    rtl_dir = os.path.join("./module", module_name, "rtl")
    if os.path.isdir(rtl_dir):
        files = sorted(glob.glob(os.path.join(rtl_dir, "*.v")))
        # Convert to relative paths from sim/ directory: ../rtl/xxx.v
        return ["../rtl/" + os.path.basename(f) for f in files]
    return [f"../rtl/{module_name}.v"]


def generate_filelist(module_name, filelist_description):
    rtl_files = _get_rtl_files(module_name)
    rtl_lines = "\\n".join(rtl_files)

    # Also add +incdir+ for RTL directory (for `include resolution)
    incdir = "+incdir+../rtl"

    content = f"""+incdir+$UVM_HOME/src
$UVM_HOME/src/uvm_pkg.sv
{incdir}
{rtl_lines}
../testbench/{module_name}_if.sv
../testbench/{module_name}_seq_item.sv
../testbench/{module_name}_reference_model.sv
../testbench/{module_name}_subscriber.sv
../testbench/{module_name}_seq.sv
../testbench/{module_name}_sequencer.sv
../testbench/{module_name}_driver.sv
../testbench/{module_name}_monitor.sv
../testbench/{module_name}_agent.sv
../testbench/{module_name}_scoreboard.sv
../testbench/{module_name}_env.sv
../testbench/{module_name}_test.sv
../testbench/{module_name}_Top.sv
"""

    file_name = f"{module_name}_list.f"
    file_path = os.path.join("./auto_top", file_name)
    with open(file_path, "w") as file:
        file.write(content)
    print(f"Generated filelist: {file_path}")


def main():
    with open("./module_info.json", "r") as file:
        data = json.load(file)
    module_name = data["modules"][0]["moduleName"]
    generate_filelist(module_name, f"This is a description of {module_name}_list.")


if __name__ == "__main__":
    main()
'''
    fpath.write_text(new_content)
    print("  Patched: auto_top/generate_filelist.py (multi-file RTL)")


# ── Step 6: Fix broken script references ─────────────────────────────────


def fix_broken_references() -> None:
    """Create symlinks for gpt4o_*_old.py → actual files + fix python path."""
    # auto_code_coverage.sh calls gpt4o_*_old.py but they don't exist
    symlinks = {
        "auto_add_seq/code/line/gpt4o_add_line_code_seq_old.py":
            "add_line_code_seq.py",
        "auto_add_seq/code/cond/gpt4o_add_cond_code_seq_old.py":
            "add_cond_code_seq.py",
        "auto_add_seq/code/branch/gpt4o_add_branch_code_seq_old.py":
            "add_branch_code_seq.py",
        "auto_add_seq/code/fsm/gpt4o_add_fsm_code_seq_old.py":
            "add_fsm_code_seq.py",
        "auto_add_seq/code/toggle/gpt4o_add_toggle_code_seq_old.py":
            "add_toggle_code_seq.py",
        "auto_add_seq/function/gpt4o_add_func_seq_old.py":
            "add_func_seq.py",
    }
    count = 0
    for link_rel, target_name in symlinks.items():
        link_path = UVMM_DST / link_rel
        if not link_path.exists():
            link_path.symlink_to(target_name)
            count += 1

    # increase_seq.sh calls auto_add_test_old.py but only auto_add_test.py exists
    old_test = UVMM_DST / "auto_test" / "auto_add_test_old.py"
    if not old_test.exists():
        actual = UVMM_DST / "auto_test" / "auto_add_test.py"
        if actual.exists():
            old_test.symlink_to("auto_add_test.py")
            count += 1

    print(f"  Created {count} symlinks for broken references")

    # Fix hardcoded python path in auto_function_coverage.sh
    fcov = UVMM_DST / "auto_coverage" / "auto_function_coverage.sh"
    if fcov.exists():
        text = fcov.read_text()
        text = text.replace(
            "/Soft/anaconda3_2024/bin/python3.11",
            "python3",
        )
        fcov.write_text(text)
        print("  Fixed: auto_coverage/auto_function_coverage.sh (python path)")

    # Fix auto_code_coverage.sh: fsm script path is wrong
    # (calls ./auto_add_seq/code/gpt4o_add_fsm_code_seq_old.py but should be
    #  ./auto_add_seq/code/fsm/gpt4o_add_fsm_code_seq_old.py)
    acov = UVMM_DST / "auto_coverage" / "auto_code_coverage.sh"
    if acov.exists():
        text = acov.read_text()
        text = text.replace(
            "./auto_add_seq/code/gpt4o_add_fsm_code_seq_old.py",
            "./auto_add_seq/code/fsm/gpt4o_add_fsm_code_seq_old.py",
        )
        acov.write_text(text)
        print("  Fixed: auto_coverage/auto_code_coverage.sh (fsm script path)")


# ── Step 7: Set up per-design directories ────────────────────────────────


def _get_rtl_files(design_key: str) -> list[Path]:
    """List all .v files in hdl/{design}/rtl/."""
    rtl_dir = HDL_DIR / design_key / "rtl"
    if not rtl_dir.is_dir():
        return []
    return sorted(rtl_dir.glob("*.v"))


def _gen_reference_model_sv(module_name: str) -> str:
    """Generate a minimal reference model SV file.

    UVM² requires {module}_reference_model.sv in testbench/ as input to
    auto_scb.py. We provide a simple pass-through reference model with
    analysis ports so auto_scb.py generates a type-2 (dual-port) scoreboard.
    The LLM then fills in the comparison logic.
    """
    return f"""\
`ifndef {module_name.upper()}_REF_MODEL_SV
`define {module_name.upper()}_REF_MODEL_SV

class {module_name}_ref_model extends uvm_component;
    `uvm_component_utils({module_name}_ref_model)

    // Analysis ports
    uvm_analysis_imp #({module_name}_seq_item, {module_name}_ref_model) input_imp;
    uvm_analysis_port #({module_name}_seq_item) output_ap;

    function new(string name, uvm_component parent);
        super.new(name, parent);
        input_imp = new("input_imp", this);
        output_ap = new("output_ap", this);
    endfunction

    // Pass-through: forward input transaction as expected output.
    // The LLM-generated scoreboard will fill in actual comparison logic.
    function void write({module_name}_seq_item seq_item);
        {module_name}_seq_item out_tr = new();
        out_tr.copy(seq_item);
        output_ap.write(out_tr);
    endfunction
endclass

`endif // {module_name.upper()}_REF_MODEL_SV
"""


def _gen_subscriber_sv(module_name: str) -> str:
    """Generate a minimal subscriber (functional coverage collector).

    This satisfies the filelist requirement. Code coverage (which is what
    UVM² measures) is independent of this subscriber.
    """
    return f"""\
class {module_name}_subscriber extends uvm_subscriber#({module_name}_seq_item);
    `uvm_component_utils({module_name}_subscriber)

    int txn_count = 0;

    function new(string name="{module_name}_subscriber", uvm_component parent=null);
        super.new(name, parent);
    endfunction

    function void write({module_name}_seq_item t);
        txn_count++;
    endfunction

    function void report_phase(uvm_phase phase);
        `uvm_info("{module_name}_subscriber",
            $sformatf("Total transactions observed: %0d", txn_count), UVM_NONE)
    endfunction
endclass
"""


def _gen_brun_vcs(module_name: str, has_c_model: bool) -> str:
    """Generate brun_vcs.sh for a design."""
    gcc_block = ""
    vcs_c_model = ""
    if has_c_model:
        gcc_block = f"""\
# Compile C reference model
gcc -c -o c_model.o ../testbench/c_model.c -I$UVM_HOME/src/dpi
if [ $? -ne 0 ]; then
    echo "WARNING: c_model.c compilation failed, continuing without DPI-C"
fi
"""
        vcs_c_model = "c_model.o"

    return f"""\
#!/bin/bash
test_name="{module_name}_test"
top_mod="{module_name}_Top"

seed=$RANDOM

# Compile
vlogan -full64 -sverilog -timescale=1ns/1ps -f ../testbench/{module_name}_list.f \\
    -ntb_opts uvm +incdir+$UVM_HOME/src -assert svaext \\
    +verilog2001ext+.v -l compile.log
if [ $? -ne 0 ]; then
    exit -1
fi

{gcc_block}\
# Elaborate
vcs -full64 -debug_acc+all -timescale=1ns/1ps $top_mod -o simv \\
    $UVM_HOME/src/dpi/uvm_dpi.cc {vcs_c_model} -CFLAGS -DVCS \\
    -cm line+cond+fsm+tgl+branch -cm_dir coverage/cov.vdb \\
    -l elaborate.log
if [ $? -ne 0 ]; then
    exit -1
fi

# Simulate
./simv +UVM_TESTNAME=$test_name +UVM_VERBOSITY=UVM_HIGH \\
    +ntb_random_seed=$seed -l simv.log \\
    -cm line+cond+fsm+tgl+branch
if [ $? -ne 0 ]; then
    exit -1
fi
"""


def _gen_makefile(module_name: str) -> str:
    return f"""\
SCRIPT=brun_vcs.sh

all: run

run:
\tbash $(SCRIPT)

clean:
\trm -rf AN.DB c_model.o csrc simv simv.daidir test.vcd simv.log \\
\t  ucli.key vc_hdrs.h DVEfiles simv.vdb vcs_output_files coverage \\
\t  cm.log compile.log elaborate.log

.PHONY: all run clean
"""


def setup_designs() -> None:
    """Create module/{design}/ dirs with RTL, testbench stubs, and sim scripts."""
    module_dir = UVMM_DST / "module"
    module_dir.mkdir(exist_ok=True)

    for design_key, (module_name, top_module, clk, rst, rst_level) in DESIGNS.items():
        print(f"  Setting up: {design_key} ({module_name})")
        base = module_dir / module_name

        # rtl/ — symlinks to actual HDL files
        rtl_dir = base / "rtl"
        rtl_dir.mkdir(parents=True, exist_ok=True)
        rtl_files = _get_rtl_files(design_key)
        for f in rtl_files:
            link = rtl_dir / f.name
            if not link.exists():
                link.symlink_to(f.resolve())

        # Copy spec
        spec_src = HDL_DIR / design_key / "spec" / "spec.md"
        spec_dst = rtl_dir / f"{module_name}_spec.md"
        if spec_src.exists() and not spec_dst.exists():
            shutil.copy2(spec_src, spec_dst)

        # testbench/ — reference model + subscriber stubs
        tb_dir = base / "testbench"
        tb_dir.mkdir(parents=True, exist_ok=True)

        ref_model_sv = tb_dir / f"{module_name}_reference_model.sv"
        if not ref_model_sv.exists():
            ref_model_sv.write_text(_gen_reference_model_sv(module_name))

        subscriber_sv = tb_dir / f"{module_name}_subscriber.sv"
        if not subscriber_sv.exists():
            subscriber_sv.write_text(_gen_subscriber_sv(module_name))

        # Copy C reference model if available
        c_model_src = HDL_DIR / design_key / "ref" / f"{design_key}_ref.c"
        # Try alternate names
        if not c_model_src.exists():
            for alt in ["ref.c", f"{module_name}_ref.c"]:
                alt_path = HDL_DIR / design_key / "ref" / alt
                if alt_path.exists():
                    c_model_src = alt_path
                    break

        has_c_model = False
        if c_model_src.exists():
            shutil.copy2(c_model_src, tb_dir / "c_model.c")
            has_c_model = True

        # sim/ — VCS build scripts
        sim_dir = base / "sim"
        sim_dir.mkdir(parents=True, exist_ok=True)

        (sim_dir / "brun_vcs.sh").write_text(_gen_brun_vcs(module_name, has_c_model))
        (sim_dir / "makefile").write_text(_gen_makefile(module_name))

    print(f"  Set up {len(DESIGNS)} designs")


# ── Step 8: Generate module_info.json template ──────────────────────────


def gen_module_info(design_key: str) -> dict:
    """Generate module_info.json content for a single design."""
    module_name, top_module, clk, rst, rst_level = DESIGNS[design_key]
    return {
        "modules": [{
            "moduleName": module_name,
            "topModule": top_module,
            "reset_level": rst_level,
            "paths": {
                "dut": f"./module/{module_name}/rtl/{module_name}.v",
                "spec": f"./module/{module_name}/rtl/{module_name}_spec.md",
                "uvm_testbench": f"./module/{module_name}/testbench",
                "sim": f"./module/{module_name}/sim",
            },
        }],
    }


def write_all_module_infos() -> None:
    """Write per-design module_info JSON files and a default one."""
    cfg_dir = UVMM_DST / "configs"
    cfg_dir.mkdir(exist_ok=True)
    for design_key in DESIGNS:
        info = gen_module_info(design_key)
        path = cfg_dir / f"module_info_{design_key}.json"
        path.write_text(json.dumps(info, indent=2))

    # Write default (first design) as module_info.json
    first = next(iter(DESIGNS))
    default = gen_module_info(first)
    (UVMM_DST / "module_info.json").write_text(json.dumps(default, indent=2))
    print(f"  Written {len(DESIGNS)} module_info configs + default")


# ── Step 9: Create logs directory ────────────────────────────────────────


def create_logs_dir() -> None:
    (UVMM_DST / "logs").mkdir(exist_ok=True)
    print("  Created logs/ directory")


# ── Main ─────────────────────────────────────────────────────────────────


def main() -> None:
    if not UVMM_SRC.exists():
        print(f"ERROR: UVM² source not found at {UVMM_SRC}", file=sys.stderr)
        print("Clone it first: git clone <uvmm-repo> /tmp/uvmm-machine")
        sys.exit(1)

    print("=" * 60)
    print("Setting up UVM² baseline for 9 HAVEN benchmark designs")
    print("=" * 60)

    print("\n[1/9] Copying UVM² codebase...")
    copy_uvmm()

    print("\n[2/9] Writing llm_api.py (OpenAI wrapper)...")
    write_llm_api()

    print("\n[3/9] Patching get_request() in 22 Python files...")
    patch_get_request_files()

    print("\n[4/9] Patching auto_top.py (clock patterns + remove Verdi)...")
    patch_auto_top()

    print("\n[5/9] Patching auto_interface.py (clock patterns)...")
    patch_auto_interface()

    print("\n[6/9] Patching generate_filelist.py (multi-file RTL)...")
    patch_generate_filelist()

    print("\n[7/9] Fixing broken script references + permissions...")
    fix_broken_references()
    # Ensure all .sh files are executable
    import subprocess
    subprocess.run(
        ["find", str(UVMM_DST), "-name", "*.sh", "-type", "f", "-exec",
         "chmod", "+x", "{}", ";"],
        check=False,
    )

    print("\n[8/9] Setting up per-design directories...")
    setup_designs()

    print("\n[9/9] Writing module_info configs...")
    write_all_module_infos()
    create_logs_dir()

    print("\n" + "=" * 60)
    print("Setup complete!")
    print(f"UVM² baseline ready at: {UVMM_DST}")
    print(f"\nNext: run 'bash scripts/run_uvm2.sh' to execute UVM² on all designs")
    print("=" * 60)


if __name__ == "__main__":
    main()
