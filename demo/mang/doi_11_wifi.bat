@echo off
title DOI - Wi-Fi profile
net session >nul 2>&1 || (echo [LOI] Chay bang quyen Administrator! & pause & exit /b 1)
:: Profile "DoiTestWifi" tao bang tao_11_wifi.bat TRUOC khi backup.
echo Dang doi: xoa profile Wi-Fi "DoiTestWifi" ...
netsh wlan delete profile name="DoiTestWifi"
echo.
echo Cac profile Wi-Fi hien tai:
netsh wlan show profiles
pause
