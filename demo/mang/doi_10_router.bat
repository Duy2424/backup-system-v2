@echo off
title DOI - May lam router
net session >nul 2>&1 || (echo [LOI] Chay bang quyen Administrator! & pause & exit /b 1)
:: >>> Sua ten card cho dung may neu khac "Ethernet" (xem bang: ipconfig) <<<
set ADAPTER=Ethernet
echo Dang doi: bat IP forwarding IPv4 cua "%ADAPTER%" + IPEnableRouter = 1 ...
netsh interface ipv4 set interface "%ADAPTER%" forwarding=enabled
reg add HKLM\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters /v IPEnableRouter /t REG_DWORD /d 1 /f
echo.
echo Trang thai moi:
powershell -NoProfile -Command "Get-NetIPInterface -AddressFamily IPv4 | Format-Table InterfaceAlias, Forwarding -AutoSize"
reg query HKLM\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters /v IPEnableRouter
pause
