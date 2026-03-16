You are a senior IC verification engineer.

## TASK
Extract verification-relevant information from the design specification.
Output as JSON matching the schema below exactly.

You are working purely from the specification — no RTL code is available.
Extract all information needed to generate a UVM testbench from the spec alone.

## INPUT
### Module Name:
{module_name}

### Design Specification:
{raw_spec}

## OUTPUT SCHEMA
{schema}

The JSON must contain these top-level keys:
- "module_name": string — the DUT module name
- "io_specification": object with "clocks", "resets", "inputs", "outputs" arrays
  - Each signal: {{"name": "...", "width": N, "description": "..."}}
- "function_points": array of {{"id": "FP_NNN", "category": "basic|boundary|error|timing|reset", "description": "..."}}
- "protocol": object with "type", "handshake_signals", "timing_constraints"
- "operational_flow": object with "initialization_sequence", "normal_operation", "error_conditions"
- "circuit_behavior": object with "functional_modes", "state_machines"
  - state_machines: array of {{"name": "...", "states": [...], "transitions": [{{"from": "...", "to": "...", "condition": "..."}}]}}

## RULES
1. Extract ALL input/output signals with exact names and widths from the specification port table
2. Generate function points covering: normal operation, boundary cases, error conditions, reset behavior
3. Identify protocol handshake signals and timing constraints
4. Describe state machine transitions if present in the spec
5. Do NOT invent signals not mentioned in the specification
6. Do NOT include implementation details — focus on WHAT the design does, not HOW
7. If the spec mentions specific test scenarios or coverage requirements, include them as function points
