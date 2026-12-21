@echo off
title CHECK - May lam router
echo ===== IP forwarding tung card hien tai =====
powershell -NoProfile -Command "Get-NetIPInterface -AddressFamily IPv4 | Format-Table InterfaceAlias, Forwarding -AutoSize"
echo ===== IPEnableRouter (1 = may lam router) =====
reg query HKLM\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters /v IPEnableRouter
echo ===== NAT =====
powershell -NoProfile -Command "Get-NetNat -ErrorAction SilentlyContinue | Format-Table Name, InternalIPInterfaceAddressPrefix -AutoSize"
echo ===== ARP tinh =====
powershell -NoProfile -Command "Get-NetNeighbor -AddressFamily IPv4 -State Permanent | Where-Object IPAddress -notmatch '^(22[4-9]|23\d|255)\.|\.255$' | Format-Table InterfaceAlias, IPAddress, LinkLayerAddress -AutoSize"
echo ===== Route luu theo card =====
powershell -NoProfile -Command "Get-NetRoute -PolicyStore PersistentStore | Format-Table DestinationPrefix, NextHop, InterfaceAlias, RouteMetric -AutoSize"
pause
