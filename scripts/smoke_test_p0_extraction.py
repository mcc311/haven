#!/usr/bin/env python3
"""Smoke test: Can Phase 0 LLM extract haven.json info from spec + RTL?

For each design that has a haven.json with non-ref_model overrides,
ask the planning LLM to extract the same info from spec + RTL,
then compare against the hand-written ground truth.

Usage:
    uv run python scripts/smoke_test_p0_extraction.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from haven.utils.llm_client import LLMClient

DESIGNS_DIR = Path(__file__).resolve().parent.parent / "hdl"

# Designs with non-ref_model overrides that we want to test
DESIGNS_TO_TEST = {
    "sdram": {
        "has": ["module_name", "clock", "static_signals", "extra_resets", "bfm_overrides"],
    },
    "can": {
        "has": ["clock"],
    },
    "ue_spi": {
        "has": ["clock", "reset"],
    },
    "ue_timer": {
        "has": ["clock", "reset"],
    },
    "ue_uart": {
        "has": ["clock", "reset", "bfm_configs"],
    },
    "ue_gpio": {
        "has": ["clock", "reset", "bfm_configs"],
    },
}

PROMPT_TEMPLATE = """\
You are a hardware verification engineer setting up a UVM testbench.
Given the specification and RTL port list below, extract the following
information as JSON.

## What to extract

1. **clock**: The primary clock port name (e.g. "clk", "clk_i", "wb_clk_i").
   Look at `always @(posedge ...)` patterns in RTL for the most-used clock.

2. **reset**: The primary reset port name and whether it is active-high or active-low.
   Look at `if (rst)` vs `if (!rst_n)` in RTL.

3. **static_signals**: Input ports that are configuration/parameter ports which
   must be tied to constant values for the DUT to function. These are typically:
   - Enable signals (e.g. cfg_sdr_en)
   - Width/mode selectors
   - Timing parameters
   - Any input port that is NOT part of the bus protocol and NOT a clock/reset
   For each, provide a reasonable default value based on the spec description.
   Use Verilog literal format (e.g. "1'b1", "2'b01", "4'd5").
   If there are no static signals, return an empty object.

4. **extra_resets**: Secondary reset signals (different clock domain resets).
   For each, provide signal name, active level ("high" or "low"), and
   suggested delay in ns. If none, return an empty list.

5. **bfm_configs**: Bus Functional Model configurations for peripheral interfaces
   (NOT the main bus interface). For example:
   - UART: tx/rx serial lines → uart_serial BFM
   - SPI: sclk/mosi/miso/ss_n → spi_slave BFM
   - I2C: scl/sda → i2c_slave BFM
   - GPIO: gpio_in/gpio_out/gpio_oe → gpio BFM
   - SDRAM: sdr_* signals → sdram_model BFM
   For each BFM, provide: protocol name, signal mapping (logical→RTL port name),
   and any relevant params (baudrate, width, clock_domain, etc).
   If there are no peripheral interfaces (pure bus device), return an empty list.

## Specification

{spec_text}

## RTL Port List

{rtl_ports}

## Output Format

