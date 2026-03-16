You are a senior IC verification engineer.

## TASK
Generate a UVM subscriber class with functional coverage for {module_name}.

## CONTEXT
### Design Context:
{blueprint_json}

### Existing Components:
{existing_components}

### Seq Item Code:
{seq_item_code}

## CRITICAL RULES (must follow exactly)
- Virtual interface declaration: `virtual {module_name}_if vif;` — NO modport suffix
- Covergroup MUST use this exact pattern (VCS-compatible). The covergroup name IS the instance handle — do NOT declare a separate variable:

```systemverilog
covergroup cg;
  // coverpoints reference class member variables, NOT function arguments
  cp_example: coverpoint txn.field_name {{ bins ... }}
endgroup

// In constructor — cg is already the instance handle:
function new(...);
  super.new(...);
  cg = new();
endfunction

// In write() method:
function void write({module_name}_seq_item t);
  txn = t;  // store to class member
  cg.sample();
endfunction
```

- Do NOT use `covergroup ... with function sample(...)` — it causes VCS compatibility issues
- Store the transaction in a class member variable, then call `cg.sample()`
- Coverpoints must reference `txn.field` (class member), not function parameters
- Do NOT use SystemVerilog reserved keywords as bin names. Specifically avoid: `assert`, `assume`, `cover`, `property`, `sequence`, `default`, `class`, `module`, `function`, `task`, `begin`, `end`, `return`, `break`. Use descriptive alternatives (e.g. `asserted` instead of `assert`, `not_op` instead of `not`).
- **NEVER use open array bins `[]` on fields wider than 8 bits.** `bins name[] = {{[a:b]}}` creates one bin per value — a 32-bit range creates billions of bins and crashes VCS with `FCABEL`. Instead use named range bins:

```systemverilog
// WRONG — crashes VCS:
bins data_other[] = {{[32'h1:32'hFFFF_FFFF]}};

// CORRECT — use named range bins:
bins data_low  = {{[32'h0000_0001:32'h0000_FFFF]}};
bins data_mid  = {{[32'h0001_0000:32'h7FFF_FFFF]}};
bins data_high = {{[32'h8000_0000:32'hFFFF_FFFE]}};
bins data_max  = {{32'hFFFF_FFFF}};
```

## REQUIREMENTS
1. Class name: {module_name}_subscriber extending uvm_subscriber #({module_name}_seq_item)
2. Use `uvm_component_utils({module_name}_subscriber)` macro
3. Declare a class member: `{module_name}_seq_item txn;`
4. Define a covergroup (see CRITICAL RULES above) with:
   - One coverpoint per input/output signal
   - Bins derived from function points (boundary values, special cases)
   - Cross coverage for related signals
5. In write() method: store transaction to `txn`, then call `cg.sample()`
6. Report coverage in report_phase

## OUTPUT FORMAT
Return a JSON object with a single "code" field containing the pure SystemVerilog code.
Do NOT include any explanation, markdown, or text outside the code.
