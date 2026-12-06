# SDR 보드 HW 설계 사양서 (초안)

2026-12-06 작성. Zynq-7020과 AD9361로 SDR 보드 전체를 직접 설계하기 위한 기준 문서입니다.
기능 요구는 [SDR 기능 정의서](requirements.md)를 따르고, 회로 구조는 참고 보드 회로도
[`schematic_SDR.pdf`](references/board/schematic_SDR.pdf) (15장)에서 출발합니다.
KiCad 프로젝트는 [`hw/SDR/`](../hw/SDR/)에 있습니다.

표기 규칙은 다음과 같습니다.

- **미정**: 팀이 결정해야 하는 값
- **확인 필요**: 참고 회로도 PDF의 텍스트로만 읽은 값. 실물 측정이나 회로도 원본으로 확인해야 함
- 참고 페이지 `p.N`은 `schematic_SDR.pdf`의 N번째 장

## 1. 설계 원칙

1. 참고 보드의 회로 구조를 기본값으로 두고, 바꾸는 부분만 3절 결정표에서 정합니다.
2. AD9361과 Zynq PL 사이 핀 배치는 현재 [`system_constr.xdc`](../vivado_project/sdr/sdr.srcs/constrs_1/new/system_constr.xdc)를 유지합니다.
   이렇게 하면 지금의 HDL과 bare-metal 펌웨어를 새 보드에서 그대로 쓸 수 있습니다.
   핀을 바꾸면 XDC도 같은 커밋에서 함께 고칩니다.
3. 회로도의 넷 이름은 XDC 포트 이름과 맞춥니다. 예: `rx_data_in_p[0]` → 넷 `RX_DATA_IN_P0`
4. 회로도 작성은 전원 → Zynq 코어와 부팅 → DDR3 → AD9361 → 주변장치 순서로 진행합니다.

## 2. 블록 구성

| 블록 | 참고 보드 구성 | 참고 | 새 보드 | KiCad 시트 |
| --- | --- | --- | --- | --- |
| 전원 입력 | USB-C 2개(JTAG, OTG), 5V 전원 전환 (AO3407A, AO3400A) | p.1 | 미정 (HD-05) | `Power_Input` |
| Zynq 전원 | TPS82130 4개: 1.0 / 1.8 / 1.35 / 3.3 V, PG 연쇄 | p.2 | 유지 | `Power_Zynq` |
| Zynq 전원 핀 | XC7Z020-1CLG400 전원·GND 유닛, 디커플링 | p.3 | 유지 | `Zynq_Power` |
| 설정, 부팅 | Bank 0, JTAG, 2P 부팅 스위치, QSPI, LED | p.4 | 유지 | `Zynq_Config` |
| DDR3 | PS DDR 포트 502, 32 bit | p.5 | 용량 미정 (HD-07) | `DDR3` |
| 이더넷 | RTL8211E, RGMII | p.6 | 유지 | `Ethernet` |
| PL 뱅크 | Bank 13 / 34 / 35 | p.7 | VCCO 미정 (HD-06) | `Zynq_PL` |
| PS MIO | Bank 500 (3.3 V), 501 (1.8 V) | p.8 | 유지 | `Zynq_PS_MIO` |
| SD 카드 | microSD, TXS02612 레벨 변환 | p.9 | 유지 | `SD_Card` |
| JTAG, UART | FT2232HL, 12 MHz | p.10 | 유지 | `USB_JTAG_UART` |
| USB OTG | USB3320, 24 MHz | p.11 | 미정 (HD-10) | `USB_OTG` |
| AD9361 전원 | TPS82130 1.6 V, TPS7A9201 2개로 1.3 V A/B | p.12, p.14 | 유지 | `AD9361_Power` |
| AD9361 디지털 | LVDS P0/P1, SPI, CTRL | p.13 | 유지 | `AD9361_Digital` |
| AD9361 RF | RX1A, RX2A, TX1A, TX2A, 발룬 TC1-1-13M+ | p.15 | 미정 (HD-02, HD-03) | `AD9361_RF` |
| 클럭 | PS_CLK, AD9361 기준 클럭 | p.4, p.15 | 미정 (HD-04) | `Clocks` |

