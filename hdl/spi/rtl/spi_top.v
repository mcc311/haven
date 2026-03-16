//-----------------------------------------------------------------------------
// SPI Master Top Module
// M68HC11 compatible SPI controller with Wishbone interface
//-----------------------------------------------------------------------------
module spi_top (
    input  wire       clk_i,
    input  wire       rst_i,
    input  wire       cyc_i,
    input  wire       stb_i,
    input  wire [1:0] adr_i,
    input  wire       we_i,
    input  wire [7:0] dat_i,
    output reg  [7:0] dat_o,
    output wire       ack_o,
    output wire       inta_o,
    output wire       sck_o,
    output wire       mosi_o,
    input  wire       miso_i
);

    // Register addresses
    localparam [1:0] ADDR_SPCR = 2'b00,
                     ADDR_SPSR = 2'b01,
                     ADDR_SPDR = 2'b10,
                     ADDR_SPER = 2'b11;

    // FSM states
    localparam [2:0] ST_IDLE     = 3'b001,
                     ST_TRANSFER = 3'b010,
                     ST_STORE    = 3'b100;

    // Registers
    reg [7:0] spcr_reg;  // Control: SPIE, SPE, -, MSTR, CPOL, CPHA, SPR[1:0]
    reg [7:0] spsr_reg;  // Status: SPIF, WCOL, -, -, WFFULL, WFEMPTY, RFFULL, RFEMPTY
    reg [7:0] sper_reg;  // Extensions: ICNT[1:0], -, -, -, -, ESPR[1:0]

    // Control bits
    wire       spie = spcr_reg[7];
    wire       spe  = spcr_reg[6];
    wire       cpol = spcr_reg[3];
    wire       cpha = spcr_reg[2];
    wire [1:0] spr  = spcr_reg[1:0];
    wire [1:0] espr = sper_reg[1:0];
    wire [1:0] icnt = sper_reg[7:6];

    // Status bits
    wire spif   = spsr_reg[7];
    wire wcol   = spsr_reg[6];

    // FSM
    reg [2:0] state;
    reg [3:0] bit_cnt;
    reg [7:0] shift_reg;
    reg [2:0] xfer_cnt;

    // Clock divider
    reg [11:0] clk_cnt;
    reg [11:0] clk_div;
    reg        sck_reg;
    reg        sck_en;

    // TX FIFO signals
    wire       tx_push;
    wire       tx_pop;
    wire [7:0] tx_data;
    wire       tx_empty;
    wire       tx_full;

    // RX FIFO signals
    wire       rx_push;
    wire       rx_pop;
    wire [7:0] rx_data;
    wire       rx_empty;
    wire       rx_full;

    // Wishbone interface
    wire wb_acc = cyc_i & stb_i;
    wire wb_wr  = wb_acc & we_i;
    wire wb_rd  = wb_acc & ~we_i;

    assign ack_o = wb_acc;

    // TX FIFO write
    assign tx_push = wb_wr && (adr_i == ADDR_SPDR);

    // RX FIFO read
    assign rx_pop = wb_rd && (adr_i == ADDR_SPDR);

    // FIFO clear on falling edge of SPE
    reg spe_prev;
    always @(posedge clk_i or posedge rst_i) begin
        if (rst_i)
            spe_prev <= 1'b0;
        else
            spe_prev <= spe;
    end
    wire fifo_clear = spe_prev & ~spe;

    // TX FIFO
    spi_fifo u_tx_fifo (
        .clk      (clk_i),
        .rst_n    (~rst_i),
        .clear    (fifo_clear),
        .push     (tx_push),
        .pop      (tx_pop),
        .data_in  (dat_i),
        .data_out (tx_data),
        .empty    (tx_empty),
        .full     (tx_full),
        .count    ()
    );

    // RX FIFO
    spi_fifo u_rx_fifo (
        .clk      (clk_i),
        .rst_n    (~rst_i),
        .clear    (fifo_clear),
        .push     (rx_push),
        .pop      (rx_pop),
        .data_in  (shift_reg),
        .data_out (rx_data),
        .empty    (rx_empty),
        .full     (rx_full),
        .count    ()
    );

    // Clock divider lookup
    function [11:0] get_divider;
        input [3:0] sel;
        case (sel)
            4'b0000: get_divider = 12'd1;
            4'b0001: get_divider = 12'd2;
            4'b0010: get_divider = 12'd8;
            4'b0011: get_divider = 12'd16;
            4'b0100: get_divider = 12'd4;
            4'b0101: get_divider = 12'd32;
            4'b0110: get_divider = 12'd64;
            4'b0111: get_divider = 12'd128;
            4'b1000: get_divider = 12'd256;
            4'b1001: get_divider = 12'd512;
            4'b1010: get_divider = 12'd1024;
            4'b1011: get_divider = 12'd2048;
            default: get_divider = 12'd1;
        endcase
    endfunction

    // Clock generation and transfer FSM
    wire clk_tick = (clk_cnt == clk_div - 1);

    // For Mode 0 (CPOL=0, CPHA=0):
    // - SCK idles low
    // - Data is sampled on rising edge of SCK
    // - Data is shifted out on falling edge of SCK
    // Rising edge: sck_reg goes 0->1, so we sample when sck_reg==0 and clk_tick
    // Falling edge: sck_reg goes 1->0, so we shift when sck_reg==1 and clk_tick
    wire sck_rising  = clk_tick & sck_en & ~sck_reg;  // About to go high
    wire sck_falling = clk_tick & sck_en & sck_reg;   // About to go low

    // Sample edge depends on mode
    wire sample_edge = (cpha == 1'b0) ? sck_rising : sck_falling;

    // TX FIFO pop when loading shift register
    assign tx_pop = (state == ST_IDLE) && spe && !tx_empty;

    // RX FIFO push when storing received data
    assign rx_push = (state == ST_STORE);

    // SPI outputs
    assign sck_o  = sck_en ? sck_reg : cpol;
    assign mosi_o = shift_reg[7];

    // Interrupt output
    assign inta_o = spie & spif;

    // Register read
    always @(*) begin
        case (adr_i)
            ADDR_SPCR: dat_o = spcr_reg;
            ADDR_SPSR: dat_o = {spif, wcol, 2'b00, tx_full, tx_empty, rx_full, rx_empty};
            ADDR_SPDR: dat_o = rx_data;
            ADDR_SPER: dat_o = sper_reg;
        endcase
    end

    // Main FSM and register logic
    always @(posedge clk_i or posedge rst_i) begin
        if (rst_i) begin
            spcr_reg  <= 8'h10;
            spsr_reg  <= 8'h00;
            sper_reg  <= 8'h00;
            state     <= ST_IDLE;
            bit_cnt   <= 4'd0;
            shift_reg <= 8'h00;
            xfer_cnt  <= 3'd0;
            clk_cnt   <= 12'd0;
            clk_div   <= 12'd1;
            sck_reg   <= 1'b0;
            sck_en    <= 1'b0;
        end else begin
            // Update clock divider
            clk_div <= get_divider({espr, spr});

            // Register writes
            if (wb_wr) begin
                case (adr_i)
                    ADDR_SPCR: spcr_reg <= {dat_i[7:5], 1'b1, dat_i[3:0]};
                    ADDR_SPSR: begin
                        if (dat_i[7]) spsr_reg[7] <= 1'b0;
                        if (dat_i[6]) spsr_reg[6] <= 1'b0;
                    end
                    ADDR_SPDR: begin
                        if (tx_full)
                            spsr_reg[6] <= 1'b1;
                    end
                    ADDR_SPER: sper_reg <= dat_i;
                endcase
            end

            // Clock counter
            if (sck_en) begin
                if (clk_tick) begin
                    clk_cnt <= 12'd0;
                    sck_reg <= ~sck_reg;
                end else begin
                    clk_cnt <= clk_cnt + 1'b1;
                end
            end else begin
                clk_cnt <= 12'd0;
                sck_reg <= cpol;
            end

            // Transfer FSM
            case (state)
                ST_IDLE: begin
                    sck_en <= 1'b0;
                    if (spe && !tx_empty) begin
                        shift_reg <= tx_data;
                        bit_cnt   <= 4'd8;
                        clk_cnt   <= 12'd0;
                        sck_reg   <= cpol;
                        sck_en    <= 1'b1;
                        state     <= ST_TRANSFER;
                    end
                end

                ST_TRANSFER: begin
                    if (sample_edge) begin
                        shift_reg <= {shift_reg[6:0], miso_i};
                        bit_cnt   <= bit_cnt - 1'b1;
                        if (bit_cnt == 4'd1) begin
                            sck_en <= 1'b0;
                            state  <= ST_STORE;
                        end
                    end
                end

                ST_STORE: begin
                    xfer_cnt <= xfer_cnt + 1'b1;
                    if (xfer_cnt == {1'b0, icnt}) begin
                        spsr_reg[7] <= 1'b1;
                        xfer_cnt    <= 3'd0;
                    end
                    if (spe && !tx_empty) begin
                        shift_reg <= tx_data;
                        bit_cnt   <= 4'd8;
                        clk_cnt   <= 12'd0;
                        sck_reg   <= cpol;
                        sck_en    <= 1'b1;
                        state     <= ST_TRANSFER;
                    end else begin
                        state <= ST_IDLE;
                    end
                end

                default: state <= ST_IDLE;
            endcase

            // Clear state when SPE disabled
            if (!spe) begin
                state   <= ST_IDLE;
                sck_en  <= 1'b0;
                bit_cnt <= 4'd0;
            end
        end
    end

endmodule
