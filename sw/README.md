# 소프트웨어

보드의 PS에서 실행할 펌웨어와 PC에서 실행할 수신·복조 프로그램을 관리합니다.

- `board/`: Zynq Linux에서 실행할 SDRP TCP 서버와 통신 헤더
- `host/`: PC 데이터 수신, 저장과 스펙트럼 표시 코드
- `tools/`: Windows, WSL 개발 환경 확인 스크립트
- `tools/bin/`: 로컬 `make.exe` 등 빌드 도구, Git 관리에서 제외

`host/rx_capture.py`는 libiio 기반 수신 경로입니다.
`board/sdr_server.c`와 `host/sdrp_client.py`는 별도 SDRP 통신 경로의 코드입니다.
사용 방법은 [PC 프로그램 안내](host/README.md)와 [보드 구동 절차](../docs/bringup.md)를 참고합니다.

각 프로그램을 추가할 때 개발 환경, 의존성, 빌드·실행 방법을 함께 기록합니다.
