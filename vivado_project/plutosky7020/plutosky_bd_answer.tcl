# plutosky_bd_answer.tcl : "수동 블록 디자인" 정답 스크립트
#   가이드 8장의 GUI 단계와 1:1 로 같은 순서/이름으로 작성했다.
#   GUI 로 직접 만든 뒤 막히거나 결과를 비교하고 싶을 때만 사용한다.
#   사용법 : Vivado Tcl Console 에서 프로젝트를 연 상태로
#            source C:/02_projects/12_SDR/vivado_project/plutosky7020/plutosky_bd_answer.tcl
#   (STEP 0 의 프로젝트 생성 부분은 이미 프로젝트가 있으면 건너뛴다)

set PLUTOSKY_DIR [file dirname [file normalize [info script]]]
set HDL         [file normalize [file join $PLUTOSKY_DIR .. hdl]]
set PRESET      [file join $PLUTOSKY_DIR plutosky_ps7_preset.tcl]

# ---------------------------------------------------------------- STEP 0 : 프로젝트 / IP 저장소
if {[catch {current_project}]} {
  create_project plutosky7020 [file join $PLUTOSKY_DIR build plutosky7020] -part xc7z020clg400-2 -force
}
set_property ip_repo_paths $HDL/library [current_project]
update_ip_catalog
create_bd_design system

# ---------------------------------------------------------------- STEP 1 : Zynq PS7
create_bd_cell -type ip -vlnv xilinx.com:ip:processing_system7:5.5 sys_ps7
source $PRESET
set_property -dict [list \
  CONFIG.PCW_EN_CLK1_PORT {1} \
  CONFIG.PCW_FPGA0_PERIPHERAL_FREQMHZ {100} \
  CONFIG.PCW_FPGA1_PERIPHERAL_FREQMHZ {200} \
  CONFIG.PCW_USE_FABRIC_INTERRUPT {1} \
  CONFIG.PCW_IRQ_F2P_INTR {1} \
  CONFIG.PCW_IRQ_F2P_MODE {REVERSE} \
  CONFIG.PCW_GPIO_EMIO_GPIO_ENABLE {1} \
  CONFIG.PCW_GPIO_EMIO_GPIO_IO {64} \
  CONFIG.PCW_SPI0_PERIPHERAL_ENABLE {1} \
  CONFIG.PCW_SPI0_SPI0_IO {EMIO} \
  CONFIG.PCW_USE_S_AXI_HP1 {1} \
  CONFIG.PCW_USE_S_AXI_HP2 {1} \
] [get_bd_cells sys_ps7]

# DDR / FIXED_IO 외부 포트 (GUI: Run Block Automation 후 포트 이름 변경)
create_bd_intf_port -mode Master -vlnv xilinx.com:interface:ddrx_rtl:1.0 ddr
create_bd_intf_port -mode Master -vlnv xilinx.com:display_processing_system7:fixedio_rtl:1.0 fixed_io
connect_bd_intf_net [get_bd_intf_ports ddr]      [get_bd_intf_pins sys_ps7/DDR]
connect_bd_intf_net [get_bd_intf_ports fixed_io] [get_bd_intf_pins sys_ps7/FIXED_IO]

# EMIO GPIO 64-bit 포트
create_bd_port -dir I -from 63 -to 0 gpio_i
create_bd_port -dir O -from 63 -to 0 gpio_o
create_bd_port -dir O -from 63 -to 0 gpio_t
connect_bd_net [get_bd_ports gpio_i] [get_bd_pins sys_ps7/GPIO_I]
connect_bd_net [get_bd_ports gpio_o] [get_bd_pins sys_ps7/GPIO_O]
connect_bd_net [get_bd_ports gpio_t] [get_bd_pins sys_ps7/GPIO_T]

