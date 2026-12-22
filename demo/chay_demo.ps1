<#
.SYNOPSIS
    Mo 3 cua so cho buoi demo tren MAY SERVER: server (tro toi kho), app quan tri, agent (Administrator).

.DESCRIPTION
    Lam dung muc 3 + 4 cua HUONG_DAN_2_MAY.md trong mot lenh:
      1. Kiem tra kho tren may kho tra loi /health va da khoi tao (initialized: True).
      2. Kiem tra agent\agent_config.txt: ENGINE=v2, V2_REPO=server, file mat khau kho co that.
      3. Mo cua so SERVER voi BACKUP_KHO_URL=http://<KhoIp>:<KhoPort>, cho cong 5000 mo.
      4. Mo cua so APP quan tri (python -m desktop).
      5. Mo cua so AGENT bang quyen Administrator (Windows hien hop thoai UAC, bam Yes).
    Buoc nao da chay san (cong 5000 dang nghe, agent dang chay) thi bo qua, khong mo trung.
    Moi cua so la PowerShell -NoExit: dong cua so = tat thanh phan do; Ctrl+C de dung.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File demo\chay_demo.ps1 -KhoIp 100.101.102.103
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File demo\chay_demo.ps1 -KhoIp 100.101.102.103 -KhongAgent
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$KhoIp,
    [int]$KhoPort = 8080,
    [string]$CodeDir = '',
    [switch]$KhongApp,
    [switch]$KhongAgent
)
$ErrorActionPreference = 'Stop'
if (-not $CodeDir) { $CodeDir = Split-Path -Parent $PSScriptRoot }
$CodeDir = [IO.Path]::GetFullPath($CodeDir)
$py = Join-Path $CodeDir '.venv\Scripts\python.exe'
$khoUrl = "http://${KhoIp}:$KhoPort"

function Write-Ok($m) { Write-Host "[OK]   $m" -ForegroundColor Green }
function Write-Bo($m) { Write-Host "[BO QUA] $m" -ForegroundColor DarkGray }
function Stop-Loi($m) { Write-Host "[LOI]  $m" -ForegroundColor Red; exit 1 }