## 3. 변경점 결정표

회로도를 그리기 전에 채웁니다. 결정 칸에 날짜와 결정 내용을 적습니다.

| ID | 항목 | 참고 보드 | 선택지 | 결정 |
| --- | --- | --- | --- | --- |
| HD-01 | RX 입력 수 | RX1A, RX2A 2개 | 2 RX 유지 (HW-04) | 미정 |
| HD-02 | TX 경로 | TX1A, TX2A 발룬 | 포함 (EXT-04 대비) / 제외 | 미정 |
| HD-03 | RF 프런트엔드 | 발룬만 확인됨. 기존 문서의 "PA 포함"은 회로도 15장에서 찾지 못함 (확인 필요) | 발룬만 / LNA, SAW 필터, RF 스위치 추가 | 미정 |
| HD-04 | 기준 클럭 | 확인 필요 | XTAL / TCXO / 외부 10 MHz 입력. EXT-03 다중 보드 동기에는 외부 입력이 필요 | 미정 |
| HD-05 | 전원 입력 | USB-C 5V | USB-C PD / DC 잭 12V + 벅 | 미정 |
| HD-06 | Bank 34/35 VCCO, AD9361 VDD_INTERFACE | VDD_INTERFACE 1.8V, Bank 34 확인 필요 | 5절 선택지 A / B | 미정 |
| HD-07 | DDR3 용량 | 32 bit (데이터 D0~D31), 칩 구성 확인 필요 | 512 MB / 1 GB | 미정 |
| HD-08 | 부팅 | QSPI + microSD | 유지 | 미정 |
| HD-09 | 이더넷 | 1 GbE RTL8211E | 유지 / 다른 PHY | 미정 |
| HD-10 | USB OTG | USB3320 | 유지 / 제외 | 미정 |
| HD-11 | 디버그 | FT2232H 온보드 JTAG + UART | 유지 / 외부 JTAG 헤더만 | 미정 |
| HD-12 | 기판 크기, 커넥터 위치 | 확인 필요 | 케이스 기준 | 미정 |
| HD-13 | 층수, 제조사 | 확인 필요 | 6층 이상 (7절) | 미정 |

`requirements.md`의 HW-09 "DDR 용량 1GHz"는 단위가 맞지 않습니다. HD-07을 정할 때 함께 고칩니다.

## 4. 전원 트리 (참고 보드)

| 레일 | 소자 | 용도 | 비고 |
| --- | --- | --- | --- |
| VCC5V | USB-C 입력, 전원 전환 | 전체 입력 | p.1 |
| VCC1V0 | TPS82130 (U5) | VCCINT, VCCBRAM, VCCPINT | p.2 |
| VCC1V8 | TPS82130 (U7) | VCCAUX, VCCPAUX, MIO Bank 501, AD9361 VDD_INTERFACE (페라이트 L3) | p.2, p.12 |
| VCC1V35 | TPS82130 (U6) | DDR3L, VCCO_DDR_502 | p.2. VTT, VREF 구성 확인 필요 |
| VCC3V3 | TPS82130 (U8) | MIO Bank 500, 주변장치, AD9361 VDD_GPO (페라이트 L4) | p.2, p.12 |
| VCC1V6 | TPS82130 (U11) | AD9361 1.3V LDO 전단으로 추정 | p.12. LDO 입력 레일 확인 필요 |
| 1V3_A, 1V3_B | TPS7A9201 (IC5, IC4) | AD9361 아날로그 1.3V | p.12, p.14 |

- 전원 순서는 PG 신호를 다음 레일의 EN에 연결하는 연쇄입니다: 1.0 → 1.8 → 1.35 → 3.3 V (텍스트 기준, 확인 필요).
  UG933과 DS187의 권장 순서(VCCINT → VCCBRAM → VCCAUX → VCCO)와 맞는지 확인합니다.
