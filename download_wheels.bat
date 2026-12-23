@echo off
title Tai thu vien de cai offline
rem Cach goi: download_wheels.bat [server^|console^|dev], vai tro giong nhu install.bat
echo Chay tren may CO Internet de tai san cac goi (Windows 64-bit,
echo Python 3.11) vao thu muc "wheels", roi chep sang may khong co mang
echo va chay install.bat (cung vai tro).
echo.

cd /d "%~dp0"
set "ROLE=%~1"
if "%ROLE%"=="" set "ROLE=server"
set "REQ="
if /i "%ROLE%"=="server" set "REQ=requirements.txt"
if /i "%ROLE%"=="console" set "REQ=requirements-console.txt"
if /i "%ROLE%"=="dev" set "REQ=requirements-dev.txt"
if not defined REQ (
    echo [LOI] Vai tro "%ROLE%" khong hop le. Dung: download_wheels.bat [server^|console^|dev]
    exit /b 2
)
if not exist wheels mkdir wheels

rem Python nao cung tai duoc, nhung lenh python co khi khong nam tren PATH, con lenh py co khi tro toi ban da go
set PYBOOT=python
py --version > nul 2>&1 && set "PYBOOT=py"
py -3.11 --version > nul 2>&1 && set "PYBOOT=py -3.11"

%PYBOOT% -m pip download -r %REQ% --dest wheels --platform win_amd64 ^
    --python-version 311 --implementation cp --only-binary :all:
if errorlevel 1 (
    echo [LOI] Tai that bai. May nay can co Python va Internet.
    if not defined NO_PAUSE pause
    exit /b 1
)
echo [OK] Da tai %REQ% vao thu muc wheels.
if not defined NO_PAUSE pause
exit /b 0
