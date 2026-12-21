@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title CHECK 05 - Thu muc chia se
echo ===== [05] Thu muc chia se SMB =====
net share %SHARE% >nul 2>&1 && echo [CO]    share %SHARE%  (chuan_bi tao, doi_05 xoa) || echo [THIEU] share %SHARE%  (chuan_bi tao, doi_05 xoa)
net share
if /i not "%~1"=="nopause" pause
