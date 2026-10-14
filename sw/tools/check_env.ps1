# check_env.ps1 : Windows 쪽 개발 환경 "설치 확인" (HDL 빌드 / JTAG / SD 기록용)
#   사용법 (PowerShell) : powershell -ExecutionPolicy Bypass -File check_env.ps1
#   Xilinx 경로가 다르면 : .\check_env.ps1 -XilinxRoot D:\Xilinx
param(
  [string]$XilinxRoot = "C:\Xilinx",
  [string]$Ver = "2022.2",
  [string]$Work = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
)
$HdlPath = Join-Path $Work 'vivado_project\hdl'
$MakePath = Join-Path $Work 'sw\tools\bin\make.exe'
$script:P = 0; $script:F = 0; $script:W = 0
function Ok($m)   { Write-Host "  [ OK ] $m"; $script:P++ }
function Miss($m) { Write-Host "  [MISS] $m" -ForegroundColor Red;    $script:F++ }
function Warn($m) { Write-Host "  [WARN] $m" -ForegroundColor Yellow; $script:W++ }
function Has($c)  { [bool](Get-Command $c -ErrorAction SilentlyContinue) }

Write-Host "== 1. Windows / 자원"
$os = Get-CimInstance Win32_OperatingSystem
Ok "$($os.Caption) $($os.Version)"
$ram = [int]((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB)
if ($ram -ge 16) { Ok "RAM $ram GB" } else { Warn "RAM $ram GB (16 GB 이상 권장)" }
$drv = Split-Path -Qualifier $Work
$free = [int]((Get-PSDrive ($drv.TrimEnd(':'))).Free / 1GB)
if ($free -ge 100) { Ok "$drv 여유 $free GB" } else { Warn "$drv 여유 $free GB (100 GB 이상 권장)" }
$lp = (Get-ItemProperty HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem).LongPathsEnabled
if ($lp -eq 1) { Ok "긴 경로(LongPaths) 사용 가능" }
else { Warn "LongPaths 꺼짐 : 작업 폴더를 짧게($Work) 유지하거나 관리자 PowerShell 로 활성화" }

Write-Host "== 2. AMD/Xilinx 도구 ($Ver)"
$viv = "$XilinxRoot\Vivado\$Ver\bin\vivado.bat"
if (Test-Path $viv) {
  $v = (& $viv -version 2>$null | Select-Object -First 1)
  if ($v -match [regex]::Escape("v$Ver")) { Ok $v } else { Warn "Vivado 버전 불일치 : $v" }
} else { Miss "Vivado $Ver ($viv)" }
if (Test-Path "$XilinxRoot\Vitis\$Ver\bin\xsct.bat") { Ok "xsct (Vitis $Ver)" } else { Miss "xsct : Vitis $Ver 미설치" }
if (Test-Path "$XilinxRoot\Vivado\$Ver\bin\bootgen.bat") { Ok "bootgen" } else { Miss "bootgen" }
if (Test-Path "$XilinxRoot\Vivado\$Ver\data\xicom\cable_drivers") { Ok "JTAG 케이블 드라이버 패키지 포함" } else { Warn "cable_drivers 폴더 없음" }
# ADI make 는 PATH 에 vivado 가 있어야 한다 (Git Bash 에서 export PATH 로 추가)
if (Has vivado) { Ok "vivado 가 PATH 에 있음" } else { Warn "PATH 에 vivado 없음 (make 실행 셸에서 PATH 추가, 4장 참고)" }

Write-Host "== 3. 빌드 보조 도구"
if (Has git)    { Ok (git --version) }    else { Miss "Git for Windows" }
if (Has make)   { Ok "make : $((Get-Command make).Source)" } else { Miss "make (Git for Windows 의 mingw64\bin 에 포함)" }
if (Test-Path $MakePath) { Ok "공백 없는 경로의 make : $MakePath" }
else { Warn "$MakePath 없음 : Git make 경로에 공백이 있으면 ADI 빌드 실패 (make.exe 복사)" }
if (Test-Path "C:\Program Files\Git\bin\bash.exe") { Ok "Git Bash" } else { Miss "Git Bash" }
if (Has python) { Ok (python --version) } else { Miss "Python 3" }

Write-Host "== 4. 소스 코드 ($Work)"
if (Test-Path "$HdlPath\.git") {
  $b = git -C $HdlPath rev-parse --abbrev-ref HEAD 2>$null
  $t = git -C $HdlPath describe --tags --exact-match 2>$null
  if ("$b $t" -match "hdl_2022_r2") { Ok "hdl ($b $t)" } else { Warn "hdl : $b $t (hdl_2022_r2 인지 확인)" }
} else { Miss "$HdlPath 미클론" }

Write-Host "== 5. WSL (리눅스 빌드용)"
$wsl = (wsl -l -q 2>$null) -replace "`0", "" | Where-Object { $_.Trim() }
if ($wsl) { Ok "WSL 배포판 : $($wsl -join ', ')" } else { Miss "WSL 배포판 없음 (wsl --install -d Ubuntu-20.04)" }

Write-Host "== 6. PC측 I/Q 수신 도구 (Windows Python)"
if (Has iio_info) { Ok "libiio (iio_info)" } else { Warn "libiio Windows 설치 파일 미설치 (I/Q 수신을 Windows 에서 할 때만 필요)" }
python -c "import iio" 2>$null;  if ($LASTEXITCODE -eq 0) { Ok "pylibiio" }  else { Warn "pylibiio 없음" }
python -c "import adi" 2>$null;  if ($LASTEXITCODE -eq 0) { Ok "pyadi-iio" } else { Warn "pyadi-iio 없음" }
python -c "import numpy, matplotlib" 2>$null; if ($LASTEXITCODE -eq 0) { Ok "numpy/matplotlib" } else { Warn "numpy/matplotlib 없음" }

Write-Host "== 7. 보드 연결 (JTAG USB-C 포트를 PC 에 연결한 상태)"
$ft = Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Where-Object { $_.InstanceId -match "VID_0403&PID_6010" }
if ($ft) { Ok "FT2232H 인식 ($(@($ft).Count)개 인터페이스)" } else { Warn "FT2232H 미검출 (케이블/전원 확인)" }
$com = [System.IO.Ports.SerialPort]::GetPortNames()
if ($com) { Ok "시리얼 포트 : $($com -join ', ')" } else { Warn "COM 포트 없음" }

Write-Host ""
Write-Host "결과 : OK=$script:P  MISS=$script:F  WARN=$script:W"
if ($script:F -eq 0) { Write-Host "=> 설치 확인 통과" } else { Write-Host "=> MISS 항목만 설치한 뒤 다시 실행" }
