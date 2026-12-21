@echo off
rem ==========================================================================================
rem  Kiem tra / tao / pha cac muc mang dung de demo "sao luu va ap lai cau hinh mang".
rem
rem    mang_demo.bat            menu
rem    mang_demo.bat kiemtra    xem 4 muc demo + IP, tuong lua, Defender (chi doc, khong can admin)
rem    mang_demo.bat tao        tao 4 muc demo (Administrator)
rem    mang_demo.bat pha        xoa 4 muc demo, gia lap may mat cau hinh (Administrator)
rem    mang_demo.bat don        don sach sau buoi demo, giong "pha" (Administrator)
rem
rem  4 muc demo, deu vo hai voi mang dang dung:
rem    hosts      10.254.254.10 kho-demo.local
rem    share SMB  BKS_Demo -> <thu muc demo>\ChiaSe (chi nguoi chay script duoc doc)
rem    route      10.254.254.0/24 qua default gateway hien tai, persistent (dai mang khong ai dung)
rem    portproxy  127.0.0.1:15000 -> 127.0.0.1:5000 (chi nghe loopback)
rem  Khong dong toi IP, DNS, tuong lua, Defender.
rem ==========================================================================================
setlocal EnableExtensions DisableDelayedExpansion

set "HOSTS=%SystemRoot%\System32\drivers\etc\hosts"
set "HOST_NAME=kho-demo.local"
set "HOST_IP=10.254.254.10"
set "SHARE=BKS_Demo"
set "ROUTE_NET=10.254.254.0"
set "ROUTE_MASK=255.255.255.0"
set "ROUTE_PREFIX=10.254.254.0/24"
set "PP_PORT=15000"
set "PP_TO_PORT=5000"
if defined DEMO_DIR (
    set "SHARE_DIR=%DEMO_DIR%\ChiaSe"
) else if exist "D:\DemoData\" (
    set "SHARE_DIR=D:\DemoData\ChiaSe"
) else if exist "D:\" (
    set "SHARE_DIR=D:\DemoData\ChiaSe"
) else (
    set "SHARE_DIR=C:\DemoData\ChiaSe"
)

set "ACTION=%~1"
if not "%ACTION%"=="" goto dispatch

:menu
echo.
echo   1. Kiem tra
echo   2. Tao 4 muc demo         (truoc khi sao luu)
echo   3. Pha 4 muc demo         (sau khi sao luu, truoc khi khoi phuc)
echo   4. Don sach sau demo
echo.
set "ACTION="
set /p "ACTION=Chon 1-4 (Enter de thoat): "
if "%ACTION%"=="" exit /b 0
if "%ACTION%"=="1" set "ACTION=kiemtra"
if "%ACTION%"=="2" set "ACTION=tao"
if "%ACTION%"=="3" set "ACTION=pha"
if "%ACTION%"=="4" set "ACTION=don"

:dispatch
if /i "%ACTION%"=="kiemtra" goto kiemtra
if /i "%ACTION%"=="tao" goto tao
if /i "%ACTION%"=="pha" goto pha
if /i "%ACTION%"=="don" goto pha
echo Lenh khong hop le: %ACTION%  (kiemtra ^| tao ^| pha ^| don)
exit /b 2

