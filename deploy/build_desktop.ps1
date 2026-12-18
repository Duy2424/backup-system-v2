<#
.SYNOPSIS
    Dong goi app quan tri (BackupConsole.exe) va tuy chon agent (BackupAgent.exe) bang PyInstaller.

.DESCRIPTION
    Ket qua: dist\BackupConsole\BackupConsole.exe  (chep ca thu muc sang may quan tri, khong can cai Python)
             dist\BackupAgent\BackupAgent.exe      (-Agent; chep CA thu muc sang may tram - gom ca deploy\agent va
                 deploy\common (thu vien khoa quyen thu muc) - roi chay trong thu muc do (Administrator):
                 deploy\agent\cai_dat_agent.ps1 -Exe .\BackupAgent.exe -ServerUrl <dia chi server> -Token <ma dang ky>)
    Can PyInstaller trong .venv:  .venv\Scripts\python.exe -m pip install -r requirements-dev.txt
    -PrintOnly: chi in lenh (khong build) - dung cho test.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File deploy\build_desktop.ps1 -Agent
#>
[CmdletBinding()]
param(
    [switch]$Agent,
    [string]$PythonExe = '',
    [switch]$PrintOnly
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) '..')).Path
if (-not $PythonExe) {
    $venv = Join-Path $root '.venv\Scripts\python.exe'
    if (Test-Path $venv) { $PythonExe = $venv } else { $PythonExe = 'python.exe' }
}
$build = Join-Path $root 'build'
$dist = Join-Path $root 'dist'
$ico = Join-Path $build 'BackupConsole.ico'
$common = @('--noconfirm', '--clean', '--distpath', $dist, '--workpath', (Join-Path $build 'pyi'),
            '--specpath', $build, '--paths', $root)

$jobs = @(@{
    Name = 'BackupConsole'
    Args = $common + @('--windowed', '--name', 'BackupConsole', '--icon', $ico,
                       '--collect-submodules', 'desktop', (Join-Path $root 'desktop\__main__.py'))
})
if ($Agent) {
    $jobs += @{
        Name = 'BackupAgent'
        Args = $common + @('--console', '--name', 'BackupAgent', '--collect-submodules', 'agent',
                           '--collect-submodules', 'core', '--collect-submodules', 'shared', (Join-Path $root 'agent\__main__.py'))
    }
}

# ban dong goi agent tu du: script cai dich vu + thu vien khoa quyen (cai_dat_agent.ps1 nap ..\common\khoa_thu_muc.ps1)
$agentScripts = @('agent', 'common')

if ($PrintOnly) {
    foreach ($j in $jobs) { Write-Host "BUILD $($j.Name): $PythonExe -m PyInstaller $($j.Args -join ' ')" }
    if ($Agent) { foreach ($d in $agentScripts) { Write-Host "COPY deploy\$d\*.ps1 -> $dist\BackupAgent\deploy\$d" } }
    exit 0
}

& $PythonExe -c "import PyInstaller" 2>$null
if ($LASTEXITCODE) { throw "Chua co PyInstaller: $PythonExe -m pip install -r requirements-dev.txt" }

# icon .ico ve tu icon cua app (Qt ghi duoc ICO)
New-Item -ItemType Directory -Force $build | Out-Null
$env:QT_QPA_PLATFORM = 'offscreen'
& $PythonExe -c "import sys; sys.path.insert(0, r'$root'); from PySide6.QtWidgets import QApplication; app = QApplication([]); from desktop import icons; assert icons.app_icon().pixmap(256, 256).save(r'$ico', 'ICO')"
Remove-Item Env:\QT_QPA_PLATFORM
if ($LASTEXITCODE) { throw 'Khong tao duoc icon' }

foreach ($j in $jobs) {
    Write-Host "== Dong goi $($j.Name)"
    & $PythonExe -m PyInstaller @($j.Args)
    if ($LASTEXITCODE) { throw "PyInstaller loi khi dong goi $($j.Name)" }
}
if ($Agent) {
    # cau hinh mau canh exe (BASE_DIR cua ban dong goi = thu muc chua exe)
    $cfgDir = Join-Path $dist 'BackupAgent\agent'
    New-Item -ItemType Directory -Force $cfgDir | Out-Null
    if (-not (Test-Path (Join-Path $cfgDir 'agent_config.txt'))) {
        Copy-Item (Join-Path $root 'agent\agent_config.txt') $cfgDir
    }
    foreach ($d in $agentScripts) {
        $to = Join-Path $dist "BackupAgent\deploy\$d"
        New-Item -ItemType Directory -Force $to | Out-Null
        Copy-Item (Join-Path $root "deploy\$d\*.ps1") $to -Force
    }
}
Write-Host "Xong: $dist"
Get-ChildItem $dist -Filter *.exe -Recurse | ForEach-Object { Write-Host "  $($_.FullName)  ($([math]::Round($_.Length / 1MB, 1)) MB)" }