# SPI0 (EMIO) : 마스터로만 쓰므로 출력 3개 + MISO 입력만 외부로, SS_I 는 1 로 고정
create_bd_port -dir O spi0_csn
create_bd_port -dir O spi0_clk
create_bd_port -dir O spi0_mosi
create_bd_port -dir I spi0_miso
connect_bd_net [get_bd_ports spi0_csn]  [get_bd_pins sys_ps7/SPI0_SS_O]
connect_bd_net [get_bd_ports spi0_clk]  [get_bd_pins sys_ps7/SPI0_SCLK_O]
connect_bd_net [get_bd_ports spi0_mosi] [get_bd_pins sys_ps7/SPI0_MOSI_O]
connect_bd_net [get_bd_ports spi0_miso] [get_bd_pins sys_ps7/SPI0_MISO_I]
create_bd_cell -type ip -vlnv xilinx.com:ip:xlconstant:1.1 spi0_ss_vcc
set_property CONFIG.CONST_VAL {1} [get_bd_cells spi0_ss_vcc]
connect_bd_net [get_bd_pins spi0_ss_vcc/dout] [get_bd_pins sys_ps7/SPI0_SS_I]

# ---------------------------------------------------------------- STEP 2 : 클럭 / 리셋
create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset:5.0 sys_rstgen
set_property CONFIG.C_EXT_RST_WIDTH {1} [get_bd_cells sys_rstgen]
connect_bd_net [get_bd_pins sys_ps7/FCLK_CLK0]     [get_bd_pins sys_rstgen/slowest_sync_clk]
connect_bd_net [get_bd_pins sys_ps7/FCLK_RESET0_N] [get_bd_pins sys_rstgen/ext_reset_in]
connect_bd_net [get_bd_pins sys_ps7/FCLK_CLK0]     [get_bd_pins sys_ps7/M_AXI_GP0_ACLK]
connect_bd_net [get_bd_pins sys_ps7/FCLK_CLK0]     [get_bd_pins sys_ps7/S_AXI_HP1_ACLK]
connect_bd_net [get_bd_pins sys_ps7/FCLK_CLK0]     [get_bd_pins sys_ps7/S_AXI_HP2_ACLK]

create_bd_cell -type ip -vlnv xilinx.com:ip:xlconstant:1.1 gnd
set_property CONFIG.CONST_VAL {0} [get_bd_cells gnd]

# ---------------------------------------------------------------- STEP 3 : axi_ad9361
create_bd_cell -type ip -vlnv analog.com:user:axi_ad9361:1.0 axi_ad9361
set_property -dict [list \
  CONFIG.ID {0} \
  CONFIG.DAC_DDS_TYPE {1} \
  CONFIG.DAC_DDS_CORDIC_DW {14} \
  CONFIG.ADC_INIT_DELAY {23} \
  CONFIG.TDD_DISABLE {1} \
] [get_bd_cells axi_ad9361]

foreach p {rx_clk_in_p rx_clk_in_n rx_frame_in_p rx_frame_in_n} {
  create_bd_port -dir I $p ; connect_bd_net [get_bd_ports $p] [get_bd_pins axi_ad9361/$p]
}
foreach p {rx_data_in_p rx_data_in_n} {
  create_bd_port -dir I -from 5 -to 0 $p ; connect_bd_net [get_bd_ports $p] [get_bd_pins axi_ad9361/$p]
}
foreach p {tx_clk_out_p tx_clk_out_n tx_frame_out_p tx_frame_out_n enable txnrx} {
  create_bd_port -dir O $p ; connect_bd_net [get_bd_ports $p] [get_bd_pins axi_ad9361/$p]
}
foreach p {tx_data_out_p tx_data_out_n} {
  create_bd_port -dir O -from 5 -to 0 $p ; connect_bd_net [get_bd_ports $p] [get_bd_pins axi_ad9361/$p]
}
foreach p {up_enable up_txnrx} {
  create_bd_port -dir I $p ; connect_bd_net [get_bd_ports $p] [get_bd_pins axi_ad9361/$p]
}
connect_bd_net [get_bd_pins sys_ps7/FCLK_CLK1]   [get_bd_pins axi_ad9361/delay_clk]
connect_bd_net [get_bd_pins axi_ad9361/l_clk]    [get_bd_pins axi_ad9361/clk]
connect_bd_net [get_bd_pins gnd/dout]            [get_bd_pins axi_ad9361/tdd_sync]

