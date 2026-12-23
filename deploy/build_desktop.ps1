<#
.SYNOPSIS
    Dong goi app quan tri (BackupConsole.exe) bang PyInstaller, them -Agent de dong goi ca agent (BackupAgent.exe).

.DESCRIPTION
    App quan tri nam o dist\BackupConsole\BackupConsole.exe. Chep ca thu muc BackupConsole sang may quan tri la chay
    duoc, may do khong can cai Python.

    Agent nam o dist\BackupAgent\BackupAgent.exe. Thu muc nay co san deploy\agent va deploy\common (thu vien khoa quyen
    thu muc), nen chep nguyen ca thu muc sang may tram, mo PowerShell quyen Administrator trong do roi chay:
      deploy\agent\cai_dat_agent.ps1 -Exe .\BackupAgent.exe -ServerUrl <dia chi server> -Token <ma dang ky>

    Can PyInstaller trong .venv:  .venv\Scripts\python.exe -m pip install -r requirements-dev.txt
    -PrintOnly: chi in lenh, khong dong goi.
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
$root = (Resolve-Path -LiteralPath (Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) '..')).Path
if (-not $PythonExe) {
    $venv = Join-Path $root '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venv) { $PythonExe = $venv } else { $PythonExe = 'python.exe' }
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

# phai chep kem ca common, vi cai_dat_agent.ps1 nap ..\common\khoa_thu_muc.ps1
$agentScripts = @('agent', 'common')

if ($PrintOnly) {
    foreach ($j in $jobs) { Write-Host "BUILD $($j.Name): $PythonExe -m PyInstaller $($j.Args -join ' ')" }
    if ($Agent) { foreach ($d in $agentScripts) { Write-Host "COPY deploy\$d\*.ps1 -> $dist\BackupAgent\deploy\$d" } }
    exit 0
}

& $PythonExe -c "import PyInstaller" 2>$null
if ($LASTEXITCODE) { throw "Chua co PyInstaller: $PythonExe -m pip install -r requirements-dev.txt" }

# file .ico duoc ve tu icon cua app, Qt ghi duoc dinh dang nay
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
    # dat file cau hinh mau canh exe, vi BASE_DIR cua ban dong goi la thu muc chua exe
    $cfgDir = Join-Path $dist 'BackupAgent\agent'
    New-Item -ItemType Directory -Force $cfgDir | Out-Null
    if (-not (Test-Path -LiteralPath (Join-Path $cfgDir 'agent_config.txt'))) {
        Copy-Item -LiteralPath (Join-Path $root 'agent\agent_config.txt') $cfgDir
    }
    foreach ($d in $agentScripts) {
        $to = Join-Path $dist "BackupAgent\deploy\$d"
        New-Item -ItemType Directory -Force $to | Out-Null
        Get-ChildItem -LiteralPath (Join-Path $root "deploy\$d") -Filter *.ps1 | Copy-Item -Destination $to -Force
    }
}
Write-Host "Xong: $dist"
Get-ChildItem -LiteralPath $dist -Filter *.exe -Recurse | ForEach-Object { Write-Host "  $($_.FullName)  ($([math]::Round($_.Length / 1MB, 1)) MB)" }
