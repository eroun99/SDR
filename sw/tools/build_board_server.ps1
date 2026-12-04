param(
    [string]$Compiler = 'C:\Xilinx\Vitis\2022.2\gnu\aarch32\nt\gcc-arm-linux-gnueabi\bin\arm-linux-gnueabihf-gcc.exe',
    [string]$OutDir = 'tmp\throughput-fastpath'
)

$ErrorActionPreference = 'Stop'
$projectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
if (-not (Test-Path -LiteralPath $Compiler -PathType Leaf)) {
    throw "ARM Linux compiler not found: $Compiler. Specify -Compiler with its full path."
}
if (-not [IO.Path]::IsPathRooted($OutDir)) {
    $OutDir = Join-Path $projectRoot $OutDir
}
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$sourceDir = Join-Path $projectRoot 'vivado_project\sdr\vitis\my_sdr\src'
$sources = Get-ChildItem -LiteralPath $sourceDir -Filter '*.c' | ForEach-Object FullName
$options = @('-std=c11', '-O2', '-mcpu=cortex-a9', '-mfpu=neon', '-mfloat-abi=hard',
             '-Wall', '-Wextra', '-Werror', '-static')
$serverPath = Join-Path $OutDir 'my_sdr.elf'
$selftestPath = Join-Path $OutDir 'stream-selftest.elf'
$tcpSourcePath = Join-Path $OutDir 'tcp-source.elf'
& $Compiler @options @sources -o $serverPath
if ($LASTEXITCODE -ne 0) { throw "Server build failed: $LASTEXITCODE" }
& $Compiler @options (Join-Path $projectRoot 'sw\tests\native\test_stream_fastpath.c') `
    (Join-Path $sourceDir 'iio_rx.c') -o $selftestPath
if ($LASTEXITCODE -ne 0) { throw "Self-test build failed: $LASTEXITCODE" }
& $Compiler @options (Join-Path $projectRoot 'sw\tools\tcp_source.c') -o $tcpSourcePath
if ($LASTEXITCODE -ne 0) { throw "TCP source build failed: $LASTEXITCODE" }
$artifacts = @($serverPath, $selftestPath, $tcpSourcePath) | ForEach-Object {
    [ordered]@{ name = [IO.Path]::GetFileName($_); sha256 = (Get-FileHash -LiteralPath $_ -Algorithm SHA256).Hash }
}
[ordered]@{
    target = 'Zynq-7000 Cortex-A9 Linux hard-float with NEON'
    compiler = $Compiler
    options = $options
    artifacts = @($artifacts)
    verification = 'Cross-build only. Run stream-selftest.elf on board before installing server.'
} | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $OutDir 'manifest.json') -Encoding UTF8
$artifacts | ForEach-Object { Write-Output ("{0}  {1}" -f $_.sha256, $_.name) }
