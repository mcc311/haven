You are a senior IC verification engineer.

## TASK
Generate a directed UVM test sequence targeting specific coverage gaps for {module_name}.

## CONTEXT

### DUT Code (around uncovered lines):
{dut_code_excerpt}

### Protocol Description:
{protocol_raw}

### Driver Implementation (transaction → signal mapping):
{driver_code}

### Component Tasks (driving/sampling strategy from blueprint):
{component_tasks_json}

### Coverage Gaps:
{coverage_gaps_json}

### Seq Item Fields:
{seq_item_fields_json}

### FSM Information:
{fsm_info_json}

### Register Map:
{register_map_table}

Use these addresses and field definitions to write targeted values for toggle/cond gaps.

### Existing Sequences:
{existing_sequences}

## REQUIREMENTS
1. Extend uvm_sequence #({module_name}_seq_item)
2. Use start_item / finish_item pattern
3. Set specific signal values to target the uncovered code paths
4. Study the DUT code to understand what input conditions reach uncovered lines
5. Follow the protocol description and driver implementation for correct stimulus
6. If targeting FSM transitions, plan the sequence of inputs to traverse the required states
7. Do NOT duplicate existing test scenarios
8. Class naming: the class MUST be named `{module_name}_cg_<gap_index>_seq`
   where <gap_index> is a short unique label derived from the gap (e.g. line
   number). Do NOT reuse a class name from the existing sequences listed above.
9. Do NOT call or reference `p_sequencer` — the sequencer has no custom methods.
   Do NOT access the virtual interface (`vif`) from sequences — sequences only
   communicate via seq_items through start_item/finish_item.
10. In task/function parameter lists, always specify direction explicitly for
    every parameter (`input`, `output`, `ref`). Never rely on direction
    inheritance from a previous parameter.
