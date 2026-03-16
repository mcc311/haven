You are a senior IC verification engineer setting up a UVM testbench.

## TASK

Extract hardware configuration from the specification and RTL port list below.

## SPECIFICATION

{spec_text}

## RTL PORT LIST

{rtl_ports}

## OUTPUT

Return a JSON object with these fields:

### Required

- `module_name`: top-level module name (e.g., "spi_top", "aes_core", "keccak")
- `clock_port`: clock signal name (e.g., "clk", "clk_i", "wb_clk_i")
- `reset_name`: reset signal name (e.g., "rst_n", "rst_i", "wb_rst_i")
- `reset_level`: "low" if active-low, "high" if active-high

### Optional (include only when applicable)

- `static_signals`: Object mapping input port names to constant Verilog values.
  These are configuration/parameter inputs that must be tied to constants for the
  DUT to function (enable signals, width/mode selectors, timing parameters).
  Do NOT include clock, reset, or bus protocol signals.
  Use Verilog literal format: "1'b1", "2'b01", "4'd5", "13'h0033".
  Omit or set to `{{}}` if none exist.

- `extra_resets`: Array of secondary reset signals (different clock domains).
  Each entry: `{{"signal": "<name>", "level": "high"|"low", "delay_ns": <int>}}`.
  Omit or set to `[]` if only one reset exists.

- `bfm_configs`: Array of peripheral Bus Functional Model configs.
  These are for peripheral interfaces (NOT the main bus), e.g.:
  - UART serial: protocol "uart_serial", signals tx/rx
  - SPI slave: protocol "spi_slave", signals sclk/mosi/miso/ss_n
  - I2C slave: protocol "i2c_slave", signals scl/sda
  - GPIO: protocol "gpio", signals gpio_in/gpio_out/gpio_oe
  - SDRAM model: protocol "sdram_model", signals cs_n/ras_n/cas_n/we_n/ba/addr/dq/dqm/cke
  Each entry: `{{"protocol": "<name>", "signals": {{"<logical>": "<rtl_port>"}}, "params": {{}}}}`.
  For params, include relevant info: baudrate, width, clock_domain ("secondary" if different from main clock).
  Omit or set to `[]` if no peripheral interfaces exist (pure bus device).

## RULES

- Extract from port tables, signal descriptions, or timing diagrams in the spec.
- Cross-reference with RTL port declarations (look at `always @(posedge ...)` for clock, `if (rst)` for reset polarity).
- If the reset name ends with `_n`, it is almost certainly active-low → `"low"`.
- Wishbone bus resets (wb_rst_i) are active-high → `"high"`.
- Resets named `rst_i` (without `_n`) or `reset` are typically active-high → `"high"`.
- If multiple clocks exist, pick the primary/system clock (usually the bus clock).
- For static_signals, choose reasonable default values based on spec descriptions.
  Enable signals should be asserted (1). Width/mode should match the most common configuration.
- If information is ambiguous or missing, omit that field (do not guess).
