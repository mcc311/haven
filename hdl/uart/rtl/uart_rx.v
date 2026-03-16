//-----------------------------------------------------------------------------
// UART Receiver
// Configurable format: 1 start bit, 8 data bits, 1 or 2 stop bits
//-----------------------------------------------------------------------------
module uart_rx (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       baud_tick,
    input  wire       rx_in,
    input  wire       stop_bits_2,  // 0=1 stop bit, 1=2 stop bits
    output reg  [7:0] rx_data,
    output reg        rx_valid,
    output reg        frame_err
);

    // FSM states
    localparam [2:0] ST_IDLE  = 3'd0,
                     ST_START = 3'd1,
                     ST_DATA  = 3'd2,
                     ST_STOP1 = 3'd3,
                     ST_STOP2 = 3'd4;

    reg [2:0] state;
    reg [3:0] tick_cnt;
    reg [2:0] bit_cnt;
    reg [7:0] shift_reg;
    reg       rx_sync1, rx_sync2;
    reg       stop_cfg;       // Latched stop bit configuration
    reg       stop1_err;      // First stop bit error

    // Synchronize RX input
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rx_sync1 <= 1'b1;
            rx_sync2 <= 1'b1;
        end else begin
            rx_sync1 <= rx_in;
            rx_sync2 <= rx_sync1;
        end
    end

    wire rx_bit = rx_sync2;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state     <= ST_IDLE;
            rx_data   <= 8'd0;
            rx_valid  <= 1'b0;
            frame_err <= 1'b0;
            tick_cnt  <= 4'd0;
            bit_cnt   <= 3'd0;
            shift_reg <= 8'd0;
            stop_cfg  <= 1'b0;
            stop1_err <= 1'b0;
        end else begin
            rx_valid  <= 1'b0;
            frame_err <= 1'b0;

            case (state)
                ST_IDLE: begin
                    if (!rx_bit) begin
                        tick_cnt  <= 4'd0;
                        stop_cfg  <= stop_bits_2;  // Latch stop bit config
                        stop1_err <= 1'b0;
                        state     <= ST_START;
                    end
                end

                ST_START: begin
                    if (baud_tick) begin
                        if (tick_cnt == 4'd7) begin
                            if (!rx_bit) begin
                                tick_cnt <= 4'd0;
                                bit_cnt  <= 3'd0;
                                state    <= ST_DATA;
                            end else begin
                                state <= ST_IDLE;
                            end
                        end else begin
                            tick_cnt <= tick_cnt + 1'b1;
                        end
                    end
                end

                ST_DATA: begin
                    if (baud_tick) begin
                        if (tick_cnt == 4'd15) begin
                            tick_cnt  <= 4'd0;
                            shift_reg <= {rx_bit, shift_reg[7:1]};
                            if (bit_cnt == 3'd7) begin
                                state <= ST_STOP1;
                            end else begin
                                bit_cnt <= bit_cnt + 1'b1;
                            end
                        end else begin
                            tick_cnt <= tick_cnt + 1'b1;
                        end
                    end
                end

                ST_STOP1: begin
                    if (baud_tick) begin
                        if (tick_cnt == 4'd15) begin
                            tick_cnt <= 4'd0;
                            if (!rx_bit) begin
                                stop1_err <= 1'b1;
                            end
                            if (stop_cfg) begin
                                state <= ST_STOP2;
                            end else begin
                                rx_data   <= shift_reg;
                                rx_valid  <= 1'b1;
                                frame_err <= !rx_bit;
                                state     <= ST_IDLE;
                            end
                        end else begin
                            tick_cnt <= tick_cnt + 1'b1;
                        end
                    end
                end

                ST_STOP2: begin
                    if (baud_tick) begin
                        if (tick_cnt == 4'd15) begin
                            rx_data   <= shift_reg;
                            rx_valid  <= 1'b1;
                            frame_err <= stop1_err || !rx_bit;
                            state     <= ST_IDLE;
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
