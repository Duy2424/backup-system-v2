<#
.SYNOPSIS
    Tuong lua Windows cho PC giu kho: mac dinh chan ket noi vao, mo cong kho (Caddy mTLS, 8443) va cong API cua server
    (5000) tren card Tailscale.

.DESCRIPTION
    Script bat tuong lua cho ca 3 profile, mac dinh chan chieu vao (Set-NetFirewallProfile), khong dung toi chieu ra.
    Sau do no tao 2 rule Allow gan voi card Tailscale (InterfaceAlias, mac dinh ten "Tailscale").
    API kho tho (8080) chi nghe 127.0.0.1 nen von khong can rule, them 1 rule chan 8080 tu ngoai cho chac.
    Rule Allow co san cua Windows va phan mem khac van con hieu luc, vd Remote Desktop dang bat. Script khong tat rule
    cua nguoi khac, chi ke ra nhung rule dang mo cong dieu khien tu xa de nguoi quan tri tu quyet.
    -Undo: xoa cac rule do script tao, khong doi lai mac dinh cua profile.
    -PrintOnly: chi in lenh, khong can quyen Administrator.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File deploy\kho\tuong_lua.ps1
    powershell -ExecutionPolicy Bypass -File deploy\kho\tuong_lua.ps1 -InterfaceAlias "Tailscale" -KhoPort 8443 -WebPort 5000
#>
[CmdletBinding()]
param(
    [int]$KhoPort = 8443,
    [int]$WebPort = 5000,
    [int]$RawPort = 8080,
    [string]$InterfaceAlias = 'Tailscale',
    [switch]$Undo,
    [switch]$PrintOnly
)
$ErrorActionPreference = 'Stop'
$rules = @(
    @{ Name = 'BackupSystem - Kho mTLS (Tailscale)'; Port = $KhoPort; Action = 'Allow'; Iface = $InterfaceAlias },
    @{ Name = 'BackupSystem - Web dieu khien (Tailscale)'; Port = $WebPort; Action = 'Allow'; Iface = $InterfaceAlias },
    @{ Name = 'BackupSystem - Chan API kho tho tu ngoai'; Port = $RawPort; Action = 'Block'; Iface = '' }
)

if (-not $PrintOnly) {
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdmin) { throw 'Can PowerShell quyen Administrator.' }
}

if ($Undo) {
    foreach ($r in $rules) {
        if ($PrintOnly) { Write-Host "REMOVE rule '$($r.Name)'"; continue }
        Get-NetFirewallRule -DisplayName $r.Name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
        Write-Host "Da xoa rule '$($r.Name)'"
    }
    exit 0
}

Write-Host '== 1. Bat tuong lua ca 3 profile, mac dinh chan ket noi vao'
if ($PrintOnly) { Write-Host 'PS Set-NetFirewallProfile -Profile Domain,Private,Public -Enabled True -DefaultInboundAction Block' }
else { Set-NetFirewallProfile -Profile Domain, Private, Public -Enabled True -DefaultInboundAction Block }

if (-not $PrintOnly) {
    $nic = Get-NetAdapter -Name $InterfaceAlias -ErrorAction SilentlyContinue
    if (-not $nic) { Write-Host "CANH BAO: khong thay card mang '$InterfaceAlias' (Tailscale chua cai?). Rule van duoc tao, co hieu luc khi card xuat hien." }
}

Write-Host "== 2. Mo $KhoPort (kho mTLS) va $WebPort (web) tren card '$InterfaceAlias', chan $RawPort tu ngoai"
foreach ($r in $rules) {
    $p = @{ DisplayName = $r.Name; Direction = 'Inbound'; Protocol = 'TCP'; LocalPort = $r.Port; Action = $r.Action; Profile = 'Any' }
    if ($r.Iface) { $p.InterfaceAlias = $r.Iface }
    $desc = "RULE '$($r.Name)': TCP $($r.Port) $($r.Action)" + $(if ($r.Iface) { " interface=$($r.Iface)" } else { ' (moi card)' })
    if ($PrintOnly) { Write-Host $desc; continue }
    Get-NetFirewallRule -DisplayName $r.Name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule @p -Description 'Tao boi deploy\kho\tuong_lua.ps1' | Out-Null
    Write-Host "Da tao $desc"
}
Write-Host '== 3. Rule co san con mo cong dieu khien tu xa'
# SSH, RPC, SMB, Remote Desktop, WinRM. Hoi qua COM vi Get-NetFirewallPortFilter cham va doi quyen quan tri.
$admin = '22', '135', '139', '445', '3389', '5985', '5986'
$open = @((New-Object -ComObject HNetCfg.FwPolicy2).Rules | Where-Object {
    $_.Enabled -and $_.Direction -eq 1 -and $_.Action -eq 1 -and $_.Protocol -eq 6 -and
    @("$($_.LocalPorts)" -split ',' | Where-Object { $admin -contains $_ }).Count })
foreach ($r in $open) { Write-Host "  TCP $($r.LocalPorts) tu $($r.RemoteAddresses): $($r.Name)" }
if ($open.Count) { Write-Host '  Khong dung thi tat: Disable-NetFirewallRule -DisplayName "<ten rule>"' }
else { Write-Host "  Khong thay rule nao cho cac cong $($admin -join ', ')" }
Write-Host 'Kiem tra: Get-NetFirewallProfile | ft Name,Enabled,DefaultInboundAction ; Get-NetFirewallRule -DisplayName "BackupSystem*"'
exit 0
