<#
  Ham ho tro cho cac file .bat trong demo\mang. Bien (CARD, HOST_NAME, GOC...) lay tu _cau_hinh.bat
  qua bien moi truong. Chay duoc tren PowerShell 4+ (Windows 8.1 / Server 2012 R2 tro len).

    -Lam doc -Muc ipv4|ipv6|tuong_lua|hosts|dinh_tuyen|router|proxy|defender
        In trang thai (chi doc, khong can Administrator).
    -Lam goc -Muc ipv4|ipv6|tuong_lua|hosts|router|proxy|defender
        Ghi lenh dua muc ve nhu luc nay vao %GOC%\<muc>.cmd. Da co file thi giu nguyen: lan ghi dau tien
        la trang thai truoc demo. don_dep.bat chay cac file nay.
    -Lam card            Card demo dung duoc khong: OK (dang rut day) | DANG_DUNG | TAT | KHONG_CO
    -Lam co_v6           1 neu card demo co dia chi IPv6 demo, 0 neu khong
    -Lam profile_ranh    Profile tuong lua khong card nao dung (domain / private / public)
    -Lam gateway         Default gateway IPv4 dang dung
    -Lam nat_tao|nat_xoa NAT demo; bo qua neu may khong co WinNAT
#>
param(
    [Parameter(Mandatory = $true)][string]$Lam,
    [string]$Muc = ''
)
$ErrorActionPreference = 'SilentlyContinue'
$ProgressPreference = 'SilentlyContinue'
$card = $env:CARD
$goc = $env:GOC
$ieKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
$tcpKey = 'HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters'

# ---------------------------------------------------------------------------------------- tien ich

function J($items) {
    $x = @($items | Where-Object { "$_" -ne '' })
    if ($x.Count) { $x -join ', ' } else { '-' }
}

function Co($ok, $text) {
    if ($ok) { "[CO]    $text" } else { "[THIEU] $text" }
}

function V($s) {
    if ("$s" -eq '') { '(trong)' } else { "$s" }
}

function Get-ProfileRanh {
    $dung = @(Get-NetConnectionProfile | ForEach-Object {
            switch ([string]$_.NetworkCategory) {
                'DomainAuthenticated' { 'domain' }
                'Private' { 'private' }
                'Public' { 'public' }
            } })
    @('domain', 'private', 'public' | Where-Object { $dung -notcontains $_ })
}

function Get-ArpTinh {
    # Cung bo loc voi agent\router_win.py: bo multicast, broadcast, MAC rong
    $alias = @{}
    foreach ($n in @(Get-NetAdapter)) { $alias[[int]$n.ifIndex] = $n.Name }
    @(Get-NetNeighbor -AddressFamily IPv4 -State Permanent | Where-Object {
            $alias.ContainsKey([int]$_.ifIndex) -and $_.LinkLayerAddress -match '^[0-9A-F]{2}(-[0-9A-F]{2}){5}$' -and
            $_.LinkLayerAddress -notmatch '^(00-00-00-00-00-00|FF-FF-FF-FF-FF-FF|01-00-5E-.*)$' -and
            $_.IPAddress -notmatch '^(22[4-9]|23\d|255)\.' -and $_.IPAddress -notlike '*.255' } |
        Sort-Object InterfaceAlias, IPAddress)
}

# ---------------------------------------------------------------------------------------- doc

