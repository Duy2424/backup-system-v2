<#
.SYNOPSIS
    Cai agent sao luu chay nen tren may tram, bang Scheduled Task \BackupSystem\BackupAgent.

.DESCRIPTION
    -Mode System (mac dinh): task chay bang tai khoan SYSTEM ngay khi may khoi dong. Khong can ai dang nhap, du quyen
    khoi phuc IP, tuong lua, share va route, nguoi dung thuong khong tat duoc.
    -Mode User: task chay khi tai khoan hien tai dang nhap, voi quyen cao nhat. Dung cach nay khi can doc o mang ma
    nguoi dung da map.

    Cau hinh nam o agent\agent_config.txt. Co the dien luon bang tham so, gia tri lay trong app quan tri, May tram >
    Them may > Tao ma dang ky:
      -ServerUrl http://may-chu.tailnet.ts.net:5000  -Token <ma dang ky dk_...>  -AgentName "Ke toan 01"
    -Token la ma dang ky may, co han va chi dung cho so may dinh truoc. Token tai khoan khong dung duoc o day. Lan chay
    dau, agent dang ky bang ma nay, nhan khoa rieng cua may (instance\agent_identity.json, chi SYSTEM va Administrators
    doc duoc) roi tu xoa ma khoi agent_config.txt. Go may tren app la thu hoi khoa, muon them lai thi can ma moi.

    Task SYSTEM nap ma tu thu muc chuong trinh, nen script khoa quyen thu muc nay: chi SYSTEM va Administrators sua
    duoc, nguoi dung chi doc duoc ma nguon, con agent_config.txt va instance\ thi chi quan tri vao duoc. Python goc cung
    duoc kiem tra. Phan nay nam trong deploy\common\khoa_thu_muc.ps1, vi vay phai chep ca thu muc deploy\ (agent va
    common) sang may tram.

    -Exe <duong dan BackupAgent.exe>: dung ban dong goi (deploy\build_desktop.ps1 -Agent) thay cho Python.
    -Uninstall: go task.
    -PrintOnly: chi in nhung viec se lam, khong doi gi va khong can quyen Administrator.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File deploy\agent\cai_dat_agent.ps1 -ServerUrl http://100.101.102.103:5000 -Token dk_abc...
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
$lib = Join-Path $here '..\common\khoa_thu_muc.ps1'
if (-not (Test-Path -LiteralPath $lib)) { throw "Thieu $lib - chep ca thu muc deploy\ (agent + common) sang may nay." }
. $lib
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

# --- 0. kiem tra tham so truoc khi doi bat cu thu gi
if ($ServerUrl -match '^(https?://)?(127\.|localhost|\[?::1\]?)') {
    throw "SERVER_URL '$ServerUrl' la dia chi loopback - may tram khac khong toi duoc. Dung IP/ten Tailscale cua server."
}
$Token = $Token.Trim()
if ($Token -and -not $Token.StartsWith('dk_')) {
    # khong in gia tri ra man hinh, vi co the la token tai khoan
    throw '-Token phai la MA DANG KY may (dk_...) tao o app quan tri > May tram > Them may. Token tai khoan khong con dung cho agent.'
}