# ---------------------------------------------------------------- STEP 4 : 샘플 클럭 (l_clk 분주)
create_bd_cell -type ip -vlnv xilinx.com:ip:xlconcat:2.1 util_ad9361_divclk_sel_concat
set_property CONFIG.NUM_PORTS {2} [get_bd_cells util_ad9361_divclk_sel_concat]
create_bd_cell -type ip -vlnv xilinx.com:ip:util_reduced_logic:2.0 util_ad9361_divclk_sel
set_property CONFIG.C_SIZE {2} [get_bd_cells util_ad9361_divclk_sel]
create_bd_cell -type ip -vlnv analog.com:user:util_clkdiv:1.0 util_ad9361_divclk
create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset:5.0 util_ad9361_divclk_reset

connect_bd_net [get_bd_pins axi_ad9361/adc_r1_mode] [get_bd_pins util_ad9361_divclk_sel_concat/In0]
connect_bd_net [get_bd_pins axi_ad9361/dac_r1_mode] [get_bd_pins util_ad9361_divclk_sel_concat/In1]
connect_bd_net [get_bd_pins util_ad9361_divclk_sel_concat/dout] [get_bd_pins util_ad9361_divclk_sel/Op1]
connect_bd_net [get_bd_pins util_ad9361_divclk_sel/Res] [get_bd_pins util_ad9361_divclk/clk_sel]
connect_bd_net [get_bd_pins axi_ad9361/l_clk] [get_bd_pins util_ad9361_divclk/clk]
connect_bd_net [get_bd_pins util_ad9361_divclk/clk_out] [get_bd_pins util_ad9361_divclk_reset/slowest_sync_clk]
connect_bd_net [get_bd_pins sys_rstgen/peripheral_aresetn] [get_bd_pins util_ad9361_divclk_reset/ext_reset_in]

# ---------------------------------------------------------------- STEP 5 : RX 경로 (wfifo -> cpack2 -> DMA)
create_bd_cell -type ip -vlnv analog.com:user:util_wfifo:1.0 util_ad9361_adc_fifo
set_property -dict [list CONFIG.NUM_OF_CHANNELS {4} CONFIG.DIN_ADDRESS_WIDTH {4} \
  CONFIG.DIN_DATA_WIDTH {16} CONFIG.DOUT_DATA_WIDTH {16}] [get_bd_cells util_ad9361_adc_fifo]
create_bd_cell -type ip -vlnv analog.com:user:util_cpack2:1.0 util_ad9361_adc_pack
set_property -dict [list CONFIG.NUM_OF_CHANNELS {4} CONFIG.SAMPLE_DATA_WIDTH {16}] [get_bd_cells util_ad9361_adc_pack]
create_bd_cell -type ip -vlnv analog.com:user:axi_dmac:1.0 axi_ad9361_adc_dma
set_property -dict [list CONFIG.DMA_TYPE_SRC {2} CONFIG.DMA_TYPE_DEST {0} CONFIG.CYCLIC {false} \
  CONFIG.SYNC_TRANSFER_START {true} CONFIG.AXI_SLICE_SRC {false} CONFIG.AXI_SLICE_DEST {false} \
  CONFIG.DMA_2D_TRANSFER {false} CONFIG.DMA_DATA_WIDTH_SRC {64}] [get_bd_cells axi_ad9361_adc_dma]

# axi_ad9361 -> wfifo (채널 순서 i0, q0, i1, q1 -> 0, 1, 2, 3)
set ch {i0 q0 i1 q1}
for {set n 0} {$n < 4} {incr n} {
  set c [lindex $ch $n]
  connect_bd_net [get_bd_pins axi_ad9361/adc_enable_$c] [get_bd_pins util_ad9361_adc_fifo/din_enable_$n]
  connect_bd_net [get_bd_pins axi_ad9361/adc_valid_$c]  [get_bd_pins util_ad9361_adc_fifo/din_valid_$n]
  connect_bd_net [get_bd_pins axi_ad9361/adc_data_$c]   [get_bd_pins util_ad9361_adc_fifo/din_data_$n]
}
connect_bd_net [get_bd_pins axi_ad9361/l_clk] [get_bd_pins util_ad9361_adc_fifo/din_clk]
connect_bd_net [get_bd_pins axi_ad9361/rst]   [get_bd_pins util_ad9361_adc_fifo/din_rst]
connect_bd_net [get_bd_pins util_ad9361_adc_fifo/din_ovf] [get_bd_pins axi_ad9361/adc_dovf]
connect_bd_net [get_bd_pins util_ad9361_divclk/clk_out] [get_bd_pins util_ad9361_adc_fifo/dout_clk]
connect_bd_net [get_bd_pins util_ad9361_divclk_reset/peripheral_aresetn] [get_bd_pins util_ad9361_adc_fifo/dout_rstn]

