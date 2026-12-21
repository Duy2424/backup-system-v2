@echo off
title CHECK - Proxy
echo ===== Proxy WinHTTP hien tai =====
netsh winhttp show proxy
echo ===== Proxy nguoi dung hien tai (Internet Settings) =====
powershell -NoProfile -Command "Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings' | Select-Object ProxyEnable, ProxyServer, ProxyOverride, AutoConfigURL"
pause
