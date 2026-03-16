// Behavioral simulation model for Xilinx RAM16X1D primitive
// 16-deep x 1-bit dual-port distributed RAM
module RAM16X1D (
  output DPO,   // Dual-port read data output
  output SPO,   // Single-port read data output
  input  D,     // Write data input
  input  WCLK,  // Write clock
  input  WE,    // Write enable
  input  A0, A1, A2, A3,       // Read/write address
  input  DPRA0, DPRA1, DPRA2, DPRA3  // Dual-port read address
);

  reg [15:0] mem;

  wire [3:0] waddr = {A3, A2, A1, A0};
  wire [3:0] raddr = {DPRA3, DPRA2, DPRA1, DPRA0};

  assign SPO = mem[waddr];
  assign DPO = mem[raddr];

  always @(posedge WCLK)
    if (WE) mem[waddr] <= D;

endmodule