# wfifo -> cpack2
for {set n 0} {$n < 4} {incr n} {
  connect_bd_net [get_bd_pins util_ad9361_adc_fifo/dout_enable_$n] [get_bd_pins util_ad9361_adc_pack/enable_$n]
  connect_bd_net [get_bd_pins util_ad9361_adc_fifo/dout_data_$n]   [get_bd_pins util_ad9361_adc_pack/fifo_wr_data_$n]
}
connect_bd_net [get_bd_pins util_ad9361_adc_fifo/dout_valid_0] [get_bd_pins util_ad9361_adc_pack/fifo_wr_en]
connect_bd_net [get_bd_pins util_ad9361_adc_pack/fifo_wr_overflow] [get_bd_pins util_ad9361_adc_fifo/dout_ovf]
connect_bd_net [get_bd_pins util_ad9361_divclk/clk_out] [get_bd_pins util_ad9361_adc_pack/clk]
connect_bd_net [get_bd_pins util_ad9361_divclk_reset/peripheral_reset] [get_bd_pins util_ad9361_adc_pack/reset]

# cpack2 -> DMA
connect_bd_intf_net [get_bd_intf_pins util_ad9361_adc_pack/packed_fifo_wr] [get_bd_intf_pins axi_ad9361_adc_dma/fifo_wr]
connect_bd_net [get_bd_pins util_ad9361_divclk/clk_out] [get_bd_pins axi_ad9361_adc_dma/fifo_wr_clk]

# ---------------------------------------------------------------- STEP 6 : TX 경로 (DMA -> upack2 -> rfifo)
create_bd_cell -type ip -vlnv analog.com:user:axi_dmac:1.0 axi_ad9361_dac_dma
set_property -dict [list CONFIG.DMA_TYPE_SRC {0} CONFIG.DMA_TYPE_DEST {1} CONFIG.CYCLIC {true} \
  CONFIG.AXI_SLICE_SRC {false} CONFIG.AXI_SLICE_DEST {false} CONFIG.DMA_2D_TRANSFER {false} \
  CONFIG.DMA_DATA_WIDTH_DEST {64}] [get_bd_cells axi_ad9361_dac_dma]
create_bd_cell -type ip -vlnv analog.com:user:util_upack2:1.0 util_ad9361_dac_upack
set_property -dict [list CONFIG.NUM_OF_CHANNELS {4} CONFIG.SAMPLE_DATA_WIDTH {16}] [get_bd_cells util_ad9361_dac_upack]
create_bd_cell -type ip -vlnv analog.com:user:util_rfifo:1.0 axi_ad9361_dac_fifo
set_property -dict [list CONFIG.DIN_ADDRESS_WIDTH {4} CONFIG.DIN_DATA_WIDTH {16} \
  CONFIG.DOUT_DATA_WIDTH {16}] [get_bd_cells axi_ad9361_dac_fifo]

connect_bd_intf_net [get_bd_intf_pins axi_ad9361_dac_dma/m_axis] [get_bd_intf_pins util_ad9361_dac_upack/s_axis]
connect_bd_net [get_bd_pins util_ad9361_divclk/clk_out] [get_bd_pins axi_ad9361_dac_dma/m_axis_aclk]

