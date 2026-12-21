@echo off
title CHECK ALL - Xem trang thai tat ca thanh phan (chi hien, khong sua)
set ADAPTER=Ethernet
set HOSTS=C:\Windows\System32\drivers\etc\hosts

echo ############################################################
echo #  CHECK ALL  -  Xem trang thai HIEN TAI (chi hien thi, khong sua gi)
echo #  Card mang dang dung: %ADAPTER%   (sua dong "set ADAPTER=" neu khac)
echo ############################################################
echo.

echo ============================================================
echo [1/11] FIREWALL  (3 profile: Domain / Private / Public)
echo ============================================================
netsh advfirewall show allprofiles state
echo.

echo ============================================================
echo [2/11] HOSTS FILE
echo ============================================================
type "%HOSTS%"
echo.

echo ============================================================
echo [3/11] SMB SHARE
echo ============================================================
net share
echo.

echo ============================================================
echo [4/11] ROUTING TABLE (IPv4)
echo ============================================================
route print -4
echo.

echo ============================================================
echo [5/11] PORT PROXY
echo ============================================================
netsh interface portproxy show all
echo.

echo ============================================================
echo [6/11] WINDOWS DEFENDER (real-time)
echo ============================================================
echo (DisableRealtimeMonitoring = True  -^> real-time DANG TAT)
powershell -NoProfile -Command "Get-MpPreference | Select-Object DisableRealtimeMonitoring, DisableBehaviorMonitoring"
echo.

echo ============================================================
echo [7/11] MAY LAM ROUTER  (IP forwarding, IPEnableRouter, NAT, ARP tinh, route theo card)
echo ============================================================
powershell -NoProfile -Command "Get-NetIPInterface -AddressFamily IPv4 | Format-Table InterfaceAlias, Forwarding -AutoSize"
reg query HKLM\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters /v IPEnableRouter
echo --- NAT ---
powershell -NoProfile -Command "Get-NetNat -ErrorAction SilentlyContinue | Format-Table Name, InternalIPInterfaceAddressPrefix -AutoSize"
echo --- ARP tinh ---
powershell -NoProfile -Command "Get-NetNeighbor -AddressFamily IPv4 -State Permanent | Where-Object IPAddress -notmatch '^(22[4-9]|23\d|255)\.|\.255$' | Format-Table InterfaceAlias, IPAddress, LinkLayerAddress -AutoSize"
echo --- Route luu theo card ---
powershell -NoProfile -Command "Get-NetRoute -PolicyStore PersistentStore | Format-Table DestinationPrefix, NextHop, InterfaceAlias, RouteMetric -AutoSize"
echo.

echo ============================================================
echo [8/11] WI-FI  (profile da luu + profile test "DoiTestWifi", Key Content = mat khau)
echo ============================================================
netsh wlan show profiles
netsh wlan show profile name="DoiTestWifi" key=clear
echo.

echo ============================================================
echo [9/11] PROXY  (WinHTTP + proxy nguoi dung)
echo ============================================================
netsh winhttp show proxy
powershell -NoProfile -Command "Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings' | Select-Object ProxyEnable, ProxyServer, ProxyOverride, AutoConfigURL"
echo.

echo ============================================================
echo [10/11] CARD MANG IPv4  -  "%ADAPTER%"
echo ============================================================
netsh interface ipv4 show config name="%ADAPTER%"
echo.
echo --- ipconfig (tom tat) ---
ipconfig
echo.

echo ============================================================
echo [11/11] CARD MANG IPv6  -  "%ADAPTER%"
echo ============================================================
netsh interface ipv6 show address "%ADAPTER%"
echo.

echo ############################################################
echo #  XONG - da xem xong 11 thanh phan.
echo ############################################################
pause
