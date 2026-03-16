You are a senior IC verification engineer.

## TASK
Generate a UVM monitor class for {module_name}.

## CONTEXT
### Design Context:
{blueprint_json}

### Existing Components:
{existing_components}

### Seq Item Code:
{seq_item_code}

### Interface Code:
{interface_code}

### Component Tasks (from Blueprint):
{component_tasks_json}

### Protocol Description (from Spec):
{protocol_spec}

## CLOCK AND RESET (ground truth — follow exactly)
- Clock: `{clock_port}` — use `@(posedge vif.{clock_port})` for all sampling
- Reset: `{reset_name}` — **{reset_polarity}**
- Do NOT sample during reset. Wait for `vif.{reset_name} == {reset_inactive_value}` before sampling.

## SIGNALS TO SAMPLE (monitor must capture ALL of these — missing any causes regeneration)
{signal_checklist}

## CRITICAL RULES (must follow exactly)
- Virtual interface declaration: `virtual {module_name}_if vif;` — NO modport suffix
- config_db get: `uvm_config_db#(virtual {module_name}_if)::get(this, "", "vif", vif)`
- Access signals as `vif.signal_name` directly — do NOT use `vif.monitor_mp.signal_name`

## REQUIREMENTS
1. Class name: {module_name}_monitor extending uvm_monitor
2. Use `uvm_component_utils({module_name}_monitor)` macro
3. Declare `uvm_analysis_port #({module_name}_seq_item) ap`
4. Get virtual interface from config_db in build_phase (see CRITICAL RULES above)
5. Implement run_phase: sample ALL signals listed above on `@(posedge vif.{clock_port})`
6. Detect transaction boundaries per component_tasks.monitor
7. Write sampled transactions to the analysis port
8. Monitor should be passive — never drive signals

## BUS PROTOCOL MONITORING (CRITICAL — wrong sampling causes 0 transactions)
If the DUT uses a bus protocol, detect transaction boundaries by the handshake completion.

**Wishbone Bus** — use this EXACT sampling pattern:

forever begin
  @(posedge vif.clk);
  if (vif.stb_i && vif.cyc_i && vif.ack_o) begin
    txn = {module_name}_seq_item::type_id::create("txn");
    txn.adr_i = vif.adr_i;
    txn.dat_i = vif.dat_i;
    txn.we_i  = vif.we_i;
    txn.dat_o = vif.dat_o;
    txn.ack_o = vif.ack_o;
    ap.write(txn);
  end
end

CRITICAL: Sample ONLY when stb AND cyc AND ack are all high on the same posedge. This is the Wishbone handshake completion point. Do NOT sample on stb alone (transaction not yet acknowledged).

**AXI**: Sample on valid & ready per channel.
**SPI**: Sample complete transfers between CS assert and deassert.
**I2C**: Sample complete byte transfers between START and STOP conditions.

## OUTPUT FORMAT
Return a JSON object with a single "code" field containing the pure SystemVerilog code.
Do NOT include any explanation, markdown, or text outside the code.
