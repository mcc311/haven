//-----------------------------------------------------------------------------
// UART Baud Rate Generator
// Generates 16x oversampling tick for TX/RX
//-----------------------------------------------------------------------------
module uart_baud_gen (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [15:0] divisor,
    output reg         baud_tick
);

    reg [15:0] counter;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            counter   <= 16'd0;
            baud_tick <= 1'b0;
        end else begin
            if (divisor == 16'd0) begin
                baud_tick <= 1'b0;
            end else if (counter >= divisor - 1) begin
                counter   <= 16'd0;
                baud_tick <= 1'b1;
            end else begin
                counter   <= counter + 1'b1;
                baud_tick <= 1'b0;
            end
        end
    end

endmodule
