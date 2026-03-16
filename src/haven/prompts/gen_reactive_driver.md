You are a senior IC verification engineer.

## TASK
Generate a UVM **reactive driver** for the **{agent_name}** agent in {module_name}.

A reactive driver does NOT use sequences. Instead, it autonomously monitors DUT outputs and responds according to the protocol. It runs continuously during the simulation.

## CONTEXT
### Blueprint:
{blueprint_json}

### Structured Spec:
{structured_spec_json}

### Agent Need:
{agent_need_json}

### Interface Code:
{interface_code}

### Signals This Agent Controls:
{signal_list}

### Signals This Agent Monitors (DUT outputs):
{monitor_signal_list}

## CLOCK AND RESET (ground truth — follow exactly)
- Clock: `{clock_port}` — use `@(posedge vif.{clock_port})` for all timing
- Reset: `{reset_name}` — **{reset_polarity}**
- Wait for reset deassert before responding

## REACTIVE DRIVER PATTERN (MUST follow exactly)

The driver must be **self-running** — no `seq_item_port`, no `get_next_item()`.

```sv
class {class_name} extends uvm_driver;
  `uvm_component_utils({class_name})

  virtual {module_name}_if vif;

  function new(string name = "{class_name}", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  function void build_phase(uvm_phase phase);
    super.build_phase(phase);
    if (!uvm_config_db#(virtual {module_name}_if)::get(this, "", "vif", vif))
      `uvm_fatal(get_type_name(), "Failed to get virtual interface vif")
  endfunction

  task run_phase(uvm_phase phase);
    // Raise objection — reactive driver runs for entire simulation
    phase.raise_objection(this);

    // Wait for reset deassert
    wait (vif.{reset_name} == {reset_inactive_value});
    @(posedge vif.{clock_port});

    // Initialize response signals to idle state
    // ... (drive all controlled signals to safe defaults)

    // Main reactive loop
    fork
      reactive_loop();
      // Drop objection after timeout to allow simulation to end
      begin
        #10_000_000;  // 10ms timeout
        phase.drop_objection(this);
      end
    join_any
    disable fork;
  endtask

  task reactive_loop();
    forever @(posedge vif.{clock_port}) begin
      // Monitor DUT outputs and respond
      // ... protocol-specific response logic
    end
  endtask
endclass
```

## REACTIVE AGENT TYPES

### Type: `reactive_memory` (Wishbone/AXI slave memory model)
The DUT has a master bus port that initiates read/write transactions.
The driver must:
1. Monitor the DUT's master output signals (cyc_o, stb_o, we_o, adr_o, dat_o)
2. When a bus cycle is detected, respond with ack and read data
3. Maintain an internal memory array for read/write consistency
4. Pattern:
```sv
logic [31:0] mem [0:16383];  // 64KB memory model

task reactive_loop();
  forever @(posedge vif.{clock_port}) begin
    if (/* DUT asserts bus request */) begin
      vif.ack_signal <= 1'b1;
      if (/* write */)
        mem[address] <= write_data;
      else
        vif.read_data_signal <= mem[address];
    end else begin
      vif.ack_signal <= 1'b0;
    end
  end
endtask
```

### Type: `protocol_bfm` (Protocol Bus Functional Model)
The DUT has a protocol interface (MII, SPI slave, I2C slave, SDRAM, etc.).
The driver must:
1. Understand the protocol from the spec
2. Generate valid protocol responses (clocks, data, handshakes)
3. For receive paths: periodically inject valid frames/data
4. For bidirectional buses: respond to commands with appropriate data
5. Pattern depends on protocol — use spec to determine correct behavior

## CRITICAL RULES
- Virtual interface declaration: `virtual {module_name}_if vif;` — NO modport suffix
- config_db get: `uvm_config_db#(virtual {module_name}_if)::get(this, "", "vif", vif)`
- Access signals as `vif.signal_name` directly
- The driver MUST raise_objection in run_phase (otherwise simulation ends immediately)
- The driver MUST have a timeout to drop_objection (otherwise simulation hangs)
- Do NOT use `seq_item_port` or `get_next_item()` — this is a reactive driver
- Initialize ALL controlled signals to safe idle values before the reactive loop

## OUTPUT FORMAT
Return a JSON object with a single "code" field containing the pure SystemVerilog code.
Do NOT include any explanation, markdown, or text outside the code.