# --- 1. khoa quyen thu muc chuong trinh, noi task SYSTEM nap ma
$lockDirs = @((Resolve-Path -LiteralPath $RepoDir).ProviderPath.TrimEnd('\'))
if ($Exe) {
    if (Test-Path -LiteralPath $Exe -PathType Leaf) {
        $Exe = (Resolve-Path -LiteralPath $Exe).ProviderPath  # task can duong dan tuyet doi, khong nhan .\
        $exeDir = Split-Path -Parent $Exe
        if ($exeDir.TrimEnd('\') -ine $lockDirs[0]) { $lockDirs += $exeDir }
    } elseif (-not $PrintOnly) { throw "Khong thay $Exe" }
}
foreach ($d in $lockDirs) { Lock-InstallDir -Dir $d -PrintOnly:$PrintOnly }

# --- 2. cau hinh agent_config.txt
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
    if ($PrintOnly) {
        Write-Host "CONFIG $cfg :" $(if ($ServerUrl) { "SERVER_URL=$ServerUrl" }) $(if ($Token) { 'AGENT_TOKEN=***' }) $(if ($AgentName) { "AGENT_NAME=$AgentName" })
    } else {
        $lines = if (Test-Path $cfg) { Get-Content $cfg -Encoding UTF8 } else { @() }
        if ($ServerUrl) { $lines = Set-CfgLine $lines 'SERVER_URL' $ServerUrl.TrimEnd('/') }
        if ($Token) { $lines = Set-CfgLine $lines 'AGENT_TOKEN' $Token }
        if ($AgentName) { $lines = Set-CfgLine $lines 'AGENT_NAME' $AgentName }
        # File moi tao ke thua quyen doc cua agent\, nen phai khoa quyen xong moi ghi ma vao. Ghi de len file co san thi
        # quyen cua no giu nguyen.
        if (-not (Test-Path -LiteralPath $cfg)) { New-Item -ItemType File -Path $cfg | Out-Null }
        Protect-SecretFile $cfg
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
    $tok = (($text | Where-Object { $_ -match '^\s*AGENT_TOKEN\s*=' } | Select-Object -Last 1) -replace '^\s*AGENT_TOKEN\s*=\s*', '').Trim()
    if (-not $hasId -and -not $tok) {
        Write-Host 'CANH BAO: may chua dang ky va AGENT_TOKEN con trong - tao MA DANG KY o app quan tri > May tram > Them may.'
    } elseif ($tok -and -not $tok.StartsWith('dk_')) {
        Write-Host 'CANH BAO: AGENT_TOKEN trong agent_config.txt khong phai ma dang ky (dk_...) - token tai khoan khong con dung cho agent (agent se tu xoa). Tao ma dang ky o app quan tri > May tram > Them may.'
    }
    # file mat khau kho chi de SYSTEM va Administrators doc
    $pw = ($text | Where-Object { $_ -match '^\s*V2_PASSWORD_FILE\s*=' } | Select-Object -Last 1) -replace '^\s*V2_PASSWORD_FILE\s*=\s*', ''
    if ($pw -and (Test-Path $pw)) {
        & icacls $pw /inheritance:r /grant:r '*S-1-5-18:F' '*S-1-5-32-544:F' | Out-Null
        Write-Host "Da khoa quyen file mat khau kho $pw (chi SYSTEM + Administrators)"
    }
}

# --- 3. scheduled task, goi Python bang duong dan tuyet doi da kiem tra chu khong tim theo PATH
if ($Mode -eq 'System') { $when = 'AtStartup SYSTEM'; $acct = 'SYSTEM' } else { $when = "AtLogOn $user"; $acct = $user }
if ($Exe) { $exePath = $Exe; $arg = '' }
else { $exePath = Get-ServicePython -PythonExe $PythonExe -InstallDir $RepoDir -Account $acct -PrintOnly:$PrintOnly; $arg = '-B -m agent' }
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
# loi thi moi phut chay lai mot lan, toi da 999 lan; khong gioi han thoi gian chay, dung pin van chay
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskPath $taskPath -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal `
    -Settings $settings -Description "Backup agent - $when, quyen cao nhat (deploy\agent\cai_dat_agent.ps1)" -Force | Out-Null
Start-ScheduledTask -TaskPath $taskPath -TaskName $TaskName
Write-Host "Da cai task $taskPath$TaskName ($when) va chay ngay. Log: $RepoDir\work\logs\agent.log"
if ($Token) {
    # Cho agent dang ky bang dung ma vua dien. File identity khong luu ma, chi luu dau van tay sha256(ma)[:16].
    $sha = [Security.Cryptography.SHA256]::Create()
    $fp = (-join ($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Token)) | ForEach-Object { $_.ToString('x2') })).Substring(0, 16)
    $idFile = Join-Path $RepoDir 'instance\agent_identity.json'
    $done = $false
    for ($i = 0; $i -lt 30 -and -not $done; $i++) {
        Start-Sleep -Seconds 1
        try { $done = ((Get-Content -LiteralPath $idFile -Raw -ErrorAction Stop | ConvertFrom-Json).enrolled_with -eq $fp) } catch { }
    }
    if ($done) { Write-Host 'Agent da dang ky voi server bang ma vua dien (ma da bi xoa khoi agent_config.txt).' }
    else { Write-Host "Agent chua dang ky xong sau 30 giay - xem $RepoDir\work\logs\agent.log (ma sai / het han / da dung het, hoac khong toi duoc server)." }
}
Write-Host 'May se hien trong app quan tri > May tram sau vai giay.'
