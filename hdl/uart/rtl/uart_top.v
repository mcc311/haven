//-----------------------------------------------------------------------------
// UART Top Module with Wishbone Interface
// Configurable baud rate and stop bits (1 or 2) with 16-byte FIFOs
// Includes modem control/status signals (RTS/CTS/DTR/DSR/DCD/RI)
//-----------------------------------------------------------------------------
module uart_top (
    // Wishbone Interface
    input  wire        wb_clk_i,
    input  wire        wb_rst_i,
    input  wire [2:0]  wb_adr_i,
    input  wire [7:0]  wb_dat_i,
    output reg  [7:0]  wb_dat_o,
    input  wire        wb_we_i,
    input  wire        wb_stb_i,
    input  wire        wb_cyc_i,
    output reg         wb_ack_o,

    // UART Interface
    input  wire        srx_i,
    output wire        stx_o,

    // Modem Control Outputs (directly driven by MCR, directly active-low)
    output wire        rts_o,
    output wire        dtr_o,

    // Modem Status Inputs (directly active-low)
    input  wire        cts_i,
    input  wire        dsr_i,
    input  wire        dcd_i,
    input  wire        ri_i,

    // Interrupt
    output wire        int_o
);

    // Register addresses
    localparam [2:0] ADDR_RBR_THR = 3'd0,  // RX Buffer / TX Holding (DLAB=0)
                     ADDR_IER     = 3'd1,  // Interrupt Enable (DLAB=0)
                     ADDR_IIR_FCR = 3'd2,  // Interrupt ID / FIFO Control
                     ADDR_LCR     = 3'd3,  // Line Control
                     ADDR_MCR     = 3'd4,  // Modem Control
                     ADDR_LSR     = 3'd5,  // Line Status
                     ADDR_MSR     = 3'd6,  // Modem Status
                     ADDR_SCR     = 3'd7;  // Scratch

    // Registers
    reg [7:0] dll_reg;      // Divisor Latch Low
    reg [7:0] dlm_reg;      // Divisor Latch High
    reg [7:0] ier_reg;      // Interrupt Enable
    reg [7:0] lcr_reg;      // Line Control
    reg [7:0] mcr_reg;      // Modem Control
    reg [7:0] scr_reg;      // Scratch

    wire dlab = lcr_reg[7];
    wire loopback = mcr_reg[4];
    wire stop_bits_2 = lcr_reg[2];  // 0=1 stop bit, 1=2 stop bits

    // MCR output signals (directly active-low: MCR bit=1 means output asserted=0)
    assign dtr_o = ~mcr_reg[0];
    assign rts_o = ~mcr_reg[1];

    // Modem input synchronizers (2-stage for metastability)
    reg [3:0] modem_in_sync1, modem_in_sync2;
    wire [3:0] modem_in_raw = {dcd_i, ri_i, dsr_i, cts_i};

    always @(posedge wb_clk_i or posedge wb_rst_i) begin
        if (wb_rst_i) begin
            modem_in_sync1 <= 4'b1111;
            modem_in_sync2 <= 4'b1111;
        end else begin
            modem_in_sync1 <= modem_in_raw;
            modem_in_sync2 <= modem_in_sync1;
        end
    end

    // Modem status (directly active-high internal: input active-low inverted)
    // Loopback: MCR[1]->CTS, MCR[0]->DSR, MCR[2]->RI, MCR[3]->DCD
    wire [3:0] modem_status = loopback ?
        {mcr_reg[3], mcr_reg[2], mcr_reg[0], mcr_reg[1]} :
        ~modem_in_sync2;

    // Delta detection (sticky until MSR read)
    reg [3:0] modem_status_prev;
    reg [3:0] msr_delta;

    always @(posedge wb_clk_i or posedge wb_rst_i) begin
        if (wb_rst_i) begin
            modem_status_prev <= 4'b0000;
            msr_delta <= 4'b0000;
        end else begin
            modem_status_prev <= modem_status;
            // DCTS: any change in CTS
            if (modem_status[0] != modem_status_prev[0])
                msr_delta[0] <= 1'b1;
            // DDSR: any change in DSR
            if (modem_status[1] != modem_status_prev[1])
                msr_delta[1] <= 1'b1;
            // TERI: trailing edge of RI only (RI goes from asserted to deasserted)
            if (!modem_status[2] && modem_status_prev[2])
                msr_delta[2] <= 1'b1;
            // DDCD: any change in DCD
            if (modem_status[3] != modem_status_prev[3])
                msr_delta[3] <= 1'b1;
            // Clear delta on MSR read
            if (wb_stb_i && wb_cyc_i && !wb_we_i && wb_adr_i == ADDR_MSR && !wb_ack_o)
                msr_delta <= 4'b0000;
        end
    end

    // MSR register: [7:4]=status, [3:0]=delta
    wire [7:0] msr_reg = {modem_status, msr_delta};

    // Baud generator
    wire [15:0] divisor = {dlm_reg, dll_reg};
    wire baud_tick;

    uart_baud_gen u_baud_gen (
        .clk       (wb_clk_i),
        .rst_n     (~wb_rst_i),
        .divisor   (divisor),
        .baud_tick (baud_tick)
    );

    // TX FIFO
    reg        tx_fifo_push;
    wire       tx_fifo_pop;
    wire [7:0] tx_fifo_dout;
    wire       tx_fifo_empty;
    wire       tx_fifo_full;
    reg        tx_fifo_clear;

    uart_fifo u_tx_fifo (
        .clk      (wb_clk_i),
        .rst_n    (~wb_rst_i),
        .clear    (tx_fifo_clear),
        .push     (tx_fifo_push),
        .pop      (tx_fifo_pop),
        .data_in  (wb_dat_i),
        .data_out (tx_fifo_dout),
        .empty    (tx_fifo_empty),
        .full     (tx_fifo_full),
        .count    ()
    );

    // RX FIFO
    wire       rx_fifo_push;
    reg        rx_fifo_pop;
    wire [7:0] rx_fifo_din;
    wire [7:0] rx_fifo_dout;
    wire       rx_fifo_empty;
    wire       rx_fifo_full;
    reg        rx_fifo_clear;

    uart_fifo u_rx_fifo (
        .clk      (wb_clk_i),
        .rst_n    (~wb_rst_i),
        .clear    (rx_fifo_clear),
        .push     (rx_fifo_push),
        .pop      (rx_fifo_pop),
        .data_in  (rx_fifo_din),
        .data_out (rx_fifo_dout),
        .empty    (rx_fifo_empty),
        .full     (rx_fifo_full),
        .count    ()
    );

    // Transmitter
    wire       tx_busy;
    wire       tx_done;
    wire       tx_out_int;
    reg        tx_start;

    uart_tx u_tx (
        .clk        (wb_clk_i),
        .rst_n      (~wb_rst_i),
        .baud_tick  (baud_tick),
        .tx_start   (tx_start),
        .tx_data    (tx_fifo_dout),
        .stop_bits_2(stop_bits_2),
        .tx_out     (tx_out_int),
        .tx_busy    (tx_busy),
        .tx_done    (tx_done)
    );

    assign stx_o = tx_out_int;
    assign tx_fifo_pop = tx_done && !tx_fifo_empty;

    // TX FSM - start transmission when FIFO has data and TX is idle
    always @(posedge wb_clk_i or posedge wb_rst_i) begin
        if (wb_rst_i) begin
            tx_start <= 1'b0;
        end else begin
            if (!tx_busy && !tx_fifo_empty && !tx_start)
                tx_start <= 1'b1;
            else
                tx_start <= 1'b0;
        end
    end

    // Receiver
    wire [7:0] rx_data;
    wire       rx_valid;
    wire       rx_frame_err;
    wire       rx_in_mux;

    assign rx_in_mux = loopback ? tx_out_int : srx_i;

    uart_rx u_rx (
        .clk        (wb_clk_i),
        .rst_n      (~wb_rst_i),
        .baud_tick  (baud_tick),
        .rx_in      (rx_in_mux),
        .stop_bits_2(stop_bits_2),
        .rx_data    (rx_data),
        .rx_valid   (rx_valid),
        .frame_err  (rx_frame_err)
    );

    assign rx_fifo_push = rx_valid && !rx_fifo_full;
    assign rx_fifo_din  = rx_data;

    // Line Status Register
    wire [7:0] lsr_reg;
    reg        overrun_err;
    reg        frame_err_latch;

    assign lsr_reg = {1'b0,                    // [7] Error in RX FIFO
                      tx_fifo_empty && !tx_busy, // [6] TX Empty
                      tx_fifo_empty,           // [5] THR Empty
                      1'b0,                    // [4] Break Interrupt
                      frame_err_latch,         // [3] Framing Error
                      1'b0,                    // [2] Parity Error
                      overrun_err,             // [1] Overrun Error
                      !rx_fifo_empty};         // [0] Data Ready

    always @(posedge wb_clk_i or posedge wb_rst_i) begin
        if (wb_rst_i) begin
            overrun_err     <= 1'b0;
            frame_err_latch <= 1'b0;
        end else begin
            if (rx_valid && rx_fifo_full)
                overrun_err <= 1'b1;
            else if (wb_stb_i && wb_cyc_i && !wb_we_i && wb_adr_i == ADDR_LSR)
                overrun_err <= 1'b0;

            if (rx_frame_err)
                frame_err_latch <= 1'b1;
            else if (wb_stb_i && wb_cyc_i && !wb_we_i && wb_adr_i == ADDR_LSR)
                frame_err_latch <= 1'b0;
        end
    end

    // Interrupt Identification Register
    wire [7:0] iir_reg;
    wire       int_rx_data  = ier_reg[0] && !rx_fifo_empty;
    wire       int_tx_empty = ier_reg[1] && tx_fifo_empty;
    wire       int_modem    = ier_reg[3] && (|msr_delta);

    // IIR priority: Line Status (highest) > RX Data > TX Empty > Modem Status (lowest)
    assign iir_reg = int_rx_data  ? 8'hC4 :
                     int_tx_empty ? 8'hC2 :
                     int_modem    ? 8'hC0 : 8'hC1;

    assign int_o = int_rx_data || int_tx_empty || int_modem;

    // Wishbone Interface
    wire wb_access = wb_stb_i && wb_cyc_i;

    always @(posedge wb_clk_i or posedge wb_rst_i) begin
        if (wb_rst_i) begin
            wb_ack_o      <= 1'b0;
            wb_dat_o      <= 8'd0;
            dll_reg       <= 8'd1;
            dlm_reg       <= 8'd0;
            ier_reg       <= 8'd0;
            lcr_reg       <= 8'd0;
            mcr_reg       <= 8'd0;
            scr_reg       <= 8'd0;
            tx_fifo_push  <= 1'b0;
            tx_fifo_clear <= 1'b0;
            rx_fifo_pop   <= 1'b0;
            rx_fifo_clear <= 1'b0;
        end else begin
            wb_ack_o      <= 1'b0;
            tx_fifo_push  <= 1'b0;
            tx_fifo_clear <= 1'b0;
            rx_fifo_pop   <= 1'b0;
            rx_fifo_clear <= 1'b0;

            if (wb_access && !wb_ack_o) begin
                wb_ack_o <= 1'b1;

                if (wb_we_i) begin
                    // Write
                    case (wb_adr_i)
                        ADDR_RBR_THR: begin
                            if (dlab)
                                dll_reg <= wb_dat_i;
                            else
                                tx_fifo_push <= 1'b1;
                        end
                        ADDR_IER: begin
                            if (dlab)
                                dlm_reg <= wb_dat_i;
                            else
                                ier_reg <= wb_dat_i;
                        end
                        ADDR_IIR_FCR: begin
                            // FCR write
                            if (wb_dat_i[1]) tx_fifo_clear <= 1'b1;
                            if (wb_dat_i[2]) rx_fifo_clear <= 1'b1;
                        end
                        ADDR_LCR: lcr_reg <= wb_dat_i;
                        ADDR_MCR: mcr_reg <= wb_dat_i;
                        ADDR_SCR: scr_reg <= wb_dat_i;
                        default: ;
                    endcase
                end else begin
                    // Read
                    case (wb_adr_i)
                        ADDR_RBR_THR: begin
                            if (dlab)
                                wb_dat_o <= dll_reg;
                            else begin
                                wb_dat_o    <= rx_fifo_dout;
                                rx_fifo_pop <= 1'b1;
                            end
                        end
                        ADDR_IER: wb_dat_o <= dlab ? dlm_reg : ier_reg;
                        ADDR_IIR_FCR: wb_dat_o <= iir_reg;
                        ADDR_LCR: wb_dat_o <= lcr_reg;
                        ADDR_MCR: wb_dat_o <= mcr_reg;
                        ADDR_LSR: wb_dat_o <= lsr_reg;
                        ADDR_MSR: wb_dat_o <= msr_reg;
                        ADDR_SCR: wb_dat_o <= scr_reg;
                        default: wb_dat_o <= 8'd0;
                    endcase
                end
            end
        end
    end

endmodule
