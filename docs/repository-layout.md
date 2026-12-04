# 저장소 관리 구조

프로젝트 기준 폴더는 `C:\02_projects\12_SDR`입니다.
이 폴더의 Git 원격 저장소는 `https://github.com/eroun99/SDR.git`입니다.
GitHub에서 관리하는 최상위 구조는 다음과 같습니다.

```text
12_SDR/
├─ docs/                         요구사항, 인터페이스, 가이드, 참고 자료
├─ sw/
│  ├─ board/                     Zynq Linux용 보드 프로그램
│  ├─ host/                      PC 수신, 저장, 신호 분석
│  └─ tools/                     개발 환경 확인 도구
├─ vivado_project/
│  ├─ sdr/                       현재 Vivado 프로젝트와 Block Design
│  │  └─ vitis/sdr/              bare-metal 펌웨어(src)와 PC 도구(tools)
│  └─ plutosky7020/              보드 RTL, XDC, PS7 preset, 참고 Tcl
├─ .gitignore
└─ README.md
```

로컬에서는 다음 폴더도 사용하지만 프로젝트 Git에는 올리지 않습니다.

| 위치 | 용도 |
| --- | --- |
| `vivado_project/hdl/` | ADI HDL 별도 저장소, 라이선스와 Git 기록 보존 |
| `vivado_project/sdr/vitis/no-OS/` | ADI no-OS 별도 체크아웃. 앱 빌드에 쓰는 사본은 `vitis/sdr/src/no-OS/` |
| `sw/tools/bin/` | 로컬 빌드 도구 `make.exe` |
| `vivado_project/plutosky7020/build/` | 참고 Tcl로 만드는 실험 프로젝트 |
| `outputs/`, `captures/` | 로컬 결과와 I/Q 캡처 (`outputs/measurements/`에 벤치마크 JSON과 iperf 결과) |
| `vivado_project/sdr/sdr.gen/` | Vivado가 `system.bd`에서 만드는 출력물 |
| `vivado_project/sdr/vitis/system_top/`의 `export/`, `hw/`, `ps7_cortexa9_0/`, `zynq_fsbl/`, `resources/` | Vitis 플랫폼 생성물 |
| `tmp/` | 임시 파일, 폴더 정리 전 백업 |

## ADI HDL 준비

기존 ADI HDL 체크아웃은 `SDR/hdl/`에서 `vivado_project/hdl/`로 옮겼습니다.
ADI 원격 저장소와 로컬 `plutosky` 브랜치, 기존 빌드 결과를 보존했습니다.
2026-10-14 정리 시점의 HEAD는 `ae6e248f219a5bb2e63733c762e9561c072d037e`입니다.

새 PC에서는 프로젝트 루트에서 다음 명령으로 같은 소스 버전을 준비할 수 있습니다.
기존 `vivado_project/hdl/`이 있으면 다시 clone하지 않습니다.

```powershell
git clone --branch hdl_2022_r2 https://github.com/analogdevicesinc/hdl.git vivado_project/hdl
git -C vivado_project/hdl checkout -b plutosky ae6e248f219a5bb2e63733c762e9561c072d037e
```

`hdl/`은 별도 Git 저장소이므로 여기에서 수정한 내용은 프로젝트 루트에서 커밋되지 않습니다.
팀이 작성한 보드 파일은 `plutosky7020/`에서 관리하고, ADI 원본을 수정할 때는 별도 저장소에서 변경을 기록합니다.

Windows용 `make.exe`는 `sw/tools/bin/`에 둡니다.
Git Bash에서 빌드할 셸의 PATH를 설정합니다.

```bash
export PATH="/c/02_projects/12_SDR/sw/tools/bin:/c/Xilinx/Vivado/2022.2/bin:$PATH"
cd /c/02_projects/12_SDR/vivado_project/hdl
```

## 현재 Vivado와 Vitis 프로젝트

`vivado_project/sdr/sdr.xpr`은 `sdr.srcs/sources_1/bd/system/system.bd`와
`vivado_project/hdl/library/` IP 저장소를 참조합니다. ADI 레퍼런스 프로젝트는
`vivado_project/hdl/projects/fmcomms2/zed/`에 있습니다.

현재 Vitis 애플리케이션은 `vivado_project/sdr/vitis/sdr/`이고, 옆의 `system_top/` 플랫폼에서
내보낸 standalone BSP를 사용합니다. 실행과 검증 절차는 [bare-metal 수신 프로젝트](../vivado_project/sdr/vitis/sdr/README.md)에 있습니다.
`.xpr`이 참조하는 `sdr.gen/.../system_wrapper.v`는 Git에 올리지 않습니다. 새로 받은 뒤에는 Vivado에서
`system.bd`의 Generate Output Products와 Create HDL Wrapper를 실행해 만듭니다.
`sdr.srcs/utils_1/`의 증분 합성 체크포인트는 Git에 둡니다.

Vitis 플랫폼은 `vitis/system_top.xsa`, `system_top/platform.spr`, `system_top/platform.tcl`만 Git에 둡니다.
새로 받은 뒤에는 `xsct system_top/platform.tcl`로 플랫폼을 만들고,
`xsct sdr/tools/generate_platform.tcl`로 lwIP 설정을 적용해 BSP를 생성합니다.

## 2026-10-14 이동 기록과 백업

| 이전 위치 | 현재 위치 |
| --- | --- |
| `hw/plutosky7020/` | `vivado_project/plutosky7020/` |
| `SDR/hdl/` | `vivado_project/hdl/` |
| `SDR/bin/` | `sw/tools/bin/` |
| `SDR/manual/ad_iobuf.v` | `vivado_project/plutosky7020/ad_iobuf.v`에 복사 |
| 안쪽 `SDR`의 나머지 파일과 Git 기록 | `tmp/structure-migration-20261014/SDR/` |

겹치는 manual의 Tcl, RTL, XDC 네 파일은 기존 `hw/plutosky7020/` 파일과 내용이 같았습니다.
manual 원본과 시뮬레이션 결과는 백업에 보존했습니다.
이동한 파일은 이동 직후 SHA-256으로 내용이 같은지 확인했습니다.
문서와 경로 변경 전 파일도 `tmp/structure-migration-20261014/original-files/`에 보관했습니다.

폴더 정리 작업은 로컬 파일에만 적용했습니다.
GitHub 반영은 프로젝트 루트에서 변경 내용을 검토한 뒤 커밋과 push로 진행합니다.
