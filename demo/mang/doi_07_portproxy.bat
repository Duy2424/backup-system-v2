@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title DOI 07 - Port proxy
call "%~dp0_admin.bat" "%~f0" || exit /b
echo ===== [07] DOI port proxy: xoa 127.0.0.1:%PP_PORT% -^> 127.0.0.1:%PP_TO_PORT% =====
rem App chi them port proxy THIEU, khong xoa cai THUA: vi vay doi = xoa muc demo
netsh interface portproxy delete v4tov4 listenaddress=127.0.0.1 listenport=%PP_PORT%
echo --- Sau khi doi:
netsh interface portproxy show all

if /i not "%~1"=="nopause" pause
exit /b 0
