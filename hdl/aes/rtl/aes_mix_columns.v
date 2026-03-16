//-----------------------------------------------------------------------------
// AES MixColumns - GF(2^8) matrix multiplication
//-----------------------------------------------------------------------------
module aes_mix_columns (
    input  wire [127:0] in,
    output wire [127:0] out
);

    // xtime: multiply by 2 in GF(2^8)
    function [7:0] xtime;
        input [7:0] b;
        begin
            xtime = (b[7]) ? ({b[6:0], 1'b0} ^ 8'h1b) : {b[6:0], 1'b0};
        end
    endfunction

    // Multiply by 3 in GF(2^8): 3*b = 2*b ^ b
    function [7:0] mul3;
        input [7:0] b;
        begin
            mul3 = xtime(b) ^ b;
        end
    endfunction

    // Mix one column
    function [31:0] mix_column;
        input [31:0] col;
        reg [7:0] s0, s1, s2, s3;
        reg [7:0] r0, r1, r2, r3;
        begin
            s0 = col[31:24];
            s1 = col[23:16];
            s2 = col[15:8];
            s3 = col[7:0];
            r0 = xtime(s0) ^ mul3(s1) ^ s2 ^ s3;
            r1 = s0 ^ xtime(s1) ^ mul3(s2) ^ s3;
            r2 = s0 ^ s1 ^ xtime(s2) ^ mul3(s3);
            r3 = mul3(s0) ^ s1 ^ s2 ^ xtime(s3);
            mix_column = {r0, r1, r2, r3};
        end
    endfunction

    assign out[127:96] = mix_column(in[127:96]);
    assign out[95:64]  = mix_column(in[95:64]);
    assign out[63:32]  = mix_column(in[63:32]);
    assign out[31:0]   = mix_column(in[31:0]);

endmodule