- 레일별 전류는 **미정**입니다. Xilinx Power Estimator(XPE)와 AD9361 소비 전류로 계산한 뒤 소자 정격과 비교합니다.
  TPS82130의 출력 정격은 3 A입니다.

## 5. Zynq I/O 뱅크와 VCCO

Vivado 2022.2에서 `xc7z020clg400-1` 패키지 정보로 XDC 핀의 뱅크를 확인했습니다.

| 뱅크 | 사용자 I/O | 용도 | XDC IOSTANDARD | 필요한 VCCO | VCCO 핀 |
| --- | ---: | --- | --- | --- | --- |
| 500 (MIO) | - | QSPI, 부팅 스트랩, LED | - | 3.3 V (참고 회로도 주석) | - |
| 501 (MIO) | - | ETH RGMII, USB ULPI, SD, UART | - | 1.8 V (참고 회로도 주석) | - |
| 502 (DDR) | - | DDR3L | - | 1.35 V | - |
| 34 (HR) | 50 중 45 사용 | AD9361 LVDS 16쌍 + 제어, SPI 13핀 | LVDS_25 32, LVCMOS25 13 | 2.5 V | N19, R15, T18, V14, W17, Y20 |
| 35 (HR) | 50 중 8 사용 | AD9361 CTRL_IN 3핀, CTRL_OUT 5핀 | LVCMOS18 8 | 1.8 V | C19, F18, H14, J17, K20, M16 |
| 13 (HR) | 25 중 0 사용 | 미사용 | - | 미정 | T8, U11, W7, Y10 |

### 확인해야 할 문제

참고 보드 전원 시트(p.2, p.12)에서 2.5 V 레일을 찾지 못했습니다. AD9361 VDD_INTERFACE는 1.8 V입니다.
또 AD9361 쪽 CTRL과 SPI 핀은 모두 VDD_INTERFACE 한 전압으로 동작하는데, XDC에서는 이 신호들이
Bank 34(LVCMOS25)와 Bank 35(LVCMOS18)로 나뉘어 있습니다. 따라서 참고 보드의 Bank 34 실제 VCCO는
1.8 V일 가능성이 있고, XDC의 `_25` 표준은 이름만 맞춘 것일 수 있습니다 (확인 필요).

7-series HR 뱅크에서 LVDS_25 **출력**은 VCCO 2.5 V를 요구합니다 (UG471, DS187).
`DIFF_TERM FALSE`인 LVDS **입력**(RX 쪽)은 다른 VCCO에서도 쓸 수 있습니다.
Bank 34가 1.8 V라면 FB_CLK, TX_FRAME, TX_D 출력은 규격 밖에서 동작하는 셈입니다.

먼저 참고 보드 실물에서 Bank 34 VCCO 핀(위 표) 옆 디커플링 커패시터 전압을 측정합니다.

| 선택지 | 내용 | 장점 | 단점 |
| --- | --- | --- | --- |
| A (권장) | Bank 34, 35 VCCO와 AD9361 VDD_INTERFACE를 모두 2.5 V로. XDC의 LVCMOS18 8개를 LVCMOS25로 바꾸고 핀 위치는 유지 | LVDS 출력이 규격 안. 전압 하나로 통일 | 2.5 V 레일 추가. AD9361 LVDS 모드의 VDD_INTERFACE 허용 범위를 데이터시트와 UG-570에서 확인 필요 |
| B | 참고 보드와 같은 1.8 V | XDC 변경 없음. 검증된 구성 복제 | TX LVDS 출력이 규격 밖. 2 RX 수신만 쓸 때도 FB_CLK는 출력됨 |

Bank 34에는 여유 I/O가 5개뿐이므로, 새 신호는 Bank 35나 Bank 13에 배치합니다.

## 6. AD9361 ↔ Zynq PL 핀 배치 (XDC 기준)

`system_constr.xdc`의 53개 핀입니다. LVDS P/N 극성은 모두 Zynq의 `_P`/`_N` 핀과 맞습니다.

