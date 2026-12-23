<#
.SYNOPSIS
    Cai API kho v2 thanh dich vu nen tren PC va cam xoa file kho bang quyen NTFS.

.DESCRIPTION
    Kho chong xoa o hai lop:
      1. API khong co lenh xoa (kho/app.py).
      2. Quyen NTFS: chi SYSTEM va Administrators sua, xoa duoc file kho. Nguoi dang nhap binh thuong chi doc duoc, nen
         ma doc chay bang ho cung vay. Tai khoan chay kho la NT AUTHORITY\LOCAL SERVICE, co san trong Windows, quyen
         thap, khong can mat khau, chi them duoc file. Don kho (prune) thi chay trong cua so Administrator.
    Dich vu nen la Scheduled Task \BackupSystem\BackupKho, chay luc khoi dong va tu chay lai khi loi, khong can NSSM.
    Co nssm.exe thi them -UseNssm de cai thanh Windows Service that.
    Them -CaddyExe <duong dan caddy.exe> neu muon cai luon task \BackupSystem\BackupKhoCaddy (mTLS, cong 8443). De caddy.exe
    va nssm.exe trong C:\Program Files, vi thu muc tu tao o C:\ thi nguoi dung thuong cung sua duoc.

    Tai khoan dich vu chay ma Python tu thu muc chuong trinh, nen script khoa quyen thu muc do: chi SYSTEM va
    Administrators sua duoc. Users va tai khoan dich vu chi doc ma nguon, khong doc duoc CSDL hay instance\ cua server.
    Python goc cung duoc kiem tra (deploy\common\khoa_thu_muc.ps1). Kho phai nam ngoai thu muc chuong trinh.

    -PrintOnly: chi in lenh, khong can quyen Administrator.
    -Uninstall: go task hoac dich vu, khong dong vao du lieu kho va quyen cua no.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File deploy\kho\cai_dat_kho.ps1 -KhoDir D:\kho-v2
    powershell -ExecutionPolicy Bypass -File deploy\kho\cai_dat_kho.ps1 -KhoDir D:\kho-v2 -CaddyExe "C:\Program Files\Caddy\caddy.exe"
#>
[CmdletBinding()]
param(
    [string]$KhoDir = 'D:\kho-v2',
    [int]$Port = 8080,
    [string]$RepoDir = '',
    [string]$PythonExe = '',
    [string]$Account = 'NT AUTHORITY\LOCAL SERVICE',
    [string]$TaskName = 'BackupKho',
    [string]$CaddyExe = '',
    [switch]$UseNssm,
    [string]$NssmExe = 'nssm.exe',
    [int]$WaitSeconds = 60,
    [switch]$Uninstall,
    [switch]$PrintOnly
)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$lib = Join-Path $here '..\common\khoa_thu_muc.ps1'
if (-not (Test-Path -LiteralPath $lib)) { throw "Thieu $lib - chep ca thu muc deploy\ (kho + common)." }
. $lib
if (-not $RepoDir) { $RepoDir = (Resolve-Path -LiteralPath (Join-Path $here '..\..')).Path }
if (-not $PythonExe) {
    $venv = Join-Path $RepoDir '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venv) { $PythonExe = $venv } else { $PythonExe = 'python.exe' }
}
$taskPath = '\BackupSystem\'
# duong dan day du, bo dau \ o cuoi: "D:\Kho chinh\" dat trong tham so thi dau \ do nuot mat dau nhay dong
$KhoDir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($KhoDir).TrimEnd('\')

function Say($m) { Write-Host $m }
function Run([string]$exe, [string[]]$argv) {
    if ($PrintOnly) { Say ("CMD $exe " + ($argv -join " ")); return }
    & $exe @argv
    if ($LASTEXITCODE -ne 0) { throw "$exe that bai (ma $LASTEXITCODE): $($argv -join " ")" }
}

if (-not $PrintOnly) {
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdmin) { throw 'Can PowerShell quyen Administrator (icacls + Scheduled Task).' }
}

# icacls dung SID thay cho ten tai khoan de khong phu thuoc ngon ngu cua Windows. LOCAL SERVICE la S-1-5-19.
try { $sid = (New-Object Security.Principal.NTAccount($Account)).Translate([Security.Principal.SecurityIdentifier]).Value }
catch { $sid = 'S-1-5-19' }

