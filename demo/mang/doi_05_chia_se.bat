@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title DOI 05 - Thu muc chia se
call "%~dp0_admin.bat" "%~f0" || exit /b
echo ===== [05] DOI thu muc chia se: xoa share %SHARE% =====
rem App chi tao lai share THIEU, khong xoa share THUA: vi vay doi = xoa share demo
net share %SHARE% >nul 2>&1
if errorlevel 1 goto chua_co
net share %SHARE% /delete /y
goto xem

:chua_co
echo [CANH BAO] Chua co share %SHARE%: chay chuan_bi.bat truoc khi sao luu.

:xem
echo --- Sau khi doi:
net share

if /i not "%~1"=="nopause" pause
exit /b 0