| 그룹 | XDC 포트 | Zynq 핀 | 뱅크 | IOSTANDARD | 핀 기능 |
| --- | --- | --- | --- | --- | --- |
| RX LVDS | `rx_clk_in_p` | U18 | 34 | LVDS_25 | `IO_L12P_T1_MRCC_34` |
| RX LVDS | `rx_clk_in_n` | U19 | 34 | LVDS_25 | `IO_L12N_T1_MRCC_34` |
| RX LVDS | `rx_frame_in_p` | Y16 | 34 | LVDS_25 | `IO_L7P_T1_34` |
| RX LVDS | `rx_frame_in_n` | Y17 | 34 | LVDS_25 | `IO_L7N_T1_34` |
| RX LVDS | `rx_data_in_p[0]` | Y18 | 34 | LVDS_25 | `IO_L17P_T2_34` |
| RX LVDS | `rx_data_in_n[0]` | Y19 | 34 | LVDS_25 | `IO_L17N_T2_34` |
| RX LVDS | `rx_data_in_p[1]` | T16 | 34 | LVDS_25 | `IO_L9P_T1_DQS_34` |
| RX LVDS | `rx_data_in_n[1]` | U17 | 34 | LVDS_25 | `IO_L9N_T1_DQS_34` |
| RX LVDS | `rx_data_in_p[2]` | V20 | 34 | LVDS_25 | `IO_L16P_T2_34` |
| RX LVDS | `rx_data_in_n[2]` | W20 | 34 | LVDS_25 | `IO_L16N_T2_34` |
| RX LVDS | `rx_data_in_p[3]` | T17 | 34 | LVDS_25 | `IO_L20P_T3_34` |
| RX LVDS | `rx_data_in_n[3]` | R18 | 34 | LVDS_25 | `IO_L20N_T3_34` |
| RX LVDS | `rx_data_in_p[4]` | T20 | 34 | LVDS_25 | `IO_L15P_T2_DQS_34` |
| RX LVDS | `rx_data_in_n[4]` | U20 | 34 | LVDS_25 | `IO_L15N_T2_DQS_34` |
| RX LVDS | `rx_data_in_p[5]` | W18 | 34 | LVDS_25 | `IO_L22P_T3_34` |
| RX LVDS | `rx_data_in_n[5]` | W19 | 34 | LVDS_25 | `IO_L22N_T3_34` |
| TX LVDS | `tx_clk_out_p` | U14 | 34 | LVDS_25 | `IO_L11P_T1_SRCC_34` |
| TX LVDS | `tx_clk_out_n` | U15 | 34 | LVDS_25 | `IO_L11N_T1_SRCC_34` |
| TX LVDS | `tx_frame_out_p` | V16 | 34 | LVDS_25 | `IO_L18P_T2_34` |
| TX LVDS | `tx_frame_out_n` | W16 | 34 | LVDS_25 | `IO_L18N_T2_34` |
| TX LVDS | `tx_data_out_p[0]` | V15 | 34 | LVDS_25 | `IO_L10P_T1_34` |
| TX LVDS | `tx_data_out_n[0]` | W15 | 34 | LVDS_25 | `IO_L10N_T1_34` |
| TX LVDS | `tx_data_out_p[1]` | V12 | 34 | LVDS_25 | `IO_L4P_T0_34` |
| TX LVDS | `tx_data_out_n[1]` | W13 | 34 | LVDS_25 | `IO_L4N_T0_34` |
| TX LVDS | `tx_data_out_p[2]` | W14 | 34 | LVDS_25 | `IO_L8P_T1_34` |
| TX LVDS | `tx_data_out_n[2]` | Y14 | 34 | LVDS_25 | `IO_L8N_T1_34` |
| TX LVDS | `tx_data_out_p[3]` | T12 | 34 | LVDS_25 | `IO_L2P_T0_34` |
| TX LVDS | `tx_data_out_n[3]` | U12 | 34 | LVDS_25 | `IO_L2N_T0_34` |
| TX LVDS | `tx_data_out_p[4]` | T11 | 34 | LVDS_25 | `IO_L1P_T0_34` |
| TX LVDS | `tx_data_out_n[4]` | T10 | 34 | LVDS_25 | `IO_L1N_T0_34` |
| TX LVDS | `tx_data_out_p[5]` | U13 | 34 | LVDS_25 | `IO_L3P_T0_DQS_PUDC_B_34` |
| TX LVDS | `tx_data_out_n[5]` | V13 | 34 | LVDS_25 | `IO_L3N_T0_DQS_34` |
| 제어 | `enable` | T15 | 34 | LVCMOS25 | `IO_L5N_T0_34` |
| 제어 | `txnrx` | P18 | 34 | LVCMOS25 | `IO_L23N_T3_34` |
| 제어 | `gpio_resetb` | R19 | 34 | LVCMOS25 | `IO_0_34` |
| 제어 | `gpio_sync` | T19 | 34 | LVCMOS25 | `IO_25_34` |
| 제어 | `gpio_en_agc` | P20 | 34 | LVCMOS25 | `IO_L14N_T2_SRCC_34` |
| CTRL_IN | `gpio_ctl[0]` | J19 | 35 | LVCMOS18 | `IO_L10N_T1_AD11N_35` |
| CTRL_IN | `gpio_ctl[1]` | K14 | 35 | LVCMOS18 | `IO_L20P_T3_AD6P_35` |
| CTRL_IN | `gpio_ctl[2]` | R14 | 34 | LVCMOS25 | `IO_L6N_T0_VREF_34` |
| CTRL_IN | `gpio_ctl[3]` | J20 | 35 | LVCMOS18 | `IO_L17P_T2_AD5P_35` |
| CTRL_OUT | `gpio_status[0]` | L20 | 35 | LVCMOS18 | `IO_L9N_T1_DQS_AD3N_35` |
| CTRL_OUT | `gpio_status[1]` | L19 | 35 | LVCMOS18 | `IO_L9P_T1_DQS_AD3P_35` |
| CTRL_OUT | `gpio_status[2]` | K19 | 35 | LVCMOS18 | `IO_L10P_T1_AD11P_35` |
| CTRL_OUT | `gpio_status[3]` | T14 | 34 | LVCMOS25 | `IO_L5P_T0_34` |
| CTRL_OUT | `gpio_status[4]` | P15 | 34 | LVCMOS25 | `IO_L24P_T3_34` |
| CTRL_OUT | `gpio_status[5]` | M20 | 35 | LVCMOS18 | `IO_L7N_T1_AD2N_35` |
| CTRL_OUT | `gpio_status[6]` | M19 | 35 | LVCMOS18 | `IO_L7P_T1_AD2P_35` |
| CTRL_OUT | `gpio_status[7]` | N20 | 34 | LVCMOS25 | `IO_L14P_T2_SRCC_34` |
| SPI | `spi_csn` | R17 | 34 | LVCMOS25 | `IO_L19N_T3_VREF_34` |
| SPI | `spi_clk` | V18 | 34 | LVCMOS25 | `IO_L21N_T3_DQS_34` |
| SPI | `spi_mosi` | P16 | 34 | LVCMOS25 | `IO_L24N_T3_34` |
| SPI | `spi_miso` | V17 | 34 | LVCMOS25 | `IO_L21P_T3_DQS_34` |

