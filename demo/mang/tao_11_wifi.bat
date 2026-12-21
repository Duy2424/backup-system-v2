@echo off
title TAO - Wi-Fi profile test (chay 1 lan, TRUOC khi backup)
net session >nul 2>&1 || (echo [LOI] Chay bang quyen Administrator! & pause & exit /b 1)
echo Dang tao profile Wi-Fi test "DoiTestWifi" (mat khau DoiTest123, khong tu ket noi) ...
netsh wlan add profile filename="%~dp0DoiTestWifi.xml"
echo.
echo Cac profile Wi-Fi hien tai:
netsh wlan show profiles
pause
