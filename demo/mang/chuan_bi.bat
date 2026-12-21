@echo off
rem ==========================================================================================
rem  Tao cac muc demo vo hai de ban sao luu co thu de ap lai, roi luu MOC.
rem  Chay 1 lan, NGAY TRUOC khi sao luu. Chay lai khong sao (muc da co thi bo qua).
rem  Don sach sau demo: don_dep.bat
rem ==========================================================================================
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title CHUAN BI - Tao muc demo truoc khi sao luu
call "%~dp0_admin.bat" "%~f0" || exit /b

echo ############################################################
echo #  CHUAN BI - tao muc demo, khong dong toi card / profile dang dung
echo ############################################################

echo [hosts] %HOST_IP% %HOST_NAME%
%MANG% -Lam goc -Muc hosts
findstr /i /c:"%HOST_NAME%" "%HOSTS%" >nul 2>&1 && goto hosts_xong
>>"%HOSTS%" echo(
>>"%HOSTS%" echo %HOST_IP% %HOST_NAME%
:hosts_xong

echo [share] %SHARE% -^> %SHARE_DIR%, chi %USERNAME% duoc doc
if not exist "%SHARE_DIR%\" mkdir "%SHARE_DIR%"
if not exist "%SHARE_DIR%\doc_toi.txt" >"%SHARE_DIR%\doc_toi.txt" echo Thu muc chia se dung trong demo sao luu cau hinh.
net share %SHARE% >nul 2>&1 || net share %SHARE%="%SHARE_DIR%" /GRANT:%USERDOMAIN%\%USERNAME%,READ /REMARK:"Demo backup cau hinh" >nul

echo [route] %ROUTE_PREFIX% qua default gateway, persistent - dai mang khong ai dung
set "GW="
for /f "usebackq delims=" %%g in (`%MANG% -Lam gateway`) do set "GW=%%g"
if not defined GW goto route_loi
route -p add %ROUTE_NET% mask %ROUTE_MASK% %GW% metric 5 >nul 2>&1
goto route_xong
:route_loi
echo   [LOI] Khong thay default gateway: bo qua route demo.
:route_xong

echo [portproxy] 127.0.0.1:%PP_PORT% -^> 127.0.0.1:%PP_TO_PORT%, chi nghe loopback
netsh interface portproxy show v4tov4 | findstr /c:"%PP_PORT%" >nul 2>&1 || netsh interface portproxy add v4tov4 listenaddress=127.0.0.1 listenport=%PP_PORT% connectaddress=127.0.0.1 connectport=%PP_TO_PORT% >nul

echo [card %CARD%] IPv6 %V6_ADDR%/%V6_PREFIX%, DNS IPv6 %V6_DNS%, route IPv6 %V6_ROUTE%, ARP tinh %ARP_IP%
call "%~dp0_card.bat" || goto card_xong
%MANG% -Lam goc -Muc ipv6
netsh interface ipv6 show addresses "%CARD%" | findstr /i /c:"%V6_ADDR%" >nul 2>&1 || netsh interface ipv6 add address "%CARD%" %V6_ADDR%/%V6_PREFIX%
netsh interface ipv6 set dnsservers name="%CARD%" static %V6_DNS% primary validate=no >nul
netsh interface ipv6 show route | findstr /i /c:"%V6_ROUTE%" >nul 2>&1 || netsh interface ipv6 add route %V6_ROUTE% "%CARD%" %V6_NEXTHOP%
netsh interface ipv4 show neighbors "%CARD%" | findstr /c:"%ARP_IP% " >nul 2>&1 || netsh interface ipv4 add neighbors "%CARD%" %ARP_IP% %ARP_MAC%
:card_xong

echo [NAT] %NAT_NAME% %NAT_PREFIX%
%MANG% -Lam nat_tao

echo [Wi-Fi] profile %WIFI_NAME% - mat khau gia, ket noi thu cong, khong bao gio tu noi
netsh wlan show profile name="%WIFI_NAME%" >nul 2>&1 || netsh wlan add profile filename="%~dp0bks_demo_wifi.xml" user=all

ipconfig /flushdns >nul
echo.
echo Kiem tra toan bo va luu MOC...
call "%~dp0check_all.bat" moc
exit /b 0
