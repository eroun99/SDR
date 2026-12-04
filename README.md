# SDR 팀 프로젝트

Zynq와 AD9361 기반 PlutoSky 보드의 SDR 수신 시스템입니다. 현재 1RX/2RX 개발 경로는
Vitis의 bare-metal 펌웨어와 Python I/Q 도구를 사용합니다. Linux/IIO 경로는 별도로 관리합니다.

## 프로젝트 구성

| 폴더 | 용도 |
| --- | --- |
| `vivado_project/sdr/` | Vivado RTL, XDC, Block Design, Vitis 프로젝트 |
| `vivado_project/sdr/vitis/sdr/` | 현재 bare-metal 펌웨어 `src/`와 PC 수신·제어·시험 도구 `tools/` |
| `sw/` | Linux 보드 서버, Linux 경로용 PC 수신·저장·복조 프로그램 |
| `docs/` | 시스템 구성, 데이터 인터페이스, 보드 구동 절차, 시험 결과 |

폴더 배치와 ADI HDL 준비는 [저장소 관리 구조](docs/repository-layout.md)를 참고합니다.

기능 초안과 초기 목표 스펙은 [SDR 기능 정의서](docs/requirements.md)에 정리합니다.

## 개발 환경

| 항목 | 상태 |
| --- | --- |
| 보드 모델, 하드웨어 리비전 | OpenSourceSDRLab PlutoSky 7020-SDR (AD9361, PA 포함), 리비전 확인 필요 |
| Vivado / Vitis | 2022.2 |
| bare-metal 펌웨어 | Cortex-A9 CPU0 standalone, ADI no-OS 2022_R2, lwIP RAW |
| bare-metal PC 도구 | Python, NumPy, Matplotlib |
| Linux 경로 | 제조사 SD 카드 펌웨어, Python PC 도구. [Linux 구동 절차](docs/bringup.md) 참고 |

## 시작하기

```powershell
git clone https://github.com/eroun99/SDR.git
cd SDR
```

Vitis 플랫폼과 BSP가 준비된 로컬 작업 폴더에서는 저장소 루트에서 펌웨어를 빌드합니다.

```powershell
$app = '.\vivado_project\sdr\vitis\sdr'
& "$app\tools\build.ps1"
```

빌드한 `Debug/sdr.elf`를 보드에서 실행한 뒤 PC 뷰어를 시작합니다.

```powershell
python -m pip install -r "$app\tools\requirements-iq.txt"
python "$app\tools\iq_stream.py" 192.168.10.2 --channels 2 --bw 4000000
```

플랫폼 준비, 프로토콜, 시험 명령과 기존 실보드 결과는 [bare-metal 수신 프로젝트](vivado_project/sdr/vitis/sdr/README.md)를 참고합니다.
Linux 서버와 PC 도구는 [Linux 소프트웨어 안내](sw/README.md)에 정리합니다.
소스가 존재하는 것과 보드에서 검증한 결과는 구분해서 기록합니다.
파일 참조에는 가능한 한 상대경로를 사용하고, 팀원이 새로 내려받은 환경에서도 빌드되는지 확인합니다.

## 협업 방법

1. 작업 내용과 완료 조건을 Issue에 정합니다.
2. 최신 `main`에서 작업 브랜치를 만듭니다.
3. 기능을 개발하고 검증 결과를 기록합니다.
4. 변경을 커밋하고 GitHub에 올립니다.
5. Pull Request로 팀원 검토 후 `main`에 합칩니다.

예시 브랜치 이름: `feature/rx-ddc`, `feature/ps-streaming`, `feature/host-demod`.

커밋 전에는 `git status`와 변경 내용을 확인합니다.
Pull Request에는 변경 이유, 확인 방법, 다른 파트에 미치는 영향을 적습니다.
보드에서 함께 동작한 버전은 사용한 소스 버전과 시험 조건을 함께 남깁니다.

## 파일 관리

- RTL, XDC, 필요한 `.xpr`, `.bd`, `.xci`, Tcl 및 사용자 IP 소스는 관리 대상입니다.
- Vivado 캐시와 빌드 결과는 `.gitignore`로 제외합니다.
- 사용자 소스는 생성, 캐시 폴더 안에 두지 않습니다.
- 큰 I/Q 녹화 파일과 배포용 빌드 결과는 별도 보관하고 위치를 문서에 기록합니다.
- `.gitignore`는 이미 Git이 추적 중인 파일을 자동으로 제거하지 않습니다.
- 기반 프로젝트를 가져올 때 원본 라이선스와 출처를 유지합니다.
