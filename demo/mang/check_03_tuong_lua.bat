@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title CHECK 03 - Tuong lua
echo ===== [03] Tuong lua: trang thai va chinh sach mac dinh cua 3 profile =====
netsh advfirewall show allprofiles state
netsh advfirewall show allprofiles firewallpolicy
%MANG% -Lam doc -Muc tuong_lua
if /i not "%~1"=="nopause" pause
