//-----------------------------------------------------------------------------
// SPI FIFO - 4-Entry Circular Buffer
//-----------------------------------------------------------------------------
module spi_fifo (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       clear,
    input  wire       push,
    input  wire       pop,
    input  wire [7:0] data_in,
    output wire [7:0] data_out,
    output wire       empty,
    output wire       full,
    output wire [2:0] count
);

    reg [7:0] mem [0:3];
    reg [1:0] wr_ptr;
    reg [1:0] rd_ptr;
    reg [2:0] cnt;

    assign data_out = mem[rd_ptr];
    assign empty    = (cnt == 3'd0);
    assign full     = (cnt == 3'd4);
    assign count    = cnt;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wr_ptr <= 2'd0;
            rd_ptr <= 2'd0;
            cnt    <= 3'd0;
        end else if (clear) begin
            wr_ptr <= 2'd0;
            rd_ptr <= 2'd0;
            cnt    <= 3'd0;
        end else begin
            case ({push, pop})
                2'b10: begin
                    mem[wr_ptr] <= data_in;
                    wr_ptr <= wr_ptr + 1'b1;
                    if (!full)
                        cnt <= cnt + 1'b1;
                    else
                        rd_ptr <= rd_ptr + 1'b1;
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
