@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title CHECK 08 - May lam router
echo ===== [08] May lam router: IP forwarding, NAT, ARP tinh, route theo card =====
%MANG% -Lam doc -Muc router
if /i not "%~1"=="nopause" pause
