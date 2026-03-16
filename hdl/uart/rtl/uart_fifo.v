//-----------------------------------------------------------------------------
// UART FIFO - 16-Entry Circular Buffer
//-----------------------------------------------------------------------------
module uart_fifo (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       clear,
    input  wire       push,
    input  wire       pop,
    input  wire [7:0] data_in,
    output wire [7:0] data_out,
    output wire       empty,
    output wire       full,
    output wire [4:0] count
);

    reg [7:0] mem [0:15];
    reg [3:0] wr_ptr;
    reg [3:0] rd_ptr;
    reg [4:0] cnt;

    assign data_out = mem[rd_ptr];
    assign empty    = (cnt == 5'd0);
    assign full     = (cnt == 5'd16);
    assign count    = cnt;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wr_ptr <= 4'd0;
            rd_ptr <= 4'd0;
            cnt    <= 5'd0;
        end else if (clear) begin
            wr_ptr <= 4'd0;
            rd_ptr <= 4'd0;
            cnt    <= 5'd0;
        end else begin
            case ({push, pop})
                2'b10: begin
                    if (!full) begin
                        mem[wr_ptr] <= data_in;
                        wr_ptr <= wr_ptr + 1'b1;
                        cnt <= cnt + 1'b1;
                    end
                end
                2'b01: begin
                    if (!empty) begin
                        rd_ptr <= rd_ptr + 1'b1;
                        cnt <= cnt - 1'b1;
                    end
                end
                2'b11: begin
                    mem[wr_ptr] <= data_in;
                    wr_ptr <= wr_ptr + 1'b1;
                    if (!empty)
                        rd_ptr <= rd_ptr + 1'b1;
                    else
                        cnt <= cnt + 1'b1;
                end
                default: ;
            endcase
        end
    end

endmodule
