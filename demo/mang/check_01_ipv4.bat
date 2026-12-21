@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title CHECK 01 - IPv4
echo ===== [01] IPv4: dia chi, subnet mask, gateway, DNS =====
echo --- Card demo "%CARD%" (doi_01 doi card nay)
netsh interface ipv4 show config name="%CARD%"
%MANG% -Lam doc -Muc ipv4
if /i not "%~1"=="nopause" pause
