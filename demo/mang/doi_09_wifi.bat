@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title DOI 09 - Wi-Fi
call "%~dp0_admin.bat" "%~f0" || exit /b
echo ===== [09] DOI Wi-Fi: xoa profile %WIFI_NAME% =====
rem App chi them profile THIEU: vi vay doi = xoa profile demo. Profile Wi-Fi that cua may khong bi dong toi.
netsh wlan show profile name="%WIFI_NAME%" >nul 2>&1
if errorlevel 1 goto chua_co
netsh wlan delete profile name="%WIFI_NAME%"
goto xem

:chua_co
echo [CANH BAO] Chua co Wi-Fi profile %WIFI_NAME%: chay chuan_bi.bat truoc khi sao luu.

:xem
echo --- Sau khi doi:
netsh wlan show profiles

if /i not "%~1"=="nopause" pause
exit /b 0