function Doc-Card($fam) {
    # Lay hang loat roi loc theo card: goi tung card cham gap nhieu lan
    $ifs = @(Get-NetIPInterface -AddressFamily $fam)
    $ips = @(Get-NetIPAddress -AddressFamily $fam)
    $gws = @(Get-NetRoute -DestinationPrefix $(if ($fam -eq 'IPv4') { '0.0.0.0/0' } else { '::/0' }))
    $dns = @(Get-DnsClientServerAddress -AddressFamily $fam)
    foreach ($a in @(Get-NetAdapter | Sort-Object Name)) {
        $idx = $a.ifIndex
        $i = $ifs | Where-Object { $_.ifIndex -eq $idx } | Select-Object -First 1
        if (-not $i) { '  {0} [{1}]: khong bat {2}' -f $a.Name, $a.Status, $fam; continue }
        $ip = $ips | Where-Object { $_.InterfaceIndex -eq $idx } | Sort-Object IPAddress | ForEach-Object {
            if ($fam -eq 'IPv4') {
                if ($_.IPAddress -like '169.254.*') { 'tu cap 169.254.x.x' } else { '{0}/{1}' -f $_.IPAddress, $_.PrefixLength }
            }
            elseif ($_.IPAddress -notlike 'fe80*' -and [string]$_.SuffixOrigin -ne 'Random') { '{0}/{1}' -f $_.IPAddress, $_.PrefixLength }
        }
        $gw = $gws | Where-Object { $_.ifIndex -eq $idx } | ForEach-Object { $_.NextHop } | Sort-Object -Unique
        $d = ($dns | Where-Object { $_.InterfaceIndex -eq $idx } | Select-Object -First 1).ServerAddresses
        if ($fam -eq 'IPv4') { '  {0} [{1}] DHCP {2}' -f $a.Name, $a.Status, $i.Dhcp } else { '  {0} [{1}]' -f $a.Name, $a.Status }
        '      {0} {1} | gateway {2} | DNS {3}' -f $(if ($fam -eq 'IPv4') { 'IP' } else { 'IPv6' }), (J $ip), (J $gw), (J $d)
    }
}

function Doc-IPv4 {
    'Tat ca card mang (trang thai, DHCP, dia chi IPv4, gateway, DNS):'
    Doc-Card 'IPv4'
}

function Doc-IPv6 {
    $mine = @(Get-NetIPAddress -InterfaceAlias $card -AddressFamily IPv6 | Where-Object { $_.IPAddress -eq $env:V6_ADDR })
    Co $mine.Count ('dia chi demo {0}/{1} tren card {2}  (chuan_bi tao)' -f $env:V6_ADDR, $env:V6_PREFIX, $card)
    'Tat ca card mang (IPv6 toan cuc - bo link-local fe80 va dia chi tam thoi; gateway; DNS):'
    Doc-Card 'IPv6'
}

function Doc-TuongLua {
    'Profile dang dung (theo card):'
    $p = @(Get-NetConnectionProfile | Sort-Object InterfaceAlias)
    if (-not $p.Count) { '  (khong card nao dang ket noi)' }
    foreach ($x in $p) { '  {0}: {1}' -f $x.InterfaceAlias, $x.NetworkCategory }
    'Profile khong card nao dung (doi_03 chi doi cac profile nay): ' + (J (Get-ProfileRanh))
}

function Doc-Hosts {
    $dong = @(Get-Content -LiteralPath $env:HOSTS | ForEach-Object { $_.Trim() } | Where-Object { $_ -and -not $_.StartsWith('#') })
    $ten = @($dong | ForEach-Object { @($_ -split '\s+') | Select-Object -Skip 1 })
    Co ($ten -contains $env:HOST_NAME) ('{0} {1}  (chuan_bi tao, doi_04 xoa)' -f $env:HOST_IP, $env:HOST_NAME)
    if ($ten -contains $env:HOST_DOI) { '[CO]    {0} {1}  (doi_04 them)' -f $env:HOST_DOI_IP, $env:HOST_DOI }
    else { '[KHONG] {0}  (doi_04 se them)' -f $env:HOST_DOI }
    'Cac dong co hieu luc trong hosts (bo dong chu thich):'
    if ($dong.Count) { $dong | ForEach-Object { '  ' + $_ } } else { '  (khong co)' }
    try { $kq = J ([System.Net.Dns]::GetHostAddresses($env:HOST_NAME) | ForEach-Object { $_.IPAddressToString }) }
    catch { $kq = 'khong phan giai duoc' }
    'Phan giai {0}: {1}' -f $env:HOST_NAME, $kq
}

