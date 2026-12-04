param([string]$VitisRoot = 'C:\Xilinx\Vitis\2022.2', [switch]$CachedRing,
      [ValidateSet(32,256)][int]$RingBlocks = 256)
$ErrorActionPreference = 'Stop'
$taskApp = Split-Path $PSScriptRoot
$taskWorkspace = Split-Path $taskApp
$taskBsp = Join-Path $taskWorkspace 'system_top\export\system_top\sw\system_top\standalone_ps7_cortexa9_0'
$taskInclude = Join-Path $taskBsp 'bspinclude\include'
$taskLib = Join-Path $taskBsp 'bsplib\lib'
$taskGcc = Join-Path $VitisRoot 'gnu\aarch32\nt\gcc-arm-none-eabi\bin\arm-none-eabi-gcc.exe'
if (-not (Test-Path -LiteralPath (Join-Path $taskLib 'liblwip4.a'))) {
    throw 'Generate the system_top standalone BSP with lwip211 1.8 first (tools/generate_platform.tcl).'
}
$taskOutput = Join-Path $taskApp 'Debug'
$taskObjectRoot = Join-Path $taskOutput 'manual_objects'
New-Item -ItemType Directory -Path $taskObjectRoot -Force | Out-Null
$taskCommon = @('-mcpu=cortex-a9','-mfpu=vfpv3','-mfloat-abi=hard','-g3','-O2',
    '-std=gnu11','-Wall','-Wextra','-Wno-unused-parameter',
    '-ffunction-sections','-fdata-sections','-DXILINX_PLATFORM',
    ('-I'+$taskInclude),('-I'+(Join-Path $taskApp 'src\board')),
    ('-I'+(Join-Path $taskApp 'src')),('-I'+(Join-Path $taskApp 'src\no-OS')))
$taskObjects = @()
if ($CachedRing) { $taskCommon += '-DPLUTOSKY_STREAM_UNCACHED=0' }
$taskCommon += ('-DPLUTOSKY_STREAM_RING_BLOCKS='+$RingBlocks)
foreach ($taskSource in Get-ChildItem -LiteralPath (Join-Path $taskApp 'src') -Recurse -File -Filter '*.c' | Sort-Object FullName) {
    $taskRelative = $taskSource.FullName.Substring((Join-Path $taskApp 'src').Length + 1)
    $taskObject = Join-Path $taskObjectRoot ($taskRelative + '.o')
    New-Item -ItemType Directory -Path (Split-Path $taskObject) -Force | Out-Null
    & $taskGcc @taskCommon -c $taskSource.FullName -o $taskObject
    if ($LASTEXITCODE -ne 0) { throw ('Compile failed: '+$taskRelative) }
    $taskObjects += $taskObject
}
$taskElf = Join-Path $taskOutput 'sdr.elf'
$taskMap = Join-Path $taskOutput 'sdr.map'
if ($CachedRing) {
    $taskElf = Join-Path $taskOutput 'sdr_cached_ring.elf'
    $taskMap = Join-Path $taskOutput 'sdr_cached_ring.map'
}
if ($RingBlocks -eq 32) {
    $taskElf = $taskElf.Replace('.elf', '_ring32.elf')
    $taskMap = $taskMap.Replace('.map', '_ring32.map')
}
$taskLink = @('-mcpu=cortex-a9','-mfpu=vfpv3','-mfloat-abi=hard',
    ('-specs='+(Join-Path $taskApp 'src\Xilinx.spec')),('-T'+(Join-Path $taskApp 'src\lscript.ld')),
    ('-L'+$taskLib),('-Wl,--gc-sections,-Map='+$taskMap),'-Wl,-build-id=none',
    '-Wl,--wrap=Xil_DCacheFlushRange','-o',$taskElf)
& $taskGcc @taskLink @taskObjects '-Wl,--start-group' '-llwip4' '-lxil' '-lgcc' '-lc' '-lm' '-Wl,--end-group'
if ($LASTEXITCODE -ne 0) { throw 'Link failed' }
Write-Output ('SDR_RX_BUILD_PASS modes=1RX,2RX sources='+$taskObjects.Count+' elf='+$taskElf+' bytes='+(Get-Item -LiteralPath $taskElf).Length+' cached_ring='+$CachedRing.IsPresent)
