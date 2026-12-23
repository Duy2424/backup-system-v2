<#
    Khoa quyen thu muc cai dat, chon Python an toan va dang ky task chay nen. Dung chung cho
    deploy\agent\cai_dat_agent.ps1, deploy\server\cai_dat_server.ps1, deploy\kho\cai_dat_kho.ps1 va
    scripts\sql\register_tasks.ps1:
        . (Join-Path $here '..\common\khoa_thu_muc.ps1')

    Cac task \BackupSystem\* chay bang SYSTEM (agent, server) hoac LOCAL SERVICE (kho), va nap ma Python tu thu muc cai
    dat, tu .venv va tu Python goc. Neu nguoi dung thuong ghi duoc vao day thi ai cung chen duoc ma chay bang SYSTEM,
    tuc la leo thang dac quyen. Rat de gap: D:\ mac dinh cho Users ghi, C:\ cho Authenticated Users sua.

    Cac script ap cung mot bo quyen, nen chay script nao, theo thu tu nao cung ra ket qua nhu nhau:
      - Chu so huu ca cay la Administrators. Nguoi tung chep file vao mat quyen WRITE_DAC di theo chu so huu.
      - Thu muc goc khong ke thua quyen cua o dia. SYSTEM va Administrators toan quyen, ke thua xuong moi thu ben trong.
        Users va tai khoan dich vu chi xem duoc chinh thu muc goc. File nam o goc (backup_system.db, -wal, -shm...) chi
        quan tri vao duoc.
      - Thu muc ma nguon va chuong trinh ($script:CodeDirs: agent, core, server, shared, kho, desktop, deploy, .venv,
        _internal...): Users va tai khoan dich vu chi doc va chay.
      - Con lai (instance, work, storage, .git, thu muc la) chi SYSTEM va Administrators vao duoc. Neu agent chay bang
        tai khoan khong phai quan tri thi tai khoan do duoc ghi instance\, work\ va agent\agent_config.txt.
      - Bi mat: agent\agent_config.txt (ma dang ky may) chi SYSTEM va Administrators; deploy\kho\certs (khoa TLS) quan
        tri va tai khoan dich vu doc duoc; rieng certs\ca.key chi quan tri.
    Tai khoan dich vu duoc nhan ra tu cac task \BackupSystem\ dang chay tu thu muc nay, vd kho la LOCAL SERVICE. Nho vay
    chay lai cai_dat_agent hay cai_dat_server sau cai_dat_kho khong lam kho mat quyen doc ma nguon.
#>

