//-----------------------------------------------------------------------------
// AES Core - AES-128/192/256 Encryption/Decryption
// Iterative single-cycle-per-round architecture with word-based key schedule
//-----------------------------------------------------------------------------
module aes_core (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         encdec,       // 1=encrypt, 0=decrypt
    input  wire         init,         // Initialize key expansion
    input  wire         next,         // Process next block
    input  wire [255:0] key,          // Cipher key (left-aligned)
    input  wire [1:0]   keylen,       // 00=128, 01=192, 10/11=256
    input  wire [127:0] block,        // Input block
    output reg          ready,        // Ready for command
    output reg  [127:0] result,       // Output block
    output reg          result_valid  // Result valid pulse
);

    // FSM states
    localparam [2:0] ST_IDLE  = 3'd0,
                     ST_INIT  = 3'd1,
                     ST_ROUND = 3'd2,
                     ST_DONE  = 3'd3;

    reg [2:0]   state;
    reg [3:0]   round_cnt;
    reg         mode_enc;
    reg [127:0] aes_state;
    reg [31:0]  w [0:59];              // Key schedule words (max 60 for AES-256)
    reg [5:0]   key_word_idx;          // Current word index for expansion
    reg [1:0]   keylen_reg;            // Latched key length
    reg [3:0]   rcon_idx;              // Rcon index

    // Number of rounds based on key length
    wire [3:0] num_rounds = (keylen_reg == 2'b00) ? 4'd10 :
                            (keylen_reg == 2'b01) ? 4'd12 : 4'd14;

    // Nk (number of 32-bit words in key)
    wire [3:0] nk = (keylen_reg == 2'b00) ? 4'd4 :
                    (keylen_reg == 2'b01) ? 4'd6 : 4'd8;

    // Total words needed
    wire [5:0] total_words = (keylen_reg == 2'b00) ? 6'd44 :
                             (keylen_reg == 2'b01) ? 6'd52 : 6'd60;

    // Decryption round key index
    wire [3:0] dec_key_idx = num_rounds - round_cnt;

    // Round key assembly from key schedule (4 consecutive words)
    wire [5:0] rk_base_enc = {round_cnt, 2'b00};  // round_cnt * 4
    wire [5:0] rk_base_dec = {dec_key_idx, 2'b00};
    wire [127:0] current_round_key = {w[rk_base_enc], w[rk_base_enc + 6'd1],
                                      w[rk_base_enc + 6'd2], w[rk_base_enc + 6'd3]};
    wire [127:0] dec_round_key = {w[rk_base_dec], w[rk_base_dec + 6'd1],
                                  w[rk_base_dec + 6'd2], w[rk_base_dec + 6'd3]};
    wire [127:0] first_round_key = {w[0], w[1], w[2], w[3]};
    wire [5:0] last_rk_base = {num_rounds, 2'b00};
    wire [127:0] last_round_key = {w[last_rk_base], w[last_rk_base + 6'd1],
                                   w[last_rk_base + 6'd2], w[last_rk_base + 6'd3]};

    // SubBytes - 16 parallel S-boxes
    wire [127:0] after_subbytes;
    wire [127:0] after_inv_subbytes;

    genvar gi;
    generate
        for (gi = 0; gi < 16; gi = gi + 1) begin : sbox_gen
            aes_sbox u_sbox (
                .in  (aes_state[127-gi*8 -: 8]),
                .out (after_subbytes[127-gi*8 -: 8])
            );
            aes_inv_sbox u_inv_sbox (
                .in  (aes_state[127-gi*8 -: 8]),
                .out (after_inv_subbytes[127-gi*8 -: 8])
            );
        end
    endgenerate

    // ShiftRows (encryption)
    wire [127:0] after_shiftrows;
    assign after_shiftrows[127:120] = after_subbytes[127:120];
    assign after_shiftrows[119:112] = after_subbytes[87:80];
    assign after_shiftrows[111:104] = after_subbytes[47:40];
    assign after_shiftrows[103:96]  = after_subbytes[7:0];
    assign after_shiftrows[95:88]   = after_subbytes[95:88];
    assign after_shiftrows[87:80]   = after_subbytes[55:48];
    assign after_shiftrows[79:72]   = after_subbytes[15:8];
    assign after_shiftrows[71:64]   = after_subbytes[103:96];
    assign after_shiftrows[63:56]   = after_subbytes[63:56];
    assign after_shiftrows[55:48]   = after_subbytes[23:16];
    assign after_shiftrows[47:40]   = after_subbytes[111:104];
    assign after_shiftrows[39:32]   = after_subbytes[71:64];
    assign after_shiftrows[31:24]   = after_subbytes[31:24];
    assign after_shiftrows[23:16]   = after_subbytes[119:112];
    assign after_shiftrows[15:8]    = after_subbytes[79:72];
    assign after_shiftrows[7:0]     = after_subbytes[39:32];

    // InvShiftRows (decryption)
    wire [127:0] after_inv_shiftrows;
    assign after_inv_shiftrows[127:120] = after_inv_subbytes[127:120];
    assign after_inv_shiftrows[119:112] = after_inv_subbytes[23:16];
    assign after_inv_shiftrows[111:104] = after_inv_subbytes[47:40];
    assign after_inv_shiftrows[103:96]  = after_inv_subbytes[71:64];
    assign after_inv_shiftrows[95:88]   = after_inv_subbytes[95:88];
    assign after_inv_shiftrows[87:80]   = after_inv_subbytes[119:112];
    assign after_inv_shiftrows[79:72]   = after_inv_subbytes[15:8];
    assign after_inv_shiftrows[71:64]   = after_inv_subbytes[39:32];
    assign after_inv_shiftrows[63:56]   = after_inv_subbytes[63:56];
    assign after_inv_shiftrows[55:48]   = after_inv_subbytes[87:80];
    assign after_inv_shiftrows[47:40]   = after_inv_subbytes[111:104];
    assign after_inv_shiftrows[39:32]   = after_inv_subbytes[7:0];
    assign after_inv_shiftrows[31:24]   = after_inv_subbytes[31:24];
    assign after_inv_shiftrows[23:16]   = after_inv_subbytes[55:48];
    assign after_inv_shiftrows[15:8]    = after_inv_subbytes[79:72];
    assign after_inv_shiftrows[7:0]     = after_inv_subbytes[103:96];

    // MixColumns
    wire [127:0] after_mixcols;
    aes_mix_columns u_mix_columns (
        .in  (after_shiftrows),
        .out (after_mixcols)
    );

    // InvMixColumns (with AddRoundKey merged for equivalent inverse cipher)
    wire [127:0] after_inv_mixcols;
    aes_inv_mix_columns u_inv_mix_columns (
        .in  (after_inv_shiftrows ^ dec_round_key),
        .out (after_inv_mixcols)
    );

    // Key expansion: get w[i-Nk] for XOR
    wire [5:0] w_idx_minus_nk = key_word_idx - {2'b00, nk};
    wire [31:0] w_prev = w[w_idx_minus_nk];

    // Key expansion: get w[i-1] for SubWord/RotWord
    wire [31:0] w_last = w[key_word_idx - 6'd1];

    // Key expansion S-boxes (RotWord + SubWord)
    wire [31:0] key_sbox_out_rot;   // SubWord(RotWord(w[i-1]))
    wire [31:0] key_sbox_out_norot; // SubWord(w[i-1]) for AES-256

    // RotWord + SubWord: rotate left by 8 bits then SubBytes
    aes_sbox u_key_sbox0 (.in(w_last[23:16]), .out(key_sbox_out_rot[31:24]));
    aes_sbox u_key_sbox1 (.in(w_last[15:8]),  .out(key_sbox_out_rot[23:16]));
    aes_sbox u_key_sbox2 (.in(w_last[7:0]),   .out(key_sbox_out_rot[15:8]));
    aes_sbox u_key_sbox3 (.in(w_last[31:24]), .out(key_sbox_out_rot[7:0]));

    // SubWord only (no rotation) - for AES-256 at i mod 8 == 4
    aes_sbox u_key_sbox4 (.in(w_last[31:24]), .out(key_sbox_out_norot[31:24]));
    aes_sbox u_key_sbox5 (.in(w_last[23:16]), .out(key_sbox_out_norot[23:16]));
    aes_sbox u_key_sbox6 (.in(w_last[15:8]),  .out(key_sbox_out_norot[15:8]));
    aes_sbox u_key_sbox7 (.in(w_last[7:0]),   .out(key_sbox_out_norot[7:0]));

    // Round constants
    function [7:0] get_rcon;
        input [3:0] idx;
        begin
            case (idx)
                4'd0:  get_rcon = 8'h01;
                4'd1:  get_rcon = 8'h02;
                4'd2:  get_rcon = 8'h04;
                4'd3:  get_rcon = 8'h08;
                4'd4:  get_rcon = 8'h10;
                4'd5:  get_rcon = 8'h20;
                4'd6:  get_rcon = 8'h40;
                4'd7:  get_rcon = 8'h80;
                4'd8:  get_rcon = 8'h1b;
                4'd9:  get_rcon = 8'h36;
                default: get_rcon = 8'h00;
            endcase
        end
    endfunction

    // Key expansion: determine operation based on i mod Nk
    // For Nk=6 (AES-192), need modulo 6 check
    reg [2:0] i_mod_nk_reg;  // Tracks i mod Nk

    wire use_rcon = (i_mod_nk_reg == 3'd0);
    wire use_subword_only = (keylen_reg[1]) && (i_mod_nk_reg == 3'd4);  // AES-256 only

    // Compute next key word
    wire [31:0] subword_rcon = {key_sbox_out_rot[31:24] ^ get_rcon(rcon_idx),
                                key_sbox_out_rot[23:16],
                                key_sbox_out_rot[15:8],
                                key_sbox_out_rot[7:0]};

    wire [31:0] next_key_word = use_rcon ? (w_prev ^ subword_rcon) :
                                use_subword_only ? (w_prev ^ key_sbox_out_norot) :
                                (w_prev ^ w_last);

    // Main FSM
    integer i;
    always @(posedge clk) begin
        if (!rst_n) begin
            state        <= ST_IDLE;
            ready        <= 1'b1;
            result       <= 128'h0;
            result_valid <= 1'b0;
            round_cnt    <= 4'h0;
            key_word_idx <= 6'h0;
            rcon_idx     <= 4'h0;
            i_mod_nk_reg <= 3'd0;
            mode_enc     <= 1'b1;
            keylen_reg   <= 2'b00;
            aes_state    <= 128'h0;
            for (i = 0; i < 60; i = i + 1) w[i] <= 32'h0;
        end else begin
            result_valid <= 1'b0;

            case (state)
                ST_IDLE: begin
                    if (init) begin
                        ready <= 1'b0;
                        mode_enc <= encdec;
                        keylen_reg <= keylen;
                        rcon_idx <= 4'h0;

                        // Load initial key words
                        w[0] <= key[255:224];
                        w[1] <= key[223:192];
                        w[2] <= key[191:160];
                        w[3] <= key[159:128];

                        if (keylen == 2'b00) begin
                            // AES-128: Nk=4
                            key_word_idx <= 6'd4;
                            i_mod_nk_reg <= 3'd0;
                        end else if (keylen == 2'b01) begin
                            // AES-192: Nk=6
                            w[4] <= key[127:96];
                            w[5] <= key[95:64];
                            key_word_idx <= 6'd6;
                            i_mod_nk_reg <= 3'd0;
                        end else begin
                            // AES-256: Nk=8
                            w[4] <= key[127:96];
                            w[5] <= key[95:64];
                            w[6] <= key[63:32];
                            w[7] <= key[31:0];
                            key_word_idx <= 6'd8;
                            i_mod_nk_reg <= 3'd0;
                        end
                        state <= ST_INIT;
                    end else if (next) begin
                        ready <= 1'b0;
                        if (mode_enc) begin
                            aes_state <= block ^ first_round_key;
                        end else begin
                            aes_state <= block ^ last_round_key;
                        end
                        round_cnt <= 4'h1;
                        state <= ST_ROUND;
                    end
                end

                ST_INIT: begin
                    if (key_word_idx < total_words) begin
                        // Store new key word
                        w[key_word_idx] <= next_key_word;

                        // Update i mod Nk counter
                        if (keylen_reg == 2'b00) begin
                            // Nk=4
                            i_mod_nk_reg <= (i_mod_nk_reg == 3'd3) ? 3'd0 : i_mod_nk_reg + 3'd1;
                        end else if (keylen_reg == 2'b01) begin
                            // Nk=6
                            i_mod_nk_reg <= (i_mod_nk_reg == 3'd5) ? 3'd0 : i_mod_nk_reg + 3'd1;
                        end else begin
                            // Nk=8
                            i_mod_nk_reg <= (i_mod_nk_reg == 3'd7) ? 3'd0 : i_mod_nk_reg + 3'd1;
                        end

                        // Update rcon index when we use it
                        if (use_rcon) begin
                            rcon_idx <= rcon_idx + 1;
                        end

                        key_word_idx <= key_word_idx + 1;
                    end else begin
                        ready <= 1'b1;
                        state <= ST_IDLE;
                    end
                end

                ST_ROUND: begin
                    if (round_cnt < num_rounds) begin
                        if (mode_enc) begin
                            aes_state <= after_mixcols ^ current_round_key;
                        end else begin
                            aes_state <= after_inv_mixcols;
                        end
                        round_cnt <= round_cnt + 1;
                    end else begin
                        // Final round (no MixColumns)
                        if (mode_enc) begin
                            result <= after_shiftrows ^ last_round_key;
                        end else begin
                            result <= after_inv_shiftrows ^ first_round_key;
                        end
                        state <= ST_DONE;
                    end
                end

                ST_DONE: begin
                    result_valid <= 1'b1;
                    ready <= 1'b1;
                    state <= ST_IDLE;
                end

                default: state <= ST_IDLE;
            endcase
        end
    end

endmodule
