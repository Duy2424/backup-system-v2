@echo off
title DOI - Proxy
net session >nul 2>&1 || (echo [LOI] Chay bang quyen Administrator! & pause & exit /b 1)
:: Khong bat ProxyEnable: 10.0.0.123 la proxy gia, bat len thi agent va app khong goi duoc server.
echo Dang doi: proxy WinHTTP + proxy nguoi dung -^> 10.0.0.123:3128 ...
netsh winhttp set proxy proxy-server="10.0.0.123:3128" bypass-list="<local>"
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyServer /t REG_SZ /d 10.0.0.123:3128 /f
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyOverride /t REG_SZ /d "<local>" /f
echo.
echo Proxy moi:
netsh winhttp show proxy
powershell -NoProfile -Command "Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings' | Select-Object ProxyEnable, ProxyServer, ProxyOverride, AutoConfigURL"
pause
