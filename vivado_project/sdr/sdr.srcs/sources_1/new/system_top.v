`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Company: 
// Engineer: 
// 
// Create Date: 2026/10/15 22:06:37
// Design Name: 
// Module Name: system_top
// Project Name: 
// Target Devices: 
// Tool Versions: 
// Description: 
// 
// Dependencies: 
// 
// Revision:
// Revision 0.01 - File Created
// Additional Comments:
// 
//////////////////////////////////////////////////////////////////////////////////

module system_top (
  inout   [14:0]  ddr_addr,
  inout   [ 2:0]  ddr_ba,
  inout           ddr_cas_n,
  inout           ddr_ck_n,
  inout           ddr_ck_p,
  inout           ddr_cke,
  inout           ddr_cs_n,
  inout   [ 3:0]  ddr_dm,
  inout   [31:0]  ddr_dq,
  inout   [ 3:0]  ddr_dqs_n,
  inout   [ 3:0]  ddr_dqs_p,
  inout           ddr_odt,
  inout           ddr_ras_n,
  inout           ddr_reset_n,
  inout           ddr_we_n,

  // PS MIO (
  inout           fixed_io_ddr_vrn,
  inout           fixed_io_ddr_vrp,
  inout   [53:0]  fixed_io_mio,
  inout           fixed_io_ps_clk,
  inout           fixed_io_ps_porb,
  inout           fixed_io_ps_srstb,

  // AD9361 LVDS 
  input           rx_clk_in_p,     // DATA_CLK
  input           rx_clk_in_n,
  input           rx_frame_in_p,   // RX_FRAME
  input           rx_frame_in_n,
  input   [ 5:0]  rx_data_in_p,    // RX_D[5:0]
  input   [ 5:0]  rx_data_in_n,
  output          tx_clk_out_p,    // FB_CLK
  output          tx_clk_out_n,
  output          tx_frame_out_p,  // TX_FRAME
  output          tx_frame_out_n,
  output  [ 5:0]  tx_data_out_p,   // TX_D[5:0]
  output  [ 5:0]  tx_data_out_n,

  // AD9361 
  output          enable,
  output          txnrx,
  inout           gpio_resetb,     // RESETB
  inout           gpio_sync,       // SYNC_IN
  inout           gpio_en_agc,     // EN_AGC
  inout   [ 3:0]  gpio_ctl,        // CTRL_IN[3:0]
  inout   [ 7:0]  gpio_status,     // CTRL_OUT[7:0]

  // AD9361 SPI (PS SPI0 via EMIO)
  output          spi_csn,
  output          spi_clk,
  output          spi_mosi,
  input           spi_miso
);

  wire    [63:0]  gpio_i;
  wire    [63:0]  gpio_o;
  wire    [63:0]  gpio_t;

    // EMIO GPIO[46:32] <-> AD9361
    // 46:resetb(100) 45:sync(99) 44:en_agc(98) 43~40:ctl  39~32:status
  ad_iobuf #(
    .DATA_WIDTH(15)
  ) i_iobuf_gpio (
    .dio_t (gpio_t[46:32]),
    .dio_i (gpio_o[46:32]),
    .dio_o (gpio_i[46:32]),
    .dio_p ({ gpio_resetb,
              gpio_sync,
              gpio_en_agc,
              gpio_ctl,
              gpio_status}));
              
    // unused
  assign gpio_i[31: 0] = gpio_o[31: 0];
  assign gpio_i[63:47] = gpio_o[63:47];

  system_wrapper i_system_wrapper (
    .ddr_addr (ddr_addr),
    .ddr_ba (ddr_ba),
    .ddr_cas_n (ddr_cas_n),
    .ddr_ck_n (ddr_ck_n),
    .ddr_ck_p (ddr_ck_p),
    .ddr_cke (ddr_cke),
    .ddr_cs_n (ddr_cs_n),
    .ddr_dm (ddr_dm),
    .ddr_dq (ddr_dq),
    .ddr_dqs_n (ddr_dqs_n),
    .ddr_dqs_p (ddr_dqs_p),
    .ddr_odt (ddr_odt),
    .ddr_ras_n (ddr_ras_n),
    .ddr_reset_n (ddr_reset_n),
    .ddr_we_n (ddr_we_n),
    .fixed_io_ddr_vrn (fixed_io_ddr_vrn),
    .fixed_io_ddr_vrp (fixed_io_ddr_vrp),
    .fixed_io_mio (fixed_io_mio),
    .fixed_io_ps_clk (fixed_io_ps_clk),
    .fixed_io_ps_porb (fixed_io_ps_porb),
    .fixed_io_ps_srstb (fixed_io_ps_srstb),
    .gpio_i (gpio_i),
    .gpio_o (gpio_o),
    .gpio_t (gpio_t),
    .rx_clk_in_p (rx_clk_in_p),
    .rx_clk_in_n (rx_clk_in_n),
    .rx_frame_in_p (rx_frame_in_p),
    .rx_frame_in_n (rx_frame_in_n),
    .rx_data_in_p (rx_data_in_p),
    .rx_data_in_n (rx_data_in_n),
    .tx_clk_out_p (tx_clk_out_p),
    .tx_clk_out_n (tx_clk_out_n),
    .tx_frame_out_p (tx_frame_out_p),
    .tx_frame_out_n (tx_frame_out_n),
    .tx_data_out_p (tx_data_out_p),
    .tx_data_out_n (tx_data_out_n),
    .enable (enable),
    .txnrx (txnrx),
    .up_enable (gpio_o[47]),         // Linux GPIO 101
    .up_txnrx (gpio_o[48]),          // Linux GPIO 102
    .spi0_csn (spi_csn),
    .spi0_clk (spi_clk),
    .spi0_mosi (spi_mosi),
    .spi0_miso (spi_miso));

endmodule

