<#
.SYNOPSIS
    Sao luu SQL Server bang sqlcmd: Full hang tuan, Diff hang ngay, Log moi 15 phut.

.DESCRIPTION
    - Kiem tra recovery model FULL truoc (ensure_full_recovery.sql).
    - Goi Diff hoac Log ma CSDL chua co ban Full nao thi sao luu Full truoc, vi chuoi log phai bat dau tu mot ban Full.
    - Moi ban sao luu deu WITH CHECKSUM va RESTORE VERIFYONLY. Ten file kem thoi gian:
        <OutDir>\<DB>\<DB>_FULL_20261014_010000.bak  /  _DIFF_ .bak  /  _LOG_ .trn
    - OutDir la thu muc de agent v2 sao luu tiep: dua len kho, khu trung lap, ma hoa.
    - Script khong xoa ban cu. Khi don thu muc phai giu lai tu ban Full gan nhat tro ve sau.
    - Log ghi vao <OutDir>\sql_backup.log. Ma thoat la 1 neu co CSDL loi.
    -PrintOnly: chi in lenh se chay, khong can SQL Server.

    Chay tay tren PC co SQL Server.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\sql\sql_backup.ps1 -Mode Full -Database ShopDB
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidateSet('Full', 'Diff', 'Log')][string]$Mode,
    [Parameter(Mandatory = $true)][string[]]$Database,
    [string]$Instance = 'localhost\SQLEXPRESS',
    [string]$OutDir = 'D:\SQLBackup',
    [switch]$PrintOnly,
    [string]$Now = ''
)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$stamp = if ($Now) { ([datetime]$Now).ToString('yyyyMMdd_HHmmss') } else { (Get-Date).ToString('yyyyMMdd_HHmmss') }
$Database = @($Database | ForEach-Object { $_ -split ',' } | Where-Object { $_ })   # -File truyen "A,B" thanh 1 chuoi
$logFile = Join-Path $OutDir 'sql_backup.log'
$plan = @{
    Full = @{ Sql = 'backup_full.sql'; Ext = 'bak'; Tag = 'FULL' }
    Diff = @{ Sql = 'backup_diff.sql'; Ext = 'bak'; Tag = 'DIFF' }
    Log  = @{ Sql = 'backup_log.sql';  Ext = 'trn'; Tag = 'LOG' }
}

function Write-Log([string]$msg) {
    $line = '{0} [{1}] {2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Mode, $msg
    Write-Host $line
    if (-not $PrintOnly) { Add-Content -LiteralPath $logFile -Value $line -Encoding UTF8 }
}

function Invoke-SqlFile([string]$file, [hashtable]$vars) {
    $path = Join-Path $here $file
    if ($PrintOnly) {
        $v = ($vars.Keys | Sort-Object | ForEach-Object { '-v {0}="{1}"' -f $_, $vars[$_] }) -join ' '
        Write-Host "SQLCMD -S $Instance -E -C -b -i `"$path`" $v"
        return 0
    }
    # Dua gia tri qua bien moi truong: "-v FILE=D:\..." goi tu PowerShell bi sqlcmd tu choi vi dau hai cham
    foreach ($k in $vars.Keys) { Set-Item -LiteralPath "env:$k" -Value $vars[$k] }
    $ErrorActionPreference = 'Continue'   # sqlcmd bao loi thi ghi vao nhat ky roi lam tiep CSDL sau
    & sqlcmd -S $Instance -E -C -b -i $path 2>&1 | ForEach-Object { Write-Log "  $_" }
    return $LASTEXITCODE
}

function Get-FullCount([string]$db) {
    $q = "SET NOCOUNT ON; SELECT COUNT(*) FROM msdb.dbo.backupset WHERE database_name = N'$db' AND type = 'D'"
    $ErrorActionPreference = 'Continue'
    $out = & sqlcmd -S $Instance -E -C -b -h -1 -W -Q $q 2>&1
    if ($LASTEXITCODE -ne 0) { Write-Log "  CANH BAO: khong doc duoc msdb ($out) - giu nguyen che do $Mode"; return 1 }
    return [int](($out | Where-Object { $_ -match '^\d+$' } | Select-Object -First 1))
}

if (-not $PrintOnly) {
    New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
    if (-not (Get-Command sqlcmd -ErrorAction SilentlyContinue)) { Write-Log 'LOI: may nay khong co sqlcmd'; exit 1 }
    $ErrorActionPreference = 'Continue'
    $out = & sqlcmd -S $Instance -E -C -b -Q 'SELECT 1' 2>&1
    if ($LASTEXITCODE -ne 0) { Write-Log "LOI: khong ket noi duoc SQL Server ${Instance}: $out"; exit 1 }
    $ErrorActionPreference = 'Stop'
}
$failed = $false
foreach ($db in $Database) {
    if ($db -notmatch '^[A-Za-z0-9_\-]+$') { Write-Log "Bo qua ten CSDL khong hop le: $db"; $failed = $true; continue }
    $dir = Join-Path $OutDir $db
    $effective = $Mode
    if ($Mode -ne 'Full') {
        if ($PrintOnly) {
            Write-Host "CHECK msdb: so ban FULL cua $db (0 -> chay FULL thay cho $Mode)"
        } elseif ((Get-FullCount $db) -eq 0) {
            Write-Log "$db chua co ban FULL -> sao luu FULL truoc (bat dau chuoi log)"
            $effective = 'Full'
        }
    }
    $p = $plan[$effective]
    $file = Join-Path $dir ('{0}_{1}_{2}.{3}' -f $db, $p.Tag, $stamp, $p.Ext)
    if (-not $PrintOnly) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }

    $rc = Invoke-SqlFile 'ensure_full_recovery.sql' @{ DB = $db }
    if ($rc -ne 0) { Write-Log "  CANH BAO: khong kiem tra/dat duoc recovery FULL cho $db (ma $rc)" }
    $rc = Invoke-SqlFile $p.Sql @{ DB = $db; FILE = $file }
    if ($rc -ne 0) {
        Write-Log "LOI: sao luu $effective $db that bai (ma $rc)"
        $failed = $true
    } else {
        $size = if ($PrintOnly) { 0 } else { (Get-Item -LiteralPath $file).Length }
        Write-Log ("OK {0} -> {1} ({2:N0} byte)" -f $effective, $file, $size)
    }
}
if ($failed) { exit 1 }
exit 0
