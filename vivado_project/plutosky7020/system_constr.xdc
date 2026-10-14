# system_constr.xdc  (핀 번호 <..> 는 회로도 ZYNQ_PL_BANK 시트에서 채운다)
# 가정: AD9361 이 연결된 PL 뱅크 VCCO = 1.8 V (보드에 2.5 V 레일 없음 → 8.5 절 참고)
#       HR 뱅크 + 1.8 V 에서는 LVDS_25 를 쓰고 DIFF_TERM 은 사용하지 않는다.

# ---- RX (AD9361 → FPGA) ----
set_property -dict {PACKAGE_PIN <DATA_CLK_P>  IOSTANDARD LVDS_25} [get_ports rx_clk_in_p]
set_property -dict {PACKAGE_PIN <DATA_CLK_N>  IOSTANDARD LVDS_25} [get_ports rx_clk_in_n]
set_property -dict {PACKAGE_PIN <RX_FRAME_P>  IOSTANDARD LVDS_25} [get_ports rx_frame_in_p]
set_property -dict {PACKAGE_PIN <RX_FRAME_N>  IOSTANDARD LVDS_25} [get_ports rx_frame_in_n]
set_property -dict {PACKAGE_PIN <RX_D0_P>     IOSTANDARD LVDS_25} [get_ports {rx_data_in_p[0]}]
set_property -dict {PACKAGE_PIN <RX_D0_N>     IOSTANDARD LVDS_25} [get_ports {rx_data_in_n[0]}]
#   … RX_D1 ~ RX_D5 동일 패턴 …

# ---- TX (FPGA → AD9361) ----
set_property -dict {PACKAGE_PIN <FB_CLK_P>    IOSTANDARD LVDS_25} [get_ports tx_clk_out_p]
set_property -dict {PACKAGE_PIN <FB_CLK_N>    IOSTANDARD LVDS_25} [get_ports tx_clk_out_n]
set_property -dict {PACKAGE_PIN <TX_FRAME_P>  IOSTANDARD LVDS_25} [get_ports tx_frame_out_p]
set_property -dict {PACKAGE_PIN <TX_FRAME_N>  IOSTANDARD LVDS_25} [get_ports tx_frame_out_n]
set_property -dict {PACKAGE_PIN <TX_D0_P>     IOSTANDARD LVDS_25} [get_ports {tx_data_out_p[0]}]
set_property -dict {PACKAGE_PIN <TX_D0_N>     IOSTANDARD LVDS_25} [get_ports {tx_data_out_n[0]}]
#   … TX_D1 ~ TX_D5 동일 패턴 …

# ---- 제어 / SPI ----
#   LVDS 와 같은 뱅크 : LVCMOS25 로 선언 (Vivado 뱅크 전압 DRC 충돌 방지)
#   LVDS 가 없는 1.8 V 뱅크 : LVCMOS18
set_property -dict {PACKAGE_PIN <ENABLE>      IOSTANDARD LVCMOS25} [get_ports enable]
set_property -dict {PACKAGE_PIN <TXNRX>       IOSTANDARD LVCMOS25} [get_ports txnrx]
set_property -dict {PACKAGE_PIN <RF_RESET>    IOSTANDARD LVCMOS25} [get_ports gpio_resetb]
set_property -dict {PACKAGE_PIN <SYNC>        IOSTANDARD LVCMOS25} [get_ports gpio_sync]
set_property -dict {PACKAGE_PIN <EN_AGC>      IOSTANDARD LVCMOS25} [get_ports gpio_en_agc]
set_property -dict {PACKAGE_PIN <CTRL_IN0>    IOSTANDARD LVCMOS25} [get_ports {gpio_ctl[0]}]
#   … CTRL_IN1~3 → gpio_ctl[1..3],  CTRL_OUT0~7 → gpio_status[0..7] …
set_property -dict {PACKAGE_PIN <SPI_CS>      IOSTANDARD LVCMOS25 PULLTYPE PULLUP} [get_ports spi_csn]
set_property -dict {PACKAGE_PIN <SPI_CLK>     IOSTANDARD LVCMOS25} [get_ports spi_clk]
set_property -dict {PACKAGE_PIN <SPI_MOSI>    IOSTANDARD LVCMOS25} [get_ports spi_mosi]
set_property -dict {PACKAGE_PIN <SPI_MISO>    IOSTANDARD LVCMOS25} [get_ports spi_miso]

# ---- 클럭 : DATA_CLK 최대 245.76 MHz (2R2T, 61.44 MSPS) → 4 ns 로 제약 ----
create_clock -name rx_clk -period 4 [get_ports rx_clk_in_p]
