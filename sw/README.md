# 소프트웨어

Linux 보드에서 실행할 서버와 PC에서 실행할 수신·복조 프로그램을 관리합니다.

- `board/`: Zynq Linux에서 실행할 SDR TCP 서버와 통신 헤더
- `host/`: PC 데이터 수신, 저장과 스펙트럼 표시 코드
- `tests/`: 서버·프로토콜·PC 코드 회귀 시험
- `tools/`: Windows, WSL 빌드·개발 환경 확인과 성능 측정 도구
- `tools/bin/`: 로컬 `make.exe` 등 빌드 도구, Git 관리에서 제외

현재 bare-metal SDR은 [Vitis `sdr` 프로젝트](../vivado_project/sdr/vitis/sdr/README.md)에서 개발합니다.
`vivado_project/sdr/vitis`를 Vitis 작업 공간으로 사용하며 펌웨어는 `sdr/src/`, 해당 PC 도구는
`sdr/tools/`에 있습니다. bare-metal의 제어·I/Q 포트는 각각 5001·5002이고 아래 Linux ICD 서버는 5000을 사용합니다.

`host/rx_capture.py`는 libiio 기반 수신 경로입니다.
`board/sdr_server.c`와 `host/sdr_client.py`는 별도 SDR 통신 경로의 코드입니다.
사용 방법은 [PC 프로그램 안내](host/README.md)와 [보드 구동 절차](../docs/bringup.md)를 참고합니다.
ICD 기능별 구현 범위, 녹화/재분석/복조, 최대 BW와 측정 방법은
[현재 구현 스펙](../docs/implemented-spec.md)에 정리합니다.

각 프로그램을 추가할 때 개발 환경, 의존성, 빌드·실행 방법을 함께 기록합니다.
