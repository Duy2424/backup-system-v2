@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title CHECK 10 - Proxy
echo ===== [10] Proxy: WinHTTP va proxy nguoi dung =====
netsh winhttp show proxy
%MANG% -Lam doc -Muc proxy
if /i not "%~1"=="nopause" pause
