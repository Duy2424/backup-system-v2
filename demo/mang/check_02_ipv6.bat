@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title CHECK 02 - IPv6
echo ===== [02] IPv6: dia chi, prefix, gateway, DNS =====
%MANG% -Lam doc -Muc ipv6
echo --- DNS IPv6 cua card demo "%CARD%" (dat tay hay qua DHCP; doi_02 doi muc nay)
netsh interface ipv6 show dnsservers "%CARD%"
if /i not "%~1"=="nopause" pause
