@echo off
title Khoi phuc cau hinh mang
rem Hai may mat ket noi vi cau hinh mang bi doi: tra lai cau hinh da ghi nhan luc con noi duoc.
rem May co agent thi agent tu ghi nhan va tu tra lai. May kho khong co agent nen dung file nay.
cd /d "%~dp0"
net session >nul 2>&1 || (echo [LOI] Chay bang quyen Administrator! & pause & exit /b 1)
if not exist ".venv\Scripts\python.exe" (echo [LOI] Chua cai dat, chay install.bat truoc. & pause & exit /b 1)

:menu
echo.
echo   1. Ghi nhan cau hinh mang dang tot (lam luc hai may dang noi duoc voi nhau)
echo   2. Xem cau hinh da bi doi gi
echo   3. Tra lai cau hinh da ghi nhan
set "CHON="
set /p "CHON=Go so roi Enter, chi Enter de thoat: "
echo.
if not defined CHON exit /b 0
if "%CHON%"=="1" .venv\Scripts\python.exe -m agent.net_recovery save
if "%CHON%"=="2" .venv\Scripts\python.exe -m agent.net_recovery show
if "%CHON%"=="3" .venv\Scripts\python.exe -m agent.net_recovery restore
goto menu
