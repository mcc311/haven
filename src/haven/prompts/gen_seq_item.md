You are a senior IC verification engineer.

## TASK
Generate a UVM sequence item class for {module_name}.

## CONTEXT
### Design Context:
{blueprint_json}

### Interface Code:
{interface_code}

## REQUIREMENTS
1. Class name: {module_name}_seq_item extending uvm_sequence_item
2. Use `uvm_object_utils({module_name}_seq_item)` macro
3. Declare all signals from data_contracts as fields
4. Mark input signals as `rand`; output signals as non-rand
5. Clock and reset signals are testbench infrastructure — NEVER include them as
   fields. This includes all clock variants (clk, wb_clk_i, clk_i, sys_clk,
   mtx_clk_pad_i, etc.) and all reset variants (rst_n, wb_rst_i, reset, arst_n,
   etc.). The top module drives these; the driver reads them via the virtual
   interface. Omit them entirely even if they appear in data_contracts.
6. For each output signal that the scoreboard should check, add an expected field named **exactly** `exp_<output_name>` (e.g. output `result` → field `exp_result`). Mark these as non-rand. Only add `exp_*` fields for outputs that carry data values worth checking — skip handshake signals like `done`, `ready`, `valid`, `ack` unless they encode meaningful status.
7. Implement `convert2string()` for debug output
8. Add meaningful constraints based on protocol and spec
9. Include `new()` constructor
{ref_model_fields}

## CONSTRAINT RULES (CRITICAL — violation causes simulation crash)
- Constraints may ONLY reference fields declared as `rand`. NEVER write a constraint on a non-rand field.
- DUT output signals (e.g. data_out, ack, done, scl_pad_o, sda_pad_o) are non-rand — do NOT constrain them.
- If you need to initialize a non-rand field, do it in the `new()` constructor, NOT in a constraint block.
- Before writing any constraint, verify the target field has the `rand` keyword in its declaration.

## BUS HANDSHAKE SIGNALS (CRITICAL — wrong declaration causes 0 transactions)
Bus protocol handshake signals are controlled by the driver, NOT randomized by the seq_item.
- **Do NOT declare these as `rand`**: cyc, stb, ack, valid, ready, sel, enable,
  HTRANS, HSEL, PENABLE, PSEL, or any signal whose sole purpose is bus handshake control.
- These may be declared as plain (non-rand) fields if the monitor needs to capture them,
  or omitted entirely if only the driver uses them.
- **Only PAYLOAD fields should be `rand`**: address, data, write-enable, byte-enables,
  burst length, and design-specific control fields.

## OUTPUT FORMAT
Return a JSON object with a single "code" field containing the pure SystemVerilog code.
Do NOT include any explanation, markdown, or text outside the code.
