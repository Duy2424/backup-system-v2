<#
.SYNOPSIS
    Lenh hay dung khi phat trien / kiem thu - chay tu thu muc goc repo (can .venv: install.bat dev).

.DESCRIPTION
    .\tasks.ps1 test                    toan bo test (app desktop chay offscreen)
    .\tasks.ps1 test -K desktop         chi test co ten khop (pytest -k)
    .\tasks.ps1 stress -Agents 200      do ap luc server (bench\ap_luc.py), ket qua JSON vao -Out neu co
    .\tasks.ps1 app-bench               do do muot app quan tri voi 300 may / 5.000 ban sao luu
    .\tasks.ps1 build [-Agent]          dong goi BackupConsole.exe (+ BackupAgent.exe)
    .\tasks.ps1 server | console | agent   chay thu tung thanh phan
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File tasks.ps1 test -K "chiu_tai or ra_soat"
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('help', 'test', 'stress', 'app-bench', 'build', 'server', 'console', 'agent')]
    [string]$Task = 'help',
    [string]$K = '',
    [int]$Agents = 200,
    [int]$Jobs = 2000,
    [string]$Out = '',
    [switch]$Agent
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root
$py = Join-Path $root '.venv\Scripts\python.exe'
if ($Task -ne 'help' -and -not (Test-Path $py)) { throw 'Chua co .venv - chay: install.bat dev' }

$env:QT_QPA_FONTDIR = Join-Path $env:WINDIR 'Fonts'  # Qt offscreen tren Windows can chi duong dan font

function Invoke-Py {
    & $py @args
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}

switch ($Task) {
    'help' { Get-Help $MyInvocation.MyCommand.Path -Detailed | Out-String | Write-Host }
    'test' {
        $env:QT_QPA_PLATFORM = 'offscreen'
        $a = @('-m', 'pytest', '-q', '-p', 'no:cacheprovider')
        if ($K) { $a += @('-k', $K) }
        Invoke-Py @a
    }
    'stress' {
        $a = @('bench\ap_luc.py', '--agents', $Agents, '--jobs', $Jobs, '--rpc', $Agents)
        if ($Out) { $a += @('--out', $Out) }
        Invoke-Py @a
    }
    'app-bench' {
        $env:QT_QPA_PLATFORM = 'offscreen'
        Invoke-Py bench\app_muot.py --machines 300 --backups 5000
    }
    'build' {
        $a = @{ PythonExe = $py }
        if ($Agent) { $a.Agent = $true }
        & (Join-Path $root 'deploy\build_desktop.ps1') @a
    }
    'server' { Invoke-Py -m server }
    'console' { Invoke-Py -m desktop }
    'agent' { Invoke-Py -m agent }
}
