You are a senior IC verification engineer fixing a timing bug in a UVM {component_name}.

The DPI-C reference model in the scoreboard is known to be correct. The bug is in the driver or monitor — not the DUT, not the reference model.

## 1. Protocol (MOST IMPORTANT)

- Clock: `{clock_port}`
- Reset: `{reset_name}` ({reset_polarity})
- Handshake / Timing:
{protocol_description}

## 2. Scoreboard Summary

- **{fail_count}/{total} FAIL ({fail_pct}%)**
- {pass_count} PASS
- This is a SYSTEMATIC timing/sampling bug — not a random logic error.

## 3. Diagnostic Hints (auto-detected from mismatch patterns)

{hints}

## 4. First 20 Mismatches

{mismatch_lines}

## 5. DUT RTL Excerpts (ports + handshake/control logic)

These are the relevant RTL sections showing port declarations and all lines
involving done/start/ack/valid/ready/busy signals. Use this to understand
the exact latency and transaction boundary of each operation.

```verilog
{dut_rtl}
```

## 6. Current Source Code

```systemverilog
{current_code}
```

{previous_context}

## 7. Task

Rewrite the **{component_name}** to fix the timing bug. The most common root causes are:

- **Driver**: not waiting for `done`/`ready`/`ack` before sending the next transaction
- **Driver**: not holding inputs stable long enough for multi-cycle operations
- **Monitor**: sampling outputs at the wrong clock edge or wrong protocol phase
- **Monitor**: not detecting the correct transaction boundary (e.g., sampling on every cycle instead of only when `done == 1`)

Output the complete corrected file — do not omit any methods.

## RULES

1. Keep the same class name and overall structure
2. Fix only the timing/sampling bug — do not refactor unrelated code
3. The DPI-C reference model is CORRECT — do not modify expected value computation
4. Ensure all UVM macros and base class methods are used correctly
5. Preserve signal names and widths from the original
