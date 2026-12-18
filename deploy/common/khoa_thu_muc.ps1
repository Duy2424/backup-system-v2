<#
    Khoa quyen thu muc cai dat - dung chung cho deploy\agent\cai_dat_agent.ps1, deploy\server\cai_dat_server.ps1 va
    deploy\kho\cai_dat_kho.ps1:   . (Join-Path $here '..\common\khoa_thu_muc.ps1')

    Vi sao: task \BackupSystem\* chay bang SYSTEM (agent, server) / LOCAL SERVICE (kho) va nap ma Python tu thu muc
    cai dat, tu .venv va tu Python goc. Thu muc ma nguoi dung thuong GHI duoc thi ai cung chen duoc ma chay bang
    SYSTEM (vd D:\ mac dinh cho Users ghi, C:\ cho Authenticated Users sua) -> leo thang dac quyen.

    Chinh sach (giong het nhau o ca 3 script: chay script nao, theo thu tu nao cung ra cung mot bo quyen):
      - chu so huu ca cay: Administrators (nguoi tung chep file mat quyen WRITE_DAC cua chu so huu)
      - thu muc goc: tat ke thua tu o dia; SYSTEM + Administrators toan quyen (ke thua xuong moi thu ben trong);
        Users + tai khoan dich vu chi xem duoc chinh thu muc goc. File o goc (backup_system.db, -wal, -shm...) chi admin.
      - thu muc ma nguon / chuong trinh ($script:CodeDirs: agent, core, server, shared, kho, desktop, deploy, .venv,
        _internal...): Users + tai khoan dich vu chi DOC / CHAY.
      - con lai (instance, work, storage, .git, thu muc la): chi SYSTEM + Administrators (tai khoan agent khong phai
        quan tri - neu co - duoc ghi instance\ va work\).
      - bi mat: agent\agent_config.txt (ma dang ky may) chi SYSTEM + Administrators; deploy\kho\certs (khoa TLS) chi
        admin + tai khoan dich vu doc; certs\ca.key chi admin.
    Tai khoan dich vu duoc tu nhan ra tu cac task \BackupSystem\ dang chay tu thu muc nay (vd kho = LOCAL SERVICE): chay
    lai cai_dat_agent / cai_dat_server sau cai_dat_kho khong lam mat quyen doc ma kho can.
#>

