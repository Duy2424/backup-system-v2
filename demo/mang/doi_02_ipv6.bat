@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title DOI 02 - IPv6
call "%~dp0_admin.bat" "%~f0" || exit /b
echo ===== [02] DOI IPv6 tren card demo "%CARD%" =====
call "%~dp0_card.bat" || goto xong
set "CO_V6="
for /f "usebackq delims=" %%s in (`%MANG% -Lam co_v6`) do set "CO_V6=%%s"
if "%CO_V6%"=="1" goto doi
echo [CANH BAO] Card chua co dia chi demo %V6_ADDR%: chay chuan_bi.bat TRUOC khi sao luu.
echo            App chi ap lai IPv6 cho card co dia chi IPv6 trong ban sao luu.

:doi
rem Chi doi DNS: app khong go dia chi IPv6 them tay, nen them / bot dia chi se khong tra lai duoc
%MANG% -Lam goc -Muc ipv6
echo Dang doi DNS IPv6 -^> %DOI_V6_DNS%
netsh interface ipv6 set dnsservers name="%CARD%" static %DOI_V6_DNS% primary validate=no
echo --- Sau khi doi:
netsh interface ipv6 show dnsservers "%CARD%"

:xong
if /i not "%~1"=="nopause" pause
exit /b 0
