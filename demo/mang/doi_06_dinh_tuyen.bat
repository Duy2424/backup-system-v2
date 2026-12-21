@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title DOI 06 - Dinh tuyen tinh
call "%~dp0_admin.bat" "%~f0" || exit /b
echo ===== [06] DOI dinh tuyen tinh: xoa persistent route %ROUTE_PREFIX% =====
rem App chi them route THIEU, khong xoa route THUA: vi vay doi = xoa route demo
route delete %ROUTE_NET% mask %ROUTE_MASK%
echo --- Sau khi doi:
%MANG% -Lam doc -Muc dinh_tuyen

if /i not "%~1"=="nopause" pause
exit /b 0