# Windows PowerShell mo tu mot tien trinh con cua PowerShell 7 (vd pytest chay trong pwsh tren GitHub Actions, file .bat
# hay python goi tu cua so pwsh) thua huong PSModulePath co thu muc module cua PowerShell 7 dung TRUOC. Khi do Get-Acl
# nap nham Microsoft.PowerShell.Security cua PowerShell 7 va bao "could not be loaded". Dua thu muc module cua chinh
# Windows PowerShell len dau de module trung ten luon lay ban dung (pwsh 7 chay thang script nay thi khong can).
if ($PSVersionTable.PSEdition -ne 'Core') {
    $env:PSModulePath = (@("$PSHOME\Modules") + @($env:PSModulePath -split ';' |
            Where-Object { $_ -and $_.TrimEnd('\') -ne "$PSHOME\Modules" })) -join ';'
}

$script:SidSystem = 'S-1-5-18'
$script:SidAdmins = 'S-1-5-32-544'
$script:SidUsers = 'S-1-5-32-545'
# SYSTEM, Administrators, TrustedInstaller, CREATOR OWNER (chi ap cho file chinh nguoi tao tao ra: ai tao duoc file thi
# da bi bat o ACE khac)
$script:TrustedSids = @('S-1-5-18', 'S-1-5-32-544', 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464',
    'S-1-3-0')
# nhom rong: Everyone, Authenticated Users, Users, Guests, INTERACTIVE, ANONYMOUS, LOCAL, CONSOLE LOGON, NETWORK, BATCH,
# SERVICE, TERMINAL SERVER USER, REMOTE INTERACTIVE (+ Domain Users / Domain Computers)
$script:BroadSids = @('S-1-1-0', 'S-1-5-11', 'S-1-5-32-545', 'S-1-5-32-546', 'S-1-5-4', 'S-1-5-7', 'S-1-2-0', 'S-1-2-1',
    'S-1-5-2', 'S-1-5-3', 'S-1-5-6', 'S-1-5-13', 'S-1-5-14')
# thu muc ma nguon / chuong trinh: nguoi dung + tai khoan dich vu chi DOC / CHAY
# ('bench', 'test-scripts': chi con tren may cai tu ban cu - van khoa neu con sot lai)
$script:CodeDirs = @('agent', 'core', 'server', 'shared', 'kho', 'desktop', 'deploy', 'scripts', 'config', 'bench',
    'tests', 'test-scripts', 'dist', '.venv', '_internal')
# quyen SUA: ghi / them du lieu, ghi thuoc tinh, xoa, xoa con, doi quyen, doi chu (+ GENERIC_ALL / GENERIC_WRITE)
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
    # Ai ngoai SYSTEM / Administrators / TrustedInstaller SUA duoc $Path: co quyen ghi / xoa / doi quyen, hoac la chu
    # so huu (chu so huu luon doi duoc quyen). Bo qua ACE Deny (danh gia than trong: co the bao thua, khong bao sot).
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
    # $true / $false; $null = khong biet (Get-LocalGroupMember loi voi tai khoan mo coi / Azure AD, nhom long nhau)
    $me = [Security.Principal.WindowsIdentity]::GetCurrent()
    if ($Sid -eq $me.User.Value -and
        ([Security.Principal.WindowsPrincipal]$me).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { return $true }
    try { $m = @(Get-LocalGroupMember -SID $script:SidAdmins -ErrorAction Stop) } catch { return $null }
    return [bool]@($m | Where-Object { $_.SID -and $_.SID.Value -eq $Sid }).Count
}

function Find-ReparsePoint([string]$Dir) {
    # junction / symlink / file OneDrive trong cay: icacls /T di theo lien ket va doi quyen cua thu muc DICH (vd ai do
    # da gai junction toi C:\Windows) -> phai dung lai truoc khi doi quyen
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
    # Tai khoan (khong phai SYSTEM / quan tri) cua cac task \BackupSystem\ chay tu thu muc $Dir: can doc ma nguon.
    foreach ($t in @(Get-ScheduledTask -TaskPath '\BackupSystem\' -ErrorAction SilentlyContinue)) {
        $sid = ConvertTo-Sid $t.Principal.UserId
        if (-not $sid -or $sid -eq $script:SidSystem -or $sid -eq $script:SidAdmins) { continue }
        if (Test-LocalAdmin $sid) { continue }  # task quan tri chay RunLevel Highest -> da du quyen qua Administrators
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
    # Thu muc kho cua cac task \BackupSystem\ (tham so --kho): kho co quyen NTFS rieng (LOCAL SERVICE ghi them, cam xoa)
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
    # PowerShell 5.1: 2>&1 tren lenh ngoai khi ErrorActionPreference = Stop -> dong stderr dau tien thanh loi dung script
    # (mat thong bao cua icacls). Tam dat Continue, gom ca stdout + stderr, roi xet ma thoat.
    $eap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { $out = @(& icacls.exe $Path @Arguments 2>&1 | ForEach-Object { "$_" }) }
    finally { $ErrorActionPreference = $eap }
    if ($LASTEXITCODE -ne 0) {
        throw ("icacls $Path $($Arguments -join ' ') that bai (ma $LASTEXITCODE): " + (@($out | Select-Object -Last 5) -join ' / '))
    }
}

function Protect-SecretFile {
    # File bi mat: chi SYSTEM + Administrators (+ $WriteSids sua duoc - agent khong phai quan tri can xoa ma da dung)
    param([string]$Path, [string[]]$WriteSids = @(), [switch]$PrintOnly)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return }
    $a = @('/inheritance:r', '/grant:r', '*S-1-5-18:F', '*S-1-5-32-544:F') +
        @($WriteSids | Where-Object { $_ } | ForEach-Object { "*${_}:(M)" })
    Invoke-Acl $Path $a -PrintOnly:$PrintOnly
}

function Protect-CertDir {
    # certs\ cua Caddy: admin + tai khoan dich vu (Caddy doc server.key, ca.crt, clients\*.crt); ca.key chi admin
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
        Khoa thu muc cai dat theo chinh sach o dau file. Chay lai bao nhieu lan cung duoc (ket qua nhu nhau).
        -ServiceSids: tai khoan chay ma tu day ngoai SYSTEM (kho: LOCAL SERVICE) -> doc / chay ma nguon.
        -DataSids   : tai khoan agent khong phai quan tri -> ghi instance\, work\, agent\agent_config.txt.
        -KhoDirs    : thu muc kho - khong duoc nam trong thu muc cai dat (kho co quyen NTFS rieng).
        -PrintOnly  : chi in lenh icacls (khong can quyen admin, khong doi gi).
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
    # 1. chu so huu ca cay -> Administrators
    Invoke-Acl $Dir @('/setowner', "*$($script:SidAdmins)", '/T', '/C', '/Q') -PrintOnly:$PrintOnly
    # 2. goc: bo ke thua tu o dia + ACE rieng con sot (vd cap cho 1 nguoi dung cu the)
    $rootArgs = @('/inheritance:r', '/grant:r', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F', '*S-1-5-32-545:(RX)') +
        @($ServiceSids | ForEach-Object { "*${_}:(RX)" })
    Invoke-Acl $Dir $rootArgs -PrintOnly:$PrintOnly
    $keep = @($trusted) + @($script:SidUsers) + @($ServiceSids)
    $explicit = @((Get-Acl -LiteralPath $Dir).GetAccessRules($true, $false, [Security.Principal.SecurityIdentifier]) |
        ForEach-Object { $_.IdentityReference.Value } | Where-Object { $keep -notcontains $_ } | Select-Object -Unique)
    foreach ($s in $explicit) { Invoke-Acl $Dir @('/remove:g', "*$s") -PrintOnly:$PrintOnly }
    # 3. moi thu ben trong: bo ACE rieng, ke thua tu goc -> mac dinh chi SYSTEM + Administrators
    Invoke-Acl (Join-Path $Dir '*') @('/reset', '/T', '/C', '/Q') -PrintOnly:$PrintOnly
    # 4. ma nguon / chuong trinh: chi doc / chay
    $readArgs = @('*S-1-5-32-545:(OI)(CI)(RX)') + @($ServiceSids | ForEach-Object { "*${_}:(OI)(CI)(RX)" })
    foreach ($d in $codeDirs) { Invoke-Acl $d (@('/grant') + $readArgs) -PrintOnly:$PrintOnly }
    # 5. agent chay bang tai khoan khong phai quan tri (neu co): ghi du lieu cua agent
    if ($DataSids.Count) {
        foreach ($n in 'instance', 'work') {
            $p = Join-Path $Dir $n
            if (-not $PrintOnly) { New-Item -ItemType Directory -Force -Path $p | Out-Null }
            Invoke-Acl $p (@('/grant') + @($DataSids | ForEach-Object { "*${_}:(OI)(CI)(M)" })) -PrintOnly:$PrintOnly
        }
    }
    # 6. bi mat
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

function Get-ServicePython {
    <#
        Python ma task (SYSTEM / LOCAL SERVICE) se chay: .venv trong thu muc cai dat (da khoa) + Python goc ma .venv tro
        toi (stdlib, DLL). Python goc ma nguoi dung thuong sua duoc -> ai do chen ma chay bang SYSTEM: DUNG LAI. Python cai
        rieng cho 1 tai khoan quan tri (AppData) -> canh bao. Tra ve duong dan tuyet doi cua python.exe (dang ky task bang
        duong dan nay - khong de task tim python.exe theo PATH).
    #>
    param([string]$PythonExe, [string]$InstallDir, [string]$Account = 'SYSTEM', [switch]$PrintOnly)
    $exe = $null
    if ([IO.Path]::IsPathRooted($PythonExe)) {
        if (Test-Path -LiteralPath $PythonExe -PathType Leaf) { $exe = (Resolve-Path -LiteralPath $PythonExe).ProviderPath }
    } else {
        $c = Get-Command $PythonExe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($c) { $exe = $c.Source }
    }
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
            $line = Get-Content -LiteralPath $cfg | Where-Object { $_ -match '^\s*home\s*=' } | Select-Object -First 1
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
