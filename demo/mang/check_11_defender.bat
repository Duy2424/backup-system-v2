@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title CHECK 11 - Windows Defender
echo ===== [11] Windows Defender: bao ve thoi gian thuc =====
%MANG% -Lam doc -Muc defender
if /i not "%~1"=="nopause" pause