- `rx_clk_in`(AD9361 DATA_CLK)은 MRCC 핀, `tx_clk_out`(FB_CLK)은 SRCC 핀에 있습니다. 클럭 입력은 반드시 MRCC/SRCC 핀에 둡니다.
- `R14`(`IO_L6N_T0_VREF_34`)와 `R17`(`IO_L19N_T3_VREF_34`)은 VREF 겸용 핀입니다. 내부 VREF를 쓰거나 VREF가 필요 없는 표준만 쓰면 일반 I/O로 써도 됩니다.
- `U13`은 `PUDC_B` 겸용 핀입니다. PUDC_B는 설정 중 풀업 동작을 정하는 핀이므로 보드에서 이 핀의 상태를 확인합니다 (UG470).

## 7. 기판 조건 (미정)

| 항목 | 기준 | 비고 |
| --- | --- | --- |
| 층수 | 6층 이상 | CLG400 0.8 mm BGA, DDR3, RF |
| 임피던스 | RF 50 Ω 단일, LVDS 100 Ω 차동, USB 90 Ω 차동, ETH MDI 100 Ω 차동, DDR3 단일 40~50 Ω | 제조사 적층표로 선폭 확정 |
| BGA 비아 | 제조사 최소 드릴, 링 폭 확인 | 0.8 mm 피치 dog-bone 가능 여부 |
| 조립 | Zynq, AD9361, DDR3 BGA | 조립 서비스 필요 |
| 길이 맞춤 | DDR3 바이트 레인, AD9361 LVDS 버스 | 규칙은 PCB 단계에서 정의 |