Return a JSON object with exactly these keys:
```json
{{
  "clock": {{"port": "<clock_port_name>"}},
  "reset": {{"name": "<reset_port_name>", "level": "high"|"low"}},
  "static_signals": {{"<signal_name>": "<verilog_value>", ...}},
  "extra_resets": [{{"signal": "<name>", "level": "high"|"low", "delay_ns": <int>}}],
  "bfm_configs": [{{
    "protocol": "<protocol_name>",
    "signals": {{"<logical>": "<rtl_port_name>", ...}},
    "params": {{...}}
  }}]
}}
```
"""


def extract_rtl_ports(design_dir: Path) -> str:
    """Extract port declarations from RTL files."""
    rtl_dir = design_dir / "rtl"
    ports_text = []
    for f in sorted(rtl_dir.glob("*.v")):
        content = f.read_text(errors="replace")
        # Find module declarations with ports
        # Just include the first 150 lines of each file (port section)
        lines = content.splitlines()[:150]
        ports_text.append(f"// === {f.name} ===\n" + "\n".join(lines))
    return "\n\n".join(ports_text)


def load_ground_truth(design_dir: Path) -> dict:
    """Load haven.json and strip ref_model."""
    hj = design_dir / "haven.json"
    if not hj.exists():
        return {}
    data = json.loads(hj.read_text())
    data.pop("ref_model", None)
    return data


def compare(design: str, extracted: dict, ground_truth: dict) -> list[str]:
    """Compare extracted vs ground truth, return list of match/mismatch lines."""
    results = []

    # Clock
    gt_clock = ground_truth.get("clock", {}).get("port", "")
    ex_clock = extracted.get("clock", {}).get("port", "")
    match = "✓" if ex_clock == gt_clock else "✗"
    results.append(f"  clock:    {match}  extracted={ex_clock:<15} expected={gt_clock}")

    # Reset
    gt_reset = ground_truth.get("reset", {})
    ex_reset = extracted.get("reset", {})
    if gt_reset:
        name_match = ex_reset.get("name") == gt_reset.get("name")
        level_match = ex_reset.get("level") == gt_reset.get("level")
        match = "✓" if (name_match and level_match) else "✗"
        results.append(
            f"  reset:    {match}  extracted={ex_reset.get('name','')}({ex_reset.get('level','')}) "
            f"expected={gt_reset.get('name','')}({gt_reset.get('level','')})"
        )

    # Static signals
    gt_static = ground_truth.get("static_signals", {})
    ex_static = extracted.get("static_signals", {})
    if gt_static:
        gt_keys = set(gt_static.keys())
        ex_keys = set(ex_static.keys())
        found = gt_keys & ex_keys
        missed = gt_keys - ex_keys
        extra = ex_keys - gt_keys
        results.append(f"  static:   found {len(found)}/{len(gt_keys)} signals")
        if missed:
            results.append(f"            missed: {sorted(missed)}")
        if extra:
            results.append(f"            extra:  {sorted(extra)}")
        # Check values for found signals
        val_match = sum(1 for k in found if _norm_verilog(ex_static[k]) == _norm_verilog(gt_static[k]))
        if found:
            results.append(f"            values correct: {val_match}/{len(found)}")
            for k in sorted(found):
                vm = "✓" if _norm_verilog(ex_static[k]) == _norm_verilog(gt_static[k]) else "✗"
                results.append(f"              {vm} {k}: extracted={ex_static[k]}  expected={gt_static[k]}")

    # Extra resets
    gt_extra = ground_truth.get("extra_resets", [])
    ex_extra = extracted.get("extra_resets", [])
    if gt_extra:
        gt_names = {r["signal"] for r in gt_extra}
        ex_names = {r.get("signal", "") for r in ex_extra}
        match = "✓" if gt_names <= ex_names else "✗"
        results.append(f"  extra_rst:{match}  extracted={sorted(ex_names)}  expected={sorted(gt_names)}")

    # BFM configs
    gt_bfm = ground_truth.get("bfm_configs", [])
    ex_bfm = extracted.get("bfm_configs", [])
    gt_bfm_overrides = ground_truth.get("bfm_overrides", {})
    if gt_bfm:
        for gb in gt_bfm:
            proto = gb["protocol"]
            matching = [b for b in ex_bfm if b.get("protocol") == proto]
            if matching:
                eb = matching[0]
                # Compare signals
                gt_sigs = gb.get("signals", {})
                ex_sigs = eb.get("signals", {})
                sig_match = sum(1 for k, v in gt_sigs.items() if ex_sigs.get(k) == v)
                match = "✓" if sig_match == len(gt_sigs) else "~"
                results.append(f"  bfm({proto}): {match}  signals {sig_match}/{len(gt_sigs)}")
                for k in gt_sigs:
                    sm = "✓" if ex_sigs.get(k) == gt_sigs[k] else "✗"
                    results.append(f"              {sm} {k}: extracted={ex_sigs.get(k, 'MISSING')}  expected={gt_sigs[k]}")
            else:
                results.append(f"  bfm({proto}): ✗  NOT FOUND in extraction")

    if gt_bfm_overrides:
        for bfm_name, override in gt_bfm_overrides.items():
            gt_sigs = override.get("signals", {})
            # Look for matching BFM in extracted
            matching = [b for b in ex_bfm if b.get("protocol") == bfm_name]
            if matching:
                eb = matching[0]
                ex_sigs = eb.get("signals", {})
                sig_match = sum(1 for k, v in gt_sigs.items() if ex_sigs.get(k) == v)
                match = "✓" if sig_match == len(gt_sigs) else "~"
                results.append(f"  bfm_override({bfm_name}): {match}  signals {sig_match}/{len(gt_sigs)}")
                for k in gt_sigs:
                    sm = "✓" if ex_sigs.get(k) == gt_sigs[k] else "✗"
                    results.append(f"              {sm} {k}: extracted={ex_sigs.get(k, 'MISSING')}  expected={gt_sigs[k]}")
            else:
                results.append(f"  bfm_override({bfm_name}): ✗  NOT FOUND")

    return results


def _norm_verilog(val: str) -> str:
    """Normalize Verilog literal for comparison (strip underscores, case)."""
    s = str(val).strip().replace("_", "").lower()
    # Extract numeric value
    m = re.match(r"(\d+)'([hbdo])([0-9a-f]+)", s)
    if m:
        base = {"h": 16, "b": 2, "d": 10, "o": 8}[m.group(2)]
        return str(int(m.group(3), base))
    try:
        return str(int(s, 0))
    except ValueError:
        return s


def main():
    llm = LLMClient.for_planning()
    print("=" * 70)
    print("Phase 0 Extraction Smoke Test")
    print(f"Model: {llm.model_name}")
    print("=" * 70)

    for design, info in DESIGNS_TO_TEST.items():
        design_dir = DESIGNS_DIR / design
        if not design_dir.exists():
            print(f"\n[SKIP] {design} — directory not found")
            continue

        print(f"\n{'=' * 50}")
        print(f"Design: {design}")
        print(f"Testing: {info['has']}")
        print("-" * 50)

        # Load inputs
        spec_path = design_dir / "spec" / "spec.md"
        if not spec_path.exists():
            print(f"  [SKIP] No spec.md found")
            continue

        spec_text = spec_path.read_text()
        # Truncate spec if very long
        if len(spec_text) > 12000:
            spec_text = spec_text[:12000] + "\n\n[... truncated ...]"

        rtl_ports = extract_rtl_ports(design_dir)
        # Truncate RTL if very long
        if len(rtl_ports) > 8000:
            rtl_ports = rtl_ports[:8000] + "\n\n[... truncated ...]"

        # Build prompt
        prompt = PROMPT_TEMPLATE.format(spec_text=spec_text, rtl_ports=rtl_ports)

        # Call LLM
        print(f"  Calling LLM ({len(prompt)} chars)...")
        try:
            result = llm.call(prompt, response_format="json")
        except Exception as e:
            print(f"  [ERROR] LLM call failed: {e}")
            continue

        if not isinstance(result, dict):
            print(f"  [ERROR] LLM returned non-dict: {type(result)}")
            continue

        # Pretty print extraction
        print(f"  LLM extracted:")
        print(f"    {json.dumps(result, indent=2)[:1000]}")

        # Compare
        ground_truth = load_ground_truth(design_dir)
        if not ground_truth:
            print(f"  [SKIP] No ground truth (haven.json has only ref_model)")
            continue

        print(f"\n  Comparison:")
        lines = compare(design, result, ground_truth)
        for line in lines:
            print(line)

    print(f"\n{'=' * 70}")
    print("Done.")


if __name__ == "__main__":
    main()
