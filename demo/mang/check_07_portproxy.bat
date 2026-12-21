@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title CHECK 07 - Port proxy
echo ===== [07] Port proxy: chuyen tiep cong netsh =====
netsh interface portproxy show v4tov4 | findstr /c:"%PP_PORT%" >nul 2>&1 && echo [CO]    127.0.0.1:%PP_PORT% -^> 127.0.0.1:%PP_TO_PORT%  (chuan_bi tao, doi_07 xoa) || echo [THIEU] 127.0.0.1:%PP_PORT% -^> 127.0.0.1:%PP_TO_PORT%  (chuan_bi tao, doi_07 xoa)
netsh interface portproxy show all
if /i not "%~1"=="nopause" pause
