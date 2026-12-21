@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title DOI 03 - Tuong lua
call "%~dp0_admin.bat" "%~f0" || exit /b
echo ===== [03] DOI tuong lua: profile khong card nao dung -^> TAT, cho phep vao/ra =====
rem Che do an toan: khong dong toi profile dang bao ve card dang ket noi
%MANG% -Lam goc -Muc tuong_lua
set "DA_DOI="
for /f "usebackq delims=" %%p in (`%MANG% -Lam profile_ranh`) do call :doi1 %%p
if not defined DA_DOI echo [BO QUA] Ca 3 profile deu dang duoc card nao do dung: che do an toan khong tat profile dang dung.
echo --- Sau khi doi:
netsh advfirewall show allprofiles state
netsh advfirewall show allprofiles firewallpolicy

if /i not "%~1"=="nopause" pause
exit /b 0

:doi1
echo Profile %1: TAT, chinh sach AllowInbound,AllowOutbound
netsh advfirewall set %1profile state off >nul
netsh advfirewall set %1profile firewallpolicy allowinbound,allowoutbound >nul
set "DA_DOI=1"
exit /b 0
