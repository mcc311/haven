//-----------------------------------------------------------------------------
// AES InvMixColumns - Inverse GF(2^8) matrix multiplication
//-----------------------------------------------------------------------------
module aes_inv_mix_columns (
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

    // Multiply by arbitrary constant using repeated xtime
    function [7:0] mul;
        input [7:0] b;
        input [3:0] n;
        reg [7:0] x2, x4, x8;
        begin
            x2 = xtime(b);
            x4 = xtime(x2);
            x8 = xtime(x4);
            case (n)
                4'h9: mul = x8 ^ b;           // 9 = 8 + 1
                4'hb: mul = x8 ^ x2 ^ b;      // 11 = 8 + 2 + 1
                4'hd: mul = x8 ^ x4 ^ b;      // 13 = 8 + 4 + 1
                4'he: mul = x8 ^ x4 ^ x2;     // 14 = 8 + 4 + 2
                default: mul = 8'h00;
            endcase
        end
    endfunction

    // Inverse mix one column
    function [31:0] inv_mix_column;
        input [31:0] col;
        reg [7:0] s0, s1, s2, s3;
        reg [7:0] r0, r1, r2, r3;
        begin
            s0 = col[31:24];
            s1 = col[23:16];
            s2 = col[15:8];
            s3 = col[7:0];
            r0 = mul(s0, 4'he) ^ mul(s1, 4'hb) ^ mul(s2, 4'hd) ^ mul(s3, 4'h9);
            r1 = mul(s0, 4'h9) ^ mul(s1, 4'he) ^ mul(s2, 4'hb) ^ mul(s3, 4'hd);
            r2 = mul(s0, 4'hd) ^ mul(s1, 4'h9) ^ mul(s2, 4'he) ^ mul(s3, 4'hb);
            r3 = mul(s0, 4'hb) ^ mul(s1, 4'hd) ^ mul(s2, 4'h9) ^ mul(s3, 4'he);
            inv_mix_column = {r0, r1, r2, r3};
        end
    endfunction

    assign out[127:96] = inv_mix_column(in[127:96]);
    assign out[95:64]  = inv_mix_column(in[95:64]);
    assign out[63:32]  = inv_mix_column(in[63:32]);
    assign out[31:0]   = inv_mix_column(in[31:0]);

endmodule
