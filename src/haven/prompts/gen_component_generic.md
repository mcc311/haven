You are generating a UVM `{component_name}` component for module `{module_name}`.

## Design Context
{blueprint_json}

## Already generated components
{existing_components}

## Seq item code (if available)
{seq_item_code}

## Interface code (if available)
{interface_code}

## Clock/Reset Configuration
- Clock port: `{clock_port}`
- Reset signal: `{reset_name}` ({reset_polarity}, deasserted at `{reset_inactive_value}`)

## Rules
1. Generate exactly ONE class/interface/module per file. Do NOT define helper classes,
   forward declarations (`typedef class`), or `import` statements in this file.
   All types from other components are already available via the package — just use them.
2. Do NOT use `` `include `` directives. All files are compiled together by the package.
3. Use `{module_name}` as the prefix for all class/interface names
   (e.g., `{module_name}_{component_name}`).
4. The code must start with `class`/`interface`/`module` and end with
   `endclass`/`endinterface`/`endmodule`.

## Component-specific guidance
- **interface**: Declare `clk` and `{reset_name}` as module ports (input logic).
  Declare all other DUT signals as internal `logic` wires. Add a driver clocking
  block `cb_drv @(posedge clk)` and a monitor clocking block `cb_mon @(posedge clk)`.
- **env**: Extend `uvm_env`. Instantiate `{module_name}_agent` and
  `{module_name}_scoreboard`. In `connect_phase`, connect
  `agent.monitor.analysis_port` to `scoreboard.analysis_export`.
  Do NOT instantiate or redefine seq_item, driver, monitor — the agent handles those.
- **scoreboard**: Extend `uvm_scoreboard`. Declare
  `uvm_analysis_imp#({module_name}_seq_item, {module_name}_scoreboard) analysis_export`.
  Implement `write({module_name}_seq_item txn)` with checking logic.
- **top**: A `module` (not class). Instantiate interface, DUT, generate clock/reset,
  use `uvm_config_db` to pass the virtual interface, call `run_test()`.
- **agent**: Extend `uvm_agent`. Instantiate sequencer, driver, monitor.
  In `connect_phase`, connect `driver.seq_item_port` to `sequencer.seq_item_export`.

## Instructions
Generate a complete, syntactically correct SystemVerilog UVM `{component_name}` component.
