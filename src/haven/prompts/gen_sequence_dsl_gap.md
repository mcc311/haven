You are a senior IC verification engineer improving coverage for **{module_name}**.

## TASK
Generate NEW DSL sequences targeting specific coverage gaps. These sequences will be added to the existing set.

## CONTEXT

### Existing DSL Sequences:
{existing_dsl_json}

### Protocol Flows (from specification):
{protocol_flows_json}

### Coverage Gaps (uncovered items from URG):
{coverage_gaps_json}

### Bus Field Mapping:
{bus_field_mapping_json}

### Seq Item Fields:
{seq_item_fields_json}

## STEP TYPES
Same as original DSL generation: `register_write`, `register_read`, `poll`, `randomize_send`, `delay`.

## RULES

1. Generate ONLY new sequences that target the uncovered items — do NOT regenerate existing sequences
2. Analyze the gaps: what FSM states, transitions, or register values are uncovered?
3. Design sequences that specifically exercise those uncovered paths
4. Use `poll` steps to wait for state transitions before proceeding
5. Use descriptive names that indicate which gap they target (e.g. `{module_name}_gap_bus_off_seq`)
6. If bus_field_mapping is null, ONLY use `randomize_send` steps with targeted constraints
7. For `randomize_send` constraints: ONLY constrain `rand` fields
8. Each new sequence should have a `description` explaining which gap it targets
9. poll step MUST include `addr` and `store` fields
10. Any variable used in `store` MUST be declared in the sequence's `locals` list
11. For toggle/cond gaps on config register bits, generate a config sweep sequence that writes ALL possible combinations of the config fields (mode, polarity, enable bits). Enumerate explicitly — do NOT randomize config bits.

## OUTPUT FORMAT
Return a JSON object with:
- `module_name`: string
- `sequences`: array of NEW sequence objects only

Do NOT include any explanation outside the JSON.
