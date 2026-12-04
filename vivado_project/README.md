# FPGA 프로젝트

FPGA RTL, XDC, Block Design, 프로젝트 생성·빌드 Tcl을 관리합니다.

| 폴더 | 용도 |
| --- | --- |
| `sdr/` | 현재 Vivado 프로젝트, Block Design `system`, 사용자 RTL 및 XDC |
| `sdr/vitis/sdr/` | CPU0 bare-metal 펌웨어와 PC 수신 도구 |
| `plutosky7020/` | PlutoSky 보드의 RTL, XDC, PS7 설정과 수동 BD 참고 Tcl |
| `hdl/` | ADI HDL 별도 Git 체크아웃, IP 패키징과 레퍼런스 빌드에 사용 |

`hdl/`은 이 저장소의 `.gitignore`로 제외하며 ADI 원본의 Git 기록과 라이선스를 보존합니다.
새 PC에서 필요한 버전을 준비하는 방법은 [저장소 관리 구조](../docs/repository-layout.md)를 참고합니다.
현재 준비된 기준은 Vivado 2022.2와 ADI `hdl_2022_r2`입니다.

[`plutosky7020/system_top.tcl`](plutosky7020/system_top.tcl)은 Vivado Tcl Console에서 실행하는 참고 스크립트입니다.
스크립트 위치를 기준으로 `../hdl/library`와 PS7 preset을 찾습니다.
새 프로젝트를 만드는 경우 출력 위치는 `plutosky7020/build/plutosky7020/`입니다.
기존 프로젝트에서 실행하면 BD를 추가하므로, 별도의 실험 프로젝트에서 사용합니다.

`plutosky7020/ad_iobuf.v`는 ADI HDL에서 가져온 모듈이며 파일 안의 저작권과 라이선스 안내를 유지합니다.
파일의 이동이나 XSA의 존재만으로 타이밍 통과 또는 실제 보드 동작을 확인했다고 보지 않습니다.

펌웨어 빌드와 PC 실행 절차는 [bare-metal 수신 프로젝트](sdr/vitis/sdr/README.md)에 있습니다.

프로젝트를 추가할 때 사용 Vivado 버전, 최상위 모듈, 대상 FPGA 부품,
프로젝트 생성·빌드 방법 및 기반 소스의 출처·버전을 기록합니다.
필요한 사용자 IP 소스도 함께 관리하고 개인 PC의 절대경로 의존성을 피합니다.