# --- go cai
if ($Uninstall) {
    foreach ($t in $TaskName, "${TaskName}Caddy") {
        if ($PrintOnly) { Say "TASK remove $taskPath$t"; continue }
        $task = Get-ScheduledTask -TaskPath $taskPath -TaskName $t -ErrorAction SilentlyContinue
        if ($task) { Stop-ScheduledTask -InputObject $task -ErrorAction SilentlyContinue; Unregister-ScheduledTask -InputObject $task -Confirm:$false; Say "Da go task $t" }
    }
    if ($UseNssm) { Run $NssmExe @('stop', $TaskName); Run $NssmExe @('remove', $TaskName, 'confirm') }
    Say "Da go dich vu. Du lieu kho van o $KhoDir. Tra lai quyen binh thuong (neu can):  icacls `"$KhoDir`" /reset /T /C /Q"
    exit 0
}

# --- 0. kiem tra truoc khi doi bat cu thu gi
if ($UseNssm) { $NssmExe = Get-ServiceProgram $NssmExe $Account -PrintOnly:$PrintOnly }
if ($CaddyExe) {
    $CaddyExe = Get-ServiceProgram $CaddyExe $Account -PrintOnly:$PrintOnly
    foreach ($f in 'certs\server.crt', 'certs\server.key', 'certs\ca.crt') {
        if (-not $PrintOnly -and -not (Test-Path -LiteralPath (Join-Path $here $f))) { throw "Thieu $f - chay make_certs.ps1 -InitCA roi -Server truoc" }
    }
}
$inside = 'packs', 'snapshots', 'keys', 'tmp', 'locks', 'logs'
# Buoc 2 thay het quyen cua thu muc kho. Tro nham vao thu muc du lieu hay goc o dia thi moi nguoi mat quyen ghi o do.
$other = Get-OtherItem $KhoDir ($inside + 'config')
if ($other) {
    $why = "$KhoDir dang chua thu khac ($other). Kho can mot thu muc rieng, vd D:\kho-v2"
    if ($PrintOnly) { Say "LOI (chay that se dung lai): $why" } else { throw $why }
}

# --- 1. thu muc kho
Say "== 1. Thu muc kho $KhoDir"
$khoFolders = @($KhoDir) + @($inside | ForEach-Object { Join-Path $KhoDir $_ })
foreach ($p in $khoFolders) {
    if ($PrintOnly) { Say "MKDIR $p" } else { New-Item -ItemType Directory -Force -Path $p | Out-Null }
}

# --- 2. quyen NTFS: chi duoc them
Say "== 2. NTFS: chi SYSTEM va Administrators sua, xoa duoc kho. $Account ($sid) chi them duoc file"
# Go het quyen rieng da cap truoc do, vd thu muc tung duoc chia se cho Everyone
foreach ($p in $khoFolders) { Run 'icacls.exe' @($p, '/reset') }
# Bo quyen thua ke, vi o D:\ mac dinh cho moi nguoi dang nhap sua va xoa. S-1-3-4 la OWNER RIGHTS: thieu no thi chu cua
# file (tai khoan da tao ra file) tu doi duoc quyen roi xoa.
Run 'icacls.exe' @($KhoDir, '/inheritance:r', '/grant:r', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F',
                   '*S-1-5-32-545:(OI)(CI)RX', '*S-1-3-4:(OI)(CI)RX')
# Thu muc: them duoc file va thu muc con. File: chi doc.
Run 'icacls.exe' @($KhoDir, '/grant', "*${sid}:(CI)(RX,WD,AD)", "*${sid}:(OI)(IO)(RX)")
# Kho ghi file vao tmp\ roi chuyen sang packs\, va file mang theo quyen no nhan o tmp\. Vi vay quyen xoa, doi ten file tam
# chi dat o thu muc tmp\ (DC), khong dat len tung file.
Run 'icacls.exe' @((Join-Path $KhoDir 'tmp'), '/grant', "*${sid}:(DC)")
# file khoa va nhat ky thi phai xoa, doi ten duoc
foreach ($d in 'locks', 'logs') { Run 'icacls.exe' @((Join-Path $KhoDir $d), '/grant', "*${sid}:(OI)(CI)(M)") }
# cam xoa: DE la delete, DC la delete child, deny thang grant
foreach ($d in 'packs', 'snapshots', 'keys') {
    Run 'icacls.exe' @((Join-Path $KhoDir $d), '/deny', "*${sid}:(OI)(CI)(DE,DC)")
}
# o thu muc goc, khong xoa duoc file nam ngay trong do (config) va cac thu muc con
Run 'icacls.exe' @($KhoDir, '/deny', "*${sid}:(OI)(NP)(IO)(DE)")
Run 'icacls.exe' @($KhoDir, '/deny', "*${sid}:(DC)")
# Tai khoan dich vu can doc ma nguon va .venv de chay python, chi vay thoi. Khoa ca thu muc chuong trinh de ngoai SYSTEM
# va Administrators khong ai sua duoc ma, va tai khoan dich vu khong doc duoc CSDL hay instance\ cua server.
Lock-InstallDir -Dir $RepoDir -ServiceSids @($sid) -KhoDirs @($KhoDir) -PrintOnly:$PrintOnly

# --- 3. dich vu nen, goi Python bang duong dan tuyet doi da kiem tra chu khong tim theo PATH
$PythonExe = Get-ServicePython -PythonExe $PythonExe -InstallDir $RepoDir -Account $Account -PrintOnly:$PrintOnly
$khoArgs = "-B -m kho --kho `"$KhoDir`" --host 127.0.0.1 --port $Port"
if (-not $PrintOnly) {
    $svc = @{ Trigger = New-ScheduledTaskTrigger -AtStartup
        Principal = New-ScheduledTaskPrincipal -UserId $Account -LogonType ServiceAccount -RunLevel Limited }
}
if ($UseNssm) {
    Say "== 3. Windows Service $TaskName (NSSM) chay bang $Account"
    Run $NssmExe @('install', $TaskName, $PythonExe, $khoArgs)
    Run $NssmExe @('set', $TaskName, 'AppDirectory', $RepoDir)
    Run $NssmExe @('set', $TaskName, 'ObjectName', $Account)
    Run $NssmExe @('set', $TaskName, 'AppStdout', (Join-Path $KhoDir 'logs\service.out.log'))
    Run $NssmExe @('set', $TaskName, 'AppStderr', (Join-Path $KhoDir 'logs\service.err.log'))
    Run $NssmExe @('set', $TaskName, 'AppRotateFiles', '1')
    Run $NssmExe @('set', $TaskName, 'Start', 'SERVICE_AUTO_START')
    Run $NssmExe @('start', $TaskName)
} else {
    Say "== 3. Scheduled Task $taskPath$TaskName (luc khoi dong, chay bang $Account, tu khoi dong lai)"
    if ($PrintOnly) {
        Say "TASK $taskPath$TaskName [AtStartup] ${Account}: $PythonExe $khoArgs  (cwd $RepoDir)"
    } else {
        Install-ServiceTask -TaskPath $taskPath -TaskName $TaskName -Execute $PythonExe -Argument $khoArgs -Dir $RepoDir @svc `
            -Description "API kho backup v2 (chi them, khong xoa) - 127.0.0.1:$Port"
    }
}

# --- 4. Caddy (mTLS), khong bat buoc
if ($CaddyExe) {
    Say "== 4. Caddy mTLS: task $taskPath${TaskName}Caddy chay '$CaddyExe run --config Caddyfile' trong $here"
    if ($PrintOnly) {
        Say "TASK $taskPath${TaskName}Caddy [AtStartup] ${Account}: $CaddyExe run --config Caddyfile  (cwd $here)"
    } else {
        # quyen doc deploy\kho va certs\ da cap trong Lock-InstallDir, o day chi con logs\
        New-Item -ItemType Directory -Force -Path (Join-Path $here 'logs') | Out-Null
        & icacls.exe (Join-Path $here 'logs') /grant "*${sid}:(OI)(CI)(M)" | Out-Null
        Install-ServiceTask -TaskPath $taskPath -TaskName "${TaskName}Caddy" -Execute $CaddyExe `
            -Argument 'run --config Caddyfile' -Dir $here @svc -Description 'Caddy mTLS truoc API kho (cong 8443)'
    }
}

# --- 5. kiem tra
if (-not $PrintOnly) {
    $h = Wait-Until { Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 5 } $WaitSeconds
    if (-not $h) { throw "Sau $WaitSeconds giay van chua goi duoc http://127.0.0.1:$Port/health - xem ly do trong $KhoDir\logs\kho.log" }
    Say ("== 5. Kho dang chay: {0} pack, {1} snapshot, {2}" -f $h.packs, $h.snapshots, $(if ($h.initialized) { 'da init' } else { 'CHUA init' }))
    if ($CaddyExe) {
        $tls = @(Get-Content -LiteralPath (Join-Path $here 'Caddyfile') -Encoding UTF8 | Where-Object { $_ -match '^:\d+' })[0] -replace '\D'
        if (-not (Wait-Until { (New-Object Net.Sockets.TcpClient('127.0.0.1', [int]$tls)).Close(); $true } $WaitSeconds)) {
            throw "Caddy chua nghe cong $tls. Vao $here roi chay thu: & '$CaddyExe' run --config Caddyfile  de xem loi (Caddyfile, chung chi)"
        }
        Say "== 5. Caddy dang nghe cong $tls"
    }
}
Say ''
Say 'Tiep theo:'
Say "  - Chua init: .venv\Scripts\python -m core init --repo http://127.0.0.1:$Port   (tren PC, mat khau kho cat ky)"
Say '  - mTLS: make_certs.ps1 -InitCA ; -Server -San "IP:<IP Tailscale>" ; -Client <ten may>  roi chay Caddy (hoac -CaddyExe)'
Say '  - Tuong lua: tuong_lua.ps1 (chi mo 8443 tren card Tailscale)'
Say "  - Thu cam xoa: mo PowerShell quyen thuong, chay  icacls `"$KhoDir\packs`"  -> thay dong Deny cho $Account"
exit 0
