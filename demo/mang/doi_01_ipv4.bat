@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title DOI 01 - IPv4
call "%~dp0_admin.bat" "%~f0" || exit /b
echo ===== [01] DOI IPv4 tren card demo "%CARD%" =====
call "%~dp0_card.bat" || goto xong
%MANG% -Lam goc -Muc ipv4
echo Dang doi: IP %DOI_V4_IP% / %DOI_V4_MASK%, DNS %DOI_V4_DNS1% va %DOI_V4_DNS2%
netsh interface ipv4 set address name="%CARD%" static %DOI_V4_IP% %DOI_V4_MASK%
netsh interface ipv4 set dnsservers name="%CARD%" static %DOI_V4_DNS1% primary validate=no
netsh interface ipv4 add dnsservers name="%CARD%" %DOI_V4_DNS2% index=2 validate=no
echo --- Sau khi doi:
netsh interface ipv4 show config name="%CARD%"

:xong
if /i not "%~1"=="nopause" pause
exit /b 0