function Doc-DinhTuyen {
    $r = @(Get-NetRoute -PolicyStore PersistentStore -AddressFamily IPv4 | Sort-Object DestinationPrefix, NextHop)
    Co (@($r | Where-Object { $_.DestinationPrefix -eq $env:ROUTE_PREFIX }).Count) ('{0} persistent  (chuan_bi tao, doi_06 xoa)' -f $env:ROUTE_PREFIX)
    'Persistent route IPv4 (giu qua khoi dong lai):'
    if (-not $r.Count) { '  (khong co)' }
    foreach ($x in $r) { '  {0} qua {1}, metric {2}, card {3}' -f $x.DestinationPrefix, $x.NextHop, $x.RouteMetric, $x.InterfaceAlias }
}

function Doc-Router {
    $ifs = @(Get-NetIPInterface)
    $f4 = ($ifs | Where-Object { $_.InterfaceAlias -eq $card -and [string]$_.AddressFamily -eq 'IPv4' }).Forwarding
    $f6 = ($ifs | Where-Object { $_.InterfaceAlias -eq $card -and [string]$_.AddressFamily -eq 'IPv6' }).Forwarding
    'IP forwarding tren card demo {0}: IPv4 {1}, IPv6 {2}  (doi_08 bat)' -f $card, (J $f4), (J $f6)
    $khac = $ifs | Where-Object { [string]$_.Forwarding -eq 'Enabled' -and $_.InterfaceAlias -ne $card } |
        Sort-Object InterfaceAlias, AddressFamily | ForEach-Object { '{0} ({1})' -f $_.InterfaceAlias, $_.AddressFamily }
    'Card khac dang bat forwarding: ' + (J $khac)
    $v = (Get-ItemProperty $tcpKey).IPEnableRouter
    'IPEnableRouter (registry, co hieu luc sau khi khoi dong lai): ' + $(if ($null -eq $v) { '(khong co)' } else { $v })

    $arp = Get-ArpTinh
    Co (@($arp | Where-Object { $_.IPAddress -eq $env:ARP_IP }).Count) ('ARP tinh {0} -> {1} tren {2}  (chuan_bi tao, doi_08 xoa)' -f $env:ARP_IP, $env:ARP_MAC, $card)
    'ARP tinh (bo multicast / broadcast, giong app):'
    if (-not $arp.Count) { '  (khong co)' }
    foreach ($x in $arp) { '  {0}: {1} -> {2}' -f $x.InterfaceAlias, $x.IPAddress, $x.LinkLayerAddress }

    $r6 = @(Get-NetRoute -PolicyStore PersistentStore -AddressFamily IPv6 | Sort-Object DestinationPrefix, NextHop)
    Co (@($r6 | Where-Object { $_.DestinationPrefix -eq $env:V6_ROUTE }).Count) ('route IPv6 {0} qua {1} tren {2}  (chuan_bi tao, doi_08 xoa)' -f $env:V6_ROUTE, $env:V6_NEXTHOP, $card)
    'Persistent route IPv6:'
    if (-not $r6.Count) { '  (khong co)' }
    foreach ($x in $r6) { '  {0} qua {1}, metric {2}, card {3}' -f $x.DestinationPrefix, $x.NextHop, $x.RouteMetric, $x.InterfaceAlias }

    try {
        $nat = @(Get-NetNat -ErrorAction Stop)
        Co (@($nat | Where-Object { $_.Name -eq $env:NAT_NAME }).Count) ('NAT {0} {1}  (chuan_bi tao, doi_08 xoa)' -f $env:NAT_NAME, $env:NAT_PREFIX)
        'NAT:'
        if (-not $nat.Count) { '  (khong co)' }
        foreach ($x in $nat) { '  {0}: {1}' -f $x.Name, $x.InternalIPInterfaceAddressPrefix }
    }
    catch { 'NAT: may nay khong co WinNAT (can Hyper-V / Containers) - bo qua' }

    $s = Get-Service RemoteAccess
    'Dich vu Routing and Remote Access: ' + $(if ($s) { [string]$s.Status } else { 'khong cai' }) + '  (app chi ghi nhan, khong khoi phuc)'
}

