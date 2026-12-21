@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title CHECK 09 - Wi-Fi
echo ===== [09] Wi-Fi: cac profile da luu =====
netsh wlan show profile name="%WIFI_NAME%" >nul 2>&1 && echo [CO]    Wi-Fi profile %WIFI_NAME%  (chuan_bi tao, doi_09 xoa) || echo [THIEU] Wi-Fi profile %WIFI_NAME%  (chuan_bi tao, doi_09 xoa)
netsh wlan show profile name="%WIFI_NAME%" 2>nul | findstr /c:"Connection mode" /c:"Authentication" /c:"Security key"
netsh wlan show profiles
if /i not "%~1"=="nopause" pause
