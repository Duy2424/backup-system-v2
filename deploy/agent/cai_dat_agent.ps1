<#
.SYNOPSIS
    Cai agent sao luu chay nen tren may tram (Scheduled Task \BackupSystem\BackupAgent).

.DESCRIPTION
    Mac dinh (-Mode System): chay bang tai khoan SYSTEM khi MAY KHOI DONG - khong can ai dang nhap,
    du quyen khoi phuc IP / tuong lua / share / route, nguoi dung thuong khong tat duoc.
    -Mode User: kieu cu - chay khi tai khoan hien tai dang nhap, quyen cao nhat (dung khi can doc o mang
    da map cua nguoi dung).

    Cau hinh: agent\agent_config.txt. Co the dien luon bang tham so (lay tu app quan tri > May tram > Them may):
      -ServerUrl http://may-chu.tailnet.ts.net:5000  -Token <token tai khoan>  -AgentName "Ke toan 01"
    Lan chay dau agent tu dang ky, nhan khoa rieng cua may (instance\agent_identity.json, chi SYSTEM/Admin doc duoc);
    sau do co the xoa dong AGENT_TOKEN.

    -Exe <duong dan BackupAgent.exe> : dung ban dong goi (deploy\build_desktop.ps1 -Agent) thay vi Python.
    -Uninstall : go task.   -PrintOnly : chi in ke hoach (khong can admin, khong doi gi) - dung cho test.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File deploy\agent\cai_dat_agent.ps1 -ServerUrl http://100.101.102.103:5000 -Token abc...
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File deploy\agent\cai_dat_agent.ps1 -Mode User
#>
[CmdletBinding()]
param(
    [ValidateSet('System', 'User')][string]$Mode = 'System',
    [string]$ServerUrl = '',
    [string]$Token = '',
    [string]$AgentName = '',
    [string]$RepoDir = '',
    [string]$PythonExe = '',
    [string]$Exe = '',
    [string]$TaskName = 'BackupAgent',
    [switch]$Uninstall,
    [switch]$PrintOnly
)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $RepoDir) { $RepoDir = (Resolve-Path (Join-Path $here '..\..')).Path }
if (-not $Exe -and -not $PythonExe) {
    $venv = Join-Path $RepoDir '.venv\Scripts\python.exe'
    if (Test-Path $venv) { $PythonExe = $venv } else { $PythonExe = 'python.exe' }
}
$taskPath = '\BackupSystem\'
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name

if (-not $PrintOnly) {
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdmin) { throw 'Can PowerShell quyen Administrator (chuot phai > Run as administrator).' }
}

if ($Uninstall) {
    if ($PrintOnly) { Write-Host "TASK remove $taskPath$TaskName"; exit 0 }
    $t = Get-ScheduledTask -TaskPath $taskPath -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($t) { Stop-ScheduledTask -InputObject $t -ErrorAction SilentlyContinue; Unregister-ScheduledTask -InputObject $t -Confirm:$false; Write-Host "Da go $TaskName" }
    else { Write-Host "Khong co task $TaskName" }
    exit 0
}

# ---- 1. cau hinh agent_config.txt
$cfg = Join-Path $RepoDir 'agent\agent_config.txt'
function Set-CfgLine([string[]]$lines, [string]$key, [string]$value) {
    $found = $false
    $out = foreach ($l in $lines) {
        if ($l -match "^\s*$key\s*=") { $found = $true; "$key=$value" } else { $l }
    }
    if (-not $found) { $out = @($out) + "$key=$value" }
    return , $out
}
if ($ServerUrl -or $Token -or $AgentName) {
    if ($ServerUrl -match '^(https?://)?(127\.|localhost|\[?::1\]?)') {
        throw "SERVER_URL '$ServerUrl' la dia chi loopback - may tram khac khong toi duoc. Dung IP/ten Tailscale cua server."
    }
    if ($PrintOnly) {
        Write-Host "CONFIG $cfg :" $(if ($ServerUrl) { "SERVER_URL=$ServerUrl" }) $(if ($Token) { 'AGENT_TOKEN=***' }) $(if ($AgentName) { "AGENT_NAME=$AgentName" })
    } else {
        $lines = if (Test-Path $cfg) { Get-Content $cfg -Encoding UTF8 } else { @() }
        if ($ServerUrl) { $lines = Set-CfgLine $lines 'SERVER_URL' $ServerUrl.TrimEnd('/') }
        if ($Token) { $lines = Set-CfgLine $lines 'AGENT_TOKEN' $Token }
        if ($AgentName) { $lines = Set-CfgLine $lines 'AGENT_NAME' $AgentName }
        [IO.File]::WriteAllLines($cfg, [string[]]$lines, (New-Object Text.UTF8Encoding $false))
        Write-Host "Da ghi cau hinh vao $cfg"
    }
}
if (-not $PrintOnly -and (Test-Path $cfg)) {
    $text = Get-Content $cfg -Encoding UTF8
    $url = ($text | Where-Object { $_ -match '^\s*SERVER_URL\s*=' } | Select-Object -Last 1) -replace '^\s*SERVER_URL\s*=\s*', ''
    if ($url -match '127\.0\.0\.1|localhost') {
        Write-Host "CANH BAO: SERVER_URL=$url chi dung khi agent chay CUNG may voi server."
    }
    $hasId = Test-Path (Join-Path $RepoDir 'instance\agent_identity.json')
    if (-not $hasId -and ($text -match '^\s*AGENT_TOKEN\s*=\s*$')) {
        Write-Host 'CANH BAO: may chua dang ky va AGENT_TOKEN con trong - lay token o app quan tri > May tram > Them may.'
    }
    # file mat khau kho: chi SYSTEM + Administrators doc duoc
    $pw = ($text | Where-Object { $_ -match '^\s*V2_PASSWORD_FILE\s*=' } | Select-Object -Last 1) -replace '^\s*V2_PASSWORD_FILE\s*=\s*', ''
    if ($pw -and (Test-Path $pw)) {
        & icacls $pw /inheritance:r /grant:r '*S-1-5-18:F' '*S-1-5-32-544:F' | Out-Null
        Write-Host "Da khoa quyen file mat khau kho $pw (chi SYSTEM + Administrators)"
    }
}

# ---- 2. scheduled task
if ($Exe) { $exePath = $Exe; $arg = '' } else { $exePath = $PythonExe; $arg = '-B -m agent' }
if ($Mode -eq 'System') { $when = 'AtStartup SYSTEM' } else { $when = "AtLogOn $user" }
if ($PrintOnly) {
    Write-Host "TASK $taskPath$TaskName [$when, RunLevel Highest]: $exePath $arg  (cwd $RepoDir)"
    exit 0
}
$action = if ($arg) { New-ScheduledTaskAction -Execute $exePath -Argument $arg -WorkingDirectory $RepoDir }
          else { New-ScheduledTaskAction -Execute $exePath -WorkingDirectory $RepoDir }
if ($Mode -eq 'System') {
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
} else {
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
}
# tu chay lai khi loi (moi phut, toi 999 lan), khong gioi han thoi gian, chay ca khi dung pin
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskPath $taskPath -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal `
    -Settings $settings -Description "Backup agent - $when, quyen cao nhat (deploy\agent\cai_dat_agent.ps1)" -Force | Out-Null
Start-ScheduledTask -TaskPath $taskPath -TaskName $TaskName
Write-Host "Da cai task $taskPath$TaskName ($when) va chay ngay. Log: $RepoDir\work\logs\agent.log"
Write-Host 'May se hien trong app quan tri > May tram sau vai giay.'