# Windows PowerShell duoc goi tu PowerShell 7 (chay file .bat hay python trong cua so pwsh) thua huong PSModulePath,
# trong do thu muc module cua PowerShell 7 dung truoc. Get-Acl khi ay nap nham Microsoft.PowerShell.Security cua
# PowerShell 7 va bao "could not be loaded". Dua thu muc module cua chinh Windows PowerShell len dau thi module trung
# ten luon lay dung ban. Chay thang script nay bang pwsh 7 thi khong can.
if ($PSVersionTable.PSEdition -ne 'Core') {
    $env:PSModulePath = (@("$PSHOME\Modules") + @($env:PSModulePath -split ';' |
            Where-Object { $_ -and $_.TrimEnd('\') -ne "$PSHOME\Modules" })) -join ';'
}

$script:SidSystem = 'S-1-5-18'
$script:SidAdmins = 'S-1-5-32-544'
$script:SidUsers = 'S-1-5-32-545'
# SYSTEM, Administrators, TrustedInstaller, CREATOR OWNER. CREATOR OWNER chi ap cho file do chinh nguoi do tao, ma ai
# tao duoc file thi da bi bat o ACE khac.
$script:TrustedSids = @('S-1-5-18', 'S-1-5-32-544', 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464',
    'S-1-3-0')
# Nhom rong: Everyone, Authenticated Users, Users, Guests, INTERACTIVE, ANONYMOUS, LOCAL, CONSOLE LOGON, NETWORK, BATCH,
# SERVICE, TERMINAL SERVER USER, REMOTE INTERACTIVE. Test-BroadSid tinh them Domain Users va Domain Computers.
$script:BroadSids = @('S-1-1-0', 'S-1-5-11', 'S-1-5-32-545', 'S-1-5-32-546', 'S-1-5-4', 'S-1-5-7', 'S-1-2-0', 'S-1-2-1',
    'S-1-5-2', 'S-1-5-3', 'S-1-5-6', 'S-1-5-13', 'S-1-5-14')
# Thu muc ma nguon va chuong trinh: nguoi dung va tai khoan dich vu chi doc va chay. 'bench', 'tests', 'test-scripts'
# khong co trong ban nay nhung van khoa neu may con sot lai tu ban cu.
$script:CodeDirs = @('agent', 'core', 'server', 'shared', 'kho', 'desktop', 'deploy', 'scripts', 'config', 'bench',
    'tests', 'test-scripts', 'dist', '.venv', '_internal')
# Nhung quyen tinh la sua duoc: ghi va them du lieu, ghi thuoc tinh, xoa, xoa con, doi quyen, doi chu, GENERIC_ALL,
# GENERIC_WRITE
$script:WriteMask = 0x2 -bor 0x4 -bor 0x10 -bor 0x40 -bor 0x100 -bor 0x10000 -bor 0x40000 -bor 0x80000 -bor 0x10000000 -bor 0x40000000

function ConvertTo-Sid([string]$Account) {
    if (-not $Account) { return $null }
    if ($Account -match '^S-1-[0-9-]+$') { return $Account }
    foreach ($n in @($Account, "NT AUTHORITY\$Account")) {
        try { return (New-Object Security.Principal.NTAccount($n)).Translate([Security.Principal.SecurityIdentifier]).Value }
        catch { }
    }
    return $null
}

function Get-SidName([string]$Sid) {
    try { return (New-Object Security.Principal.SecurityIdentifier($Sid)).Translate([Security.Principal.NTAccount]).Value }
    catch { return $Sid }
}

function Test-BroadSid([string]$Sid) {
    return (($script:BroadSids -contains $Sid) -or ($Sid -match '^S-1-5-21-[0-9-]+-(513|515)$'))
}

function Test-PathInside([string]$Path, [string]$Dir) {
    $p = $Path.TrimEnd('\')
    $d = $Dir.TrimEnd('\')
    return (($p -ieq $d) -or $p.StartsWith($d + '\', [StringComparison]::OrdinalIgnoreCase))
}

function Get-UnsafeWriter {
    # Tim xem ngoai SYSTEM, Administrators va TrustedInstaller con ai sua duoc $Path: nguoi co quyen ghi, xoa, doi
    # quyen, hoac chu so huu, vi chu so huu luc nao cung doi duoc quyen. ACE Deny duoc bo qua: tha bao thua con hon
    # bo sot.
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return }
    $acl = Get-Acl -LiteralPath $Path
    $seen = @{}
    foreach ($r in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        if ($r.AccessControlType -ne [Security.AccessControl.AccessControlType]::Allow) { continue }
        if (([int]$r.FileSystemRights -band $script:WriteMask) -eq 0) { continue }
        $sid = $r.IdentityReference.Value
        if (($script:TrustedSids -contains $sid) -or $seen.ContainsKey($sid)) { continue }
        $seen[$sid] = $true
        New-Object psobject -Property @{ Path = $Path; Sid = $sid; Name = (Get-SidName $sid); Broad = (Test-BroadSid $sid); Owner = $false }
    }
    $owner = $acl.GetOwner([Security.Principal.SecurityIdentifier])
    if ($owner -and -not ($script:TrustedSids -contains $owner.Value) -and -not $seen.ContainsKey($owner.Value)) {
        New-Object psobject -Property @{ Path = $Path; Sid = $owner.Value; Name = (Get-SidName $owner.Value)
            Broad = (Test-BroadSid $owner.Value); Owner = $true }
    }
}

function Test-LocalAdmin([string]$Sid) {
    # Tra ve $null khi khong biet chac, vi Get-LocalGroupMember loi voi tai khoan mo coi, tai khoan Azure AD va nhom
    # long nhau.
    $me = [Security.Principal.WindowsIdentity]::GetCurrent()
    if ($Sid -eq $me.User.Value -and
        ([Security.Principal.WindowsPrincipal]$me).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { return $true }
    try { $m = @(Get-LocalGroupMember -SID $script:SidAdmins -ErrorAction Stop) } catch { return $null }
    return [bool]@($m | Where-Object { $_.SID -and $_.SID.Value -eq $Sid }).Count
}

function Find-ReparsePoint([string]$Dir) {
    # Tim junction, symlink va file OneDrive trong cay. icacls /T di theo lien ket va doi quyen cua thu muc dich, vd ai
    # do gai san junction toi C:\Windows, nen gap lien ket la phai dung truoc khi doi quyen.
    $stack = New-Object System.Collections.Stack
    $stack.Push((New-Object IO.DirectoryInfo($Dir)))
    while ($stack.Count -gt 0) {
        $d = $stack.Pop()
        try { $items = $d.GetFileSystemInfos() } catch { continue }
        foreach ($i in $items) {
            if (($i.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { $i.FullName; continue }
            if ($i -is [IO.DirectoryInfo]) { $stack.Push($i) }
        }
    }
}

function Get-BackupTaskAccount([string]$Dir) {
    # Tai khoan thuong (khong phai SYSTEM hay quan tri) dang chay task \BackupSystem\ tu thu muc $Dir, can doc ma nguon.
    foreach ($t in @(Get-ScheduledTask -TaskPath '\BackupSystem\' -ErrorAction SilentlyContinue)) {
        $sid = ConvertTo-Sid $t.Principal.UserId
        if (-not $sid -or $sid -eq $script:SidSystem -or $sid -eq $script:SidAdmins) { continue }
        if (Test-LocalAdmin $sid) { continue }  # chay RunLevel Highest nen da co quyen Administrators
        foreach ($a in @($t.Actions)) {
            $wd = "$($a.WorkingDirectory)".Trim().Trim('"')
            if (-not $wd) { continue }
            try { $full = [IO.Path]::GetFullPath($wd) } catch { continue }
            if (Test-PathInside $full $Dir) {
                New-Object psobject -Property @{ Sid = $sid; Task = $t.TaskName
                    Agent = ("$($a.Execute) $($a.Arguments)" -match '(-m\s+agent\b)|BackupAgent\.exe') }
            }
        }
    }
}

function Get-BackupKhoDir {
    # Thu muc kho, lay tu tham so --kho cua cac task \BackupSystem\. Kho co quyen NTFS rieng: LOCAL SERVICE ghi them
    # duoc nhung khong xoa duoc.
    foreach ($t in @(Get-ScheduledTask -TaskPath '\BackupSystem\' -ErrorAction SilentlyContinue)) {
        foreach ($a in @($t.Actions)) {
            if ("$($a.Arguments)" -match '--kho\s+"([^"]+)"') { $Matches[1] }
            elseif ("$($a.Arguments)" -match '--kho\s+(\S+)') { $Matches[1] }
        }
    }
}

function Invoke-Acl {
    param([string]$Path, [string[]]$Arguments, [switch]$PrintOnly)
    if ($PrintOnly) { Write-Host ("CMD icacls.exe $Path " + ($Arguments -join ' ')); return }
    # O PowerShell 5.1, khi ErrorActionPreference la Stop thi 2>&1 tren lenh ngoai bien dong stderr dau tien thanh loi
    # dung script, va thong bao cua icacls mat theo. Tam dat Continue, gom ca stdout lan stderr, roi moi xet ma thoat.
    $eap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { $out = @(& icacls.exe $Path @Arguments 2>&1 | ForEach-Object { "$_" }) }
    finally { $ErrorActionPreference = $eap }
    if ($LASTEXITCODE -ne 0) {
        throw ("icacls $Path $($Arguments -join ' ') that bai (ma $LASTEXITCODE): " + (@($out | Select-Object -Last 5) -join ' / '))
    }
}

function Protect-SecretFile {
    # File bi mat chi de SYSTEM va Administrators dung. $WriteSids la tai khoan agent khong phai quan tri, can sua duoc
    # file de xoa ma da dung. /reset truoc de go quyen rieng da cap cho nguoi khac.
    param([string]$Path, [string[]]$WriteSids = @(), [switch]$PrintOnly)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return }
    Invoke-Acl $Path @('/reset') -PrintOnly:$PrintOnly
    $a = @('/inheritance:r', '/grant:r', '*S-1-5-18:F', '*S-1-5-32-544:F') +
        @($WriteSids | Where-Object { $_ } | ForEach-Object { "*${_}:(M)" })
    Invoke-Acl $Path $a -PrintOnly:$PrintOnly
}

function Protect-CertDir {
    # certs\ de quan tri va tai khoan dich vu doc, vi Caddy can server.key, ca.crt va clients\*.crt. Rieng ca.key chi
    # quan tri doc duoc.
    param([string]$Path, [string[]]$ReadSids = @(), [switch]$PrintOnly)
    $a = @('/inheritance:r', '/grant:r', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F') +
        @($ReadSids | Where-Object { $_ } | ForEach-Object { "*${_}:(OI)(CI)(RX)" })
    Invoke-Acl $Path $a -PrintOnly:$PrintOnly
    Protect-SecretFile (Join-Path $Path 'ca.key') -PrintOnly:$PrintOnly
}

function Confirm-InstallDir([string]$Dir) {
    $sys = @("$env:SystemDrive\", $env:windir, $env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:ProgramData,
        "$env:SystemDrive\Users", $env:USERPROFILE, $env:PUBLIC) | Where-Object { $_ } | ForEach-Object { $_.TrimEnd('\') }
    if ($Dir -match '^[A-Za-z]:\\?$' -or ($sys -contains $Dir.TrimEnd('\'))) {
        throw "Khong khoa quyen '$Dir': day la thu muc he thong / goc o dia. Dat chuong trinh vao thu muc rieng (vd C:\BackupSystem)."
    }
    $marks = @('shared\config.py', 'BackupAgent.exe', '_internal', 'agent\agent_config.txt')
    if (-not @($marks | Where-Object { Test-Path -LiteralPath (Join-Path $Dir $_) }).Count) {
        throw "'$Dir' khong giong thu muc chuong trinh Backup System (khong co shared\config.py / BackupAgent.exe) - kiem tra -RepoDir."
    }
}

function Lock-InstallDir {
    <#
        Khoa thu muc cai dat theo chinh sach o dau file. Chay lai bao nhieu lan cung ra ket qua nhu nhau.
        -ServiceSids: tai khoan ngoai SYSTEM chay ma tu day (kho dung LOCAL SERVICE), duoc doc va chay ma nguon.
        -DataSids: tai khoan agent khong phai quan tri, duoc ghi instance\, work\ va agent\agent_config.txt.
        -KhoDirs: thu muc kho. Kho co quyen NTFS rieng nen khong duoc nam trong thu muc cai dat.
        -PrintOnly: chi in lenh icacls, khong doi gi va khong can quyen Administrator.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Dir,
        [string[]]$ServiceSids = @(),
        [string[]]$DataSids = @(),
        [string[]]$KhoDirs = @(),
        [switch]$PrintOnly
    )
    if (-not (Test-Path -LiteralPath $Dir -PathType Container)) { throw "Khong co thu muc cai dat '$Dir'" }
    $Dir = (Resolve-Path -LiteralPath $Dir).ProviderPath.TrimEnd('\')
    Confirm-InstallDir $Dir
    $problems = @()
    $links = @(Find-ReparsePoint $Dir)
    if ($links.Count) {
        $problems += "Trong '$Dir' co lien ket (junction / symlink / file OneDrive): " + (@($links | Select-Object -First 5) -join ', ') +
            '. icacls /T se di theo lien ket va doi quyen cua thu muc DICH - xoa cac lien ket (hoac cai vao thu muc rieng, ' +
            'khong dong bo OneDrive) roi chay lai.'
    }
    foreach ($k in @(@($KhoDirs) + @(Get-BackupKhoDir) | Where-Object { $_ })) {
        try { $kf = [IO.Path]::GetFullPath($k) } catch { continue }
        if (Test-PathInside $kf $Dir) {
            $problems += "Kho '$kf' nam trong thu muc chuong trinh '$Dir' - khoa quyen se xoa quyen NTFS rieng cua kho. " +
                'Chuyen kho ra ngoai (vd D:\kho-v2) roi chay lai.'
        }
    }
    foreach ($p in $problems) {
        if ($PrintOnly) { Write-Host "LOI (chay that se dung lai): $p" } else { throw $p }
    }

    $trusted = @($script:SidSystem, $script:SidAdmins)
    foreach ($t in @(Get-BackupTaskAccount $Dir)) {
        $ServiceSids += $t.Sid
        if ($t.Agent) { $DataSids += $t.Sid }
    }
    $DataSids = @($DataSids | Where-Object { $_ -and ($trusted -notcontains $_) } | Select-Object -Unique)
    $ServiceSids = @(@($ServiceSids) + $DataSids | Where-Object { $_ -and ($trusted -notcontains $_) } | Select-Object -Unique)
    $codeDirs = @($script:CodeDirs | ForEach-Object { Join-Path $Dir $_ } | Where-Object { Test-Path -LiteralPath $_ -PathType Container })
    $before = @(@($Dir) + $codeDirs | ForEach-Object { Get-UnsafeWriter $_ })

    $who = 'Users'
    if ($ServiceSids.Count) { $who += ', ' + (@($ServiceSids | ForEach-Object { Get-SidName $_ }) -join ', ') }
    Write-Host "== Khoa quyen thu muc cai dat ${Dir}: chi SYSTEM + Administrators sua duoc; $who chi doc/chay ma nguon (co the mat vai phut)"
    # 1. dat Administrators lam chu so huu ca cay
    Invoke-Acl $Dir @('/setowner', "*$($script:SidAdmins)", '/T', '/C', '/Q') -PrintOnly:$PrintOnly
    # 2. o thu muc goc, bo quyen ke thua tu o dia va cac ACE rieng con sot, vd ACE cap cho mot nguoi dung cu the. Phai
    # /remove:g truoc, vi /grant:r de nguyen ACE cu khac co thua ke, vd Users:(OI)(CI)(M)
    $readers = @($script:SidUsers) + @($ServiceSids)
    $rootArgs = @('/inheritance:r', '/remove:g') + @($readers | ForEach-Object { "*$_" }) +
        @('/grant:r', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F') + @($readers | ForEach-Object { "*${_}:(RX)" })
    Invoke-Acl $Dir $rootArgs -PrintOnly:$PrintOnly
    $keep = @($trusted) + $readers
    $explicit = @((Get-Acl -LiteralPath $Dir).GetAccessRules($true, $false, [Security.Principal.SecurityIdentifier]) |
        ForEach-Object { $_.IdentityReference.Value } | Where-Object { $keep -notcontains $_ } | Select-Object -Unique)
    foreach ($s in $explicit) { Invoke-Acl $Dir @('/remove:g', "*$s") -PrintOnly:$PrintOnly }
    # 3. moi thu ben trong bo ACE rieng va ke thua tu goc, tuc la mac dinh chi SYSTEM va Administrators
    Invoke-Acl (Join-Path $Dir '*') @('/reset', '/T', '/C', '/Q') -PrintOnly:$PrintOnly
    # 4. ma nguon va chuong trinh: cho doc va chay
    $readArgs = @($readers | ForEach-Object { "*${_}:(OI)(CI)(RX)" })
    foreach ($d in $codeDirs) { Invoke-Acl $d (@('/grant') + $readArgs) -PrintOnly:$PrintOnly }
    # 5. neu agent chay bang tai khoan khong phai quan tri thi cho ghi du lieu cua agent
    if ($DataSids.Count) {
        foreach ($n in 'instance', 'work') {
            $p = Join-Path $Dir $n
            if (-not $PrintOnly) { New-Item -ItemType Directory -Force -Path $p | Out-Null }
            Invoke-Acl $p (@('/grant') + @($DataSids | ForEach-Object { "*${_}:(OI)(CI)(M)" })) -PrintOnly:$PrintOnly
        }
    }
    # 6. file bi mat
    Protect-SecretFile (Join-Path $Dir 'agent\agent_config.txt') -WriteSids $DataSids -PrintOnly:$PrintOnly
    $certs = Join-Path $Dir 'deploy\kho\certs'
    if (Test-Path -LiteralPath $certs -PathType Container) { Protect-CertDir $certs -ReadSids $ServiceSids -PrintOnly:$PrintOnly }
    $klogs = Join-Path $Dir 'deploy\kho\logs'
    if ((Test-Path -LiteralPath $klogs -PathType Container) -and $ServiceSids.Count) {
        Invoke-Acl $klogs (@('/grant') + @($ServiceSids | ForEach-Object { "*${_}:(OI)(CI)(M)" })) -PrintOnly:$PrintOnly
    }
    # 7. kiem tra lai
    if (-not $PrintOnly) {
        $after = @(@($Dir) + $codeDirs | ForEach-Object { Get-UnsafeWriter $_ })
        if ($after.Count) {
            throw ('Khoa quyen chua xong - van sua duoc: ' + (@($after | ForEach-Object { "$($_.Name) ($($_.Path))" }) -join ', '))
        }
        Write-Host "Da khoa quyen $Dir"
    }
    if ($before.Count) {
        $names = @($before | ForEach-Object { $_.Name } | Select-Object -Unique) -join ', '
        Write-Host "CANH BAO: truoc khi khoa, $names SUA DUOC ma nguon trong $Dir (task SYSTEM se nap ma do)."
        Write-Host '          Tu gio chi quan tri sua duoc; neu may co the da bi xam nhap truoc do, cai lai tu ban sach.'
    }
    if (Test-Path -LiteralPath (Join-Path $Dir '.git')) {
        Write-Host "LUU Y: $Dir la ban git (dev): tu nay chi Administrators sua duoc ma. Muon sua ma bang tai khoan thuong:"
        Write-Host "       go task truoc roi tra quyen:  icacls `"$Dir`" /reset /T /C /Q   (khong chay task SYSTEM tu thu muc ghi duoc)"
    }
}

function Get-OtherItem([string]$Dir, [string[]]$Known) {
    # Ten vai thu trong $Dir khong phai cua chuong trinh, rong neu khong co. Truoc khi thay het quyen cua mot thu muc phai
    # biet no co dang chua do cua nguoi khac khong.
    @(Get-ChildItem -LiteralPath "$Dir\" -Force -ErrorAction SilentlyContinue | Where-Object { $Known -notcontains $_.Name } |
        Select-Object -First 3 -ExpandProperty Name) -join ', '
}

function Find-Program([string]$Exe) {
    # Duong dan day du. Ten khong kem duong dan thi tim theo PATH
    if ([IO.Path]::IsPathRooted($Exe)) {
        if (Test-Path -LiteralPath $Exe -PathType Leaf) { return (Resolve-Path -LiteralPath $Exe).ProviderPath }
    } else {
        $c = Get-Command $Exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($c) { return $c.Source }
    }
}

function Get-ServiceProgram([string]$Exe, [string]$Account, [switch]$PrintOnly) {
    # Chuong trinh ngoai (caddy.exe, nssm.exe) chay bang tai khoan dich vu. Nguoi dung thuong thay duoc no thi chay duoc
    # chuong trinh cua ho bang tai khoan do, nen phai dung lai.
    $path = Find-Program $Exe
    $why = ''
    if (-not $path) { $why = "Khong tim thay $Exe" } else {
        $bad = @($path, (Split-Path -Parent $path) | ForEach-Object { Get-UnsafeWriter $_ } |
            Where-Object { $_.Broad -or (Test-LocalAdmin $_.Sid) -eq $false } | Select-Object -First 1)
        if ($bad.Count) {
            $why = "$($bad[0].Name) (khong phai quan tri) sua duoc $($bad[0].Path), ma chuong trinh nay se chay bang $Account. " +
                'Chep no vao mot thu muc trong C:\Program Files roi chay lai.'
        }
    }
    if ($why) { if ($PrintOnly) { Write-Host "LOI (chay that se dung lai): $why" } else { throw $why } }
    if ($path) { return $path } else { return $Exe }
}

function Get-ServicePython {
    <#
        Tim Python cho task (SYSTEM hoac LOCAL SERVICE) va kiem tra xem no co an toan khong. .venv nam trong thu muc cai
        dat nen da duoc khoa, nhung .venv con tro toi Python goc (stdlib, DLL). Python goc ma nguoi dung thuong sua duoc
        thi ho chen duoc ma chay bang SYSTEM, nen phai dung lai. Python cai rieng cho mot tai khoan quan tri (AppData)
        thi chi canh bao. Tra ve duong dan tuyet doi cua python.exe de dang ky task, khong de task tim theo PATH.
    #>
    param([string]$PythonExe, [string]$InstallDir, [string]$Account = 'SYSTEM', [switch]$PrintOnly)
    $exe = Find-Program $PythonExe
    $errs = @()
    $base = $null
    if (-not $exe) {
        $errs += "Khong tim thay $PythonExe - tao .venv trong thu muc chuong trinh bang Python cai cho moi nguoi dung " +
            '(python -m venv .venv; .venv\Scripts\pip install -r requirements.txt) hoac chi ro -PythonExe <duong dan tuyet doi>.'
    } elseif ($exe -match '\\WindowsApps\\') {
        $errs += "$exe la Python cua Microsoft Store - tai khoan $Account khong chay duoc. Cai Python tu python.org (Install for all users)."
    } else {
        $exeDir = Split-Path -Parent $exe
        $venvRoot = Split-Path -Parent $exeDir
        $cfg = Join-Path $venvRoot 'pyvenv.cfg'
        $paths = @()
        $base = $exeDir
        if (Test-Path -LiteralPath $cfg -PathType Leaf) {
            if (-not (Test-PathInside $venvRoot $InstallDir)) { $paths += $venvRoot, $exeDir, (Join-Path $venvRoot 'Lib\site-packages') }
            $line = Get-Content -LiteralPath $cfg -Encoding UTF8 | Where-Object { $_ -match '^\s*home\s*=' } | Select-Object -First 1
            $base = $null
            if ($line) { $base = ($line -replace '^\s*home\s*=\s*', '').Trim() }
        }
        if ($base -and -not (Test-PathInside $base $InstallDir)) {
            $paths += $base, (Join-Path $base 'Lib'), (Join-Path $base 'DLLs'), (Join-Path $base 'Lib\site-packages')
        }
        $bad = @($paths | Where-Object { Test-Path -LiteralPath $_ } | ForEach-Object { Get-UnsafeWriter $_ })
        $warn = @()
        foreach ($g in @($bad | Group-Object Sid)) {
            $w = $g.Group[0]
            $isAdmin = $null
            if (-not $w.Broad) { $isAdmin = Test-LocalAdmin $w.Sid }
            if ($w.Broad -or $isAdmin -eq $false) {
                $errs += "$($w.Name) (khong phai quan tri) sua duoc $($w.Path): ma Python do se chay bang $Account. Cai Python " +
                    "tu python.org (Install for all users, vao C:\Program Files), tao lai .venv bang Python do roi chay lai."
            } else { $warn += $w.Name }
        }
        if ($warn.Count) {
            Write-Host ("CANH BAO: Python goc $base cai rieng cho " + (@($warn | Select-Object -Unique) -join ', ') +
                ': chuong trinh chay quyen thuong cua tai khoan do van sua duoc Python ma task chay bang ' + $Account +
                ' nap. Khuyen nghi cai Python cho moi nguoi dung (C:\Program Files) roi tao lai .venv.')
        }
        $acctSid = ConvertTo-Sid $Account
        if ($base -and ($acctSid -eq 'S-1-5-19' -or $acctSid -eq 'S-1-5-20') -and $base -match '^[A-Za-z]:\\Users\\') {
            Write-Host "CANH BAO: $Account khong doc duoc Python trong thu muc ca nhan $base -> task se khong chay. Cai Python cho moi nguoi dung (C:\Program Files) roi tao lai .venv."
        }
    }
    foreach ($e in $errs) {
        if ($PrintOnly) { Write-Host "LOI (chay that se dung lai): $e" } else { throw $e }
    }
    if (-not $exe) { return $PythonExe }
    if ($base -and $base -ne (Split-Path -Parent $exe)) { Write-Host "PYTHON $exe (Python goc $base)" } else { Write-Host "PYTHON $exe" }
    return $exe
}

function Wait-Until([scriptblock]$Try, [int]$Seconds) {
    # Dich vu vua cai can vai giay moi tra loi, may cham hay bi quet virus thi lau hon. Thu lai toi khi $Try khong bao loi,
    # het gio thi tra ve $null.
    $end = (Get-Date).AddSeconds($Seconds)
    do { try { return & $Try } catch { Start-Sleep -Milliseconds 500 } } while ((Get-Date) -lt $end)
}

function Install-ServiceTask {
    # Dang ky task chay nen cho agent, server hoac kho roi chay luon. Khong gioi han thoi gian chay, chuyen sang pin hay
    # UPS van chay. Task Scheduler khong chac chan chay lai chuong trinh thoat voi ma loi, nen them lich 5 phut mot lan:
    # con dang chay thi IgnoreNew bo qua, da dung thi chay lai. Vi vay muon tat han phai Disable-ScheduledTask roi moi Stop.
    param([string]$TaskPath, [string]$TaskName, [string]$Execute, [string]$Argument, [string]$Dir, [CimInstance]$Trigger,
        [CimInstance]$Principal, [string]$Description)
    $task = @{ TaskPath = $TaskPath; TaskName = $TaskName }
    # Cai de len ban dang chay thi dung no truoc, neu khong IgnoreNew bo qua lenh chay va ma cu, cau hinh cu con chay tiep
    if (Get-ScheduledTask @task -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask @task -ErrorAction SilentlyContinue
        for ($i = 0; $i -lt 60 -and (Get-ScheduledTask @task).State -eq 'Running'; $i++) { Start-Sleep -Milliseconds 500 }
    }
    $run = @{ Execute = $Execute; WorkingDirectory = $Dir }
    if ($Argument) { $run.Argument = $Argument }
    $again = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5) `
        -RepetitionDuration (New-TimeSpan -Days 3650)
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
        -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $new = New-ScheduledTask -Action (New-ScheduledTaskAction @run) -Trigger @($Trigger, $again) -Principal $Principal `
        -Settings $settings -Description $Description
    Register-ScheduledTask @task -InputObject $new -Force | Out-Null
    Start-ScheduledTask @task
}