for {set n 0} {$n < 4} {incr n} {
  connect_bd_net [get_bd_pins util_ad9361_dac_upack/enable_$n] [get_bd_pins axi_ad9361_dac_fifo/din_enable_$n]
  connect_bd_net [get_bd_pins util_ad9361_dac_upack/fifo_rd_data_$n] [get_bd_pins axi_ad9361_dac_fifo/din_data_$n]
  connect_bd_net [get_bd_pins util_ad9361_dac_upack/fifo_rd_valid] [get_bd_pins axi_ad9361_dac_fifo/din_valid_in_$n]
}
connect_bd_net [get_bd_pins axi_ad9361_dac_fifo/din_valid_0] [get_bd_pins util_ad9361_dac_upack/fifo_rd_en]
connect_bd_net [get_bd_pins util_ad9361_dac_upack/fifo_rd_underflow] [get_bd_pins axi_ad9361_dac_fifo/din_unf]
connect_bd_net [get_bd_pins util_ad9361_divclk/clk_out] [get_bd_pins util_ad9361_dac_upack/clk]
connect_bd_net [get_bd_pins util_ad9361_divclk_reset/peripheral_reset] [get_bd_pins util_ad9361_dac_upack/reset]
connect_bd_net [get_bd_pins util_ad9361_divclk/clk_out] [get_bd_pins axi_ad9361_dac_fifo/din_clk]
connect_bd_net [get_bd_pins util_ad9361_divclk_reset/peripheral_aresetn] [get_bd_pins axi_ad9361_dac_fifo/din_rstn]

for {set n 0} {$n < 4} {incr n} {
  set c [lindex $ch $n]
  connect_bd_net [get_bd_pins axi_ad9361_dac_fifo/dout_enable_$n] [get_bd_pins axi_ad9361/dac_enable_$c]
  connect_bd_net [get_bd_pins axi_ad9361_dac_fifo/dout_valid_$n]  [get_bd_pins axi_ad9361/dac_valid_$c]
  connect_bd_net [get_bd_pins axi_ad9361_dac_fifo/dout_data_$n]   [get_bd_pins axi_ad9361/dac_data_$c]
}
connect_bd_net [get_bd_pins axi_ad9361/l_clk] [get_bd_pins axi_ad9361_dac_fifo/dout_clk]
connect_bd_net [get_bd_pins axi_ad9361/rst]   [get_bd_pins axi_ad9361_dac_fifo/dout_rst]
connect_bd_net [get_bd_pins axi_ad9361_dac_fifo/dout_unf] [get_bd_pins axi_ad9361/dac_dunf]

# ---------------------------------------------------------------- STEP 7 : AXI 버스 (CPU 제어 / 메모리)
create_bd_cell -type ip -vlnv xilinx.com:ip:axi_interconnect:2.1 axi_cpu_interconnect
set_property CONFIG.NUM_MI {3} [get_bd_cells axi_cpu_interconnect]
connect_bd_intf_net [get_bd_intf_pins sys_ps7/M_AXI_GP0] [get_bd_intf_pins axi_cpu_interconnect/S00_AXI]
connect_bd_intf_net [get_bd_intf_pins axi_cpu_interconnect/M00_AXI] [get_bd_intf_pins axi_ad9361/s_axi]
connect_bd_intf_net [get_bd_intf_pins axi_cpu_interconnect/M01_AXI] [get_bd_intf_pins axi_ad9361_adc_dma/s_axi]
connect_bd_intf_net [get_bd_intf_pins axi_cpu_interconnect/M02_AXI] [get_bd_intf_pins axi_ad9361_dac_dma/s_axi]

create_bd_cell -type ip -vlnv xilinx.com:ip:smartconnect:1.0 axi_hp1_interconnect
set_property -dict [list CONFIG.NUM_SI {1} CONFIG.NUM_MI {1}] [get_bd_cells axi_hp1_interconnect]
connect_bd_intf_net [get_bd_intf_pins axi_ad9361_adc_dma/m_dest_axi] [get_bd_intf_pins axi_hp1_interconnect/S00_AXI]
connect_bd_intf_net [get_bd_intf_pins axi_hp1_interconnect/M00_AXI] [get_bd_intf_pins sys_ps7/S_AXI_HP1]