function Doc-Proxy {
    $p = Get-ItemProperty $ieKey
    'Proxy nguoi dung (HKCU - trinh duyet dung):'
    '  ProxyEnable   : ' + $(if ([int]$p.ProxyEnable) { '1 (DANG BAT)' } else { '0 (tat)' })
    '  ProxyServer   : ' + (V $p.ProxyServer)
    '  ProxyOverride : ' + (V $p.ProxyOverride)
    '  AutoConfigURL : ' + (V $p.AutoConfigURL)
}

function Doc-Defender {
    try { $m = Get-MpPreference -ErrorAction Stop }
    catch { 'Khong doc duoc Windows Defender (may khong co Defender hoac dung phan mem diet virus khac)'; return }
    'Bao ve thoi gian thuc (real-time): {0}   DisableRealtimeMonitoring = {1}' -f $(if ($m.DisableRealtimeMonitoring) { 'TAT' } else { 'BAT' }), $m.DisableRealtimeMonitoring
    'Behavior monitoring              : ' + $(if ($m.DisableBehaviorMonitoring) { 'TAT' } else { 'BAT' })
    'Quet file tai ve (IOAV)          : ' + $(if ($m.DisableIOAVProtection) { 'TAT' } else { 'BAT' })
    try {
        $s = Get-MpComputerStatus -ErrorAction Stop
        'Tamper Protection                : ' + $(if ($s.IsTamperProtected) { 'BAT - script va app deu khong doi duoc real-time' } else { 'tat' })
    }
    catch { }
}

# ---------------------------------------------------------------------------------------- trang thai goc

function Cmd-Text($s) {
    # gia tri dua vao file .cmd: % phai nhan doi
    "$s" -replace '%', '%%'
}

function Prefix-Mask([int]$n) {
    $m = [uint32]0
    if ($n -gt 0) { $m = [uint32]([math]::Pow(2, 32) - [math]::Pow(2, 32 - $n)) }
    (3, 2, 1, 0 | ForEach-Object { ($m -shr (8 * $_)) -band 255 }) -join '.'
}

