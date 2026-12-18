<#
.SYNOPSIS
    Lenh hay dung khi phat trien / kiem thu - chay tu thu muc goc repo (can .venv: install.bat dev).

.DESCRIPTION
    .\tasks.ps1 test                    toan bo test (app desktop chay offscreen)
    .\tasks.ps1 test -K desktop         chi test co ten khop (pytest -k)
    .\tasks.ps1 stress [-Seed N]        test ap luc cao (tests\stress): tranh chap, fuzz API, hong du lieu.
                                        Moi lan chay in seed; chay lai dung lan do bang -Seed N
    .\tasks.ps1 build [-Agent]          dong goi BackupConsole.exe (+ BackupAgent.exe)
    .\tasks.ps1 server | console | agent   chay thu tung thanh phan
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File tasks.ps1 test -K "prune or kho"
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File tasks.ps1 stress -Seed 219781614 -K corruption
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('help', 'test', 'stress', 'build', 'server', 'console', 'agent')]
    [string]$Task = 'help',
    [string]$K = '',
    [long]$Seed = 0,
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
        $env:QT_QPA_PLATFORM = 'offscreen'
        $env:BKS_STRESS = '1'
        if ($Seed) { $env:BKS_STRESS_SEED = "$Seed" } else { Remove-Item Env:BKS_STRESS_SEED -ErrorAction SilentlyContinue }
        $a = @('-m', 'pytest', 'tests\stress', '-q', '-p', 'no:cacheprovider', '-rf', '-s')
        if ($K) { $a += @('-k', $K) }
        Invoke-Py @a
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