create_bd_cell -type ip -vlnv xilinx.com:ip:smartconnect:1.0 axi_hp2_interconnect
set_property -dict [list CONFIG.NUM_SI {1} CONFIG.NUM_MI {1}] [get_bd_cells axi_hp2_interconnect]
connect_bd_intf_net [get_bd_intf_pins axi_ad9361_dac_dma/m_src_axi] [get_bd_intf_pins axi_hp2_interconnect/S00_AXI]
connect_bd_intf_net [get_bd_intf_pins axi_hp2_interconnect/M00_AXI] [get_bd_intf_pins sys_ps7/S_AXI_HP2]

# 100 MHz(FCLK0) 클럭 / 리셋을 AXI 쪽 모든 핀에
foreach p {axi_cpu_interconnect/ACLK axi_cpu_interconnect/S00_ACLK axi_cpu_interconnect/M00_ACLK \
           axi_cpu_interconnect/M01_ACLK axi_cpu_interconnect/M02_ACLK \
           axi_ad9361/s_axi_aclk axi_ad9361_adc_dma/s_axi_aclk axi_ad9361_dac_dma/s_axi_aclk \
           axi_ad9361_adc_dma/m_dest_axi_aclk axi_ad9361_dac_dma/m_src_axi_aclk \
           axi_hp1_interconnect/aclk axi_hp2_interconnect/aclk} {
  connect_bd_net [get_bd_pins sys_ps7/FCLK_CLK0] [get_bd_pins $p]
}
foreach p {axi_cpu_interconnect/ARESETN axi_cpu_interconnect/S00_ARESETN axi_cpu_interconnect/M00_ARESETN \
           axi_cpu_interconnect/M01_ARESETN axi_cpu_interconnect/M02_ARESETN \
           axi_ad9361/s_axi_aresetn axi_ad9361_adc_dma/s_axi_aresetn axi_ad9361_dac_dma/s_axi_aresetn \
           axi_ad9361_adc_dma/m_dest_axi_aresetn axi_ad9361_dac_dma/m_src_axi_aresetn \
           axi_hp1_interconnect/aresetn axi_hp2_interconnect/aresetn} {
  connect_bd_net [get_bd_pins sys_rstgen/peripheral_aresetn] [get_bd_pins $p]
}

# ---------------------------------------------------------------- STEP 8 : 인터럽트
create_bd_cell -type ip -vlnv xilinx.com:ip:xlconcat:2.1 sys_concat_intc
set_property CONFIG.NUM_PORTS {16} [get_bd_cells sys_concat_intc]
connect_bd_net [get_bd_pins sys_concat_intc/dout] [get_bd_pins sys_ps7/IRQ_F2P]
for {set n 0} {$n < 16} {incr n} {
  if {$n == 12} {
    connect_bd_net [get_bd_pins axi_ad9361_dac_dma/irq] [get_bd_pins sys_concat_intc/In12]
  } elseif {$n == 13} {
    connect_bd_net [get_bd_pins axi_ad9361_adc_dma/irq] [get_bd_pins sys_concat_intc/In13]
  } else {
    connect_bd_net [get_bd_pins gnd/dout] [get_bd_pins sys_concat_intc/In$n]
  }
}

# ---------------------------------------------------------------- STEP 9 : 주소 지정
assign_bd_address
set_property offset 0x79020000 [get_bd_addr_segs -of_objects [get_bd_addr_spaces sys_ps7/Data] -filter {NAME =~ "*axi_ad9361_*" && NAME !~ "*dma*"}]
set_property range  64K        [get_bd_addr_segs -of_objects [get_bd_addr_spaces sys_ps7/Data] -filter {NAME =~ "*axi_ad9361_*" && NAME !~ "*dma*"}]
set_property offset 0x7C400000 [get_bd_addr_segs -of_objects [get_bd_addr_spaces sys_ps7/Data] -filter {NAME =~ "*adc_dma*"}]
set_property offset 0x7C420000 [get_bd_addr_segs -of_objects [get_bd_addr_spaces sys_ps7/Data] -filter {NAME =~ "*dac_dma*"}]

# ---------------------------------------------------------------- STEP 10 : 검증 / 저장
validate_bd_design
save_bd_design