rem ------------------------------------------------------------------------------------------
:kiemtra
echo.
echo ===== 4 muc demo =====
findstr /i /c:"%HOST_NAME%" "%HOSTS%" >nul 2>&1 && (echo [CO]    hosts     : %HOST_IP% %HOST_NAME%) || (echo [THIEU] hosts     : %HOST_NAME%)
net share %SHARE% >nul 2>&1 && (echo [CO]    share SMB : %SHARE% -^> %SHARE_DIR%) || (echo [THIEU] share SMB : %SHARE%)
powershell -NoProfile -Command "if (Get-NetRoute -PolicyStore PersistentStore -DestinationPrefix '%ROUTE_PREFIX%' -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }" >nul 2>&1 && (echo [CO]    route     : %ROUTE_PREFIX% persistent) || (echo [THIEU] route     : %ROUTE_PREFIX%)
netsh interface portproxy show v4tov4 | findstr /c:"%PP_PORT%" >nul 2>&1 && (echo [CO]    portproxy : 127.0.0.1:%PP_PORT% -^> 127.0.0.1:%PP_TO_PORT%) || (echo [THIEU] portproxy : 127.0.0.1:%PP_PORT%)
echo.
echo ===== Chi xem, script khong thay doi =====
powershell -NoProfile -Command "Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -ne '127.0.0.1' } | Sort-Object InterfaceAlias | Format-Table InterfaceAlias, IPAddress, PrefixLength, PrefixOrigin -AutoSize | Out-String -Width 120"
netsh advfirewall show allprofiles state
powershell -NoProfile -Command "try { $s = Get-MpComputerStatus -ErrorAction Stop; 'Defender bao ve thoi gian thuc: ' + $s.RealTimeProtectionEnabled } catch { 'Defender: khong doc duoc' }"
exit /b 0

rem ------------------------------------------------------------------------------------------
:tao
call :can_admin || exit /b 1
call :lay_gateway || exit /b 1
echo Tao 4 muc demo...
findstr /i /c:"%HOST_NAME%" "%HOSTS%" >nul 2>&1 || (
    >>"%HOSTS%" echo(
    >>"%HOSTS%" echo %HOST_IP% %HOST_NAME%
)
if not exist "%SHARE_DIR%\" mkdir "%SHARE_DIR%"
if not exist "%SHARE_DIR%\doc_toi.txt" >"%SHARE_DIR%\doc_toi.txt" echo Thu muc chia se dung trong demo sao luu cau hinh.
net share %SHARE% >nul 2>&1 || net share %SHARE%="%SHARE_DIR%" /GRANT:%USERDOMAIN%\%USERNAME%,READ /REMARK:"Demo backup cau hinh" >nul
route -p add %ROUTE_NET% mask %ROUTE_MASK% %GW% metric 5 >nul 2>&1
netsh interface portproxy show v4tov4 | findstr /c:"%PP_PORT%" >nul 2>&1 || netsh interface portproxy add v4tov4 listenaddress=127.0.0.1 listenport=%PP_PORT% connectaddress=127.0.0.1 connectport=%PP_TO_PORT% >nul
ipconfig /flushdns >nul
goto kiemtra

rem ------------------------------------------------------------------------------------------
:pha
call :can_admin || exit /b 1
echo Xoa 4 muc demo...
findstr /i /c:"%HOST_NAME%" "%HOSTS%" >nul 2>&1 && (
    findstr /i /v /c:"%HOST_NAME%" "%HOSTS%" >"%TEMP%\bks_hosts.tmp"
    copy /y "%TEMP%\bks_hosts.tmp" "%HOSTS%" >nul
    del "%TEMP%\bks_hosts.tmp"
)
net share %SHARE% /delete /y >nul 2>&1
route delete %ROUTE_NET% mask %ROUTE_MASK% >nul 2>&1
netsh interface portproxy delete v4tov4 listenaddress=127.0.0.1 listenport=%PP_PORT% >nul 2>&1
ipconfig /flushdns >nul
goto kiemtra

rem ------------------------------------------------------------------------------------------
:can_admin
net session >nul 2>&1 && exit /b 0
echo Can chay bang quyen Administrator: chuot phai PowerShell / Command Prompt ^> Run as administrator.
exit /b 1

:lay_gateway
set "GW="
for /f "usebackq delims=" %%g in (`powershell -NoProfile -Command "(Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | Sort-Object RouteMetric | Select-Object -First 1).NextHop"`) do set "GW=%%g"
if not defined GW (
    echo Khong tim thay default gateway, khong tao route demo duoc.
    exit /b 1
)
exit /b 0
