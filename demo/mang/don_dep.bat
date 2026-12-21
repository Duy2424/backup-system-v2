@echo off
rem ==========================================================================================
rem  Don sach sau buoi demo:
rem    1. dua cau hinh that ve nhu truoc demo, theo ket_qua\goc (doi_*.bat / chuan_bi.bat luu luc chay lan dau)
rem    2. xoa cac muc demo (hosts, share, route, portproxy, IPv6 / route / ARP tren card demo, NAT, Wi-Fi)
rem    3. xoa ket_qua (MOC, lan chay, trang thai goc)
rem  Dung duoc ca khi app khoi phuc loi.
rem ==========================================================================================
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title DON DEP - Xoa muc demo, tra cau hinh ve nhu truoc demo
call "%~dp0_admin.bat" "%~f0" || exit /b

echo [1/3] Tra cau hinh that ve nhu truoc demo (ket_qua\goc)
if not exist "%GOC%\*.cmd" echo   khong co gi de tra lai
for %%f in ("%GOC%\*.cmd") do call :tra_lai "%%~ff"

echo [2/3] Xoa cac muc demo
if not exist "%GOC%\hosts.txt" call :hosts_bo_dong
net share %SHARE% /delete /y >nul 2>&1
route delete %ROUTE_NET% mask %ROUTE_MASK% >nul 2>&1
netsh interface portproxy delete v4tov4 listenaddress=127.0.0.1 listenport=%PP_PORT% >nul 2>&1
netsh interface ipv4 delete neighbors "%CARD%" %ARP_IP% >nul 2>&1
netsh interface ipv6 delete route %V6_ROUTE% "%CARD%" %V6_NEXTHOP% >nul 2>&1
netsh interface ipv6 delete address "%CARD%" %V6_ADDR% >nul 2>&1
%MANG% -Lam nat_xoa
netsh wlan delete profile name="%WIFI_NAME%" >nul 2>&1
ipconfig /flushdns >nul

echo [3/3] Xoa ket_qua: MOC, lan chay, trang thai goc
if exist "%KQ%\" rd /s /q "%KQ%"

echo.
echo Xong. Thu muc %SHARE_DIR% duoc giu lai, xoa tay neu khong can.
echo Kiem tra lai: check_all.bat - lan chay dau se luu trang thai nay lam MOC moi.
pause
exit /b 0

:tra_lai
echo   %~n1
call %1
exit /b 0

:hosts_bo_dong
findstr /i /v /c:"%HOST_NAME%" "%HOSTS%" | findstr /i /v /c:"%HOST_DOI%" > "%TEMP%\bks_hosts.tmp"
copy /y "%TEMP%\bks_hosts.tmp" "%HOSTS%" >nul
del "%TEMP%\bks_hosts.tmp"
exit /b 0