function Test-Cong([int]$port) {
    [bool](Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
}

function Start-CuaSo([string]$tieuDe, [string]$lenh, [switch]$Admin) {
    # Lenh chay trong thu muc code, giu cua so sau khi thoat de con doc duoc loi
    $q = $CodeDir.Replace("'", "''")
    $full = "`$Host.UI.RawUI.WindowTitle = '$tieuDe'; Set-Location -LiteralPath '$q'; " +
            "`$env:PYTHONIOENCODING = 'utf-8'; $lenh"
    # PowerShell 5.1 noi cac phan tu ArgumentList bang dau cach, khong tu them ngoac kep: -Command an phan con lai
    $argv = @('-NoExit', '-ExecutionPolicy', 'Bypass', '-Command', $full)
    if ($Admin) { Start-Process powershell.exe -ArgumentList $argv -Verb RunAs | Out-Null }
    else { Start-Process powershell.exe -ArgumentList $argv | Out-Null }
}

Write-Host "Thu muc code : $CodeDir"
Write-Host "Kho          : $khoUrl"
Write-Host ''

# ---- 0. moi truong python ----
if (-not (Test-Path $py)) { Stop-Loi "Chua co $py - chay install.bat (va install.bat console) truoc" }

# ---- 1. kho ----
try { $h = Invoke-RestMethod "$khoUrl/health" -TimeoutSec 8 }
catch { Stop-Loi "Khong goi duoc $khoUrl/health ($($_.Exception.Message)). Kho chua chay, sai IP, hoac tuong lua may kho chua mo cong $KhoPort cho may nay" }
if (-not $h.initialized) { Stop-Loi "Kho tra loi nhung chua khoi tao: chay 'python -m core init' tren may kho" }
Write-Ok "Kho tra loi, da khoi tao: $($h.snapshots) snapshot, $($h.packs) pack"

# ---- 2. cau hinh agent ----
$cfgFile = Join-Path $CodeDir 'agent\agent_config.txt'
$cfg = @{}
foreach ($line in Get-Content $cfgFile -Encoding UTF8) {
    $t = $line.Trim()
    if ($t -and -not $t.StartsWith('#') -and $t.Contains('=')) {
        $k, $v = $t.Split('=', 2); $cfg[$k.Trim().ToUpper()] = $v.Trim()   # dong sau thang, giong agent
    }
}
$loiCfg = @()
if ($cfg['ENGINE'] -ne 'v2') { $loiCfg += "ENGINE=$($cfg['ENGINE']) (can v2)" }
if ($cfg['V2_REPO'] -ne 'server') { $loiCfg += "V2_REPO=$($cfg['V2_REPO']) (can server)" }
$pw = $cfg['V2_PASSWORD_FILE']
if (-not $pw) { $loiCfg += 'V2_PASSWORD_FILE trong' }
elseif (-not (Test-Path -LiteralPath $pw)) { $loiCfg += "khong thay file mat khau kho $pw" }
if ($loiCfg) { Stop-Loi ("agent\agent_config.txt: " + ($loiCfg -join '; ')) }
Write-Ok "agent_config.txt: ENGINE=v2, V2_REPO=server, mat khau kho $pw"

$coIdentity = Test-Path (Join-Path $CodeDir 'instance\agent_identity.json')
if (-not $coIdentity -and -not $cfg['AGENT_TOKEN']) {
    Write-Host '[CHU Y] May nay chua dang ky agent va AGENT_TOKEN trong: sau khi app mo, vao May tram > Them may >' -ForegroundColor Yellow
    Write-Host '        Tao ma dang ky, dan ma dk_... vao AGENT_TOKEN= trong agent\agent_config.txt (agent tu doc lai moi phut).' -ForegroundColor Yellow
}

# ---- 3. server ----
if (Test-Cong 5000) {
    Write-Bo 'Cong 5000 da co chuong trinh nghe (server dang chay?). Neu server do khong chay voi BACKUP_KHO_URL dung, dong no roi chay lai script'
} else {
    Start-CuaSo "SERVER - kho $khoUrl" "`$env:BACKUP_KHO_URL = '$khoUrl'; .venv\Scripts\python -m server"
    $han = (Get-Date).AddSeconds(40)
    while (-not (Test-Cong 5000)) {
        if ((Get-Date) -gt $han) { Stop-Loi 'Server chua mo cong 5000 sau 40 giay: xem loi trong cua so SERVER' }
        Start-Sleep -Milliseconds 500
    }
    Write-Ok 'Server dang nghe cong 5000'
}
# ---- 4. app quan tri ----
if ($KhongApp) { Write-Bo 'App quan tri (-KhongApp)' }
else {
    Start-CuaSo 'APP QUAN TRI' '.venv\Scripts\python -m desktop'
    Write-Ok 'Da mo app quan tri: http://127.0.0.1:5000, tai khoan admin'
}

# ---- 5. agent ----
$agentDangChay = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match '-m\s+agent(\s|$)' }
if ($KhongAgent) { Write-Bo 'Agent (-KhongAgent)' }
elseif ($agentDangChay) { Write-Bo "Agent dang chay (PID $($agentDangChay.ProcessId -join ', '))" }
else {
    try {
        Start-CuaSo 'AGENT (Administrator)' '.venv\Scripts\python -m agent' -Admin
        Write-Ok 'Da mo cua so agent (Administrator). Vai giay sau may hien trong app, cot engine V2'
    } catch { Write-Host '[CHU Y] Khong mo duoc cua so Administrator (da bam No o hop thoai UAC?). Mo PowerShell bang Run as administrator, cd vao thu muc code, chay: .venv\Scripts\python -m agent' -ForegroundColor Yellow }
}

Write-Host ''
Write-Host 'Tiep theo (KICH_BAN_DEMO.md, phan A):'
Write-Host '  - Du lieu demo : powershell -ExecutionPolicy Bypass -File demo\tao_du_lieu.ps1 -Dir D:\DemoData -SizeGB 1'
Write-Host '  - App: Sao luu ngay > may demo > nguon D:\DemoData > Dua vao kho tap trung, cho "Sao luu v2 xong"'
Write-Host "  - Xem kho lon len: Invoke-RestMethod $khoUrl/stats"
