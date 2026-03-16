# Generate Bayesian Optimization Constraint Template

You are an expert verification engineer optimizing coverage for a DUT using
Bayesian Optimization (BO). Your task is to create a **plusargs-driven
constraint block** for the UVM `seq_item` class that lets BO tune stimulus
distribution weights at runtime — without recompiling.

## DUT Information

```
{dut_summary}
```

## seq_item rand Fields

```systemverilog
{rand_fields}
```

## Coverage Gaps (distribution-type)

These are the uncovered toggle / condition / distribution bins that BO should
target:

```
{distribution_gaps}
```

## Previous BO Iterations

{bo_history}

If previous iterations exist, analyze what worked and what didn't:
- If a param's best weight was stuck at 1 (minimum), the targeted gap may not
  be reachable via distribution alone — **drop that param** and target something else.
- If accumulated coverage already covers certain gaps, **shift focus** to the
  remaining uncovered items.
- If the same params appeared before, try different target values or fields.

## Instructions

1. **Identify the rand fields** in `seq_item` that directly influence the
   uncovered gaps listed above. Only constrain fields that are declared as
   `rand`.

2. For each important value or range that needs higher probability, create a
   **weight parameter** (W0, W1, ..., up to W7 — maximum **8** params).
   Each weight controls one `dist` entry.

3. Generate three code blocks:

   ### `declarations`
   Static weight variables with defaults of 1, plus a one-shot load flag:
   ```systemverilog
   static int w0=1, w1=1, w2=1;
   static bit _bo_loaded = 0;
   ```

   ### `plusargs_init`
   Code to be placed inside `function new()` — reads plusargs once:
   ```systemverilog
   if (!_bo_loaded) begin
     void'($value$plusargs("W0=%d", w0));
     void'($value$plusargs("W1=%d", w1));
     void'($value$plusargs("W2=%d", w2));
     _bo_loaded = 1;
   end
   ```

   ### `constraint_code`
   A single constraint named `bo_coverage_targets` using `dist` with
   **exclusion-based ranges**. Weight variables go on specific target values;
   all other values get weight 1 via non-overlapping ranges:
   ```systemverilog
   constraint bo_coverage_targets {{
     op dist {{4'd8 := w0, 4'd9 := w1, [0:7] := 1, [10:15] := 1}};
     a dist  {{32'h0 := w2, [1:$] := 1}};
   }}
   ```

   **Critical `dist` rules:**
   - Ranges must **not overlap** with each other or with specific values.
   - Every possible value of the field must appear in exactly one entry.
   - Use `[start:end] := 1` for "background" ranges that fill gaps between
     target values.
   - Use `$` for the maximum value of the field's type.
   - Weight variables (w0, w1, ...) must use **lowercase** names matching the
     declarations.

4. For each weight parameter, provide:
   - `name`: "W0", "W1", etc. (uppercase — these are plusarg names)
   - `low`: 1 (minimum dist weight)
   - `high`: 100 (maximum dist weight)
   - `initial`: your engineering estimate (10-80) for a good starting weight
   - `description`: what coverage gap this targets

5. Keep `params` list ≤ 8 entries. Focus on the highest-impact gaps.

6. Provide `reasoning`: a brief explanation of your strategy.

## Output Format

Return a JSON object with fields: `declarations`, `plusargs_init`,
`constraint_code`, `params` (array of objects with name/low/high/initial/description),
and `reasoning`.
