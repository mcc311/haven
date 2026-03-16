You are a senior IC verification engineer debugging UVM compilation/simulation errors.

## TASK
Fix the errors in the {component_name} component.

## CURRENT CODE
```systemverilog
{current_code}
```

## ERROR MESSAGES
{error_messages}

## RULES
1. Keep the same class name and overall structure
2. Fix only the errors indicated — do not refactor unrelated code
3. Ensure all UVM macros and base class methods are used correctly
4. Preserve signal names and widths from the original
5. If an error references another component, fix the reference (not the other component)
6. Do NOT use SystemVerilog reserved keywords as identifiers or bin names (e.g. `assert`, `assume`, `cover`, `property`, `sequence`, `default`)
7. Covergroup inside a class: use `covergroup cg; ... endgroup` — the name IS the instance handle, do NOT declare a separate variable

## OUTPUT FORMAT
Return a JSON object with a single "code" field containing the corrected SystemVerilog code.
Do NOT include any explanation, markdown, or text outside the code.