## 8. KiCad 프로젝트 구조

[`SDR.kicad_sch`](../hw/SDR/SDR.kicad_sch) 루트 시트(A3)에 15개 계층 시트를 4개 열로 배치했습니다.
각 시트에는 들어갈 내용과 참고 페이지를 적은 메모만 있고, 부품은 아직 없습니다.

| 열 | 시트 | 파일 |
| --- | --- | --- |
| 전원 | Power_Input, Power_Zynq, Clocks | `power_input`, `power_zynq`, `clocks` |
| Zynq | Zynq_Power, Zynq_Config, Zynq_PS_MIO, Zynq_PL | `zynq_power`, `zynq_config`, `zynq_ps_mio`, `zynq_pl` |
| 메모리, 주변장치 | DDR3, Ethernet, SD_Card, USB_JTAG_UART, USB_OTG | `ddr3`, `ethernet`, `sd_card`, `usb_jtag_uart`, `usb_otg` |
| AD9361 | AD9361_Power, AD9361_Digital, AD9361_RF | `ad9361_power`, `ad9361_digital`, `ad9361_rf` |

라이브러리 계획은 다음과 같습니다.

- 프로젝트 전용 라이브러리 `hw/SDR/lib/SDR.kicad_sym`, `hw/SDR/lib/SDR.pretty`를 만들어 프로젝트 라이브러리 표에 등록합니다.
- XC7Z020-CLG400은 KiCad 기본 라이브러리를 먼저 확인합니다. 없으면 AMD 패키지 핀 파일로 다중 유닛 심볼을 만듭니다.
- AD9361(BC-144, 10 × 10 mm, 0.8 mm 피치)은 ADI 데이터시트 핀 표로 심볼과 풋프린트를 만듭니다.
- 직접 만든 심볼은 핀 번호를 데이터시트와 두 사람이 교차 확인합니다.

## 9. 참고 문서

| 문서 | 용도 |
| --- | --- |
| AMD UG585 Zynq-7000 TRM | MIO, 부팅, 리셋 |
| AMD UG933 Zynq-7000 PCB Design Guide | 전원, 디커플링, DDR, 레이아웃 |
| AMD DS187 Zynq-7000 데이터시트 | 전원 순서, I/O DC 특성 |
| AMD UG471 7 Series SelectIO | IOSTANDARD와 VCCO 규칙 |
| AMD UG470 7 Series Configuration | PUDC_B, 설정 핀 |
| ADI AD9361 데이터시트, UG-570 | 전원, 인터페이스, RF 매칭, 레이아웃 |
| ADI ADALM-PLUTO 회로도 | Zynq + AD936x 비교용 공개 설계 |
| Xilinx Power Estimator (XPE) | 레일별 전류 계산 |

## 10. 다음 단계

1. 3절 결정표의 HD-01 ~ HD-13을 정합니다.
2. 참고 보드에서 Bank 34 VCCO 전압을 측정하고 HD-06을 정합니다.
3. XPE로 전원 예산을 계산해 4절 전원 트리를 확정합니다.
4. 프로젝트 라이브러리를 만들고 Zynq, AD9361 심볼부터 등록합니다.
5. `Power_Input`, `Power_Zynq` 시트부터 회로도를 그립니다.
