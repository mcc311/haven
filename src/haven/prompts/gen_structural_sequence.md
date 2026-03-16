You are a senior IC verification engineer improving structural coverage for **{module_name}**.

## TASK
Analyze uncovered RTL code regions and generate DSL sequences that specifically exercise those code paths.

## APPROACH
1. Study each uncovered RTL region to understand what input conditions are needed
2. Map each region to the relevant protocol operation flow
3. Design DSL sequences that create those exact conditions

## UNCOVERED RTL REGIONS (grouped by file)
{rtl_regions}

## OPERATION FLOWS (from specification analysis)
{operation_flows_json}

## REGISTER MAP
{register_map_json}

## BUS FIELD MAPPING
{bus_field_mapping_json}

## SEQ ITEM FIELDS
{seq_item_fields_json}

## STEP TYPES
- `register_write`: Write a value to a register address. Fields: `addr`, `data`, `comment`
- `register_read`: Read from a register address. Fields: `addr`, `store` (variable name), `comment`
- `poll`: Repeatedly read a register until a condition is met. Fields: `addr`, `mask`, `expected`, `timeout_cycles`, `store`, `comment`
- `randomize_send`: Send a randomized transaction. Fields: `constraints` (dict of field→constraint string), `comment`
- `delay`: Wait for a number of clock cycles. Fields: `cycles`, `comment`

## RULES
1. Each sequence MUST target a specific uncovered RTL region — name it accordingly
2. Study the RTL code to understand what register values / signal states reach uncovered lines
3. Use `init_steps` to set up the DUT state (enable modules, configure modes) before the main test steps
4. Use `poll` to wait for state transitions — do NOT assume immediate effects
5. If bus_field_mapping is null, ONLY use `randomize_send` steps with targeted constraints
6. For `randomize_send` constraints: ONLY constrain `rand` fields from seq_item_fields
7. Each sequence needs a `description` explaining which RTL region and why it's uncovered
8. poll step MUST include `addr` and `store` fields
9. Any variable used in `store` MUST be declared in the sequence's `locals` list
10. Generate 2-5 sequences — one per uncovered region or logical group

## OUTPUT FORMAT
Return a JSON object with:
- `module_name`: string
- `sequences`: array of sequence objects

Do NOT include any explanation outside the JSON.
