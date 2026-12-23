<#
.SYNOPSIS
    Cai server sao luu chay nen tren may chu (Scheduled Task \BackupSystem\BackupServer) va mo tuong lua dung pham vi.

.DESCRIPTION
    1. Task chay bang SYSTEM khi may khoi dong, khong can ai dang nhap, loi thi tu chay lai.
    2. Tuong lua chi cho TCP <Port> tu dai dia chi Tailscale 100.64.0.0/10. Them -AllowLan de cho ca mang LAN cung
       subnet, -AllowFrom de tu ke cac dai duoc vao (nhieu VLAN, VPN cong ty), hoac -NoFirewall de bo qua buoc nay.
    3. -PublicUrl la dia chi may tram dung de toi server: ten MagicDNS hoac IP 100.x cua Tailscale. App quan tri dua dia
       chi nay vao cau hinh agent khi them may, nen khong dung localhost hay 127.0.0.1.
    4. Task SYSTEM nap ma tu thu muc chuong trinh, nen script khoa quyen thu muc do: chi SYSTEM va Administrators sua
       duoc, nguoi dung chi doc ma nguon, con CSDL, instance\, storage\ va work\ chi quan tri vao duoc. Python goc cung
       duoc kiem tra (deploy\common\khoa_thu_muc.ps1).
    -Uninstall: go task va rule tuong lua.
    -PrintOnly: chi in nhung viec se lam, khong can quyen Administrator.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File deploy\server\cai_dat_server.ps1 -PublicUrl http://may-chu.tailnet-abc.ts.net:5000
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File deploy\server\cai_dat_server.ps1 -PublicUrl http://100.101.102.103:5000 -AllowLan
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File deploy\server\cai_dat_server.ps1 -PublicUrl http://10.1.0.10:5000 -AllowFrom 10.1.0.0/16,10.2.0.0/16
#>
[CmdletBinding()]
param(
    [string]$PublicUrl = '',
    [int]$Port = 5000,
    [string]$AllowFrom = '100.64.0.0/10',
    [switch]$AllowLan,
    [switch]$NoFirewall,
    [string]$RepoDir = '',
    [string]$PythonExe = '',
    [string]$TaskName = 'BackupServer',
    [int]$WaitSeconds = 60,
    [switch]$Uninstall,
    [switch]$PrintOnly
)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$lib = Join-Path $here '..\common\khoa_thu_muc.ps1'
if (-not (Test-Path -LiteralPath $lib)) { throw "Thieu $lib - chep ca thu muc deploy\ (server + common)." }
. $lib
if (-not $RepoDir) { $RepoDir = (Resolve-Path -LiteralPath (Join-Path $here '..\..')).Path }
if (-not $PythonExe) {
    $venv = Join-Path $RepoDir '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venv) { $PythonExe = $venv } else { $PythonExe = 'python.exe' }
}
$taskPath = '\BackupSystem\'
$ruleName = "BackupSystem - Server API TCP $Port"

if (-not $PrintOnly) {
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdmin) { throw 'Can PowerShell quyen Administrator (chuot phai > Run as administrator).' }
}

if ($Uninstall) {
    if ($PrintOnly) { Write-Host "TASK remove $taskPath$TaskName"; Write-Host "RULE remove '$ruleName'"; exit 0 }
    $t = Get-ScheduledTask -TaskPath $taskPath -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($t) { Stop-ScheduledTask -InputObject $t -ErrorAction SilentlyContinue; Unregister-ScheduledTask -InputObject $t -Confirm:$false; Write-Host "Da go $TaskName" }
    Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Write-Host "Da xoa rule '$ruleName'"
    exit 0
}

if ($PublicUrl -match '^(https?://)?(127\.|localhost|\[?::1\]?)') {
    throw "PublicUrl '$PublicUrl' la dia chi loopback - may tram khac khong toi duoc. Dung ten/IP Tailscale cua may nay."
}

# --- 0. khoa quyen thu muc chuong trinh: task SYSTEM nap ma tu day, CSDL va instance\ cung o day
Lock-InstallDir -Dir $RepoDir -PrintOnly:$PrintOnly

# --- 1. tuong lua: mo cho Tailscale, them LAN neu chon
$remote = @($AllowFrom -split '[,; ]+' | Where-Object { $_ })
if ($AllowLan) { $remote += 'LocalSubnet' }
$desc = "RULE '$ruleName': inbound TCP $Port Allow tu $($remote -join ', ')"
if ($NoFirewall) { Write-Host 'Bo qua tuong lua (-NoFirewall)' }
elseif ($PrintOnly) { Write-Host $desc }
else {
    Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Protocol TCP -LocalPort $Port -Action Allow `
        -RemoteAddress $remote -Profile Any -Description 'Tao boi deploy\server\cai_dat_server.ps1' | Out-Null
    Write-Host "Da tao $desc"
    if (-not (Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.InterfaceDescription -match 'Tailscale' -or $_.Name -match 'Tailscale' })) {
        Write-Host 'CANH BAO: chua thay card Tailscale tren may nay - cai Tailscale va dang nhap tailnet de may tram o mang khac toi duoc.'
    }
}

# --- 2. dia chi cho may tram
if ($PublicUrl) {
    if ($PrintOnly) { Write-Host "PUBLIC_URL $PublicUrl" }
    else {
        Push-Location $RepoDir
        try { & $PythonExe -B -m server --set-public-url $PublicUrl; if ($LASTEXITCODE) { throw "Khong luu duoc PublicUrl" } }
        finally { Pop-Location }
    }
}

# --- 3. scheduled task SYSTEM luc khoi dong, goi Python bang duong dan tuyet doi da kiem tra chu khong tim theo PATH
$PythonExe = Get-ServicePython -PythonExe $PythonExe -InstallDir $RepoDir -Account 'SYSTEM' -PrintOnly:$PrintOnly
$arg = "-B -m server --port $Port"
if ($PrintOnly) {
    Write-Host "TASK $taskPath$TaskName [AtStartup SYSTEM, RunLevel Highest]: $PythonExe $arg  (cwd $RepoDir)"
    exit 0
}
Install-ServiceTask -TaskPath $taskPath -TaskName $TaskName -Execute $PythonExe -Argument $arg -Dir $RepoDir `
    -Trigger (New-ScheduledTaskTrigger -AtStartup) `
    -Principal (New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest) `
    -Description 'Backup server - SYSTEM luc khoi dong (deploy\server\cai_dat_server.ps1)'
Write-Host "Da cai task $taskPath$TaskName"
$name = if ($env:BACKUP_HOST -and $env:BACKUP_HOST -ne '0.0.0.0') { $env:BACKUP_HOST } else { '127.0.0.1' }
if (-not (Wait-Until { Invoke-RestMethod -Uri "http://${name}:$Port/api/ping" -TimeoutSec 5 } $WaitSeconds)) {
    throw "Sau $WaitSeconds giay van chua goi duoc http://${name}:$Port - xem ly do trong $RepoDir\work\logs\server.log"
}
Write-Host "Server dang chay o http://${name}:$Port. Log: $RepoDir\work\logs\server.log"
$pw = Join-Path $RepoDir 'instance\admin_password.txt'  # lan dau, server chay len moi tao file nay
if (Test-Path -LiteralPath $pw) { Write-Host "Mat khau admin lan dau o $pw - dang nhap app quan tri, doi mat khau roi xoa file nay." }
Write-Host 'App quan tri: desktop\start_console.bat (hoac BackupConsole.exe), nhap dia chi server o man hinh dang nhap.'
