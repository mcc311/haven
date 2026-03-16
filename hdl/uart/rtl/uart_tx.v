//-----------------------------------------------------------------------------
// UART Transmitter
// Configurable format: 1 start bit, 8 data bits, 1 or 2 stop bits
//-----------------------------------------------------------------------------
module uart_tx (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       baud_tick,
    input  wire       tx_start,
    input  wire [7:0] tx_data,
    input  wire       stop_bits_2,  // 0=1 stop bit, 1=2 stop bits
    output reg        tx_out,
    output reg        tx_busy,
    output reg        tx_done
);

    // FSM states
    localparam [1:0] ST_IDLE  = 2'd0,
                     ST_START = 2'd1,
                     ST_DATA  = 2'd2,
                     ST_STOP  = 2'd3;

    reg [1:0] state;
    reg [4:0] tick_cnt;  // Extended to 5 bits for 2 stop bits (up to 31)
    reg [2:0] bit_cnt;
    reg [7:0] shift_reg;
    reg       stop_cfg;  // Latched stop bit configuration

    // Stop bit tick count: 15 for 1 stop bit, 31 for 2 stop bits
    wire [4:0] stop_ticks = stop_cfg ? 5'd31 : 5'd15;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state     <= ST_IDLE;
            tx_out    <= 1'b1;
            tx_busy   <= 1'b0;
            tx_done   <= 1'b0;
            tick_cnt  <= 5'd0;
            bit_cnt   <= 3'd0;
            shift_reg <= 8'd0;
            stop_cfg  <= 1'b0;
        end else begin
            tx_done <= 1'b0;

            case (state)
                ST_IDLE: begin
                    tx_out  <= 1'b1;
                    tx_busy <= 1'b0;
                    if (tx_start) begin
                        shift_reg <= tx_data;
                        stop_cfg  <= stop_bits_2;  // Latch stop bit config
                        tx_busy   <= 1'b1;
                        tick_cnt  <= 5'd0;
                        state     <= ST_START;
                    end
                end

                ST_START: begin
                    tx_out <= 1'b0;
                    if (baud_tick) begin
                        if (tick_cnt == 5'd15) begin
                            tick_cnt <= 5'd0;
                            bit_cnt  <= 3'd0;
                            state    <= ST_DATA;
                        end else begin
                            tick_cnt <= tick_cnt + 1'b1;
                        end
                    end
                end

                ST_DATA: begin
                    tx_out <= shift_reg[0];
                    if (baud_tick) begin
                        if (tick_cnt == 5'd15) begin
                            tick_cnt  <= 5'd0;
                            shift_reg <= {1'b0, shift_reg[7:1]};
                            if (bit_cnt == 3'd7) begin
                                state <= ST_STOP;
                            end else begin
                                bit_cnt <= bit_cnt + 1'b1;
                            end
                        end else begin
                            tick_cnt <= tick_cnt + 1'b1;
                        end
                    end
                end

                ST_STOP: begin
                    tx_out <= 1'b1;
                    if (baud_tick) begin
                        if (tick_cnt == stop_ticks) begin
                            tx_done <= 1'b1;
                            state   <= ST_IDLE;
                        end else begin
                            tick_cnt <= tick_cnt + 1'b1;
                        end
                    end
                end

                default: state <= ST_IDLE;
            endcase
        end
    end

endmodule
