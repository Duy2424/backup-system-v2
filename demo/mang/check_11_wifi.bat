@echo off
title CHECK - Wi-Fi profile
echo ===== Cac profile Wi-Fi da luu hien tai =====
netsh wlan show profiles
echo ===== Profile test "DoiTestWifi" (Key Content = mat khau) =====
netsh wlan show profile name="DoiTestWifi" key=clear
pause
