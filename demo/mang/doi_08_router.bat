@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title DOI 08 - May lam router
call "%~dp0_admin.bat" "%~f0" || exit /b
echo ===== [08] DOI may lam router: forwarding, IPEnableRouter, ARP tinh, route IPv6, NAT =====
%MANG% -Lam goc -Muc router
call "%~dp0_card.bat" || goto khong_card
echo Bat IP forwarding IPv4 + IPv6 tren card "%CARD%"
netsh interface ipv4 set interface "%CARD%" forwarding=enabled
netsh interface ipv6 set interface "%CARD%" forwarding=enabled
echo Xoa ARP tinh %ARP_IP%
netsh interface ipv4 delete neighbors "%CARD%" %ARP_IP%
echo Xoa route IPv6 %V6_ROUTE%
netsh interface ipv6 delete route %V6_ROUTE% "%CARD%" %V6_NEXTHOP%

:khong_card
echo Dat IPEnableRouter = 1 - chi co hieu luc sau khi khoi dong lai, dung khoi dong lai truoc khi khoi phuc
reg add "HKLM\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters" /v IPEnableRouter /t REG_DWORD /d 1 /f >nul
%MANG% -Lam nat_xoa
echo --- Sau khi doi:
%MANG% -Lam doc -Muc router

if /i not "%~1"=="nopause" pause
exit /b 0
