@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title CHECK 06 - Dinh tuyen tinh
echo ===== [06] Dinh tuyen tinh: persistent route IPv4 =====
%MANG% -Lam doc -Muc dinh_tuyen
if /i not "%~1"=="nopause" pause