function Get-DnsTinh($alias, $fam) {
    # DNS dat tay (registry NameServer); rong = DNS lay qua DHCP
    $g = (Get-NetAdapter -Name $alias).InterfaceGuid
    $base = if ($fam -eq 'ipv6') { 'Tcpip6' } else { 'Tcpip' }
    $ns = (Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Services\$base\Parameters\Interfaces\$g").NameServer
    @("$ns" -split '[ ,;]+' | Where-Object { $_ })
}

function Lenh-Dns($fam, $alias, $ds) {
    $n = Cmd-Text $alias
    if (-not $ds.Count) { return "netsh interface $fam set dnsservers name=""$n"" source=dhcp >nul" }
    "netsh interface $fam set dnsservers name=""$n"" static $($ds[0]) primary validate=no >nul"
    for ($k = 1; $k -lt $ds.Count; $k++) {
        "netsh interface $fam add dnsservers name=""$n"" $($ds[$k]) index=$($k + 1) validate=no >nul"
    }
}

function Goc-Lenh($muc) {
    $n = Cmd-Text $card
    switch ($muc) {
        'ipv4' {
            $i = Get-NetIPInterface -InterfaceAlias $card -AddressFamily IPv4
            if (-not $i) { return }
            if ([string]$i.Dhcp -eq 'Enabled') { "netsh interface ipv4 set address name=""$n"" source=dhcp >nul" }
            else {
                $a = @(Get-NetIPAddress -InterfaceAlias $card -AddressFamily IPv4 | Where-Object { [string]$_.PrefixOrigin -eq 'Manual' })
                if ($a.Count) {
                    $gw = (Get-NetRoute -InterfaceAlias $card -DestinationPrefix '0.0.0.0/0' -PolicyStore PersistentStore | Select-Object -First 1).NextHop
                    $cmd = "netsh interface ipv4 set address name=""$n"" static $($a[0].IPAddress) $(Prefix-Mask $a[0].PrefixLength)"
                    if ($gw) { $cmd += " $gw 1" }
                    "$cmd >nul"
                    foreach ($x in @($a | Select-Object -Skip 1)) {
                        "netsh interface ipv4 add address name=""$n"" $($x.IPAddress) $(Prefix-Mask $x.PrefixLength) >nul"
                    }
                }
            }
            Lenh-Dns 'ipv4' $card @(Get-DnsTinh $card 'ipv4')
        }
        'ipv6' {
            # doi_02 chi doi DNS IPv6; dia chi demo do don_dep.bat xoa
            if (Get-NetIPInterface -InterfaceAlias $card -AddressFamily IPv6) { Lenh-Dns 'ipv6' $card @(Get-DnsTinh $card 'ipv6') }
        }
        'tuong_lua' {
            $fw = New-Object -ComObject HNetCfg.FwPolicy2
            if (-not $fw) { return }
            foreach ($p in @(@('domain', 1), @('private', 2), @('public', 4))) {
                $st = if ($fw.FirewallEnabled($p[1])) { 'on' } else { 'off' }
                $in = if ($fw.DefaultInboundAction($p[1]) -eq 1) { 'allowinbound' } else { 'blockinbound' }
                $out = if ($fw.DefaultOutboundAction($p[1]) -eq 0) { 'blockoutbound' } else { 'allowoutbound' }
                "netsh advfirewall set $($p[0])profile state $st >nul"
                "netsh advfirewall set $($p[0])profile firewallpolicy $in,$out >nul"
            }
        }
        'hosts' {
            $ban = Join-Path $goc 'hosts.txt'
            Copy-Item -LiteralPath $env:HOSTS -Destination $ban -Force -ErrorAction Stop
            "copy /y ""$(Cmd-Text $ban)"" ""$(Cmd-Text $env:HOSTS)"" >nul"
            'ipconfig /flushdns >nul'
        }
        'router' {
            foreach ($fam in 'ipv4', 'ipv6') {
                $i = Get-NetIPInterface -InterfaceAlias $card -AddressFamily $fam
                if ($i) { "netsh interface $fam set interface ""$n"" forwarding=$(([string]$i.Forwarding).ToLower()) >nul" }
            }
            $v = (Get-ItemProperty $tcpKey).IPEnableRouter
            $k = 'HKLM\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters'
            if ($null -eq $v) { "reg delete ""$k"" /v IPEnableRouter /f >nul 2>&1" }
            else { "reg add ""$k"" /v IPEnableRouter /t REG_DWORD /d $([int]$v) /f >nul" }
        }
        'proxy' {
            # Doc ban netsh tieng Anh (giong agent); khong doc duoc thi tra ve truy cap thang
            $t = (netsh winhttp show proxy) -join "`n"
            if ($t -match 'Proxy Server\(s\)\s*:\s*(\S+)') {
                $cmd = "netsh winhttp set proxy proxy-server=""$(Cmd-Text $Matches[1])"""
                if ($t -match 'Bypass List\s*:\s*(\S+)') {
                    if ($Matches[1] -ne '(none)') { $cmd += " bypass-list=""$(Cmd-Text $Matches[1])""" }
                }
                "$cmd >nul"
            }
            else { 'netsh winhttp reset proxy >nul' }
            $p = Get-ItemProperty $ieKey
            $k = 'HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
            foreach ($ten in 'ProxyServer', 'ProxyOverride') {
                if ($null -ne $p.$ten) { "reg add ""$k"" /v $ten /t REG_SZ /d ""$(Cmd-Text $p.$ten)"" /f >nul" }
                else { "reg delete ""$k"" /v $ten /f >nul 2>&1" }
            }
        }
        'defender' {
            $m = Get-MpPreference
            if ($m) {
                'powershell -NoProfile -Command "Set-MpPreference -DisableRealtimeMonitoring $' +
                ([string]$m.DisableRealtimeMonitoring).ToLower() + '"'
            }
        }
    }
}

function Luu-Goc($muc) {
    if (-not $goc) { 'Thieu bien GOC (chay qua file .bat)'; return }
    New-Item -ItemType Directory -Force -Path $goc | Out-Null
    $file = Join-Path $goc "$muc.cmd"
    if (Test-Path -LiteralPath $file) { "Trang thai goc '$muc' da luu tu truoc, giu nguyen."; return }
    try { $lines = @(Goc-Lenh $muc) }
    catch { "Khong luu duoc trang thai goc '$muc': $($_.Exception.Message)"; return }
    if (-not $lines.Count) { "Khong doc duoc trang thai goc '$muc' - khong luu."; return }
    $enc = [Console]::OutputEncoding
    if ($enc.CodePage -eq 65001) { $enc = New-Object System.Text.UTF8Encoding $false }
    $head = "@rem Hoan tac '$muc' - trang thai luc $(Get-Date -Format 'yyyy-MM-dd HH:mm')"
    [System.IO.File]::WriteAllLines($file, [string[]](@($head) + $lines), $enc)
    "Da luu trang thai goc '$muc' (don_dep.bat dung de tra lai): ket_qua\goc\$muc.cmd"
}

# ---------------------------------------------------------------------------------------- NAT

function Nat($tao) {
    try { $nat = @(Get-NetNat -ErrorAction Stop) }
    catch { 'NAT: may nay khong co WinNAT (can Hyper-V / Containers) - bo qua'; return }
    $co = @($nat | Where-Object { $_.Name -eq $env:NAT_NAME }).Count
    if ($tao) {
        if ($co) { "NAT $($env:NAT_NAME) da co"; return }
        try {
            New-NetNat -Name $env:NAT_NAME -InternalIPInterfaceAddressPrefix $env:NAT_PREFIX -ErrorAction Stop | Out-Null
            "Tao NAT $($env:NAT_NAME) $($env:NAT_PREFIX)"
        }
        catch { 'Khong tao duoc NAT (Windows chi cho 1 NAT; Docker / WSL co the dang dung): ' + $_.Exception.Message }
    }
    else {
        if (-not $co) { "Chua co NAT $($env:NAT_NAME)"; return }
        try { Remove-NetNat -Name $env:NAT_NAME -Confirm:$false -ErrorAction Stop; "Xoa NAT $($env:NAT_NAME)" }
        catch { 'Khong xoa duoc NAT: ' + $_.Exception.Message }
    }
}

# ---------------------------------------------------------------------------------------- chay

switch ($Lam) {
    'doc' {
        switch ($Muc) {
            'ipv4' { Doc-IPv4 }
            'ipv6' { Doc-IPv6 }
            'tuong_lua' { Doc-TuongLua }
            'hosts' { Doc-Hosts }
            'dinh_tuyen' { Doc-DinhTuyen }
            'router' { Doc-Router }
            'proxy' { Doc-Proxy }
            'defender' { Doc-Defender }
            default { "Muc khong hop le: $Muc"; exit 2 }
        }
    }
    'goc' { Luu-Goc $Muc }
    'card' {
        $a = Get-NetAdapter -Name $card
        if (-not $a) { 'KHONG_CO' }
        elseif ([string]$a.Status -eq 'Disconnected') { 'OK' }
        elseif ([string]$a.Status -eq 'Up') { 'DANG_DUNG' }
        else { 'TAT' }
    }
    'co_v6' {
        if (Get-NetIPAddress -InterfaceAlias $card -AddressFamily IPv6 | Where-Object { $_.IPAddress -eq $env:V6_ADDR }) { '1' } else { '0' }
    }
    'profile_ranh' { Get-ProfileRanh }
    'gateway' { (Get-NetRoute -DestinationPrefix '0.0.0.0/0' | Sort-Object RouteMetric | Select-Object -First 1).NextHop }
    'nat_tao' { Nat $true }
    'nat_xoa' { Nat $false }
    default { "Viec khong hop le: $Lam"; exit 2 }
}
