@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title CHECK 04 - File hosts
echo ===== [04] File hosts: ban ghi ten mien noi bo =====
ipconfig /flushdns >nul 2>&1
%MANG% -Lam doc -Muc hosts
if /i not "%~1"=="nopause" pause
