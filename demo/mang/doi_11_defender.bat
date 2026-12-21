@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0_cau_hinh.bat"
title DOI 11 - Windows Defender
call "%~dp0_admin.bat" "%~f0" || exit /b
echo ===== [11] DOI Windows Defender: dao bao ve thoi gian thuc =====
%MANG% -Lam goc -Muc defender
set "CUR="
for /f "usebackq tokens=*" %%i in (`powershell -NoProfile -Command "(Get-MpPreference).DisableRealtimeMonitoring"`) do set "CUR=%%i"
if /i "%CUR%"=="True" goto bat
if /i "%CUR%"=="False" goto tat
echo Khong doc duoc Windows Defender: may khong co Defender hoac dung phan mem diet virus khac.
goto xong

:tat
echo Real-time dang BAT -^> TAT  (DisableRealtimeMonitoring = True)
powershell -NoProfile -Command "Set-MpPreference -DisableRealtimeMonitoring $true"
goto kiem

:bat
echo Real-time dang TAT -^> BAT lai  (DisableRealtimeMonitoring = False)
powershell -NoProfile -Command "Set-MpPreference -DisableRealtimeMonitoring $false"

:kiem
set "MOI="
for /f "usebackq tokens=*" %%i in (`powershell -NoProfile -Command "(Get-MpPreference).DisableRealtimeMonitoring"`) do set "MOI=%%i"
if /i not "%MOI%"=="%CUR%" goto da_doi
echo [BI CHAN] Windows khong cho doi: Tamper Protection dang bat.
echo           Mo Windows Security ^> Virus ^& threat protection ^> Manage settings,
echo           tat Tamper Protection roi chay lai file nay.
goto xem

:da_doi
if /i "%MOI%"=="True" echo CANH BAO: may dang KHONG co bao ve thoi gian thuc cho den khi khoi phuc hoac chay don_dep.bat.

:xem
echo --- Sau khi doi:
%MANG% -Lam doc -Muc defender

:xong
if /i not "%~1"=="nopause" pause
exit /b 0
